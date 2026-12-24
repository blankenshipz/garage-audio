"""Acoustic measurement history, comparison and drift as ops tools, in both modes (stdlib only).

Like acoustics_ops.py: no sound, no contact with the dashboard or CamillaDSP. The snapshots are in one private file in
the ``state_dir`` of this server. ``acoustic_history`` validates, stores and calculates; this module refuses private
values, which the engine would only redact in part, holds the write lock of the ops server and adds the guidance.
Guidance is to cut or to move something, never to boost.
"""
import re
import unicodedata
from pathlib import Path

from .. import acoustic_history, audit_report, profile_bundles, source_routing
from .errors import OpsError

SILENT = {'playback_started': False, 'live_sound_changed': False}
EQ_POLICY = {'eq_policy': 'cut_only', 'do_not_boost': True}
DEFAULT_LIMIT = 20
RECORD_OPTIONS = ('tags', 'notes', 'source', 'topology', 'active_scene', 'metrics', 'dsp_summary', 'recorded_at')
CHECKED = ('label', 'notes', 'tags', 'source', 'topology', 'active_scene', 'dsp_summary')
DRIVE = re.compile(r'(?<![A-Za-z])[A-Za-z]:[\\/]')  # also a bare one, which the shared rules let pass
# What to do about a level that rose or fell: (action, guidance).
RISE = ('cut_only_peq_candidate', 'The level rose. If it is now a peak, move the speaker or the listener, or cut it '
        'with cut-only EQ.')
FALL = ('reposition_only', 'The level fell. Do not boost it: check the positions of the speakers, the listener and the '
        'microphone, move what changed, then measure again.')


def _invalid(message):
    return OpsError('invalid_argument', message)


# ---- storage -------------------------------------------------------------------------------
def _unusable(error):
    return OpsError('storage_failed', f'The state directory cannot be used: {error.strerror or "failed"}')


def _open(ctx):
    """The store and its whole list, newest first and without bands. A damaged file is refused here, so that every later
    refusal of the engine is about an argument."""
    store = acoustic_history.AcousticHistoryStore(Path(ctx.config.state_dir) / acoustic_history.DEFAULT_FILENAME)
    try:
        return store, store.list_snapshots()
    except acoustic_history.AcousticHistoryError as error:
        raise OpsError('storage_invalid', f'{error}. It was not changed') from None
    except OSError as error:
        raise _unusable(error) from None


def _run(function, *args, **options):
    """Call the engine and translate its refusals. No message has a path or repeats a private value."""
    try:
        return function(*args, **options)
    except acoustic_history.SnapshotNotFound as error:
        raise OpsError('not_found', str(error)) from None
    except acoustic_history.AcousticHistoryError as error:
        raise _invalid(str(error)) from None
    except OSError as error:
        raise _unusable(error) from None


def _check_ids(args, names, listed):
    """Say which of the ids is malformed or unknown."""
    known = {snapshot['id'] for snapshot in listed['snapshots']}
    for name in names:
        if name not in args:
            continue
        if not acoustic_history._ID.fullmatch(args[name]):
            raise _invalid(f'{name}: 32 lower-case hexadecimal characters, an id from acoustic_history_list')
        if args[name] not in known:
            raise OpsError('not_found', f'{name}: there is no such acoustic snapshot')


