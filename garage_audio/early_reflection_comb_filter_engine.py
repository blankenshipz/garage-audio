"""Early-reflection, SBIR and comb-filter geometry engine for a garage (stdlib only).

Coordinates, in metres: the origin is the front-left floor corner of the room. x runs along the length L from the front
wall (x = 0) to the rear wall (x = L), y along the width W from the left wall (y = 0) to the right wall (y = W), and z
up from the floor (z = 0) to the ceiling (z = H).

``analyze(...)`` gives the first-order reflections of one speaker or a left/right pair at the listener, off the six
surfaces and an optional workbench or vehicle roof: mirror point, path difference, delay, level, comb notches and
peaks, the verdict, treatment and repositioning advice. ``dsp_config(...)`` gives a cut-only CamillaDSP configuration,
checked by ``dsp_linter`` before it is returned. Both take a ``preset`` and keyword values that replace its values.

``analyze(...)['early_response']`` adds the frequency-dependent view: r(f) of each surface, the summed response H(f),
its notches and their phase class, the energy ranking and the left/right symmetry.

Every invalid value raises ``EarlyReflectionError``, a ``ValueError``. Positive equalizer gain is always refused.

Nothing here opens a file, a device or a network connection, plays or applies anything.
"""
from __future__ import annotations

import argparse
import cmath
import dataclasses
import json
import math
import os
import sys

from garage_audio import dsp_linter
from garage_audio import sbir_reflection_advisor as sbir

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.early_reflection_comb_filter_engine'

# Judgements.
SEVERE_MARGIN_DB = 6.0          # a direct-to-reflected margin below this is severe
SEVERE_ITDG_MS = 6.0            # an initial time delay gap below this is severe
SIGNIFICANT_DB = -10.0          # a reflection at this level or above counts for the ITDG
SBIR_BAND_HZ = (60.0, 300.0)    # a first front-wall notch in here is a bass dip
ASYMMETRY_MS = 0.5              # left and right side-wall delays may differ by this much
OFF_AXIS_DB_90 = 6.0            # directivity: attenuation = this * (1 - cos(angle off the aim))

# Reflection loss in dB = 10 log10(1 - absorption), one broadband value per material.
# One broadband value for each material: it sets level_db and the verdict. Where there is a table below, it is the mean
# of the 500 Hz, 1 kHz and 2 kHz bands, rounded to 0.01.
ABSORPTION = {'concrete': 0.02, 'steel_door': 0.10, 'drywall': 0.05, 'plywood': 0.10, 'acoustic_panel': 0.90,
              'cinderblock': 0.07, 'wood_stud': 0.12, 'garage_door_steel': 0.06, 'mineral_wool_4in': 0.97,
              'heavy_curtain': 0.66}
# Typical absorption in octave bands, for early_response. Not the data of a product. A material without a table
# (steel_door, plywood, acoustic_panel) has its broadband value at all frequencies.
OCTAVE_BANDS_HZ = (125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0)
OCTAVE_ABSORPTION = {
    'concrete': (0.01, 0.01, 0.02, 0.02, 0.02, 0.03),           # smooth, sealed
    'drywall': (0.29, 0.10, 0.05, 0.04, 0.07, 0.09),            # 13 mm on studs
    'cinderblock': (0.10, 0.05, 0.06, 0.07, 0.09, 0.08),        # painted; bare block absorbs more
    'wood_stud': (0.28, 0.22, 0.17, 0.09, 0.10, 0.11),          # stud wall with thin wood sheathing
    'garage_door_steel': (0.15, 0.10, 0.07, 0.05, 0.05, 0.05),  # thin uninsulated panels
    'mineral_wool_4in': (0.80, 0.95, 0.97, 0.97, 0.97, 0.95),   # 100 mm, flat on the wall
    'heavy_curtain': (0.14, 0.35, 0.55, 0.72, 0.70, 0.65),      # draped to half its width
}
SURFACE_NAMES = ('front', 'rear', 'left', 'right', 'floor', 'ceiling', 'bench', 'vehicle_roof')
SURFACE_ALIASES = {'front_wall': 'front', 'back_wall': 'rear', 'left_wall': 'left', 'right_wall': 'right',
                   'workbench': 'bench'}
BOUNDARY_NAMES = {**{name: name for name in SURFACE_NAMES}, **{old: new for new, old in SURFACE_ALIASES.items()}}
OBSTACLES = ('bench', 'vehicle_roof')
DEFAULT_SURFACES = {'front': 'drywall', 'rear': 'drywall', 'left': 'drywall', 'right': 'drywall',
                    'floor': 'concrete', 'ceiling': 'drywall', 'bench': 'plywood',
                    'vehicle_roof': 'garage_door_steel'}
PLANES = {'front': (0, False), 'rear': (0, True), 'left': (1, False), 'right': (1, True),
          'floor': (2, False), 'ceiling': (2, True)}

ROOM_LIMITS_M = ((1.0, 15.0), (1.0, 15.0), (1.5, 6.0))
CLEARANCE_M = 0.01
MIN_DIRECT_M = 0.1
MIN_PATH_DIFF_M = 1e-5          # below this there is no comb to speak of, and nothing is divided by it
AUDIBLE_HZ = 20000.0
NOTCH_COUNT, PEAK_COUNT = 5, 4
PRACTICAL_PANEL_M = 0.2

# The summed early response.
HAAS_MS = (1.0, 15.0)           # reflections in this window pull the stereo image
EARLY_MS = 50.0
RESPONSE_BAND_HZ = (100.0, 10000.0)
GRID_POINTS, REPORTED_POINTS = 4096, 161        # log-spaced: searched for notches, and written to the report
WORST_NOTCHES = 5
NEAR_UNITY = 0.8                # a reflection of this amplitude against the direct sound approaches it
PAIR_ASYMMETRY_DB = 3.0         # left and right may differ by this much in one mirrored reflection

# Hard bounds of dsp-config. A value outside is refused, never clamped.
LIMITER_DBFS = (-12.0, -0.1)
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
MAX_SWEEP_DBFS = -12.0
MAX_IDENTIFY_DBFS = -20.0
MIN_SIGNAL_DBFS = -60.0
MIN_TWEETER_HPF_HZ, MAX_TWEETER_HPF_HZ = 800.0, 10000.0
SUB_DELAY_MS = (0.0, 20.0)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.7
PORT_TUNING_HZ = (15.0, 100.0)
SUB_CROSSOVER_HZ = (40.0, 200.0)
MAX_PLAY_MINUTES = 240.0

LAYOUTS = ('stereo', '2.1', 'biamp')
CUT_DB, CUT_Q, NOTCH_GUARD = -3.0, 2.0, 0.10
VERDICTS = ('pass', 'warn', 'fail')
EXIT_CODES = {'pass': 0, 'warn': 1, 'fail': 2}

_BARE = dict.fromkeys(('front', 'rear', 'left', 'right', 'floor', 'ceiling'), 'acoustic_panel')


def _preset(description, room, speakers, listener, surfaces=None, **more):
    return {'description': description, 'room': room, 'speakers': speakers, 'listener': listener,
            'surfaces': {**_BARE, **(surfaces or {})}, **more}


_TWO_CAR = ((6.0, 6.0, 2.7), ((0.2, 2.1, 1.2), (0.2, 3.9, 1.2)), (2.6, 3.0, 1.2))

PRESETS = {
    'two-car-treated-symmetric': _preset(
        'two-car garage, speakers flush and symmetric, first-reflection points treated', *_TWO_CAR,
        surfaces={'rear': 'drywall'}),
    'bare-concrete-floor-bounce': _preset(
        'treated walls and ceiling, bare concrete floor', *_TWO_CAR, surfaces={'floor': 'concrete'}),
    'front-wall-sbir-dip': _preset(
        'speakers 0.9 m in front of the front wall, with a bass dip near 100 Hz', (6.0, 6.0, 2.7),
        ((0.9, 2.1, 1.2), (0.9, 3.9, 1.2)), (3.3, 3.0, 1.2)),
    'workbench-nearfield-comb-warn': _preset(
        'nearfield monitors on stands above a plywood workbench', (5.0, 6.0, 2.7),
        ((0.25, 2.65, 1.35), (0.25, 3.35, 1.35)), (0.95, 3.0, 1.5), surfaces={'bench': 'plywood'},
        bench=(0.9, 0.0, 0.8, 2.0, 4.0)),
    'asymmetric-side-wall-slap': _preset(
        'left speaker 0.5 m from bare drywall, right speaker far from its wall', (6.0, 6.0, 2.7),
        ((0.2, 0.5, 1.2), (0.2, 2.3, 1.2)), (2.6, 1.4, 1.2), surfaces={'left': 'drywall'}),
    'low-ceiling-garage-warn': _preset(
        'low drywall ceiling above an otherwise treated spot', (6.0, 6.0, 2.3),
        ((0.2, 2.5, 1.1), (0.2, 3.5, 1.1)), (2.0, 3.0, 1.1), surfaces={'ceiling': 'drywall'}),
    'steel-door-rear-slap': _preset(
        'seat 0.6 m in front of a steel garage door', (5.0, 6.0, 2.7),
        ((2.0, 2.2, 1.2), (2.0, 3.8, 1.2)), (4.4, 3.0, 1.2), surfaces={'rear': 'steel_door'}),
    'unsafe-notch-boost-fail': _preset(
        'a request to boost a cancellation notch, which is refused', *_TWO_CAR,
        surfaces={'rear': 'drywall'}, eq=((450.0, 6.0, 4.0),)),
}

