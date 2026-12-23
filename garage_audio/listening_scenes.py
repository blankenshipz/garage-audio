"""Listening scenes: named, cut-only sound settings, and the private file that keeps them (stdlib only).

A scene is data: correction filters for the mains and the sub, a sub trim, a volume ceiling and a
duration. ``plan`` turns one into a complete worker configuration with ``listening_presets`` and
``dsp_model``, so the limits are the worker's own. A scene has no field for the limiter, protection,
crossover, outputs, headroom or a measurement level, so it cannot change them.

``SceneStore`` only keeps records; ``control_bridge`` applies them. A file that cannot be read back
exactly is reported and left alone, never overwritten.
"""
import copy
import json
import math
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path

from . import dsp_model, listening_presets, private_records
from .capability_registry import BOUNDS, PLAY_CAP_SECONDS, CapabilityError
from .dsp_snapshots import _refused_character

SCHEMA = 1
MAX_SCENES = 32
MAX_NAME, MAX_DESCRIPTION = 60, 300
MAX_BYTES = 512 * 1024
MAX_DURATION_MINUTES = PLAY_CAP_SECONDS // 60
VOLUME_CEILING = (1, BOUNDS['volume'][1])  # a ceiling of 0 would be a mute, which has its own tool
SCENE_ID = '[a-z0-9][a-z0-9_-]{0,39}'
FIELDS = ('id', 'name', 'description', 'filters', 'sub_trim_db', 'max_volume_pct', 'duration_minutes')
EMPTY = {'schema': SCHEMA, 'scenes': [], 'active': None, 'revert': None}
ACTIVE_FIELDS = {'id', 'name', 'applied_at', 'expires_at', 'max_volume_pct', 'configuration', 'sub_trim'}
REVERT_FIELDS = {'id', 'captured_at', 'configuration', 'active'}


def _preset(identifier):
    return listening_presets.public(listening_presets.get(identifier))['filters']


def _scene(identifier, name, description, filters, sub_trim_db=None, max_volume_pct=None, duration_minutes=None):
    return dict(zip(FIELDS, (identifier, name, description, filters, sub_trim_db, max_volume_pct, duration_minutes)))


BUILTINS = (
    _scene('reference', 'Reference / Flat', 'No correction EQ, and the subwoofer at your own trim',
           _preset('flat'), sub_trim_db=0),
    _scene('late_night', 'Late Night', 'Gently reduced bass and a volume ceiling, for listening while others sleep',
           {'mains': [{'type': 'Lowshelf', 'freq': 120, 'q': .7, 'gain': -4}],
            'sub': [{'type': 'Lowshelf', 'freq': 60, 'q': .7, 'gain': -4}]}, sub_trim_db=-4, max_volume_pct=40),
    _scene('speech_podcast', 'Speech & Podcast', 'Less subwoofer and low-mid warmth, so that voices are clear',
           _preset('builtin:vocal-clarity'), sub_trim_db=-6),
    _scene('garage_party', 'Garage Party', 'Full bass and treble with a light midrange cut, for a lively room',
           {'mains': [{'freq': 500, 'q': .6, 'gain': -2.5}], 'sub': []}, sub_trim_db=0, max_volume_pct=85,
           duration_minutes=MAX_DURATION_MINUTES),
    _scene('background_ambient', 'Background / Ambient', 'Soft treble and a low volume ceiling, easy to talk over',
           {'mains': [{'freq': 1000, 'q': .5, 'gain': -2}, {'type': 'Highshelf', 'freq': 5000, 'q': .7, 'gain': -3}],
            'sub': []}, sub_trim_db=-2, max_volume_pct=30),
)
BUILTIN_IDS = frozenset(scene['id'] for scene in BUILTINS)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def problems(scene):
    """Why this is not a valid scene: a list of reasons, empty if it is one."""
    if not isinstance(scene, dict) or set(scene) != set(FIELDS):
        return ['a scene has exactly the fields ' + ', '.join(FIELDS)]
    found = []
    if not isinstance(scene['id'], str) or not re.fullmatch(SCENE_ID, scene['id']):
        found.append('id: 1-40 lower-case letters, digits, "_" or "-", starting with a letter or digit')
    for field, low, high in (('name', 1, MAX_NAME), ('description', 0, MAX_DESCRIPTION)):
        text = scene[field]
        if not isinstance(text, str) or not low <= len(text.strip()) <= len(text) <= high:
            found.append(f'{field}: {low}-{high} characters, not blank')
        elif _refused_character(text) is not None:
            found.append(f'{field}: contains a control or invisible character')
    filters = scene['filters']
    if not isinstance(filters, dict) or set(filters) != {'mains', 'sub'}:
        found.append('filters: exactly mains and sub')
    else:
        for name, channel in (('mains', 'left'), ('sub', 'sub')):
            found += [f"filters.{name}: {p['reason']}" for p in dsp_model.check_filters(channel, filters[name])[1]]
    low, high = BOUNDS['sub_trim_db']
    if scene['sub_trim_db'] is not None and not (_number(scene['sub_trim_db']) and low <= scene['sub_trim_db'] <= high):
        found.append(f'sub_trim_db: {low} to {high} dB, cut-only')
    for field, (low, high) in (('max_volume_pct', VOLUME_CEILING), ('duration_minutes', (1, MAX_DURATION_MINUTES))):
        if scene[field] is not None and not (type(scene[field]) is int and low <= scene[field] <= high):
            found.append(f'{field}: a whole number from {low} to {high}')
    return found


