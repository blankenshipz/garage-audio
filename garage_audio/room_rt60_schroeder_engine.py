"""Octave-band reverberation, Schroeder frequency and critical distance of a garage (stdlib only).

A setup is a rectangular room whose six faces have a material, optional patches of other materials and one optional
roll-up door. ``analyze`` gives the RT60 per octave band after Sabine, Eyring and Fitzroy, the Schroeder frequency, the
critical distance, the direct-to-reverberant ratio and the bass ratio. ``compare_door`` closes and opens the door,
``size_treatment`` sizes 4 inch mineral wool, and ``dsp_config`` builds a cut-only CamillaDSP configuration, which
``dsp_linter`` has to pass without a warning.

Axes: x is the length (front and rear faces), y the width (left and right), z the height (floor and ceiling).

Every refusal is a ``RoomRt60Error``, a ``ValueError``; a value outside of a limit is refused and never clamped. Nothing
here opens an audio device or a network connection, writes a file, plays or applies anything.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import stat
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.room_rt60_schroeder_engine'

BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)
MID_BANDS = (2, 3)                          # 500 and 1000 Hz
SABINE = 0.161                              # s/m
SCHROEDER = 2000.0
CRITICAL_DISTANCE = 0.057
# Energy attenuation of air in 1/m, 20 C and 50% humidity. Below 2 kHz it is negligible in a garage and left out.
AIR_M = (0.0, 0.0, 0.0, 0.0, 0.0019, 0.0058)

# Absorption per band. The guide says where the values come from and which of them are assumptions.
MATERIALS = {
    'bare_concrete': (0.01, 0.01, 0.02, 0.02, 0.02, 0.03),
    'painted_cinderblock': (0.10, 0.05, 0.06, 0.07, 0.09, 0.08),
    'drywall_on_studs': (0.29, 0.10, 0.05, 0.04, 0.07, 0.09),
    'steel_garage_door': (0.15, 0.10, 0.06, 0.05, 0.04, 0.04),
    'insulated_garage_door': (0.25, 0.15, 0.08, 0.06, 0.05, 0.05),
    'exposed_wood_joists': (0.25, 0.20, 0.15, 0.12, 0.12, 0.12),
    'open_door_aperture': (1.0,) * 6,
    'mineral_wool_2in': (0.17, 0.86, 0.99, 0.99, 0.99, 0.98),
    'mineral_wool_4in': (0.84, 0.99, 0.99, 0.99, 0.99, 0.97),
    'heavy_shop_curtain': (0.14, 0.35, 0.55, 0.72, 0.70, 0.65),
    'parked_vehicle_area': (0.20, 0.15, 0.12, 0.10, 0.10, 0.10),
}
TREATMENT_MATERIAL = 'mineral_wool_4in'
OPEN = 'open_door_aperture'

AXES = {'x': ('front', 'rear'), 'y': ('left', 'right'), 'z': ('floor', 'ceiling')}
FACES = tuple(face for pair in AXES.values() for face in pair)
DOOR_FACES = ('front', 'rear', 'left', 'right')
MODELS = ('sabine', 'eyring', 'fitzroy')

# Judgements.
BOOMY_ABOVE = 1.2                           # bass ratio
HARSH_BELOW = 0.9
FLUTTER_RATIO = 1.5                         # midband Fitzroy / Eyring from which one axis dominates the decay
NARROW_Q = 3.0                              # a narrower peaking cut belongs below the Schroeder frequency

# Input limits. Sizes outside are typing errors, not garages.
SIZE_M = (0.5, 100.0)
SPEAKER_Q = (0.1, 100.0)
DISTANCE_M = (0.01, 100.0)
TARGET_S = (0.05, 10.0)
MAX_INPUT_BYTES = 64 * 1024
MAX_ITEMS = 16

# Hard bounds of the configuration.
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
LIMITER_DBFS = (-12.0, -0.1)
FILTER_TYPES = {'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf', 'peaking': 'Peaking'}
MIN_CUT_DB = -40.0
# Automatic taming: half of the reverberant excess, at most this much.
MAX_AUTO_CUT_DB = 4.0
LOW_SHELF_HZ, HIGH_SHELF_HZ, AUTO_SHELF_Q = 250.0, 2000.0, 0.5
# CamillaDSP changed the spelling of the sample formats in version 4; each version refuses the other one.
SAMPLE_FORMATS = {'2.1': 'S32LE', '4.1': 'S32_LE'}

NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
SAFETY_NOTE = 'Calculated, not measured. No sound was played and no setting was applied.'


class RoomRt60Error(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(RoomRt60Error):
    """A request that breaks a hard limit of the configuration."""

    def __init__(self, message):
        super().__init__(f'Refused: {message}', 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
def _finite(value, field):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:
        pass
    raise RoomRt60Error(f'{field}: must be a finite number')


def _number(value, field, limits, unit=''):
    number = _finite(value, field)
    if not limits[0] <= number <= limits[1]:
        raise RoomRt60Error(f'{field}: must be from {limits[0]:g} to {limits[1]:g} {unit}'.rstrip())
    return number


def _positive(value, field):
    number = _finite(value, field)
    if not number > 0:
        raise RoomRt60Error(f'{field}: must be above 0')
    return number


def _absorption(value, field):
    return _number(value, field, (0.0, 1.0))


def _object(value, field, allowed, required=()):
    if type(value) is not dict:
        raise RoomRt60Error(f'{field}: must be an object')
    if any(key not in allowed for key in value):
        raise RoomRt60Error(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    for key in required:
        if key not in value:
            raise RoomRt60Error(f'{field}.{key}: is missing', 'missing_field')
    return value


def _list(value, field, low, high):
    if type(value) not in (list, tuple) or not low <= len(value) <= high:
        raise RoomRt60Error(f'{field}: must be a list of {low} to {high} items' if low != high else
                            f'{field}: must be a list of {low} items')
    return value


def _choice(value, field, allowed, code='invalid_argument'):
    if type(value) is not str or value not in allowed:
        raise RoomRt60Error(f"{field}: must be one of {', '.join(allowed)}", code)
    return value


def _name(value, field):
    if type(value) is not str or not NAME.fullmatch(value):
        raise RoomRt60Error(f'{field}: must be 1 to 64 letters, digits, _, . or - and start with a letter or digit')
    return value


@dataclasses.dataclass(frozen=True)
class Filter:
    type: str
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class Door:
    face: str
    width_m: float
    height_m: float
    material: str
    open: bool

    @property
    def area_m2(self):
        return self.width_m * self.height_m


@dataclasses.dataclass(frozen=True)
class Setup:
    """A checked setup. Build it with ``parse_setup``."""
    name: str
    length_m: float
    width_m: float
    height_m: float
    bases: dict             # face: material
    patches: tuple          # (face, material, area)
    door: object            # Door or None
    materials: dict         # all of them, with the ones of the input
    speaker_q: float
    listening_distance_m: float
    model: str
    target_rt60_s: float
    cover: str
    eq: object              # a tuple of Filter, or None for the automatic cuts
    limiter_dbfs: float

    @property
    def volume_m3(self):
        return self.length_m * self.width_m * self.height_m

    @property
    def surface_m2(self):
        return sum(self.face_area(face) for face in FACES)

    def face_area(self, face):
        return {'x': self.width_m * self.height_m, 'y': self.length_m * self.height_m,
                'z': self.length_m * self.width_m}[_axis_of(face)]

    def base_area(self, face):
        """What the door and the patches leave of a face."""
        used = [area for where, _, area in self.patches if where == face]
        if self.door and self.door.face == face:
            used.append(self.door.area_m2)
        return max(0.0, self.face_area(face) - sum(used))

    def areas(self, face):
        """[(material, area)] of a face."""
        found = [(self.bases[face], self.base_area(face))]
        found += [(material, area) for where, material, area in self.patches if where == face]
        if self.door and self.door.face == face:
            found.append((OPEN if self.door.open else self.door.material, self.door.area_m2))
        return found

    def face_sabins(self, face, band):
        return sum(area * self.materials[material][band] for material, area in self.areas(face))


def _axis_of(face):
    return next(axis for axis, pair in AXES.items() if face in pair)


def _parse_filter(value, index):
    field = f'eq[{index}]'
    _object(value, field, ('type', 'freq_hz', 'q', 'gain_db'), ('type', 'freq_hz', 'q', 'gain_db'))
    item = Filter(_choice(value['type'], f'{field}.type', tuple(FILTER_TYPES)),
                  _number(value['freq_hz'], f'{field}.freq_hz', (10.0, 20000.0), 'Hz'),
                  _number(value['q'], f'{field}.q', (0.1, 20.0)), _finite(value['gain_db'], f'{field}.gain_db'))
    if item.gain_db > MAX_EQ_GAIN_DB:
        raise UnsafeRequestError(f'{field}.gain_db: {item.gain_db:g} dB is a boost; only cuts are allowed')
    if item.gain_db < MIN_CUT_DB:
        raise RoomRt60Error(f'{field}.gain_db: must be from {MIN_CUT_DB:g} to 0 dB')
    if item.type != 'peaking' and item.q > MAX_SHELF_Q:
        raise UnsafeRequestError(f'{field}.q: a shelf Q above {MAX_SHELF_Q} overshoots into a boost')
    return item


def _parse_materials(value):
    if type(value) is not dict or len(value) > MAX_ITEMS:
        raise RoomRt60Error(f'materials: must be an object of at most {MAX_ITEMS} materials')
    found = dict(MATERIALS)
    for name, bands in value.items():
        _name(name, 'materials')
        if name in MATERIALS:
            raise RoomRt60Error(f'materials.{name}: is built in; choose another name')
        found[name] = tuple(_absorption(item, f'materials.{name}[{BANDS_HZ[index]} Hz]')
                            for index, item in enumerate(_list(bands, f'materials.{name}', 6, 6)))
    return found


def _parse_door(value, materials):
    _object(value, 'door', ('face', 'width_m', 'height_m', 'material', 'open'),
            ('face', 'width_m', 'height_m', 'material'))
    is_open = value.get('open', False)
    if type(is_open) is not bool:
        raise RoomRt60Error('door.open: must be true or false')
    material = _choice(value['material'], 'door.material', tuple(materials), 'unknown_material')
    if material == OPEN:
        raise RoomRt60Error('door.material: name what the closed door is made of, and use door.open')
    return Door(_choice(value['face'], 'door.face', DOOR_FACES), _positive(value['width_m'], 'door.width_m'),
                _positive(value['height_m'], 'door.height_m'), material, is_open)


_FIELDS = ('name', 'room', 'surfaces', 'door', 'materials', 'speaker_q', 'listening_distance_m', 'model', 'treatment',
           'eq', 'limiter_dbfs')


def parse_setup(value):
    """The checked ``Setup`` of a dict, or of a preset by its name."""
    if isinstance(value, Setup):
        return value
    if isinstance(value, str):
        value = preset_data(value)
    _object(value, 'setup', _FIELDS, ('room', 'surfaces', 'listening_distance_m'))
    sizes = ('length_m', 'width_m', 'height_m')
    room = _object(value['room'], 'room', sizes, sizes)
    length, width, height = (_number(room[name], f'room.{name}', SIZE_M, 'm') for name in sizes)
    materials = _parse_materials(value.get('materials', {}))
    bases, patches = {}, []
    for face, item in _object(value['surfaces'], 'surfaces', FACES, FACES).items():
        field = f'surfaces.{face}'
        _object(item, field, ('material', 'patches'), ('material',))
        bases[face] = _choice(item['material'], f'{field}.material', tuple(materials), 'unknown_material')
        for index, patch in enumerate(_list(item.get('patches', []), f'{field}.patches', 0, MAX_ITEMS)):
            where = f'{field}.patches[{index}]'
            _object(patch, where, ('material', 'area_m2'), ('material', 'area_m2'))
            patches.append((face, _choice(patch['material'], f'{where}.material', tuple(materials),
                                          'unknown_material'), _positive(patch['area_m2'], f'{where}.area_m2')))
    door = None if value.get('door') is None else _parse_door(value['door'], materials)
    treatment = _object(value.get('treatment', {}), 'treatment', ('target_rt60_s', 'cover'))
    eq = value.get('eq')
    if eq is not None:
        eq = tuple(_parse_filter(item, index) for index, item in enumerate(_list(eq, 'eq', 0, MAX_ITEMS)))
    limiter = _finite(value.get('limiter_dbfs', -1.0), 'limiter_dbfs')
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        raise UnsafeRequestError(f'limiter_dbfs: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS')
    setup = Setup(
        name=_name(value.get('name', 'room'), 'name'), length_m=length, width_m=width, height_m=height, bases=bases,
        patches=tuple(patches), door=door, materials=materials,
        speaker_q=_number(value.get('speaker_q', 2.0), 'speaker_q', SPEAKER_Q),
        listening_distance_m=_number(value['listening_distance_m'], 'listening_distance_m', DISTANCE_M, 'm'),
        model=_choice(value.get('model', 'eyring'), 'model', MODELS),
        target_rt60_s=_number(treatment.get('target_rt60_s', 0.45), 'treatment.target_rt60_s', TARGET_S, 's'),
        cover=_choice(treatment.get('cover', 'ceiling'), 'treatment.cover', FACES), eq=eq, limiter_dbfs=limiter)
    if door:
        wall = length if door.face in AXES['y'] else width
        if door.width_m > wall or door.height_m > height:
            raise RoomRt60Error(f'door: is larger than the {door.face} wall')
    for face in FACES:
        used = sum(area for _, area in setup.areas(face)[1:])
        if used > setup.face_area(face) * (1 + 1e-9):
            raise RoomRt60Error(f'surfaces.{face}: the door and the patches are larger than the face')
    return setup


def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise RoomRt60Error('input: a JSON object has the same key twice', 'invalid_json')
        found[key] = value
    return found


def _no_constant(_):
    raise RoomRt60Error('input: NaN and Infinity are not JSON numbers', 'invalid_json')


def parse_json(text):
    """The object in a JSON text (str or bytes). ``parse_setup`` checks what is in it."""
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except RoomRt60Error:
        raise
    except (ValueError, RecursionError):
        raise RoomRt60Error('input: is not valid JSON', 'invalid_json') from None
    if type(value) is not dict:
        raise RoomRt60Error('input: must be a JSON object', 'invalid_json')
    return value


def read_input(path):
    """The JSON object in a regular file."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise RoomRt60Error('input: is not a regular file', 'file_unreadable')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise RoomRt60Error(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except RoomRt60Error:
        raise
    except ValueError:                      # a null byte in the path
        raise RoomRt60Error('input: is not a usable path', 'file_unreadable') from None
    if len(data) > MAX_INPUT_BYTES:
        raise RoomRt60Error(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'invalid_json')
    return parse_json(data)