_HARD = {'front': 'drywall', 'rear': 'garage_door_steel', 'left': 'drywall', 'right': 'drywall', 'floor': 'concrete',
         'ceiling': 'drywall'}
_WOOL = dict.fromkeys(('front', 'rear', 'left', 'right', 'ceiling'), 'mineral_wool_4in')

# Whole garages with the frequency-dependent materials.
GARAGE_PRESETS = {
    'two_car_concrete_bare': _preset(
        'bare two-car garage: concrete floor, block side walls, steel door', *_TWO_CAR,
        surfaces={**_HARD, 'left': 'cinderblock', 'right': 'cinderblock'}),
    'asymmetric_workbench_bounce': _preset(
        'workbench on the left only, stud wall on the left, standing listener', (6.0, 5.5, 2.7),
        ((0.3, 1.2, 1.6), (0.3, 3.4, 1.6)), (2.4, 2.3, 1.6),
        surfaces={**_HARD, 'left': 'wood_stud', 'bench': 'plywood'}, bench=(0.9, 0.0, 2.0, 0.5, 2.0)),
    'treated_first_reflection_points': _preset(
        '4 in mineral wool on walls and ceiling, heavy fabric on the floor', *_TWO_CAR,
        surfaces={**_WOOL, 'floor': 'heavy_curtain'}),
    'nearfield_shop_desk': _preset(
        'nearfield speakers on a shop desk, wool behind them, curtain at the door', (6.0, 5.5, 2.7),
        ((0.3, 2.3, 1.15), (0.3, 3.2, 1.15)), (1.1, 2.75, 1.25),
        surfaces={**_HARD, 'front': 'mineral_wool_4in', 'rear': 'heavy_curtain', 'bench': 'plywood'},
        bench=(0.75, 0.0, 0.9, 1.8, 3.7)),
    'unsafe_speaker_outside_room': _preset(
        'a speaker behind the front wall, which is refused', (6.0, 6.0, 2.7),
        ((-0.4, 2.1, 1.2), (0.2, 3.9, 1.2)), (2.6, 3.0, 1.2), surfaces=_HARD),
    'unsafe_boost_comb_notch': _preset(
        'a request for +9 dB on the floor-bounce notch, which is refused', *_TWO_CAR, surfaces=_HARD,
        eq=((181.0, 9.0, 4.0),)),
}
ALL_PRESETS = {**PRESETS, **GARAGE_PRESETS}

FIELDS = ('room', 'speakers', 'listener', 'aims', 'bench', 'vehicle_roof', 'surfaces', 'temperature_c', 'eq', 'shelves')


class EarlyReflectionError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=-math.inf, high=math.inf, unit=''):
    """A finite float from low to high; a bool, NaN, an infinity or a text is refused."""
    try:
        good = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        good = False
    if not good:
        bounds = '' if low == -math.inf and high == math.inf else f' from {low:g} to {high:g} {unit}'.rstrip()
        raise EarlyReflectionError(f'{name}: must be a finite number{bounds}')
    return float(value) + 0.0


def _items(value, name, count):
    if type(value) not in (list, tuple) or len(value) != count:
        raise EarlyReflectionError(f'{name}: must have {count} values')
    return value


def _vector(value, name):
    """Three finite numbers."""
    return tuple(_number(item, name) for item in _items(value, name, 3))


def _temperature(value):
    return _number(value, 'temperature_c', *sbir.LIMITS['temperature_c'])


def _point(value, name, room):
    return tuple(_number(item, f'{name}.{axis}', CLEARANCE_M, size - CLEARANCE_M, 'm')
                 for item, axis, size in zip(_items(value, name, 3), 'xyz', room))


@dataclasses.dataclass(frozen=True)
class Setup:
    room: tuple
    speakers: tuple
    listener: tuple
    aims: tuple             # None for a speaker that is aimed at the listener
    bench: tuple            # (height, x0, x1, y0, y1) or None
    surfaces: dict
    temperature_c: float
    eq: tuple               # (freq, gain, q)
    shelves: tuple          # (freq, gain, q)
    vehicle_roof: tuple = None      # as bench


def _filters_in(value, name, default_q):
    if type(value) not in (list, tuple) or len(value) > 16:
        raise EarlyReflectionError(f'{name}: must be a list of at most 16 filters')
    result = []
    for item in value:
        if type(item) not in (list, tuple) or len(item) not in (2, 3):
            raise EarlyReflectionError(f'{name}: each filter is frequency, gain and optionally Q')
        freq = _number(item[0], f'{name}.freq_hz', 1.0, AUDIBLE_HZ, 'Hz')
        gain = _number(item[1], f'{name}.gain_db')
        q = _number(item[2], f'{name}.q', 0.1, 20.0) if len(item) == 3 else default_q
        result.append((freq, gain, q))
    return tuple(result)


def _rectangle(value, name, room):
    """The checked (height, x0, x1, y0, y1) of a horizontal obstacle, or None."""
    if value is None:
        return None
    height, x0, x1, y0, y1 = _items(value, name, 5)
    result = (_number(height, f'{name}.height', CLEARANCE_M, room[2] - CLEARANCE_M, 'm'),
              _number(x0, f'{name}.x0', 0.0, room[0], 'm'), _number(x1, f'{name}.x1', 0.0, room[0], 'm'),
              _number(y0, f'{name}.y0', 0.0, room[1], 'm'), _number(y1, f'{name}.y1', 0.0, room[1], 'm'))
    if not (result[1] < result[2] and result[3] < result[4]):
        raise EarlyReflectionError(f'{name}: needs x0 < x1 and y0 < y1')
    return result


def make_setup(preset=None, **values):
    """The checked Setup of a preset and the given values; a value of None is not given."""
    for name in values:
        if name not in FIELDS:
            raise EarlyReflectionError(f'{name}: is not a known argument', 'unknown_field')
    if preset is not None and (type(preset) is not str or preset not in ALL_PRESETS):
        raise EarlyReflectionError(f"preset: must be one of {', '.join(ALL_PRESETS)}")
    stated = {name: value for name, value in values.items() if value is not None}
    data = {key: value for key, value in ALL_PRESETS[preset].items() if key != 'description'} if preset else {}
    surfaces = dict(DEFAULT_SURFACES)
    for source in (data.get('surfaces', {}), stated.get('surfaces', {})):
        if type(source) is not dict:
            raise EarlyReflectionError('surfaces: must be an object')
        for key, material in source.items():
            key = SURFACE_ALIASES.get(key, key)
            if key not in SURFACE_NAMES:
                raise EarlyReflectionError(
                    f"surfaces: the names are {', '.join((*SURFACE_NAMES, *SURFACE_ALIASES))}")
            if type(material) is not str or material not in ABSORPTION:
                raise EarlyReflectionError(f"surfaces.{key}: must be one of {', '.join(ABSORPTION)}")
            surfaces[key] = material
    data.update(stated)
    for name in ('room', 'speakers', 'listener'):
        if name not in data:
            raise EarlyReflectionError(f'{name}: is required without a preset', 'missing_field')
    room = tuple(_number(value, f'room.{axis}', low, high, 'm') for value, axis, (low, high)
                 in zip(_items(data['room'], 'room', 3), 'LWH', ROOM_LIMITS_M))
    listener = _point(data['listener'], 'listener', room)
    speakers = data['speakers']
    if type(speakers) not in (list, tuple) or len(speakers) not in (1, 2):
        raise EarlyReflectionError('speakers: give one speaker, or two as left and right')
    speakers = tuple(_point(item, f'speakers[{index}]', room) for index, item in enumerate(speakers))
    for index, speaker in enumerate(speakers):
        if math.dist(speaker, listener) < MIN_DIRECT_M:
            raise EarlyReflectionError(f'speakers[{index}]: is at the listener; {MIN_DIRECT_M:g} m apart at least')
    aims = data.get('aims')
    if aims is None:
        aims = (None,) * len(speakers)
    else:
        if type(aims) not in (list, tuple) or len(aims) != len(speakers):
            raise EarlyReflectionError('aims: give one aim point for each speaker')
        aims = tuple(tuple(_number(item, 'aims') for item in _items(aim, 'aims', 3)) for aim in aims)
        if any(math.dist(aim, speaker) < CLEARANCE_M for aim, speaker in zip(aims, speakers)):
            raise EarlyReflectionError('aims: must not be the position of the speaker')
    bench, vehicle_roof = (_rectangle(data.get(name), name, room) for name in OBSTACLES)
    temperature = _temperature(data.get('temperature_c', 20.0))
    return Setup(room, speakers, listener, aims, bench, surfaces, temperature,
                 _filters_in(data.get('eq', ()), 'eq', CUT_Q), _filters_in(data.get('shelves', ()), 'shelves', 0.7),
                 vehicle_roof)