# ---- private values ------------------------------------------------------------------------
def _found(text):
    """What in a text belongs to one host or looks like a secret: a list of labels. The engine drops invisible
    characters, which could join the parts of an address, so the text is also searched without them."""
    visible = ''.join(c for c in text if c in '\n\t' or unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    labels = set()
    for version in {text, visible}:
        found = set(source_routing._private(version))
        if DRIVE.search(version):
            found.add('file path')
        if not found and (audit_report._spans(version) or acoustic_history.redact_text(version) != version):
            found.add('private value')
        labels |= found
    return sorted(labels)


def _refuse_private(value, where):
    """Refuse host-specific and secret values at any depth. The message names the place, never the value."""
    if isinstance(value, str):
        if found := _found(value):
            raise _invalid(f'{where}: contains a host-specific or secret value ({", ".join(found)})')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _refuse_private(item, f'{where}[{index}]')
    elif isinstance(value, dict):
        for key, item in value.items():
            inside = f"{where}.{'?' if _found(key) else profile_bundles._part(key)}"
            _refuse_private(key, inside)
            secret = acoustic_history._SECRET_KEY.search(key.strip()) and not (item is None or isinstance(item, bool))
            # A section such as "devices" may hold numbers that say nothing about the host; a name in it does.
            if secret or (profile_bundles._host_key(key) and isinstance(item, str) and item.strip()):
                raise _invalid(f'{inside}: this field holds a host-specific or secret value; leave it out')
            _refuse_private(item, inside)


# ---- guidance ------------------------------------------------------------------------------
def _affected(bands, threshold):
    """Neighbouring bands that moved the same way by at least ``threshold`` dB, as ranges."""
    ranges, previous = [], 0
    for band in bands:
        delta = band['delta_db']
        direction = 0 if abs(delta) < threshold else 1 if delta > 0 else -1
        if direction and direction == previous:
            item = ranges[-1]
            item['high_hz'], item['band_count'] = band['freq_hz'], item['band_count'] + 1
            if abs(delta) > abs(item['max_shift_db']):
                item['max_shift_db'], item['max_shift_hz'] = delta, band['freq_hz']
        elif direction:
            action, guidance = RISE if direction > 0 else FALL
            ranges.append({'low_hz': band['freq_hz'], 'high_hz': band['freq_hz'], 'band_count': 1,
                           'direction': 'rise' if direction > 0 else 'fall', 'max_shift_db': delta,
                           'max_shift_hz': band['freq_hz'], 'action': action, 'do_not_boost': True,
                           'guidance': guidance})
        previous = direction
    return ranges


def _guidance(comparison, threshold):
    """The affected ranges, and advice for them in plain words."""
    bands = comparison['bands']
    affected = _affected(bands, threshold)
    advice = []
    if len(bands) > 1 and affected and affected[0]['band_count'] == len(bands):
        advice.append('Every band moved the same way: first check that the playback level and the microphone position '
                      'were the same.')
    return affected, advice + list(dict.fromkeys(item['guidance'] for item in affected))


# ---- tools ---------------------------------------------------------------------------------
def history_list(ctx, args):
    _, listed = _open(ctx)
    found = listed['snapshots']
    if 'tag' in args:
        tag = _run(acoustic_history._tags, [args['tag']])[0]
        found = [snapshot for snapshot in found if tag in snapshot['tags']]
    if 'source' in args:
        source = ' '.join(args['source'].split()).casefold()
        if not source:
            raise _invalid('source: must not be blank')
        found = [snapshot for snapshot in found if snapshot['source'].casefold() == source]
    return {'ok': True, 'total': listed['total'], 'matching': len(found), 'max_snapshots': listed['max_snapshots'],
            'reference_id': listed['reference_id'], 'snapshots': found[:args.get('limit', DEFAULT_LIMIT)], **SILENT}


def history_get(ctx, args):
    store, listed = _open(ctx)
    _check_ids(args, ('snapshot_id',), listed)
    return {'ok': True, 'snapshot': _run(store.get_snapshot, args['snapshot_id']), **SILENT}


def history_record(ctx, args):
    for name in CHECKED:  # before the lock, which writes a file
        if name in args:
            _refuse_private(args[name], name)
    with ctx.exclusive():
        store, before = _open(ctx)
        snapshot = _run(store.record_snapshot, args['label'], args['bands'],
                        **{name: args[name] for name in RECORD_OPTIONS if name in args})
        _, after = _open(ctx)
    kept = {item['id'] for item in after['snapshots']}
    return {'ok': True, 'snapshot': snapshot, 'total': after['total'], 'max_snapshots': after['max_snapshots'],
            'dropped_snapshot_ids': [item['id'] for item in before['snapshots'] if item['id'] not in kept], **SILENT}


def history_compare(ctx, args):
    store, listed = _open(ctx)
    _check_ids(args, ('before_id', 'after_id'), listed)
    comparison = _run(store.compare_snapshots, args['before_id'], args['after_id'])
    threshold = acoustic_history.DEFAULT_THRESHOLDS['max_band_shift_db']
    affected, advice = _guidance(comparison, threshold)
    return {'ok': True, 'comparison': comparison, 'affected_threshold_db': threshold, 'affected_bands': affected,
            'guidance': advice or [f'No band moved by {threshold:g} dB or more, so no correction is suggested.'],
            **EQ_POLICY, **SILENT}


def history_drift(ctx, args):
    store, listed = _open(ctx)
    _check_ids(args, ('snapshot_id', 'reference_id'), listed)
    result = _run(store.detect_drift, args.get('snapshot_id'), args.get('reference_id'), args.get('thresholds'))
    # The actions of the engine are guidance here too; this server has one list of advice.
    actions = result.pop('recommended_actions')
    if result['status'] == 'insufficient_data':
        severity, affected = 'unknown', []
        guidance = ['Record another measurement with acoustic_history_record, or choose two different snapshots.']
    else:
        levels = {finding['severity'] for finding in result['findings']}
        severity = 'critical' if 'critical' in levels else 'warning' if levels else 'none'
        affected, advice = _guidance(result['comparison'], result['thresholds']['max_band_shift_db'])
        guidance = actions + advice
    return {'ok': True, **result, 'severity': severity, 'affected_bands': affected, 'guidance': guidance,
            **EQ_POLICY, **SILENT}