# ---- physics -------------------------------------------------------------------------------------
def _air(air_m):
    number = _finite(air_m, 'air_m')
    if number < 0:
        raise RoomRt60Error('air_m: must not be below 0')
    return number


def _eyring_exponent(alpha):
    """-ln(1 - alpha), infinite for a surface that absorbs everything."""
    return math.inf if alpha >= 1 else -math.log1p(-alpha)


def _decay(volume, absorption):
    """0.161 V / A. No absorption: infinite. Everything absorbed: 0."""
    return math.inf if absorption <= 0 else SABINE * volume / absorption


def sabine_rt60(volume_m3, sabins_m2, air_m=0.0):
    """0.161 V / (A + 4 m V) in seconds."""
    volume, sabins = _positive(volume_m3, 'volume_m3'), _finite(sabins_m2, 'sabins_m2')
    if sabins < 0:
        raise RoomRt60Error('sabins_m2: must not be below 0')
    return _decay(volume, sabins + 4 * _air(air_m) * volume)


def eyring_rt60(volume_m3, surface_m2, alpha_bar, air_m=0.0):
    """0.161 V / (-S ln(1 - alpha_bar) + 4 m V) in seconds; 0 when alpha_bar is 1. ``alpha_bar`` is without the air."""
    volume, surface = _positive(volume_m3, 'volume_m3'), _positive(surface_m2, 'surface_m2')
    alpha = _absorption(alpha_bar, 'alpha_bar')
    return _decay(volume, surface * _eyring_exponent(alpha) + 4 * _air(air_m) * volume)