# ---- geometry ------------------------------------------------------------------------------------
def image_point(speaker, listener, axis, position):
    """(mirror point, image distance) of a plane at ``position`` across ``axis``, both on the same side of it."""
    speaker, listener = _vector(speaker, 'speaker'), _vector(listener, 'listener')
    if type(axis) is not int or axis not in (0, 1, 2):
        raise EarlyReflectionError('axis: must be 0, 1 or 2')
    position = _number(position, 'position')
    if not (speaker[axis] - position) * (listener[axis] - position) > 0:
        raise EarlyReflectionError('position: speaker and listener must be on the same side of the plane')
    image = list(speaker)
    image[axis] = 2 * position - speaker[axis]
    share = (position - image[axis]) / (listener[axis] - image[axis])
    point = [a + share * (b - a) for a, b in zip(image, listener)]
    point[axis] = position
    return tuple(point), math.dist(image, listener)


def off_axis_db(speaker, aim, toward):
    """Attenuation in dB, 0 on the aim: OFF_AXIS_DB_90 * (1 - cos(angle)), for all frequencies alike."""
    speaker = _vector(speaker, 'speaker')
    a = [x - y for x, y in zip(_vector(aim, 'aim'), speaker)]
    b = [x - y for x, y in zip(_vector(toward, 'toward'), speaker)]
    length = math.hypot(*a) * math.hypot(*b)
    if not length:
        return 0.0
    cosine = max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)) / length))
    return OFF_AXIS_DB_90 * (1 - cosine)


def comb(path_diff_m, temperature_c=20.0):
    """(notches, peaks) up to 20 kHz: (2n - 1) c / (2 dd) and n c / dd. Empty for a path difference near 0."""
    path_diff_m = _number(path_diff_m, 'path_diff_m', 0.0, 100.0, 'm')
    temperature_c = _temperature(temperature_c)
    if path_diff_m < MIN_PATH_DIFF_M:
        return (), ()
    speed = sbir.speed_of_sound(temperature_c)
    if path_diff_m <= sbir.LIMITS['path_diff_m'][1]:
        notches = sbir.comb_notches_hz(path_diff_m, temperature_c, NOTCH_COUNT)
    else:
        notches = tuple((2 * n - 1) * speed / (2 * path_diff_m) for n in range(1, NOTCH_COUNT + 1))
    peaks = tuple(n * speed / path_diff_m for n in range(1, PEAK_COUNT + 1))
    return (tuple(f for f in notches if f <= AUDIBLE_HZ), tuple(f for f in peaks if f <= AUDIBLE_HZ))


def classify(level_db, delay_ms):
    """'pass', 'warn' (one severe criterion) or 'fail' (both) for one reflection.

    Severe criteria: a margin (-level) below 6 dB; a delay below 6 ms of a reflection that counts for the ITDG.
    """
    level_db, delay_ms = _number(level_db, 'level_db'), _number(delay_ms, 'delay_ms')
    loud = -level_db < SEVERE_MARGIN_DB
    early = level_db >= SIGNIFICANT_DB and delay_ms < SEVERE_ITDG_MS
    return VERDICTS[loud + early]


def _reflect(setup, speaker, aim, surface):
    """One reflection record, or None for an obstacle that the sound does not bounce off."""
    listener = setup.listener
    if surface in OBSTACLES:
        if getattr(setup, surface) is None:
            return None
        height, x0, x1, y0, y1 = getattr(setup, surface)
        if speaker[2] <= height or listener[2] <= height:
            return None
        axis, position = 2, height
    else:
        axis, top = PLANES[surface]
        position = setup.room[axis] if top else 0.0
    point, reflected = image_point(speaker, listener, axis, position)
    if surface in OBSTACLES and not (x0 <= point[0] <= x1 and y0 <= point[1] <= y1):
        return None
    direct = math.dist(speaker, listener)
    # reflected - direct without the loss of digits: reflected^2 - direct^2 = 4 a b.
    path_diff = 4 * abs(speaker[axis] - position) * abs(listener[axis] - position) / (reflected + direct)
    speed = sbir.speed_of_sound(setup.temperature_c)
    aimed = aim or listener
    distance_db = -20 * math.log10(reflected / direct)
    material = setup.surfaces[surface]
    surface_db = 10 * math.log10(1 - ABSORPTION[material])
    directivity_db = off_axis_db(speaker, aimed, listener) - off_axis_db(speaker, aimed, point)
    level = distance_db + surface_db + directivity_db
    delay = 1000 * path_diff / speed
    notches, peaks = comb(path_diff, setup.temperature_c)
    return {'surface': surface, 'material': material, 'mirror_point_m': list(point),
            'direct_m': direct, 'reflected_m': reflected, 'path_difference_m': path_diff, 'delay_ms': delay,
            'level_db': level, 'distance_db': distance_db, 'surface_db': surface_db,
            'directivity_db': directivity_db, 'notches_hz': list(notches), 'peaks_hz': list(peaks),
            'severity': classify(level, delay)}


def _sbir_dip(record):
    """Whether this front-wall reflection makes a bass dip. Bass goes all round and thin absorbers do not stop it, so
    only the distance counts here: neither the material nor the directivity."""
    return (record['surface'] == 'front' and bool(record['notches_hz'])
            and SBIR_BAND_HZ[0] <= record['notches_hz'][0] <= SBIR_BAND_HZ[1]
            and -record['distance_db'] < SEVERE_MARGIN_DB)


def _speakers(setup):
    names = ('left', 'right') if len(setup.speakers) == 2 else ('speaker',)
    result = []
    for name, speaker, aim in zip(names, setup.speakers, setup.aims):
        records = [record for surface in SURFACE_NAMES if (record := _reflect(setup, speaker, aim, surface))]
        counted = [record['delay_ms'] for record in records if record['level_db'] >= SIGNIFICANT_DB]
        result.append({'speaker': name, 'position_m': list(speaker), 'itdg_ms': min(counted, default=None),
                       'reflections': records})
    return result


def _judge(setup, speakers):
    findings = []
    for speaker in speakers:
        for record in speaker['reflections']:
            where = f"{speaker['speaker']} {record['surface']}"
            if record['severity'] != 'pass':
                findings.append({'severity': record['severity'], 'code': 'severe_comb', 'speaker': speaker['speaker'],
                                 'surface': record['surface'], 'message':
                                 f"{where}: {record['level_db']:.1f} dB, {record['delay_ms']:.2f} ms after the direct "
                                 'sound, severe comb filtering.'})
            if _sbir_dip(record):
                findings.append({'severity': 'warn', 'code': 'sbir_dip', 'speaker': speaker['speaker'],
                                 'surface': 'front', 'message':
                                 f"{where}: bass dip at {record['notches_hz'][0]:.0f} Hz (speaker-boundary "
                                 'interference). Move the speaker; do not boost.'})
    if len(speakers) == 2:
        by_name = [{r['surface']: r for r in speaker['reflections']} for speaker in speakers]
        left, right = by_name[0]['left'], by_name[1]['right']
        difference = abs(left['delay_ms'] - right['delay_ms'])
        if difference > ASYMMETRY_MS and max(left['level_db'], right['level_db']) >= SIGNIFICANT_DB:
            findings.append({'severity': 'warn', 'code': 'asymmetry', 'speaker': 'both', 'surface': 'side walls',
                             'message': f'The side-wall reflections of left and right differ by {difference:.2f} ms, '
                             'so the stereo image pulls to one side.'})
    return findings