def create(id, name, description='', filters=None, sub_trim_db=None, max_volume_pct=None, duration_minutes=None):
    """A checked custom scene, or CapabilityError. Nothing is clamped."""
    if id in BUILTIN_IDS:
        raise builtin_refusal(id)
    if filters is None or isinstance(filters, dict):
        filters = {'mains': [], 'sub': [], **(filters or {})}
    scene = _scene(id, name, description, copy.deepcopy(filters), sub_trim_db, max_volume_pct, duration_minutes)
    found = problems(scene)
    if found:
        raise CapabilityError('outside_safe_limits', 'The scene is not allowed: ' + '; '.join(found),
                              ['Correct the named fields; a scene can only cut'], problems=found)
    return scene


def builtin_refusal(identifier):
    return CapabilityError('scene_builtin', f'{identifier} is a built-in scene and cannot be changed or deleted',
                           ['Save your version as a custom scene with another id'])


def public(scene):
    return {**copy.deepcopy(scene), 'kind': 'builtin' if scene['id'] in BUILTIN_IDS else 'custom'}


def find(identifier, custom=()):
    scene = next((s for s in (*BUILTINS, *custom) if s['id'] == identifier), None)
    if scene is None:
        raise CapabilityError('scene_not_found', 'No such scene', ['Use an id from scene_list'])
    return scene


# ---- conversion ------------------------------------------------------------------------------
def sub_trim(spec):
    """The trim (dB) of the loudest routed sub, or None without one."""
    state = dsp_model.alignment_of(spec)
    return max((state[role]['trim_db'] for role in dsp_model.speakers(spec, 'sub')), default=None)


def plan(scene, spec, protection=None, active=None):
    """(configuration with the scene, notes, sub trim record). ``spec`` is not modified.

    A scene never raises the sub above the trim it had before any scene. ``active`` (the record of the
    active scene) supplies that trim, as long as the trim it set is still in place.
    """
    try:
        planned, notes = listening_presets.apply({'name': scene['name'], **scene['filters']}, spec, protection)
    except listening_presets.PresetIncompatible as error:
        raise CapabilityError('scene_not_supported', f'The device cannot reproduce this scene: {error}',
                              ['Choose another scene, or correct this one'], problems=error.problems) from None
    if any(spec.get('correction', {}).values()):
        notes.append('the scene replaces the present correction EQ, also a measured one; scene_revert brings it back')
    current = sub_trim(spec)
    if current is None:
        if scene['sub_trim_db'] is not None:
            notes.append('no subwoofer is routed: the sub trim of the scene is not used')
        return planned, notes, None
    known = (active or {}).get('sub_trim')
    own = known['own'] if known and known['applied'] == current else current
    wanted = own if scene['sub_trim_db'] is None else min(own, scene['sub_trim_db'])
    if scene['sub_trim_db'] is not None and wanted < scene['sub_trim_db']:
        notes.append(f"the sub trim is limited to your own {own:g} dB; the scene would allow {scene['sub_trim_db']:g} dB")
    if wanted != current:
        state, subs = dsp_model.alignment_of(planned), dsp_model.speakers(planned, 'sub')
        # Two subs move together: a level difference between them is kept.
        trims = {role: value['trim_db'] + (wanted - current if role in subs else 0) for role, value in state.items()}
        result = dsp_model.alignment_to_worker_spec(None, trims, planned, protection)
        if not result['ok']:
            reasons = [p['reason'] for p in result['incompatibilities']]
            raise CapabilityError('scene_not_supported', 'The device cannot reproduce this scene: ' + '; '.join(reasons),
                                  ['Choose another scene, or correct this one'], problems=reasons)
        planned = result['spec']
    return planned, notes, {'own': own, 'applied': sub_trim(planned)}