def fitzroy_rt60(volume_m3, axes, air_m=0.0):
    """Eyring for each axis, weighted with its share of the surface. ``axes``: [(area of the pair, mean alpha)]."""
    pairs = [(_positive(area, 'axis area'), alpha) for area, alpha in axes]
    if not pairs:
        raise RoomRt60Error('axes: must not be empty')
    total = sum(area for area, _ in pairs)
    return sum(area / total * eyring_rt60(volume_m3, total, alpha, air_m) for area, alpha in pairs)


def schroeder_hz(rt60_s, volume_m3):
    rt60 = _finite(rt60_s, 'rt60_s')
    if rt60 < 0:
        raise RoomRt60Error('rt60_s: must not be below 0')
    return SCHROEDER * math.sqrt(rt60 / _positive(volume_m3, 'volume_m3'))


def critical_distance_m(speaker_q, volume_m3, rt60_s):
    """Where the direct and the reverberant sound are equally loud. RT60 must be above 0."""
    return CRITICAL_DISTANCE * math.sqrt(_positive(speaker_q, 'speaker_q') * _positive(volume_m3, 'volume_m3')
                                         / _positive(rt60_s, 'rt60_s'))


def direct_to_reverberant_db(critical_m, distance_m):
    """10 log10((Dc / r)^2)"""
    return 20 * math.log10(_positive(critical_m, 'critical_m') / _positive(distance_m, 'distance_m'))