def _boosts(setup, speakers):
    """One finding for every requested filter with positive gain."""
    notches = [(f, s['speaker'], r['surface']) for s in speakers for r in s['reflections'] for f in r['notches_hz']]
    findings = []
    for kind, filters in (('eq', setup.eq), ('shelf', setup.shelves)):
        for freq, gain, _ in filters:
            if gain <= MAX_EQ_GAIN_DB:
                continue
            near = min(notches, key=lambda item: abs(item[0] / freq - 1), default=None)
            on = ''
            if near and abs(near[0] / freq - 1) <= NOTCH_GUARD:
                on = f' It sits on the {near[0]:.0f} Hz cancellation notch of the {near[1]} {near[2]} reflection.'
            findings.append({'severity': 'fail', 'code': 'boost_refused', 'speaker': 'both', 'surface': kind,
                             'message': f'Refused: {kind} {gain:+g} dB at {freq:g} Hz. A boost cannot fill a '
                             f'cancellation, as the reflection is boosted too.{on}'})
    return findings


def _worst(findings):
    return VERDICTS[max((VERDICTS.index(item['severity']) for item in findings), default=0)]


def _score(findings):
    """Lower is better: the verdict, then the severe criteria."""
    return VERDICTS.index(_worst(findings)), sum(VERDICTS.index(item['severity']) for item in findings)


def _moved(setup, what, axis, delta):
    """The setup with the listener or all speakers moved, or None where that leaves the room."""
    def shift(point):
        value = round(point[axis] + delta, 6)
        if not CLEARANCE_M <= value <= setup.room[axis] - CLEARANCE_M:
            return None
        return (*point[:axis], value, *point[axis + 1:])

    if what == 'listener':
        listener, speakers = shift(setup.listener), setup.speakers
    else:
        listener, speakers = setup.listener, tuple(shift(item) for item in setup.speakers)
    if listener is None or None in speakers or any(math.dist(s, listener) < MIN_DIRECT_M for s in speakers):
        return None
    # A move from above an obstacle to below it would hide the sound behind it, which is not computed.
    for obstacle in (setup.bench, setup.vehicle_roof):
        if obstacle and any(old[2] > obstacle[0] >= new[2] for old, new in
                            zip((setup.listener, *setup.speakers), (listener, *speakers))):
            return None
    return dataclasses.replace(setup, listener=listener, speakers=speakers)


def _repositioning(setup, findings):
    """For each kind of move the smallest one, in steps of 0.1 m up to 1 m, whose recomputed geometry is better."""
    before, result = _score(findings), []
    if not findings:
        return result
    for what, axis in (('listener', 0), ('listener', 2), ('speakers', 0), ('speakers', 2)):
        for step, sign in ((step, sign) for step in range(1, 11) for sign in (1, -1)):
            delta = sign * step / 10
            moved = _moved(setup, what, axis, delta)
            if moved is None:
                continue
            after = _judge(moved, _speakers(moved))
            if _score(after) < before:
                result.append({'move': what, 'axis': 'xyz'[axis], 'delta_m': delta, 'verdict_after': _worst(after),
                               'findings_before': len(findings), 'findings_after': len(after),
                               'speakers_m': [list(item) for item in moved.speakers],
                               'listener_m': list(moved.listener)})
                break
    return result


def _treatments(setup, speakers):
    speed, result = sbir.speed_of_sound(setup.temperature_c), []
    for speaker in speakers:
        for record in speaker['reflections']:
            if record['severity'] == 'pass' and not _sbir_dip(record):
                continue
            freq = record['notches_hz'][0] if record['notches_hz'] else None
            thickness = speed / (4 * freq) if freq else None
            practical = thickness is not None and thickness <= PRACTICAL_PANEL_M
            if thickness is None:
                note = 'No notch below 20 kHz.'
            elif practical:
                note = 'A porous panel of this thickness, centred on the mirror point, reaches the first notch.'
            else:
                note = (f'Impractically thick for the first notch: a {PRACTICAL_PANEL_M:g} m panel only reaches down '
                        f'to about {speed / (4 * PRACTICAL_PANEL_M):.0f} Hz. For the notch, move the speaker or '
                        'the seat.')
            result.append({'speaker': speaker['speaker'], 'surface': record['surface'],
                           'mirror_point_m': record['mirror_point_m'], 'first_notch_hz': freq,
                           'min_porous_thickness_m': thickness, 'practical': practical, 'note': note})
    return result


# ---- summed early response -----------------------------------------------------------------------
def absorption_at(material, freq_hz):
    """Absorption coefficient, interpolated over log frequency between octave bands and constant beyond them."""
    if type(material) is not str or material not in ABSORPTION:
        raise EarlyReflectionError(f"material: must be one of {', '.join(ABSORPTION)}")
    freq_hz = _number(freq_hz, 'freq_hz', 1.0, AUDIBLE_HZ, 'Hz')
    table = OCTAVE_ABSORPTION.get(material)
    if table is None:
        return ABSORPTION[material]
    place = max(0.0, min(len(table) - 1.0, math.log2(freq_hz / OCTAVE_BANDS_HZ[0])))
    index = min(int(place), len(table) - 2)
    return table[index] + (place - index) * (table[index + 1] - table[index])


def reflection_coefficient(material, freq_hz):
    """Pressure reflection coefficient r(f) = sqrt(1 - absorption(f))."""
    return math.sqrt(1 - absorption_at(material, freq_hz))


def _log_grid(count):
    low, high = RESPONSE_BAND_HZ
    return [low * (high / low) ** (index / (count - 1)) for index in range(count)]


_GRID = _log_grid(GRID_POINTS)
_GRID_COEFFICIENTS = {}         # material: r(f) on _GRID


def _spreading(record):
    """Amplitude against the direct sound before absorption. Directivity counts only where it makes the reflection
    louder, for a speaker aimed away from the listener; else the speaker is taken as omnidirectional."""
    return record['direct_m'] / record['reflected_m'] * max(1.0, 10 ** (record['directivity_db'] / 20))


def _amplitudes(paths, freq):
    """[(amplitude, delay in s)] of the reflections at a frequency."""
    return [(gain * reflection_coefficient(material, freq), delay) for material, gain, delay in paths]


def _sum_at(paths, freq):
    """H at a frequency."""
    return 1 + sum(a * cmath.exp(-2j * math.pi * freq * delay) for a, delay in _amplitudes(paths, freq))


def _level(amplitude):
    return max(-120.0, 20 * math.log10(max(amplitude, 1e-9)))


def _zero_near(echoes, freq):
    """The zero of 1 + sum(a exp(-s t)) next to s = j 2 pi freq by Newton's method, or None if there is none within
    half a ripple of the longest delay."""
    start = s = 2j * math.pi * freq
    for _ in range(30):
        terms = [(a * cmath.exp(-s * delay), delay) for a, delay in echoes]
        slope = -sum(delay * term for term, delay in terms)
        if not slope:
            return None
        step = (1 + sum(term for term, _ in terms)) / slope
        s -= step
        if abs(s - start) > math.pi / max(delay for _, delay in echoes):
            return None
        if abs(step) < 1e-6:
            return s
    return None


def _notch(paths, freq):
    """A notch of the sum. It is non-minimum-phase if the zero of H that makes it is in the right half of the s-plane:
    the inverse is then unstable or not causal. That needs reflections that add up to the direct sound or more. The
    absorption is held at its value at the notch."""
    echoes = _amplitudes(paths, freq)
    amount = sum(a for a, _ in echoes)
    zero = _zero_near(echoes, freq) if amount >= 1 else None
    return {'freq_hz': freq, 'level_db': _level(abs(_sum_at(paths, freq))), 'reflected_amplitude_sum': amount,
            'non_minimum_phase': zero is not None and zero.real > 0}


def _lowest(paths, low, high):
    """The frequency of the minimum of |H| between two frequencies around it."""
    for _ in range(40):
        a, b = low + (high - low) / 3, high - (high - low) / 3
        if abs(_sum_at(paths, a)) < abs(_sum_at(paths, b)):
            high = b
        else:
            low = a
    return (low + high) / 2