# ---- storage ---------------------------------------------------------------------------------
def _usable_active(value):
    if value is None:
        return True
    return (isinstance(value, dict) and set(value) == ACTIVE_FIELDS
            and isinstance(value['id'], str) and isinstance(value['name'], str)
            and isinstance(value['configuration'], dict)
            and _number(value['applied_at']) and (value['expires_at'] is None or _number(value['expires_at']))
            and (value['max_volume_pct'] is None or type(value['max_volume_pct']) is int)
            and (value['sub_trim'] is None or (isinstance(value['sub_trim'], dict)
                                               and set(value['sub_trim']) == {'own', 'applied'}
                                               and all(map(_number, value['sub_trim'].values())))))


def _usable_revert(value):
    if value is None:
        return True
    return (isinstance(value, dict) and set(value) == REVERT_FIELDS and isinstance(value['id'], str)
            and _number(value['captured_at']) and isinstance(value['configuration'], dict)
            and bool(value['configuration']) and _usable_active(value['active']))


def _usable(data):
    if not isinstance(data, dict) or set(data) != set(EMPTY) or data['schema'] != SCHEMA:
        return False
    scenes = data['scenes']
    return (isinstance(scenes, list) and len(scenes) <= MAX_SCENES and not any(map(problems, scenes))
            and len({s['id'] for s in scenes} | BUILTIN_IDS) == len(scenes) + len(BUILTINS)
            and _usable_active(data['active']) and _usable_revert(data['revert']))


class SceneStore:
    """``{'schema', 'scenes', 'active', 'revert'}`` in one private file, replaced as a whole."""

    def __init__(self, path):
        self.path, self.lock = Path(path), threading.Lock()

    @contextmanager
    def _directory(self):
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            private_records.check(os.fstat(fd), True)
            yield fd
        finally:
            os.close(fd)

    def _read(self):
        """Only an absent file (or directory) counts as empty."""
        try:
            try:
                with self._directory() as fd:
                    data = private_records.read(fd, self.path.name, MAX_BYTES)
            except FileNotFoundError:
                return copy.deepcopy(EMPTY)
            if not _usable(data):
                raise ValueError('Scene file invalid')
            return data
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise CapabilityError('scenes_unreadable', 'The scene file cannot be read; it was left as it is',
                                  [f'The owner checks {self.path.name} in the dashboard state directory: a private '
                                   'file (mode 600) with valid content, in a private directory (mode 700). Move a '
                                   'damaged file away to start again']) from None

    def _write(self, data):
        try:
            encoded = json.dumps(data, allow_nan=False).encode()
            if not _usable(data) or len(encoded) > MAX_BYTES:  # it would make the whole file unreadable
                raise ValueError('Scene file invalid')
            with self._directory() as fd:
                private_records.write(fd, self.path.name, encoded)  # temporary file, fsync, rename; mode 0600
        except (OSError, ValueError, TypeError):
            raise CapabilityError('scenes_not_saved', 'The scene file could not be written; it was left as it is',
                                  ['Check the free space and permissions of the dashboard state directory']) from None

    def read(self):
        with self.lock:
            return self._read()

    def save(self, scene):
        """Create or replace a custom scene. True if it is new."""
        with self.lock:
            data = self._read()
            index = next((i for i, s in enumerate(data['scenes']) if s['id'] == scene['id']), None)
            if index is not None:
                data['scenes'][index] = scene
            elif len(data['scenes']) >= MAX_SCENES:
                raise CapabilityError('scene_limit', 'The scene store is full; nothing is deleted automatically',
                                      ['Delete a scene that is no longer needed with scene_delete'], maximum=MAX_SCENES)
            else:
                data['scenes'].append(scene)
            self._write(data)
            return index is None

    def delete(self, identifier):
        if identifier in BUILTIN_IDS:
            raise builtin_refusal(identifier)
        with self.lock:
            data = self._read()
            scene = find(identifier, data['scenes'])
            data['scenes'].remove(scene)
            self._write(data)
            return scene

    def set_state(self, active, revert):
        """Replace the active scene and the revert snapshot; the scenes stay."""
        with self.lock:
            self._write({**self._read(), 'active': active, 'revert': revert})


def _self_check():
    """A built-in scene that is not allowed is a programming error: fail at import, not at apply."""
    for scene in BUILTINS:
        found = problems(scene)
        if found:
            raise ValueError(f"{scene['id']}: " + '; '.join(found))
        for base in listening_presets.CHECK_SPECS:
            plan(scene, base)


_self_check()