def bass_ratio(rt60_s):
    """(RT125 + RT250) / (RT500 + RT1000) of the six bands; None if it has no value."""
    values = [float(item) for item in _list(rt60_s, 'rt60_s', 6, 6)]
    low, mid = sum(values[:2]), sum(values[index] for index in MID_BANDS)
    return low / mid if mid > 0 and math.isfinite(low) and math.isfinite(mid) else None


def classify_bass(ratio):
    if ratio is None:
        return 'undefined'
    return 'boomy_bass' if ratio > BOOMY_ABOVE else 'bright_harsh' if ratio < HARSH_BELOW else 'balanced'


def _rt60(setup, model, band, panel_m2=0.0):
    """RT60 of a band. ``panel_m2`` of mineral wool replace the base material of the face to cover."""
    sabins = {face: setup.face_sabins(face, band) for face in FACES}
    if panel_m2:
        sabins[setup.cover] += panel_m2 * _gain_per_m2(setup, band)
    volume, surface, air = setup.volume_m3, setup.surface_m2, AIR_M[band]
    if model == 'sabine':
        return sabine_rt60(volume, sum(sabins.values()), air)
    if model == 'eyring':
        return eyring_rt60(volume, surface, min(1.0, sum(sabins.values()) / surface), air)
    axes = []
    for pair in AXES.values():
        area = sum(setup.face_area(face) for face in pair)
        axes.append((area, min(1.0, sum(sabins[face] for face in pair) / area)))
    return fitzroy_rt60(volume, axes, air)


def rt60_bands(setup, model=None):
    """RT60 of the six bands with one model."""
    setup = parse_setup(setup)
    return [_rt60(setup, _choice(model or setup.model, 'model', MODELS), band) for band in range(6)]


def _mid(values):
    return sum(values[band] for band in MID_BANDS) / len(MID_BANDS)


# ---- treatment -----------------------------------------------------------------------------------
def _gain_per_m2(setup, band):
    """What a square metre of mineral wool adds to the material that it hides."""
    return setup.materials[TREATMENT_MATERIAL][band] - setup.materials[setup.bases[setup.cover]][band]


def _size(setup):
    """The smallest panel area for the midband target, or None if the model does not get there."""
    def midband(area):
        return sum(_rt60(setup, setup.model, band, area) for band in MID_BANDS) / len(MID_BANDS)

    if midband(0.0) <= setup.target_rt60_s:
        return 0.0
    gains = [_gain_per_m2(setup, band) for band in MID_BANDS]
    if min(gains) <= 0:
        return None
    # The formula is followed beyond the free area of the face, up to a mean absorption of 1.
    faces = AXES[_axis_of(setup.cover)] if setup.model == 'fitzroy' else FACES
    low, high = 0.0, max((sum(setup.face_area(face) - setup.face_sabins(face, band) for face in faces)) / gain
                         for band, gain in zip(MID_BANDS, gains))
    if setup.model == 'sabine':             # has no such end
        high = max(high, 2 * SABINE * setup.volume_m3 / setup.target_rt60_s / min(gains))
    if midband(high) > setup.target_rt60_s:
        return None
    for _ in range(100):
        middle = (low + high) / 2
        if midband(middle) <= setup.target_rt60_s:
            high = middle
        else:
            low = middle
    return high