def _response(paths):
    totals = [1 + 0j] * GRID_POINTS
    for material, gain, delay in paths:
        if material not in _GRID_COEFFICIENTS:
            _GRID_COEFFICIENTS[material] = [reflection_coefficient(material, freq) for freq in _GRID]
        turn = -2j * math.pi * delay
        totals = [total + gain * r * cmath.exp(turn * freq)
                  for total, r, freq in zip(totals, _GRID_COEFFICIENTS[material], _GRID)]
    sizes = [abs(total) for total in totals]
    dips = [i for i in range(1, GRID_POINTS - 1) if sizes[i - 1] > sizes[i] <= sizes[i + 1]]
    worst = [_notch(paths, _lowest(paths, _GRID[i - 1], _GRID[i + 1]))
             for i in sorted(dips, key=sizes.__getitem__)[:WORST_NOTCHES]]
    worst.sort(key=lambda item: item['level_db'])
    unfixable = sum(_notch(paths, _GRID[i])['non_minimum_phase'] for i in dips)
    peak = _level(max(sizes))
    lowest = min([_level(min(sizes)), *(item['level_db'] for item in worst)])
    levels = [_level(size) for size in sizes]
    mean = sum(levels) / len(levels)
    ripple = math.sqrt(sum((level - mean) ** 2 for level in levels) / len(levels))
    points = _log_grid(REPORTED_POINTS)
    return {'peak_db': peak, 'notch_db': lowest, 'peak_to_notch_db': peak - lowest, 'ripple_rms_db': ripple,
            'worst_notches': worst, 'notch_count': len(dips), 'non_minimum_phase_count': unfixable,
            'non_minimum_phase': bool(unfixable) or any(item['non_minimum_phase'] for item in worst),
            'response': {'freq_hz': points, 'magnitude_db': [_level(abs(_sum_at(paths, f))) for f in points]}}


def _phase_class(ratio):
    if ratio >= 1:
        return 'non_minimum_phase'
    return 'near_non_minimum_phase' if ratio >= NEAR_UNITY else 'minimum_phase'


def _early_path(position, listener, record):
    """The record of one reflection in early_response."""
    surface, material, point = record['surface'], record['material'], record['mirror_point_m']
    axis = 2 if surface in OBSTACLES else PLANES[surface][0]
    angles = [math.degrees(math.acos(min(1.0, abs(end[axis] - point[axis]) / math.dist(end, point))))
              for end in (position, listener)]
    coefficients = [reflection_coefficient(material, freq) for freq in OCTAVE_BANDS_HZ]
    gain, delay = _spreading(record), record['delay_ms']
    ratio = gain * max(coefficients)
    energy = gain ** 2 * sum(r * r for r in coefficients) / len(coefficients)
    return {'surface': BOUNDARY_NAMES[surface], 'material': material,
            'mirror_point_m': dict(zip('xyz', point)), 'incidence_deg': angles[0], 'reflection_deg': angles[1],
            'delta_d_m': record['path_difference_m'], 'delta_t_ms': delay,
            'inverse_square_db': record['distance_db'],
            'reflection_coefficient': {f'{freq:g}': r for freq, r in zip(OCTAVE_BANDS_HZ, coefficients)},
            'energy': energy, 'energy_db': 10 * math.log10(energy), 'amplitude_ratio': ratio,
            'phase': _phase_class(ratio), 'haas': HAAS_MS[0] <= delay <= HAAS_MS[1]}


def _symmetry(speakers):
    """Left against right. The left wall of the left speaker is the mirror image of the right wall of the right one."""
    left, right = ({item['surface']: item for item in speaker['ranking']} for speaker in speakers)
    swap, pairs = {'left_wall': 'right_wall', 'right_wall': 'left_wall'}, []
    for name in BOUNDARY_NAMES.values():
        a, b = left.get(name), right.get(swap.get(name, name))
        if a is None and b is None:
            continue
        both = a is not None and b is not None
        given = [item for item in (a, b) if item]
        difference = abs(a['energy_db'] - b['energy_db']) if both else None
        risk = (any(item['haas'] and item['energy_db'] >= SIGNIFICANT_DB for item in given)
                and (not both or difference > PAIR_ASYMMETRY_DB))
        pairs.append({'left_surface': name, 'right_surface': swap.get(name, name), 'level_difference_db': difference,
                      'delay_difference_ms': abs(a['delta_t_ms'] - b['delta_t_ms']) if both else None,
                      'one_side_only': not both, 'image_shift_risk': risk})
    return {'asymmetry_db': abs(speakers[0]['early_energy_db'] - speakers[1]['early_energy_db']), 'pairs': pairs,
            'image_shift_risk': any(pair['image_shift_risk'] for pair in pairs)}


EQ_POLICY = ('Cut only. At a notch the reflection cancels the direct sound, and a boost raises both alike. Where the '
             'notch is non-minimum-phase, no stable causal filter can undo it at all. Move or treat instead.')


def _early_response(setup, speakers):
    result = []
    for speaker in speakers:
        records = speaker['reflections']
        items = [_early_path(speaker['position_m'], setup.listener, record) for record in records]
        early = sum(item['energy'] for item in items if item['delta_t_ms'] <= EARLY_MS)
        response = _response([(r['material'], _spreading(r), r['delay_ms'] / 1000) for r in records])
        # The floor is at most 6 m away from both ends, so there is always a reflection within 50 ms.
        result.append({'speaker': speaker['speaker'], 'c50_db': -10 * math.log10(early), 'd50': 1 / (1 + early),
                       'early_energy_db': 10 * math.log10(early),
                       'ranking': sorted(items, key=lambda item: -item['energy']), **response})
    return {'band_hz': RESPONSE_BAND_HZ, 'eq_policy': EQ_POLICY, 'speakers': result,
            'symmetry': _symmetry(result) if len(result) == 2 else None}