def _treatment(setup):
    area = _size(setup)
    free = setup.base_area(setup.cover)
    gain = sum(_gain_per_m2(setup, band) for band in MID_BANDS) / len(MID_BANDS)
    before = _mid(rt60_bands(setup))
    if area == 0:
        status, note = 'already_at_target', 'The room is at or below the target. Nothing has to be added.'
    elif area is None:
        status, note = 'not_reachable', ('Covering this face cannot reach the target with this model. Choose another '
                                         'face, or treat the axis with the longest decay.')
    elif area > free * (1 + 1e-9):
        status, note = 'more_than_this_face', ('More than the face has free. Spread the panels: another face adds about '
                                               'the same per square metre if its surface is as hard.')
    else:
        status, note = 'fits', 'Fits on the face.'
    return {'material': TREATMENT_MATERIAL, 'cover': setup.cover, 'covered_material': setup.bases[setup.cover],
            'target_rt60_mid_s': setup.target_rt60_s, 'current_rt60_mid_s': before, 'status': status,
            'net_absorption_per_m2': gain, 'added_sabins_m2': None if area is None else area * gain,
            'panel_area_m2': area, 'free_area_m2': free, 'note': note}


# ---- reports -------------------------------------------------------------------------------------
def _clean(value, digits=4):
    """Rounded for a report. Infinite values, which JSON does not have, become None."""
    if type(value) is float:
        return round(value, digits) + 0.0 if math.isfinite(value) else None
    if type(value) is dict:
        return {key: _clean(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_clean(item, digits) for item in value]
    return value


def _ratio(above, below):
    return above / below if below > 0 and math.isfinite(above) and math.isfinite(below) else None


def _metrics(setup):
    """Unrounded values of one state of the room."""
    models = {model: rt60_bands(setup, model) for model in MODELS}
    chosen = models[setup.model]
    mid = _mid(chosen)
    if not math.isfinite(mid):
        raise RoomRt60Error('surfaces: nothing absorbs sound in the midband, so the decay has no end', 'no_absorption')
    volume = setup.volume_m3
    bands = []
    for band, freq in enumerate(BANDS_HZ):
        rt60 = chosen[band]
        # At 0 s there is no reverberant field and so no critical distance.
        distance = critical_distance_m(setup.speaker_q, volume, rt60) if 0 < rt60 < math.inf else None
        bands.append({
            'freq_hz': freq, 'surface_sabins_m2': sum(setup.face_sabins(face, band) for face in FACES),
            'air_sabins_m2': 4 * AIR_M[band] * volume,
            **{f'rt60_{model}_s': models[model][band] for model in MODELS},
            'critical_distance_m': distance,
            'direct_to_reverberant_db': None if distance is None else
            direct_to_reverberant_db(distance, setup.listening_distance_m)})
    distance = critical_distance_m(setup.speaker_q, volume, mid) if mid > 0 else None
    ratio = bass_ratio(chosen)
    return {'bands': bands, 'rt60_mid_s': mid, 'rt60_mid_by_model_s': {name: _mid(models[name]) for name in MODELS},
            'schroeder_hz': schroeder_hz(mid, volume), 'critical_distance_mid_m': distance,
            'direct_to_reverberant_mid_db': None if distance is None else
            direct_to_reverberant_db(distance, setup.listening_distance_m),
            'bass_ratio': ratio, 'bass_class': classify_bass(ratio)}


def _flutter(setup, metrics):
    """Which axis decays longest in the midband, and whether it dominates."""
    alphas = {axis: sum(setup.face_sabins(face, band) for face in pair for band in MID_BANDS)
              / len(MID_BANDS) / sum(setup.face_area(face) for face in pair) for axis, pair in AXES.items()}
    axis = min(alphas, key=alphas.get)
    mids = metrics['rt60_mid_by_model_s']
    ratio = _ratio(mids['fitzroy'], mids['eyring'])
    return {'mean_absorption_by_axis': alphas, 'fitzroy_to_eyring': ratio, 'hardest_axis': axis,
            'hardest_faces': list(AXES[axis]), 'risk': mids['fitzroy'] == math.inf or
            (ratio is not None and ratio >= FLUTTER_RATIO)}


def _room(setup):
    return {'length_m': setup.length_m, 'width_m': setup.width_m, 'height_m': setup.height_m,
            'volume_m3': setup.volume_m3, 'surface_m2': setup.surface_m2,
            'door': None if setup.door is None else 'open' if setup.door.open else 'closed'}


def _report(kind, setup, **parts):
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'name': setup.name, 'model': setup.model,
            'room': _clean(_room(setup)), **{key: _clean(value) for key, value in parts.items()},
            'applied': False, 'safety_note': SAFETY_NOTE}


def analyze(setup):
    """The whole report on one state of the room, as a dict without infinite values."""
    setup = parse_setup(setup)
    metrics = _metrics(setup)
    return _report('analyze', setup, speaker_q=setup.speaker_q, listening_distance_m=setup.listening_distance_m,
                   **metrics, flutter=_flutter(setup, metrics), treatment=_treatment(setup))


def compare_door(setup):
    """The same room with the door closed and open."""
    setup = parse_setup(setup)
    if setup.door is None:
        raise RoomRt60Error('door: is needed to compare', 'missing_field')
    closed, opened = (_metrics(dataclasses.replace(setup, door=dataclasses.replace(setup.door, open=state)))
                      for state in (False, True))

    def change(before, after, prefix=''):
        """Of the RT60 and the critical distance of a band or of the midband."""
        old, new = before[0], after[0]
        found = {'rt60_closed_s': old, 'rt60_open_s': new, 'rt60_drop_s': old - new,
                 'rt60_drop_percent': None if old <= 0 or not math.isfinite(old) else 100 * (old - new) / old,
                 'critical_distance_closed_m': before[1], 'critical_distance_open_m': after[1]}
        both = None not in (before[1], after[1])
        found['critical_distance_gain_m'] = after[1] - before[1] if both else None
        found['critical_distance_factor'] = after[1] / before[1] if both else None
        found['direct_to_reverberant_gain_db'] = 20 * math.log10(after[1] / before[1]) if both else None
        return found

    field = f'rt60_{setup.model}_s'
    bands = [{'freq_hz': before['freq_hz'],
              **change(*((item[field], item['critical_distance_m']) for item in (before, after)))}
             for before, after in zip(closed['bands'], opened['bands'])]
    parts = {name: {key: item[key] for key in ('rt60_mid_s', 'schroeder_hz', 'critical_distance_mid_m',
                                               'direct_to_reverberant_mid_db', 'bass_ratio', 'bass_class')}
             for name, item in (('closed', closed), ('open', opened))}
    report = _report('compare-door', setup, door_area_m2=setup.door.area_m2, speaker_q=setup.speaker_q,
                     listening_distance_m=setup.listening_distance_m, **parts, bands=bands,
                     midband=change(*((item['rt60_mid_s'], item['critical_distance_mid_m'])
                                      for item in (closed, opened))))
    report['room']['door'] = 'compared'
    return report


def size_treatment(setup):
    """How much 4 inch mineral wool the midband target needs."""
    setup = parse_setup(setup)
    _metrics(setup)                         # refuses a room without an end of the decay
    return _report('treatment', setup, **_treatment(setup))


# ---- configuration -------------------------------------------------------------------------------
def _automatic_cuts(setup, metrics):
    """Half of the reverberant excess as broad shelves: bass over midband, and midband over the target."""
    def cut(ratio):
        return max(-MAX_AUTO_CUT_DB, round(-5 * math.log10(ratio), 2))      # half of 10 log10

    found, ratio, mid = [], metrics['bass_ratio'], metrics['rt60_mid_s']
    if ratio is not None and ratio > BOOMY_ABOVE:
        found.append(Filter('lowshelf', LOW_SHELF_HZ, AUTO_SHELF_Q, cut(ratio)))
    if mid > setup.target_rt60_s:
        found.append(Filter('highshelf', HIGH_SHELF_HZ, AUTO_SHELF_Q, cut(mid / setup.target_rt60_s)))
    return tuple(item for item in found if item.gain_db < 0)


def build_config(setup, camilladsp='2.1'):
    """The CamillaDSP configuration as a dict: the cuts, then the limiter. Neutral stdin and stdout devices."""
    setup = parse_setup(setup)
    sample_format = SAMPLE_FORMATS[_choice(camilladsp, 'camilladsp', tuple(SAMPLE_FORMATS))]
    items = setup.eq if setup.eq is not None else _automatic_cuts(setup, _metrics(setup))
    filters = {f'reverb_cut_{number}': {'type': 'Biquad', 'parameters': {
        'type': FILTER_TYPES[item.type], 'freq': _clean(item.freq_hz), 'q': _clean(item.q),
        'gain': _clean(item.gain_db)}} for number, item in enumerate(items, 1)}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _clean(setup.limiter_dbfs), 'soft_clip': False}}
    return {'devices': {'samplerate': 48000, 'chunksize': 1024,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': sample_format},
                        'playback': {'type': 'Stdout', 'channels': 2, 'format': sample_format}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # never as 1e-05, which YAML 1.1 reads as text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is list:
        return f"[{', '.join(map(_scalar, value))}]"
    return str(value)


def to_yaml(value, indent=0):
    """Block YAML of a configuration of this module: objects, lists of objects, lists of scalars and scalars."""
    pad, lines = ' ' * indent, []
    for key, item in value.items():
        if type(item) is dict:
            lines += [f'{pad}{key}:', to_yaml(item, indent + 2)]
        elif type(item) is list and item and type(item[0]) is dict:
            lines.append(f'{pad}{key}:')
            for entry in item:
                inner = to_yaml(entry, indent + 4)
                lines.append(f'{pad}  - {inner.lstrip()}')
        else:
            lines.append(f'{pad}{key}: {_scalar(item)}')
    return '\n'.join(lines)


def dsp_config(setup, camilladsp='2.1'):
    """The report with the configuration, its YAML text and the result of the linter, which has to be a clean pass."""
    setup = parse_setup(setup)
    config, metrics = build_config(setup, camilladsp), _metrics(setup)
    lint = lint_dsp_config(config, speaker_mode='stereo')
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise RoomRt60Error('Refused by the DSP linter: ' + ' '.join(lint['violations'] + lint['warnings']),
                            'lint_failed')
    limit = metrics['schroeder_hz']
    notes = [f'Room: {setup.name}. Cut-only stereo, not applied. For CamillaDSP {camilladsp}.',
             'EQ lowers the level of the sound. It does not shorten the decay: absorption does.',
             f'Schroeder frequency {limit:.0f} Hz: narrow modal cuts belong below it.']
    notes += [f'reverb_cut_{number}: Q {item.q:g} at {item.freq_hz:g} Hz is narrow and above the Schroeder frequency. '
              'It fits one microphone position only.' for number, item in enumerate(setup.eq or (), 1)
              if item.type == 'peaking' and item.q > NARROW_Q and item.freq_hz > limit]
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config)]) + '\n'
    report = _report('emit-yaml', setup, rt60_mid_s=metrics['rt60_mid_s'], schroeder_hz=limit,
                     lint={key: lint[key] for key in ('verdict', 'violations', 'warnings')})
    return {**report, 'camilladsp': camilladsp, 'notes': notes, 'config': config, 'yaml': text}