def _plain(value):
    """JSON types with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 4) + 0.0 if type(value) is float else value


def analyze(preset=None, **values):
    """The report of a room as a JSON-ready dict. ``verdict`` is pass, warn or fail; see the module for the fields."""
    setup = make_setup(preset, **values)
    speakers = _speakers(setup)
    findings = _judge(setup, speakers)
    moves = _repositioning(setup, findings)
    refused = _boosts(setup, speakers)
    findings = refused + findings
    return _plain({'schema_version': SCHEMA_VERSION, 'preset': preset, 'verdict': _worst(findings),
                   'refused': bool(refused), 'room_m': setup.room, 'listener_m': setup.listener,
                   'temperature_c': setup.temperature_c,
                   'speed_of_sound_mps': sbir.speed_of_sound(setup.temperature_c), 'speakers': speakers,
                   'findings': findings, 'treatments': _treatments(setup, speakers), 'repositioning': moves,
                   'early_response': _early_response(setup, speakers)})


def thresholds():
    return {'severe_margin_db': SEVERE_MARGIN_DB, 'severe_itdg_ms': SEVERE_ITDG_MS,
            'itdg_significance_db': SIGNIFICANT_DB, 'sbir_band_hz': list(SBIR_BAND_HZ),
            'asymmetry_ms': ASYMMETRY_MS, 'off_axis_db_at_90_deg': OFF_AXIS_DB_90,
            'absorption': dict(ABSORPTION), 'limiter_dbfs': list(LIMITER_DBFS), 'max_eq_gain_db': MAX_EQ_GAIN_DB,
            'max_shelf_q': MAX_SHELF_Q, 'max_sweep_dbfs': MAX_SWEEP_DBFS, 'max_identify_dbfs': MAX_IDENTIFY_DBFS,
            'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'sub_delay_ms': list(SUB_DELAY_MS),
            'min_subsonic_hz': SUBSONIC_MIN_HZ, 'subsonic_share_of_port_tuning': SUBSONIC_SHARE,
            'max_play_minutes': MAX_PLAY_MINUTES, 'octave_bands_hz': list(OCTAVE_BANDS_HZ),
            'octave_absorption': {name: list(values) for name, values in OCTAVE_ABSORPTION.items()},
            'haas_ms': list(HAAS_MS), 'early_ms': EARLY_MS, 'response_band_hz': list(RESPONSE_BAND_HZ),
            'near_non_minimum_phase_ratio': NEAR_UNITY, 'pair_asymmetry_db': PAIR_ASYMMETRY_DB}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': round(freq, 3), 'q': round(q, 4),
                                             'gain': round(gain, 3) + 0.0}}


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': round(freq, 3), 'order': 4}}


def _cuts(speaker, speakers):
    """(freq, gain, q, surface) cuts at the reinforcement peaks of one speaker, and notes on those left out."""
    notches = [(f, s['speaker'], r['surface']) for s in speakers if s is speaker for r in s['reflections']
               if r['level_db'] >= SIGNIFICANT_DB or _sbir_dip(r) for f in r['notches_hz']]
    low, high = sbir.FILTER_LIMITS['Peaking']['freq_hz']
    cuts, notes = [], []
    for record in speaker['reflections']:
        if not (record['level_db'] >= SIGNIFICANT_DB or _sbir_dip(record)):
            continue
        surface = record['surface']
        if not record['peaks_hz']:
            notes.append(f"No cut for the {speaker['speaker']} {surface}: it has no peak below "
                         f'{AUDIBLE_HZ:g} Hz.')
            continue
        freq = record['peaks_hz'][0]
        if not low <= freq <= high:
            notes.append(f"No cut for the {speaker['speaker']} {surface} peak at {freq:.0f} Hz: outside "
                         f'{low:g} to {high:g} Hz.')
            continue
        hit = next((n for n in notches if n[2] != surface and abs(n[0] / freq - 1) <= NOTCH_GUARD), None)
        near = next((other for other in cuts if abs(other[0] / freq - 1) <= NOTCH_GUARD), None)
        if hit:
            notes.append(f"No cut for the {speaker['speaker']} {surface} peak at {freq:.0f} Hz: it is on the "
                         f'{hit[0]:.0f} Hz notch of the {hit[2]}.')
        elif near:
            notes.append(f"No second cut for the {speaker['speaker']} {surface} peak at {freq:.0f} Hz: the "
                         f'{near[0]:.0f} Hz cut for the {near[3]} covers it.')
        else:
            cuts.append((freq, CUT_DB, CUT_Q, surface))
    return cuts, notes


def _user_filters(setup, speakers):
    """The requested filters as CutSuggestions, refused if they could raise a level, and notes on notches."""
    items, notes = [], []
    for kind, filters in (('Peaking', setup.eq), ('Lowshelf', setup.shelves)):
        for freq, gain, q in filters:
            if gain > MAX_EQ_GAIN_DB:
                raise EarlyReflectionError(f'Refused: positive gain ({gain:+g} dB at {freq:g} Hz). A cancellation '
                                           'notch cannot be boosted; no configuration is given.', 'boost_refused')
            if kind == 'Lowshelf' and q > MAX_SHELF_Q:
                raise EarlyReflectionError(f'shelves.q: must be at most {MAX_SHELF_Q:g}', 'unsafe_filter')
            items.append({'type': kind, 'freq_hz': freq, 'q': q, 'gain_db': gain})
            for s in speakers:
                for r in s['reflections']:
                    if any(abs(n / freq - 1) <= NOTCH_GUARD for n in r['notches_hz']):
                        notes.append(f"Your {freq:g} Hz filter lands on a notch of the {s['speaker']} "
                                     f"{r['surface']} reflection.")
    try:
        sbir.assert_cut_only(items)
    except sbir.SbirReflectionAdvisorError as error:
        raise EarlyReflectionError(error.message, error.code) from None
    return items, notes


def check_bounds(config, tweeters=(), ported=(), port_tuning_hz=None):
    """Refuse a configuration that breaks a hard bound. Only the filter types that this engine writes are allowed, so
    nothing else (Gain, Volume, Loudness, processors) can add level. A malformed configuration is refused too."""
    try:
        _check_bounds(config, tweeters, ported, port_tuning_hz)
    except EarlyReflectionError:
        raise
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
        raise EarlyReflectionError('Refused: the configuration is malformed', 'unsafe_config') from None


def _check_bounds(config, tweeters, ported, port_tuning_hz):
    def refuse(text):
        raise EarlyReflectionError(f'Refused: {text}', 'unsafe_config')

    if set(config) - {'devices', 'filters', 'mixers', 'pipeline'} or \
            set(config['devices']) - {'samplerate', 'chunksize', 'capture', 'playback'}:
        refuse('the configuration has a section that is not allowed')
    for mixer in config.get('mixers', {}).values():
        for route in mixer['mapping']:
            gains = [source['gain'] for source in route['sources']]
            if any(set(source) != {'channel', 'gain'} for source in route['sources']) or \
                    not all(gain <= 0 for gain in gains) or sum(10 ** (gain / 20) for gain in gains) > 1.001:
                refuse('a mixer output could be louder than its input')
    for name, item in config['filters'].items():
        kind, values = item['type'], item['parameters']
        if kind == 'Limiter':
            if not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
                refuse(f'{name}: the limiter must be from -12 to -0.1 dBFS')
        elif kind == 'Biquad' and values['type'] in ('Peaking', 'Lowshelf'):
            if not values['gain'] <= MAX_EQ_GAIN_DB:
                refuse(f'{name}: the gain must not be above 0 dB')
            if values['type'] == 'Lowshelf' and not values['q'] <= MAX_SHELF_Q:
                refuse(f'{name}: the shelf Q must not be above {MAX_SHELF_Q:g}')
        elif kind == 'Delay':
            if values['unit'] != 'ms' or not SUB_DELAY_MS[0] <= values['delay'] <= SUB_DELAY_MS[1]:
                refuse(f'{name}: the delay must be from 0 to 20 ms')
        elif not (kind == 'BiquadCombo' and values['type'] in
                  ('LinkwitzRileyHighpass', 'LinkwitzRileyLowpass', 'ButterworthHighpass')):
            refuse(f'{name}: this filter type is not allowed')
    chains = {}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            for channel in step['channels']:
                chains.setdefault(channel, []).extend(config['filters'][name] for name in step['names'])
        elif step['type'] != 'Mixer':
            refuse('the pipeline has a step that is not allowed')
    for channel in range(config['devices']['playback']['channels']):
        chain = chains.get(channel, [])
        if not chain or chain[-1]['type'] != 'Limiter':
            refuse(f'output {channel} does not end in a limiter')
        highpass = max((f['parameters']['freq'] for f in chain if f['type'] == 'BiquadCombo'
                        and f['parameters']['type'].endswith('Highpass')), default=0.0)
        if channel in tweeters and not highpass >= MIN_TWEETER_HPF_HZ:
            refuse(f'output {channel}: a tweeter needs a high-pass of {MIN_TWEETER_HPF_HZ:g} Hz or more')
        if channel in ported:
            if port_tuning_hz is None or not highpass >= max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * port_tuning_hz):
                refuse(f'output {channel}: a ported woofer needs a high-pass of max(18, 0.7 Fb) Hz or more')


def _scalar(value):
    return ('true' if value else 'false') if type(value) is bool else json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """YAML of the dicts, lists, texts, numbers and bools of a CamillaDSP configuration. Texts are quoted."""
    pad, lines = '  ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (dict, list):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 1)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            if type(item) is dict:
                inner = to_yaml(item, indent + 1).split('\n')
                lines += [f'{pad}- {inner[0].lstrip()}', *inner[1:]]
            else:
                lines.append(f'{pad}- {_scalar(item)}')
    return '\n'.join(lines)


def dsp_config(preset=None, layout='stereo', *, limiter_dbfs=-1.0, tweeter_hpf_hz=None, sub_crossover_hz=None,
               sub_delay_ms=None, port_tuning_hz=None, subsonic_hz=None, sweep_dbfs=-18.0, identify_dbfs=-30.0,
               play_minutes=60.0, **values):
    """{'config', 'yaml', 'notes', 'room_verdict', 'lint_options'} of a layout, or EarlyReflectionError.

    Outputs: stereo is left, right; 2.1 is left, right, sub; biamp is tweeter L, tweeter R, woofer L, woofer R.
    ``port_tuning_hz`` says that the bass driver is ported: the sub of 2.1, else the mains or woofers.
    """
    if type(layout) is not str or layout not in LAYOUTS:
        raise EarlyReflectionError(f"layout: must be one of {', '.join(LAYOUTS)}")
    for name, given, wanted in (('tweeter_hpf_hz', tweeter_hpf_hz, 'biamp'),
                                ('sub_crossover_hz', sub_crossover_hz, '2.1'), ('sub_delay_ms', sub_delay_ms, '2.1')):
        if given is not None and layout != wanted:
            raise EarlyReflectionError(f'{name}: only for the {wanted} layout', 'conflict')
    limiter = _number(limiter_dbfs, 'limiter_dbfs', *LIMITER_DBFS, 'dBFS')
    sweep = _number(sweep_dbfs, 'sweep_dbfs', MIN_SIGNAL_DBFS, MAX_SWEEP_DBFS, 'dBFS')
    identify = _number(identify_dbfs, 'identify_dbfs', MIN_SIGNAL_DBFS, MAX_IDENTIFY_DBFS, 'dBFS')
    minutes = _number(play_minutes, 'play_minutes', 1.0, MAX_PLAY_MINUTES, 'min')
    tweeter_hz = _number(2000.0 if tweeter_hpf_hz is None else tweeter_hpf_hz, 'tweeter_hpf_hz',
                         MIN_TWEETER_HPF_HZ, MAX_TWEETER_HPF_HZ, 'Hz')
    crossover = _number(80.0 if sub_crossover_hz is None else sub_crossover_hz, 'sub_crossover_hz',
                        *SUB_CROSSOVER_HZ, 'Hz')
    delay = _number(0.0 if sub_delay_ms is None else sub_delay_ms, 'sub_delay_ms', *SUB_DELAY_MS, 'ms')
    subsonic = tuning = None
    if port_tuning_hz is not None:
        tuning = _number(port_tuning_hz, 'port_tuning_hz', *PORT_TUNING_HZ, 'Hz')
        floor = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * tuning)
        # The default is rounded up to 0.1 Hz, so that rounding cannot take it below the floor.
        subsonic = _number(math.ceil(floor * 10 - 1e-9) / 10 if subsonic_hz is None else subsonic_hz,
                           'subsonic_hz', floor, 200.0, 'Hz')
    elif subsonic_hz is not None:
        raise EarlyReflectionError('subsonic_hz: needs port_tuning_hz', 'missing_field')

    setup = make_setup(preset, **values)
    speakers = _speakers(setup)
    user, notes = _user_filters(setup, speakers)
    room_verdict = _worst(_judge(setup, speakers))

    filters = {'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': True}}}
    # Your own filters act as if before the crossover: every output chain gets all of them.
    yours = [(f'user_{number}', _biquad(item['type'], item['freq_hz'], item['q'], item['gain_db']))
             for number, item in enumerate(user, 1)]
    sides = []          # the cuts of each side, from its geometry
    for index, side in enumerate(('left', 'right')):
        speaker = speakers[min(index, len(speakers) - 1)]
        cuts, left_out = _cuts(speaker, speakers)
        notes += left_out
        sides.append([(f'{side}_{surface}_cut_{number}', _biquad('Peaking', freq, q, gain))
                      for number, (freq, gain, q, surface) in enumerate(cuts, 1)])
        if layout == '2.1':
            notes += [f'The {side} {freq:.0f} Hz cut is at or below the crossover: the mains carry it, but the sub, '
                      'which plays most of that range, does not.' for freq, *_ in cuts if freq <= crossover]
    if len(speakers) == 1:
        notes.append('One speaker given: both outputs get its cuts.')

    def chain(names_and_filters):
        for name, item in names_and_filters:
            filters[name] = item
        return [name for name, _ in names_and_filters] + ['output_limiter']

    protect = [] if subsonic is None else [('subsonic', _combo('ButterworthHighpass', subsonic))]
    mixer, tweeters, ported = None, [], []
    if layout == 'stereo':
        labels = ['left', 'right']
        chains = [chain(protect + sides[0] + yours), chain(protect + sides[1] + yours)]
        ported = [0, 1] if protect else []
    elif layout == '2.1':
        labels = ['left', 'right', 'sub']
        highpass = ('mains_highpass', _combo('LinkwitzRileyHighpass', crossover))
        lowpass = ('sub_lowpass', _combo('LinkwitzRileyLowpass', crossover))
        delayed = [('sub_delay', {'type': 'Delay', 'parameters': {'delay': round(delay, 3), 'unit': 'ms'}})] \
            if round(delay, 3) else []
        chains = [chain([highpass] + sides[0] + yours), chain([highpass] + sides[1] + yours),
                  chain(protect + [lowpass] + yours + delayed)]
        ported = [2] if protect else []
        mixer = [[(0, 0.0)], [(1, 0.0)], [(0, -6.03), (1, -6.03)]]
        notes.append('The sub position is not part of the geometry, so the sub gets your own filters only.')
    else:
        labels = ['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right']
        highpass = ('tweeter_highpass', _combo('LinkwitzRileyHighpass', tweeter_hz))
        lowpass = ('woofer_lowpass', _combo('LinkwitzRileyLowpass', tweeter_hz))
        chains = [chain([highpass] + sides[0] + yours), chain([highpass] + sides[1] + yours),
                  chain(protect + [lowpass] + sides[0] + yours), chain(protect + [lowpass] + sides[1] + yours)]
        tweeters, ported = [0, 1], [2, 3] if protect else []
        mixer = [[(0, 0.0)], [(1, 0.0)], [(0, 0.0)], [(1, 0.0)]]
        notes.append('Check the tweeter high-pass against the data sheet, and test the outputs without tweeters first.')

    config = {'devices': {'samplerate': 48000, 'chunksize': 1024,
                          'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER',
                                      'format': 'S32_LE'},
                          'playback': {'type': 'Alsa', 'channels': len(chains), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                       'format': 'S32_LE'}},
              'filters': filters}
    pipeline = []
    if mixer:
        config['mixers'] = {'layout': {'channels': {'in': 2, 'out': len(chains)}, 'labels': labels, 'mapping': [
            {'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
            for dest, sources in enumerate(mixer)]}}
        pipeline.append({'type': 'Mixer', 'name': 'layout'})
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': names} for index, names in enumerate(chains)]
    config['pipeline'] = pipeline

    check_bounds(config, tweeters, ported, tuning)
    options = {'speaker_mode': layout, 'tweeter_channels': tweeters or None, 'ported_sub_channels': ported or None,
               'port_tuning_hz': tuning if ported else None}
    report = dsp_linter.lint_dsp_config(config, **options)
    if report['verdict'] != 'pass' or report['warnings']:
        problems = '; '.join(report['violations'] + report['warnings'])
        raise EarlyReflectionError(f'Refused by the DSP linter: {problems}', 'lint_failed')

    notes = list(dict.fromkeys(notes))
    header = [f'{PROG}: {layout}, cut-only. Placeholder device names: replace them.',
              'Outputs: ' + ', '.join(f'{index} {label}' for index, label in enumerate(labels)),
              f'Room verdict: {room_verdict.upper()}. A configuration does not fix a reflection.',
              f'Test signals: sweep at most {sweep:g} dBFS, identify at most {identify:g} dBFS, '
              f'play at most {minutes:g} minutes.', *notes]
    text = '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])
    return {'config': config, 'yaml': text, 'notes': notes, 'room_verdict': room_verdict, 'lint_options': options}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: {' '.join(message.split())}")
        self.exit(2)

    def print_help(self, file=None):
        _write(file or sys.stdout, self.format_help().rstrip('\n'))


def _filter_argument(text):
    parts = text.split(':')
    if len(parts) not in (2, 3):
        raise argparse.ArgumentTypeError('use FREQ:GAIN or FREQ:GAIN:Q')
    try:
        return tuple(float(part) for part in parts)
    except ValueError:
        raise argparse.ArgumentTypeError('use numbers: FREQ:GAIN or FREQ:GAIN:Q') from None


def _surface_argument(text):
    name, separator, material = text.partition('=')
    if not separator:
        raise argparse.ArgumentTypeError('use SURFACE=MATERIAL')
    return name, material


_COORDINATES = ('Coordinates in metres: origin at the front-left floor corner; x along the length from the front wall, '
                'y along the width from the left wall, z up.')


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False, description='First-order reflections, comb filtering and SBIR of '
                     'a garage, and a cut-only CamillaDSP configuration. ' + _COORDINATES,
                     epilog='Exit status: 0 pass, 1 warn, 2 fail, refused or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND', parser_class=_Parser)
    for name, text in (('analyze', 'the whole report'), ('reflections', 'mirror points, delays and levels'),
                       ('comb', 'notches and peaks'), ('mirrors', 'where to put panels'),
                       ('impulse', 'summed response H(f), energy ranking, notch phase and symmetry'),
                       ('compare', 'before and after a change'), ('dsp-config', 'a cut-only CamillaDSP YAML'),
                       ('presets', 'the example rooms'), ('thresholds', 'the limits used')):
        command = commands.add_parser(name, help=text, allow_abbrev=False, description=f'{text}. {_COORDINATES}')
        command.add_argument('--json', action='store_true', help='print JSON')
        if name in ('presets', 'thresholds'):
            continue
        add = command.add_argument
        add('--preset', metavar='NAME', help=f"{', '.join(ALL_PRESETS)}; other options replace its values")
        add('--room', nargs=3, type=float, metavar=('L', 'W', 'H'))
        add('--speaker', dest='speakers', nargs=3, type=float, action='append', metavar=('X', 'Y', 'Z'),
            help='once, or twice for left then right')
        add('--listener', nargs=3, type=float, metavar=('X', 'Y', 'Z'))
        add('--aim', dest='aims', nargs=3, type=float, action='append', metavar=('X', 'Y', 'Z'),
            help='where each speaker points (default: at the listener)')
        add('--bench', nargs=5, type=float, metavar=('HEIGHT', 'X0', 'X1', 'Y0', 'Y1'), help='a flat workbench top')
        add('--vehicle-roof', nargs=5, type=float, metavar=('HEIGHT', 'X0', 'X1', 'Y0', 'Y1'),
            help='the roof of a parked vehicle, as a flat rectangle')
        add('--surface', dest='surfaces', type=_surface_argument, action='append', metavar='SURFACE=MATERIAL',
            help=f"surfaces {', '.join((*SURFACE_NAMES, *SURFACE_ALIASES))}; materials {', '.join(ABSORPTION)}")
        add('--temperature-c', type=float, metavar='C')
        add('--eq', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]', help='a peaking cut')
        add('--shelf', dest='shelves', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]',
            help='a low-shelf cut')
        if name == 'compare':
            add('--against', metavar='PRESET', help='the preset to compare with')
            add('--move-listener', nargs=3, type=float, metavar=('X', 'Y', 'Z'))
            add('--move-speaker', nargs=3, type=float, action='append', metavar=('X', 'Y', 'Z'))
        if name == 'dsp-config':
            add('--layout', choices=LAYOUTS, default='stereo')
            for option in ('limiter-dbfs', 'tweeter-hpf-hz', 'sub-crossover-hz', 'sub-delay-ms', 'port-tuning-hz',
                           'subsonic-hz', 'sweep-dbfs', 'identify-dbfs', 'play-minutes'):
                add(f'--{option}', type=float, metavar='N')
    return parser


def _xyz(point):
    return '(' + ', '.join(f'{value:.2f}' for value in point) + ')'


def _hz(values):
    return ', '.join(f'{value:.0f}' for value in values[:4]) or 'none below 20 kHz'


def _verdict_lines(report):
    return [f"Verdict: {report['verdict'].upper()}",
            *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]


def _width(report, key, least):
    return max([least, *(len(r[key]) for speaker in report['speakers'] for r in speaker['reflections'])])


def _reflection_lines(report):
    lines, wide, deep = [], _width(report, 'surface', 8), _width(report, 'material', 15)
    for speaker in report['speakers']:
        itdg = 'none counts' if speaker['itdg_ms'] is None else f"{speaker['itdg_ms']:.2f} ms"
        lines.append(f"{speaker['speaker']} at {_xyz(speaker['position_m'])}, ITDG {itdg}")
        lines.append(f"  {'surface':<{wide}} {'material':<{deep}} {'mirror point':<21} extra m     ms     dB  severity")
        for r in speaker['reflections']:
            lines.append(f"  {r['surface']:<{wide}} {r['material']:<{deep}} {_xyz(r['mirror_point_m']):<21} "
                         f"{r['path_difference_m']:>7.3f} {r['delay_ms']:>6.2f} {r['level_db']:>6.1f}  {r['severity']}")
    return lines


def _comb_lines(report):
    lines, wide = [], _width(report, 'surface', 8)
    for speaker in report['speakers']:
        lines.append(f"{speaker['speaker']}:")
        for r in speaker['reflections']:
            lines.append(f"  {r['surface']:<{wide}} notches {_hz(r['notches_hz'])}; peaks {_hz(r['peaks_hz'])}")
    return lines


def _mirror_lines(report):
    lines, wide = ['Mirror points (x, y, z):'], _width(report, 'surface', 8)
    for speaker in report['speakers']:
        lines += [f"  {speaker['speaker']:<8} {r['surface']:<{wide}} {_xyz(r['mirror_point_m'])}"
                  for r in speaker['reflections']]
    lines.append('Treat first:' if report['treatments'] else 'No reflection needs a panel.')
    for item in report['treatments']:
        thickness = item['min_porous_thickness_m']
        depth = '' if thickness is None else f", porous thickness {thickness:.2f} m for {item['first_notch_hz']:.0f} Hz"
        lines.append(f"  {item['speaker']} {item['surface']} at {_xyz(item['mirror_point_m'])}{depth}. {item['note']}")
    return lines


def _move_lines(report):
    if not report['repositioning']:
        return ['No single move of up to 1 m helps.'] if report['treatments'] else []
    return ['Moves that help (recomputed):', *(
        f"  {m['move']} {m['axis']} {m['delta_m']:+.1f} m: {m['verdict_after'].upper()}, findings "
        f"{m['findings_before']} -> {m['findings_after']}" for m in report['repositioning'])]


def _impulse_lines(report):
    lines, early = [], report['early_response']
    for s in early['speakers']:
        lines += [f"{s['speaker']}: C50 {s['c50_db']:+.1f} dB, D50 {s['d50']:.2f}, "
                  f"peak to notch {s['peak_to_notch_db']:.1f} dB from {early['band_hz'][0]:g} to "
                  f"{early['band_hz'][1]:g} Hz, ripple {s['ripple_rms_db']:.1f} dB rms",
                  '  surface       material          energy dB  delay ms  r 125 Hz  r 1 kHz  r 4 kHz  flags']
        for r in s['ranking']:
            flags = [name for name, on in (('haas', r['haas']), (r['phase'], r['phase'] != 'minimum_phase')) if on]
            c = r['reflection_coefficient']
            lines.append(f"  {r['surface']:<13} {r['material']:<17} {r['energy_db']:>9.1f} {r['delta_t_ms']:>9.2f} "
                         f"{c['125']:>9.2f} {c['1000']:>8.2f} {c['4000']:>8.2f}  {', '.join(flags) or '-'}")
        lines.append('  worst notches:')
        lines += [f"    {n['freq_hz']:>6.0f} Hz {n['level_db']:>6.1f} dB  "
                  f"{'NON-MINIMUM-PHASE' if n['non_minimum_phase'] else 'minimum-phase'}" for n in s['worst_notches']]
        lines.append(f"  {s['non_minimum_phase_count']} of {s['notch_count']} notches are non-minimum-phase.")
    symmetry = early['symmetry']
    if symmetry:
        lines.append(f"Left/right early energy differs by {symmetry['asymmetry_db']:.1f} dB.")
        for pair in symmetry['pairs']:
            if pair['image_shift_risk']:
                how = ('on one side only' if pair['one_side_only'] else
                       f"{pair['level_difference_db']:.1f} dB apart")
                lines.append(f"  Image shift risk: left {pair['left_surface']} against right "
                             f"{pair['right_surface']}, {how}.")
    return [*lines, f"EQ: {early['eq_policy']}"]


_VIEWS = {'analyze': (_reflection_lines, _comb_lines, _mirror_lines, _move_lines), 'reflections': (_reflection_lines,),
          'comb': (_comb_lines,), 'mirrors': (_mirror_lines, _move_lines),
          'impulse': (_impulse_lines,)}


def _preset_verdict(name):
    try:
        return analyze(name)['verdict']
    except EarlyReflectionError:
        return 'fail'


def _run(options):
    """(text for stdout, exit status)."""
    command, as_json = options.pop('command'), options.pop('json')

    def dump(value):
        return json.dumps(value, indent=2, allow_nan=False)

    if command == 'presets':
        if as_json:
            return dump(_plain(ALL_PRESETS)), 0
        return '\n'.join(f"{name:<31} {_preset_verdict(name):<5} {item['description']}"
                         for name, item in ALL_PRESETS.items()), 0
    if command == 'thresholds':
        if as_json:
            return dump(thresholds()), 0
        return '\n'.join(f'{name:<30} {value}' for name, value in thresholds().items()), 0
    if options.get('surfaces') is not None:
        options['surfaces'] = dict(options['surfaces'])
    preset = options.pop('preset', None)
    if command == 'compare':
        against = options.pop('against', None)
        listener, speakers = options.pop('move_listener', None), options.pop('move_speaker', None)
        if against is None and listener is None and speakers is None:
            raise EarlyReflectionError('compare: give --against, --move-listener or --move-speaker', 'missing_field')
        before = analyze(preset, **options)
        changed = dict(options)
        if listener is not None:
            changed['listener'] = listener
        if speakers is not None:
            changed['speakers'] = speakers
        after = analyze(against or preset, **changed)
        status = EXIT_CODES[after['verdict']]
        if before['refused']:
            status = 2
        if as_json:
            return dump({'schema_version': SCHEMA_VERSION, 'before': before, 'after': after}), status
        return '\n'.join(['Before', *_verdict_lines(before), 'After', *_verdict_lines(after)]), status
    if command == 'dsp-config':
        given = {key: value for key, value in options.items() if value is not None}
        result = dsp_config(preset, **given)
        return (dump(result) if as_json else result['yaml']), 0
    report = analyze(preset, **options)
    status = EXIT_CODES[report['verdict']]
    if as_json:
        return dump(report), status
    lines = _verdict_lines(report)
    for view in _VIEWS[command]:
        lines += view(report)
    return '\n'.join(lines), status


def _write(stream, text):
    """Print and flush. A closed pipe is not an error; the stream then goes to the null device, so that the flush at
    interpreter shutdown is silent too."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 pass, 1 warn, 2 fail, refused or invalid. dsp-config: 0 with a configuration, 2 without."""
    options = vars(_parser().parse_args(argv))
    as_json = options.get('json')
    try:
        text, status = _run(options)
    except EarlyReflectionError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'code': error.code, 'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return status


if __name__ == '__main__':
    sys.exit(main())