# ---- presets -------------------------------------------------------------------------------------
def _face(material, **patches):
    return {'material': material, 'patches': [{'material': name, 'area_m2': area} for name, area in patches.items()]}


def _two_car(**changes):
    return {
        'room': {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7},
        'surfaces': {'front': _face('drywall_on_studs'), 'rear': _face('drywall_on_studs'),
                     'left': _face('painted_cinderblock'), 'right': _face('painted_cinderblock'),
                     'floor': _face('bare_concrete'), 'ceiling': _face('drywall_on_studs')},
        'door': {'face': 'rear', 'width_m': 4.9, 'height_m': 2.1, 'material': 'steel_garage_door', 'open': False},
        'speaker_q': 5.0, 'listening_distance_m': 2.5, **changes}


_OPEN_DOOR = {**_two_car()['door'], 'open': True}

_PRESETS = {
    'bare_two_car_door_closed': (True, 'two-car garage, concrete, drywall and block, steel door closed', _two_car()),
    'bare_two_car_door_open': (True, 'the same garage with the roll-up door open', _two_car(door=_OPEN_DOOR)),
    'treated_workshop_mineral_wool': (True, 'workshop with treated walls under a hard ceiling, one car inside', _two_car(
        room={'length_m': 7.3, 'width_m': 6.1, 'height_m': 2.7},
        surfaces={'front': _face('drywall_on_studs', mineral_wool_4in=9.0),
                  'rear': _face('drywall_on_studs'),
                  'left': _face('drywall_on_studs', mineral_wool_2in=10.0),
                  'right': _face('drywall_on_studs', mineral_wool_2in=6.0, heavy_shop_curtain=6.0),
                  'floor': _face('bare_concrete', parked_vehicle_area=8.0),
                  'ceiling': _face('drywall_on_studs')},
        door={**_OPEN_DOOR, 'material': 'insulated_garage_door', 'open': False}, listening_distance_m=1.2)),
    'small_single_car_concrete': (True, 'single-car garage, block walls, wood joists, nearfield bench', _two_car(
        room={'length_m': 5.5, 'width_m': 3.0, 'height_m': 2.4},
        surfaces={**{face: _face('painted_cinderblock') for face in DOOR_FACES},
                  'floor': _face('bare_concrete'), 'ceiling': _face('exposed_wood_joists')},
        door={**_OPEN_DOOR, 'width_m': 2.4, 'open': False}, listening_distance_m=1.0)),
    'unsafe_invalid_absorption': (False, 'a material that absorbs 120%, which is refused', _two_car(
        materials={'miracle_foam': [0.5, 0.9, 1.2, 1.2, 1.1, 1.0]})),
    'unsafe_positive_eq_boost': (False, 'a +3 dB shelf, which is refused', _two_car(
        eq=[{'type': 'lowshelf', 'freq_hz': 100.0, 'q': 0.7, 'gain_db': 3.0}])),
}
PRESETS = tuple(_PRESETS)
SAFE_PRESETS = tuple(name for name, item in _PRESETS.items() if item[0])


def preset_data(name):
    """A copy of the input of a preset. It is not checked yet: two of them are refused on purpose."""
    if type(name) is not str or name not in _PRESETS:
        raise RoomRt60Error(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **copy.deepcopy(_PRESETS[name][2])}


def list_presets():
    return [{'name': name, 'safe': safe, 'description': text} for name, (safe, text, _) in _PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def _text(value, digits=2, unit=''):
    return '-' if value is None else f'{value:.{digits}f}{unit}'


def _treatment_lines(item):
    lines = [f"Treatment: {item['material']} on the {item['cover']} ({item['covered_material']}), "
             f"target {item['target_rt60_mid_s']:.2f} s, now {item['current_rt60_mid_s']:.2f} s"]
    if item['panel_area_m2'] is not None:
        lines.append(f"  add {item['added_sabins_m2']:.2f} sabins (m2) = {item['panel_area_m2']:.2f} m2 of panel; "
                     f"free on the face: {item['free_area_m2']:.2f} m2")
    return [*lines, f"  {item['note']}"]


def format_report(report):
    """The text for the terminal."""
    if report['kind'] == 'emit-yaml':
        return report['yaml'].rstrip('\n')
    room = report['room']
    lines = [f"{report['name']}: {room['length_m']:g} x {room['width_m']:g} x {room['height_m']:g} m, "
             f"{room['volume_m3']:.1f} m3, door {room['door'] or 'none'}, model {report['model']}"]
    if report['kind'] == 'analyze':
        lines.append('    Hz   Sabine  Eyring  Fitzroy    Dc m   D/R dB')
        lines += [f"  {item['freq_hz']:>4}  {_text(item['rt60_sabine_s']):>6}  {_text(item['rt60_eyring_s']):>6}  "
                  f"{_text(item['rt60_fitzroy_s']):>7}  {_text(item['critical_distance_m']):>6}  "
                  f"{_text(item['direct_to_reverberant_db'], 1):>7}" for item in report['bands']]
        flutter = report['flutter']
        lines += [
            f"Midband RT60 {report['rt60_mid_s']:.2f} s, Schroeder frequency {report['schroeder_hz']:.0f} Hz",
            f"Critical distance {_text(report['critical_distance_mid_m'], 2, ' m')} with Q {report['speaker_q']:g}; "
            f"D/R {_text(report['direct_to_reverberant_mid_db'], 1, ' dB')} at {report['listening_distance_m']:g} m",
            f"Bass ratio {_text(report['bass_ratio'])}: {report['bass_class']}",
            f"Flutter risk: {'yes' if flutter['risk'] else 'no'}. Fitzroy / Eyring "
            f"{_text(flutter['fitzroy_to_eyring'])}, hardest pair {' and '.join(flutter['hardest_faces'])}",
            *_treatment_lines(report['treatment'])]
    elif report['kind'] == 'treatment':
        lines += _treatment_lines(report)
    else:
        lines.append('    Hz   closed    open    drop   drop %   Dc closed   Dc open')
        for name, item in [*((item['freq_hz'], item) for item in report['bands']), ('mid', report['midband'])]:
            lines.append(f"  {name:>4}  {_text(item['rt60_closed_s']):>7} {_text(item['rt60_open_s']):>7} "
                         f"{_text(item['rt60_drop_s']):>7}  {_text(item['rt60_drop_percent'], 1):>7}   "
                         f"{_text(item['critical_distance_closed_m']):>9} "
                         f"{_text(item['critical_distance_open_m']):>9}")
        lines.append(f"Opening {report['door_area_m2']:.2f} m2: critical distance x "
                     f"{_text(report['midband']['critical_distance_factor'])}, D/R "
                     f"{_text(report['midband']['direct_to_reverberant_gain_db'], 1, ' dB')} better, Schroeder "
                     f"{report['closed']['schroeder_hz']:.0f} -> {report['open']['schroeder_hz']:.0f} Hz")
    return '\n'.join([*lines, report['safety_note']])


def _emit(text, error=False):
    """Print a text. A reader that left is no error."""
    stream = sys.stderr if error else sys.stdout
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
    except OSError as failure:
        if error:
            return
        raise RoomRt60Error(f"output: {failure.strerror or 'cannot be written'}", 'output_failed') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _emit(f"error: {' '.join(message.split())}", error=True)
        sys.exit(2)


_COMMANDS = {'analyze': (analyze, 'RT60, Schroeder frequency, critical distance, bass ratio and flutter'),
             'compare-door': (compare_door, 'the roll-up door closed and open'),
             'treatment': (size_treatment, 'how much 4 inch mineral wool a midband RT60 needs'),
             'emit-yaml': (dsp_config, 'a cut-only CamillaDSP configuration')}


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False,
                     description='Reverberation and acoustic transition of a garage. Read-only.',
                     epilog='Exit status: 0 done, 2 refused, unusable input or wrong arguments.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, (_, text) in _COMMANDS.items():
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--input', metavar='FILE', help=f'JSON file, at most {MAX_INPUT_BYTES // 1024} KB')
        source.add_argument('--all', action='store_true', help='every safe preset')
        command.add_argument('--model', choices=MODELS, help='for all values derived from RT60 (default: eyring)')
        command.add_argument('--speaker-q', type=float, metavar='Q')
        command.add_argument('--listening-distance-m', type=float, metavar='M')
        command.add_argument('--target-rt60-s', type=float, metavar='S', help='midband (default: 0.45)')
        command.add_argument('--cover', choices=FACES, help='the face that gets the panels (default: ceiling)')
        if name == 'emit-yaml':
            command.add_argument('--limiter-dbfs', type=float, metavar='DBFS')
            command.add_argument('--camilladsp', choices=tuple(SAMPLE_FORMATS), default='2.1',
                                 help='version; it decides how the sample format is spelled')
        command.add_argument('--json', action='store_true', help='print JSON')
    command = commands.add_parser('presets', help='list the presets', allow_abbrev=False)
    command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _with_options(data, options):
    """The input with the values of the command line in place of its own."""
    for name in ('model', 'speaker_q', 'listening_distance_m', 'limiter_dbfs'):
        if getattr(options, name, None) is not None:
            data[name] = getattr(options, name)
    given = {name: getattr(options, name) for name in ('target_rt60_s', 'cover') if getattr(options, name) is not None}
    if given:
        treatment = data.get('treatment', {})
        data['treatment'] = {**treatment, **given} if type(treatment) is dict else treatment
    return data


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _run(options):
    if options.command == 'presets':
        found = list_presets()
        return _json({'schema_version': SCHEMA_VERSION, 'presets': found}) if options.json else '\n'.join(
            f"{item['name']:<30} {'safe' if item['safe'] else 'REFUSED':<8} {item['description']}" for item in found)
    if options.input is not None:
        inputs = [read_input(options.input)]
    else:
        inputs = [preset_data(name) for name in (SAFE_PRESETS if options.all else [options.preset])]
    extra = {'camilladsp': options.camilladsp} if options.command == 'emit-yaml' else {}
    reports = [_COMMANDS[options.command][0](parse_setup(_with_options(data, options)), **extra) for data in inputs]
    if options.json:
        return _json({'schema_version': SCHEMA_VERSION, 'reports': reports} if options.all else reports[0])
    return ('\n' if options.command == 'emit-yaml' else '\n\n').join(map(format_report, reports))


def main(argv=None):
    """Run one command: 0 done, 2 refused or unusable."""
    options = _parser().parse_args(argv)
    try:
        _emit(_run(options))
    except RoomRt60Error as error:
        if options.json and error.code != 'output_failed':
            _emit(_json({'ok': False, 'error': {'code': error.code, 'message': error.message}}))
        _emit(f'error: {error.message}', error=True)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
