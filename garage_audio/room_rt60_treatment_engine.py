"""Reverberation, clarity and flutter echo of a rectangular garage, and a treatment plan for it (stdlib only).

``analyze_room(room, target, safety)`` judges a room as it is. ``plan_room_treatment(room, target, ...)`` adds corner
bass traps, wall panels and ceiling clouds until a target is met or a limit stops it. Both return plain JSON values.
``load_room`` makes the ``RoomSpec`` from a preset, a dict or both. The formulas are also there on their own.

Every invalid value raises ``RoomRT60TreatmentError``, a ``ValueError`` whose message starts with the name of the
field. Bools, NaN, infinities and texts are no numbers. Read-only: nothing here plays sound or applies a setting.

Geometry. The front wall is behind the speakers. The axis X runs between the left and the right wall (span: width), Y
between front and back (span: length), Z between floor and ceiling (span: height). V is the volume and S the whole
surface. Openings and other partial areas replace a part of the material of their surface.

Reverberation, per octave band, with alpha the area mean of the absorption and m the energy attenuation of the air in
1/m, from ISO 9613-1 (pure tone at the band centre, at sea level):

* Sabine    T = 0.161 V / (S alpha + 4 m V)
* Eyring    T = 0.161 V / (-S ln(1 - alpha) + 4 m V)
* For each axis i, T_i is the Eyring time of the whole room if all of it absorbed like the two surfaces of the axis.
* Fitzroy   T = sum (S_i / S) T_i, the arithmetic mean
* Arau-Puchades   T = product T_i ^ (S_i / S), the geometric mean, which is never above Fitzroy

The effective RT60 depends on the contrast, the largest -ln(1 - alpha_i) over the smallest one. Below 1.5 the sound
field is even enough for Eyring. From there on Fitzroy is used, the more cautious one, while it is at most 10 % above
Arau-Puchades. Where they differ more, Fitzroy is known to exaggerate and Arau-Puchades is used.

Everything else follows from the effective RT60 T of a band; the mid band is the mean T of 500 and 1000 Hz:

* Schroeder frequency   f_s = 2000 sqrt(T_mid / V)
* critical distance     D_c = 0.057 sqrt(Q V / T). This is sqrt(Q R / (16 pi)) for R = S alpha / (1 - alpha), if alpha
  is small and Sabine holds. The form with T is used, as it also takes the air and an uneven room into account.
* direct to reverberant ratio at the distance r   DR = 20 log10(D_c / r) dB, as an energy ratio d = (D_c / r)^2
* clarity, for te = 50 ms (C50) or 80 ms (C80). The reverberant energy 1 decays as exp(-13.8155 t / T) and the direct
  sound d arrives at t = 0, so early = d + 1 - exp(-x) and late = exp(-x) with x = 13.8155 te / T, and
  C = 10 log10(d + 1 - exp(-x)) + 10 x / ln(10). This form has no quotient that could overflow for a short T.
* early decay time, six times the time to -10 dB of the same decay   EDT = T max(0, 1 - log10(1 + d))

Flutter echo. Between two facing surfaces a sound loses -10 log10((1 - alpha_a)(1 - alpha_b)) dB on each round trip of
2 L / c, with the reflection product averaged over 1000, 2000 and 4000 Hz. The severity is the time for 60 dB of that:
low below 0.7 s, moderate below 1.2 s, high below 2.5 s, critical from there on.

Verdict, for ``analyze`` about the room as it is and for ``plan`` about the treated room:

* FAIL: the mid-band RT60 is more than 25 % above the longest time of the target.
* WARN: it is outside the target otherwise, also when the room is too dry, or C50 or C80 is below the target, or the
  flutter echo is high or critical.
* PASS: everything else. C50 or C80 above the target band is only noted.

Exit status of the command line: 0 PASS or WARN, and for ``materials`` and ``presets``; 1 FAIL; 2 invalid values, JSON
or arguments, with a line on stderr. With ``--json`` invalid values and JSON give an object with ``code`` and
``message`` on stdout instead; arguments that cannot be parsed always give the line. A reader that leaves early
(``| head``) changes none of these. Values outside the safety bounds are refused (2), never judged.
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

SCHEMA_VERSION = 1
KIND_ANALYSIS, KIND_PLAN = 'room_rt60_analysis', 'room_rt60_treatment_plan'

BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)
MID_BANDS_HZ = (500, 1000)
NRC_BANDS_HZ = (250, 500, 1000, 2000)
FLUTTER_BANDS_HZ = (1000, 2000, 4000)
SURFACES = ('floor', 'ceiling', 'front_wall', 'back_wall', 'left_wall', 'right_wall')
WALLS = ('front_wall', 'back_wall', 'left_wall', 'right_wall')
AXES = {'x': ('left_wall', 'right_wall'), 'y': ('front_wall', 'back_wall'), 'z': ('floor', 'ceiling')}

SABINE = 0.161                              # s/m
DECAY = 6 * math.log(10)                    # 60 dB as an exponent of the energy
ALPHA = (0.005, 0.99)
# What the formulas on their own take. No result of theirs can overflow or divide by zero within these.
LEAST_ALPHA, POSITIVE = 1e-9, (1e-12, 1e12)
CONTRAST_LIMIT, FITZROY_AGREEMENT = 1.5, 1.10
SEVERITIES = ('low', 'moderate', 'high', 'critical')
FLUTTER_DECAY_S = (0.7, 1.2, 2.5)           # from here on moderate, high, critical
FAIL_FACTOR = 1.25
BASS_RATIO_NOTE = 1.5

# The smallest and the largest value, both allowed, and the unit.
LIMITS = {
    'length_m': (1.0, 40.0, 'm'), 'width_m': (1.0, 40.0, 'm'), 'height_m': (1.0, 12.0, 'm'),
    'listening_distance_m': (0.1, 60.0, 'm'), 'speaker_directivity_q': (0.01, 100.0, ''),
    'temperature_c': (-20.0, 50.0, 'C'), 'relative_humidity_pct': (5.0, 100.0, '%'), 'area_m2': (0.01, 1600.0, 'm2'),
    'max_budget_usd': (0.0, 1e7, 'USD'), 'max_wall_coverage_pct': (0.0, 100.0, '%')}
# Not to be widened: these bounds hold in the whole project.
SAFETY_LIMITS = {
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'sweep_dbfs': (-90.0, -12.0, 'dBFS'),
    'identify_dbfs': (-90.0, -20.0, 'dBFS'), 'delay_ms': (0.0, 20.0, 'ms')}
PLAY_CAP_MIN = 240.0
PEQ_LIMITS = {'freq_hz': (10.0, 20000.0, 'Hz'), 'gain_db': (-24.0, 0.0, 'dB'), 'q': (0.1, 30.0, '')}
MAX_PEQ_FILTERS, MAX_OVERRIDES, MAX_NAME = 32, 32, 64
MAX_JSON_BYTES, MAX_JSON_DEPTH = 256 * 1024, 16


def _material(display_name, category, typical_use, *alphas):
    return {'display_name': display_name, 'category': category, 'typical_use': typical_use,
            'alpha_by_band': dict(zip(BANDS_HZ, alphas))}


# Typical random-incidence values from common tables; those of the garage doors and the joists are estimates from
# similar panels. Laboratory values above 1 come from the edges of the sample and are cut to 0.99.
MATERIALS = {
    'poured_concrete_slab': _material(
        'Poured concrete slab', 'masonry', 'sealed or troweled garage floor', 0.01, 0.01, 0.015, 0.02, 0.02, 0.02),
    'bare_concrete_wall': _material(
        'Bare concrete wall', 'masonry', 'poured foundation walls', 0.02, 0.03, 0.03, 0.03, 0.04, 0.07),
    'painted_cmu_block': _material(
        'Painted CMU block', 'masonry', 'block walls with closed pores', 0.10, 0.05, 0.06, 0.07, 0.09, 0.08),
    'gypsum_drywall_studs': _material(
        'Gypsum drywall on studs', 'panel', 'finished walls and ceilings', 0.29, 0.10, 0.05, 0.04, 0.07, 0.09),
    'insulated_steel_garage_door': _material(
        'Insulated steel garage door', 'opening', 'sectional door with a foam core',
        0.15, 0.10, 0.07, 0.05, 0.04, 0.04),
    'uninsulated_metal_garage_door': _material(
        'Uninsulated metal garage door', 'opening', 'single-skin door, rattles', 0.22, 0.14, 0.09, 0.06, 0.05, 0.05),
    'plywood_osb_sheathing': _material(
        'Plywood or OSB sheathing', 'panel', 'shop walls over studs', 0.28, 0.22, 0.17, 0.09, 0.10, 0.11),
    'exposed_wood_joists': _material(
        'Exposed wood joists', 'panel', 'open ceiling under a wooden deck', 0.20, 0.16, 0.14, 0.12, 0.11, 0.10),
    'glass_window': _material(
        'Glass window', 'opening', 'ordinary window glass', 0.35, 0.25, 0.18, 0.12, 0.07, 0.04),
    'rubber_gym_matting': _material(
        'Rubber gym matting', 'floor_covering', 'crumb rubber mats on concrete', 0.04, 0.05, 0.08, 0.12, 0.10, 0.10),
    'carpet_on_pad': _material(
        'Carpet on a pad', 'floor_covering', 'listening rooms on concrete', 0.08, 0.24, 0.57, 0.69, 0.71, 0.73),
    'mineral_wool_2in_panel': _material(
        '2 inch mineral wool panel', 'absorber', 'reflections and flutter echo', 0.20, 0.80, 0.99, 0.99, 0.99, 0.98),
    'mineral_wool_4in_panel': _material(
        '4 inch mineral wool broadband panel with air gap', 'absorber', 'broadband decay control',
        0.85, 0.99, 0.99, 0.99, 0.99, 0.97),
    'superchunk_corner_bass_trap': _material(
        'Superchunk corner bass trap', 'absorber', 'solid mineral wool wedge in a corner',
        0.95, 0.99, 0.99, 0.99, 0.97, 0.95),
    'perforated_slat_panel': _material(
        'Perforated slat panel', 'absorber', 'keeps some treble alive', 0.35, 0.75, 0.85, 0.60, 0.40, 0.30),
}
NOT_MOUNTABLE = ('opening', 'absorber')     # nothing is put on a door, on a window or on another absorber

TARGETS = {
    'garage_workshop_balanced': {
        'description': 'workshop that is easy to talk in and still pleasant for music',
        'rt60_s': (0.45, 0.65), 'c50_db': (2.0, 12.0), 'c80_db': (5.0, 18.0)},
    'music_listening_room': {
        'description': 'stereo listening at a distance', 'rt60_s': (0.35, 0.50), 'c50_db': (4.0, 14.0),
        'c80_db': (8.0, 22.0)},
    'home_gym_energetic': {
        'description': 'lively gym in which a coach is still understood', 'rt60_s': (0.55, 0.75), 'c50_db': (1.0, 11.0),
        'c80_db': (4.0, 16.0)},
    'studio_nearfield': {
        'description': 'dry room for mixing on near-field monitors', 'rt60_s': (0.25, 0.35), 'c50_db': (7.0, 22.0),
        'c80_db': (12.0, 34.0)},
}
DEFAULT_TARGET = 'garage_workshop_balanced'

TRAP_LEG_M, TRAP_HEIGHT_M = 0.43, 0.60
TRAP_FACE_M2 = math.sqrt(2) * TRAP_LEG_M * TRAP_HEIGHT_M
PANEL_SIZE_M = (0.6, 1.2)
PANEL_M2 = PANEL_SIZE_M[0] * PANEL_SIZE_M[1]
MAX_CEILING_COVERAGE_PCT = 60.0             # leaves room for lights, the door track and sprinklers
COST_TIERS = ('diy', 'commercial')
PRODUCTS = {
    'corner_bass_trap': {
        'display_name': 'Superchunk corner bass trap, 0.6 m module', 'material': 'superchunk_corner_bass_trap',
        'dimensions_m': (TRAP_LEG_M, TRAP_LEG_M, TRAP_HEIGHT_M), 'effective_area_m2': TRAP_FACE_M2,
        'mounted_area_m2': 2 * TRAP_LEG_M * TRAP_HEIGHT_M, 'diy_usd': (40.0, 70.0), 'commercial_usd': (130.0, 260.0),
        'guidance': 'Stack the modules from the floor up in the vertical corners, without a gap to the walls.'},
    'wall_panel': {
        'display_name': '4 inch mineral wool broadband wall panel', 'material': 'mineral_wool_4in_panel',
        'dimensions_m': (*PANEL_SIZE_M, 0.10), 'effective_area_m2': PANEL_M2, 'mounted_area_m2': PANEL_M2,
        'diy_usd': (35.0, 60.0), 'commercial_usd': (110.0, 220.0),
        'guidance': 'Start at the mirror points between speakers and listener, then stagger the panels so that bare '
                    'wall never faces bare wall. Keep an air gap of 5 to 10 cm.'},
    'ceiling_cloud': {
        'display_name': '4 inch mineral wool ceiling cloud', 'material': 'mineral_wool_4in_panel',
        'dimensions_m': (*PANEL_SIZE_M, 0.10), 'effective_area_m2': PANEL_M2, 'mounted_area_m2': PANEL_M2,
        'diy_usd': (45.0, 80.0), 'commercial_usd': (140.0, 280.0),
        'guidance': 'Hang the first clouds between speakers and listener. Fix them to the structure with rated '
                    'hardware, clear of the door track, lights, heaters and sprinklers.'},
}
# (name, wall on the Y axis, wall on the X axis), in the order in which they are filled.
CORNERS = (('front_left', 'front_wall', 'left_wall'), ('front_right', 'front_wall', 'right_wall'),
           ('back_left', 'back_wall', 'left_wall'), ('back_right', 'back_wall', 'right_wall'))
# What the planner prefers. None of this is counted in the RT60.
BAND_WEIGHTS = (0.5, 0.75, 1.0, 1.0, 0.5, 0.25)
CORNER_BASS_PRIORITY = 16.0                 # every mode has a pressure maximum in the corners; fades as they fill up
FLUTTER_PRIORITY = 0.5                      # for each step of severity of the axis


def _room(length, width, height, distance, surfaces, overrides=()):
    return {'length_m': length, 'width_m': width, 'height_m': height, 'listening_distance_m': distance,
            'surfaces': dict(zip(SURFACES, surfaces)),
            'overrides': [{'surface': surface, 'material': material, 'area_m2': area, 'label': label}
                          for surface, material, area, label in overrides]}


_SLAB, _CONCRETE, _BLOCK = 'poured_concrete_slab', 'bare_concrete_wall', 'painted_cmu_block'
_DRYWALL, _PLYWOOD, _JOISTS = 'gypsum_drywall_studs', 'plywood_osb_sheathing', 'exposed_wood_joists'
_DOOR, _METAL, _GLASS = 'insulated_steel_garage_door', 'uninsulated_metal_garage_door', 'glass_window'
_RUBBER, _CARPET, _PANEL = 'rubber_gym_matting', 'carpet_on_pad', 'mineral_wool_4in_panel'
PRESETS = {
    'two_car_bare_concrete_garage': {
        'description': 'two-car garage with concrete all around', 'target': 'garage_workshop_balanced',
        'room': _room(6.1, 6.1, 2.7, 3.0, (_SLAB, _CONCRETE, _CONCRETE, _CONCRETE, _CONCRETE, _CONCRETE),
                      [('back_wall', _DOOR, 10.4, 'garage door')])},
    'drywall_woodshop_garage': {
        'description': 'finished garage as a woodshop, with a plywood tool wall', 'target': 'garage_workshop_balanced',
        'room': _room(7.0, 6.0, 2.7, 2.5, (_SLAB, _DRYWALL, _PLYWOOD, _DRYWALL, _DRYWALL, _DRYWALL),
                      [('back_wall', _DOOR, 10.4, 'garage door'), ('left_wall', _GLASS, 1.2, 'window')])},
    'home_gym_rubber_floor': {
        'description': 'gym with rubber mats between concrete walls', 'target': 'home_gym_energetic',
        'room': _room(6.0, 5.5, 2.6, 3.0, (_RUBBER, _CONCRETE, _CONCRETE, _CONCRETE, _CONCRETE, _CONCRETE),
                      [('back_wall', _DOOR, 8.0, 'garage door')])},
    'basement_listening_room': {
        'description': 'basement with carpet, drywall and one block wall', 'target': 'music_listening_room',
        'room': _room(6.5, 4.5, 2.4, 2.8, (_CARPET, _DRYWALL, _BLOCK, _DRYWALL, _DRYWALL, _DRYWALL),
                      [('right_wall', _GLASS, 0.8, 'window')])},
    'metal_barn_workshop': {
        'description': 'high barn with sheathed walls, open joists and metal doors',
        'target': 'garage_workshop_balanced',
        'room': _room(12.0, 9.0, 4.2, 4.0, (_SLAB, _JOISTS, _PLYWOOD, _PLYWOOD, _METAL, _PLYWOOD),
                      [('back_wall', _METAL, 14.0, 'barn door')])},
    'treated_garage_studio': {
        'description': 'garage studio with carpet and some panels already up', 'target': 'studio_nearfield',
        'room': _room(5.5, 4.0, 2.6, 1.2, (_CARPET, _DRYWALL, _DRYWALL, _DRYWALL, _DRYWALL, _DRYWALL),
                      [('front_wall', _PANEL, 1.44, 'panels'), ('back_wall', _PANEL, 2.16, 'panels'),
                       ('left_wall', _PANEL, 1.44, 'panels'), ('right_wall', _PANEL, 1.44, 'panels'),
                       ('ceiling', _PANEL, 0.72, 'cloud')])},
    'single_car_project_bay': {
        'description': 'narrow bay with block walls and open joists', 'target': 'garage_workshop_balanced',
        'room': _room(6.0, 3.4, 2.5, 2.0, (_SLAB, _JOISTS, _BLOCK, _BLOCK, _BLOCK, _BLOCK),
                      [('back_wall', _METAL, 5.0, 'garage door')])},
    'three_car_open_shop': {
        'description': 'three-car shop with drywall, two doors and rubber mats at the bench',
        'target': 'garage_workshop_balanced',
        'room': _room(9.5, 7.0, 3.0, 3.5, (_SLAB, _DRYWALL, _DRYWALL, _DRYWALL, _DRYWALL, _DRYWALL),
                      [('left_wall', _DOOR, 10.4, 'double door'), ('left_wall', _DOOR, 5.2, 'single door'),
                       ('floor', _RUBBER, 12.0, 'bench mats'), ('back_wall', _GLASS, 1.5, 'window')])},
    'cinder_block_band_room': {
        'description': 'rehearsal room of painted block with a drywall ceiling', 'target': 'music_listening_room',
        'room': _room(5.5, 5.0, 2.7, 2.5, (_CARPET, _DRYWALL, _BLOCK, _BLOCK, _BLOCK, _BLOCK))},
}

ASSUMPTIONS = (
    'The room is a box. Furniture, cars, shelves and people are not counted; they shorten the decay.',
    'The formulas assume a diffuse sound field. Below the Schroeder frequency single modes decide, and the RT60 there '
    'is only a rough guide.',
    'The absorption values are typical. A real product or wall can differ by a third.',
    'The position of doors and windows on their wall is not known, only their area. Check that everything fits.',
    'Costs are rough ranges for material only, without tools, freight or tax.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation and not a measurement: measure before you buy '
               'and after you build. Use fire-rated material and keep exits, vents, heaters and electrical panels '
               'clear.')
PHYSICAL_SCOPE = ('reverberation decay', 'flutter echo', 'early reflections', 'C50 and C80 clarity')
DSP_SCOPE = ('measured modal peaks, by cuts only',)
NEVER = ('Never boost a null: it is a cancellation, and a boost only takes headroom.',
         'Never use EQ against reverberation or flutter echo: it changes the level and not the decay.')


class RoomRT60TreatmentError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a RoomRT60TreatmentError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, limits=LIMITS, label=None):
    low, high, unit = limits[name]
    if not _is_finite(value) or not low <= value <= high:
        raise RoomRT60TreatmentError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _positive(value, name, zero=False):
    """A finite number within POSITIVE, or also 0, for the formulas on their own."""
    low, high = POSITIVE
    if not _is_finite(value) or not low <= value <= high and not (zero and value == 0):
        raise RoomRT60TreatmentError(
            f"{name}: must be {'0 or ' if zero else ''}a finite number from {low:g} to {high:g}")
    return float(value) + 0.0


def _finite(value, name):
    if not _is_finite(value):
        raise RoomRT60TreatmentError(f'{name}: must be a finite number')
    return float(value)


def _alpha(value, name='alpha'):
    if not _is_finite(value) or not LEAST_ALPHA <= value <= ALPHA[1]:
        raise RoomRT60TreatmentError(f'{name}: must be a finite number from {LEAST_ALPHA:g} to {ALPHA[1]}')
    return float(value)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise RoomRT60TreatmentError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _object(value, name, allowed):
    if type(value) is not dict:
        raise RoomRT60TreatmentError(f'{name}: must be an object')
    for key in value:
        if key not in allowed:
            shown = key if type(key) is str and key.isprintable() and len(key) <= MAX_NAME else 'a key'
            raise RoomRT60TreatmentError(f'{name}: {shown} is not one of {", ".join(allowed)}', 'unknown_field')
    return value


def _list(value, name, most):
    if type(value) not in (list, tuple) or len(value) > most:
        raise RoomRT60TreatmentError(f'{name}: must be a list of at most {most} entries')
    return value


def check_depth(value, name='value'):
    """Refuse nested lists and dicts of more than MAX_JSON_DEPTH levels, without recursion. Also ends for a cycle."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if type(item) in (dict, list, tuple):
            if depth > MAX_JSON_DEPTH:
                raise RoomRT60TreatmentError(f'{name}: nested more than {MAX_JSON_DEPTH} levels deep', 'too_deep')
            stack.extend((child, depth + 1) for child in (item.values() if type(item) is dict else item))
    return value


def _check_text_depth(text, name):
    depth, quoted, escaped = 0, False, False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == '\\':
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in '[{':
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise RoomRT60TreatmentError(f'{name}: nested more than {MAX_JSON_DEPTH} levels deep', 'too_deep')
        elif character in ']}':
            depth -= 1


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError('a key is there twice')
    return found


def _no_constant(_):
    raise ValueError('NaN and Infinity are not JSON')


def parse_json(data, name='json'):
    """The object in a JSON text or bytes of at most MAX_JSON_BYTES and MAX_JSON_DEPTH levels.

    The depth is checked in the text, before the parser runs. NaN, Infinity and a key that is there twice are refused.
    """
    if type(data) not in (str, bytes):
        raise RoomRT60TreatmentError(f'{name}: must be a JSON text')
    # The first check keeps a huge text from being encoded.
    if len(data) > MAX_JSON_BYTES or type(data) is str and len(data.encode('utf-8', 'replace')) > MAX_JSON_BYTES:
        raise RoomRT60TreatmentError(f'{name}: larger than {MAX_JSON_BYTES} bytes', 'too_large')
    try:
        text = data if type(data) is str else data.decode('utf-8')
    except UnicodeDecodeError:
        raise RoomRT60TreatmentError(f'{name}: is not UTF-8', 'invalid_json') from None
    _check_text_depth(text, name)
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise RoomRT60TreatmentError(f'{name}: is not valid JSON, or a key is there twice', 'invalid_json') from None
    if type(value) is not dict:
        raise RoomRT60TreatmentError(f'{name}: must be an object', 'invalid_json')
    return value


def read_json_file(path, name='json'):
    """``parse_json`` of a regular file. The messages do not repeat the path."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise RoomRT60TreatmentError(f'{name}: not a regular file', 'file_unreadable')
            data = stream.read(MAX_JSON_BYTES + 1)
    except OSError as error:
        raise RoomRT60TreatmentError(f"{name}: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except (TypeError, ValueError) as error:
        if isinstance(error, RoomRT60TreatmentError):
            raise
        raise RoomRT60TreatmentError(f'{name}: not a usable path', 'file_unreadable') from None
    return parse_json(data, name)


def _tidy(value, digits=4):
    return round(value, digits) + 0.0


def _plain(value):
    """As JSON types, with rounded numbers and texts as keys."""
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


# ---- materials -----------------------------------------------------------------------------------
def noise_reduction_coefficient(alpha_by_band):
    """NRC: the mean absorption of 250 to 2000 Hz, rounded to the nearest 0.05."""
    if type(alpha_by_band) is not dict or not all(band in alpha_by_band for band in NRC_BANDS_HZ):
        raise RoomRT60TreatmentError('alpha_by_band: must have 250, 500, 1000 and 2000 Hz')
    mean = sum(_alpha(alpha_by_band[band], f'alpha_by_band[{band}]') for band in NRC_BANDS_HZ) / len(NRC_BANDS_HZ)
    return round(math.floor(mean * 20 + 0.5 + 1e-9) / 20, 2)


def get_material(name):
    """One material as a copy: display_name, category, typical_use, alpha_by_band (keys in Hz) and nrc."""
    found = copy.deepcopy(MATERIALS[_choice(name, 'material', MATERIALS)])
    return {**found, 'nrc': noise_reduction_coefficient(found['alpha_by_band'])}


def list_materials():
    """All materials by name."""
    return {name: get_material(name) for name in MATERIALS}


def _alphas(name):
    return tuple(MATERIALS[name]['alpha_by_band'].values())


def list_targets():
    """All target profiles by name, as a copy."""
    return copy.deepcopy(TARGETS)


def list_presets():
    """All presets by name, as a copy: description, target and room."""
    return copy.deepcopy(PRESETS)


# ---- formulas ------------------------------------------------------------------------------------
def air_attenuation(frequency_hz, temperature_c=20.0, relative_humidity_pct=50.0):
    """The energy attenuation m of the air in 1/m, after ISO 9613-1 at sea level."""
    frequency = _positive(frequency_hz, 'frequency_hz')
    kelvin = _number(temperature_c, 'temperature_c') + 273.15
    humidity = _number(relative_humidity_pct, 'relative_humidity_pct')
    ratio = kelvin / 293.15
    water = humidity * 10 ** (4.6151 - 6.8346 * (273.16 / kelvin) ** 1.261)
    oxygen = 24 + 4.04e4 * water * (0.02 + water) / (0.391 + water)
    nitrogen = ratio ** -0.5 * (9 + 280 * water * math.exp(-4.170 * (ratio ** (-1 / 3) - 1)))
    db_per_m = 8.686 * frequency ** 2 * (1.84e-11 * math.sqrt(ratio) + ratio ** -2.5 * (
        0.01275 * math.exp(-2239.1 / kelvin) / (oxygen + frequency ** 2 / oxygen)
        + 0.1068 * math.exp(-3352.0 / kelvin) / (nitrogen + frequency ** 2 / nitrogen)))
    return db_per_m * math.log(10) / 10


def speed_of_sound(temperature_c=20.0):
    """In m/s."""
    return 331.3 * math.sqrt(1 + _number(temperature_c, 'temperature_c') / 273.15)


def sabine_rt60(volume_m3, surface_m2, alpha, air_m=0.0):
    """0.161 V / (S alpha + 4 m V) in s."""
    volume = _positive(volume_m3, 'volume_m3')
    return SABINE * volume / (_positive(surface_m2, 'surface_m2') * _alpha(alpha)
                              + 4 * _positive(air_m, 'air_m', True) * volume)


def eyring_rt60(volume_m3, surface_m2, alpha, air_m=0.0):
    """0.161 V / (-S ln(1 - alpha) + 4 m V) in s."""
    volume = _positive(volume_m3, 'volume_m3')
    return SABINE * volume / (-_positive(surface_m2, 'surface_m2') * math.log1p(-_alpha(alpha))
                              + 4 * _positive(air_m, 'air_m', True) * volume)


def _axis_times(volume_m3, areas_m2, alphas, air_m):
    if any(type(values) not in (list, tuple) or len(values) != 3 for values in (areas_m2, alphas)):
        raise RoomRT60TreatmentError('areas_m2: and alphas must have three values, for the axes X, Y and Z')
    areas = [_positive(area, 'areas_m2') for area in areas_m2]
    total = sum(areas)
    return [(area / total, eyring_rt60(volume_m3, total, alpha, air_m)) for area, alpha in zip(areas, alphas)]


def fitzroy_rt60(volume_m3, areas_m2, alphas, air_m=0.0):
    """The arithmetic mean of the Eyring times of the axes X, Y and Z, weighted with their areas, in s."""
    return math.fsum(share * time for share, time in _axis_times(volume_m3, areas_m2, alphas, air_m))


def arau_puchades_rt60(volume_m3, areas_m2, alphas, air_m=0.0):
    """The geometric mean of the Eyring times of the axes X, Y and Z, weighted with their areas, in s."""
    return math.exp(math.fsum(share * math.log(time)
                              for share, time in _axis_times(volume_m3, areas_m2, alphas, air_m)))


def absorption_contrast(alphas):
    """The largest -ln(1 - alpha) of the axes over the smallest one; 1 is an even room."""
    if type(alphas) not in (list, tuple) or not alphas:
        raise RoomRT60TreatmentError('alphas: must be a list of absorption coefficients')
    exponents = [-math.log1p(-_alpha(alpha, 'alphas')) for alpha in alphas]
    return max(exponents) / min(exponents)


def select_model(eyring_s, fitzroy_s, arau_puchades_s, contrast):
    """(name, seconds, reason) of the RT60 to use; see the text of the module."""
    eyring_s, fitzroy_s, arau_puchades_s, contrast = (
        _positive(value, name) for value, name in ((eyring_s, 'eyring_s'), (fitzroy_s, 'fitzroy_s'),
                                                   (arau_puchades_s, 'arau_puchades_s'), (contrast, 'contrast')))
    if contrast < CONTRAST_LIMIT:
        return 'eyring', eyring_s, f'The axes absorb alike (contrast {contrast:.2f}), so Eyring holds.'
    if fitzroy_s <= FITZROY_AGREEMENT * arau_puchades_s:
        return 'fitzroy', fitzroy_s, (f'The axes absorb unevenly (contrast {contrast:.2f}). Fitzroy and Arau-Puchades '
                                      'agree within 10 %, and Fitzroy is the more cautious one.')
    return 'arau_puchades', arau_puchades_s, (
        f'The axes absorb very unevenly (contrast {contrast:.2f}). Fitzroy exaggerates here, so Arau-Puchades is used.')


def schroeder_frequency(rt60_s, volume_m3):
    """2000 sqrt(T / V) in Hz."""
    return 2000 * math.sqrt(_positive(rt60_s, 'rt60_s') / _positive(volume_m3, 'volume_m3'))


def critical_distance(directivity_q, volume_m3, rt60_s):
    """0.057 sqrt(Q V / T) in m, where direct and reverberant sound are equally loud."""
    return 0.057 * math.sqrt(_positive(directivity_q, 'directivity_q') * _positive(volume_m3, 'volume_m3')
                             / _positive(rt60_s, 'rt60_s'))


def direct_to_reverberant_db(critical_distance_m, listening_distance_m):
    """20 log10(D_c / r) in dB."""
    return 20 * math.log10(_positive(critical_distance_m, 'critical_distance_m')
                           / _positive(listening_distance_m, 'listening_distance_m'))


def _direct_energy(direct_to_reverberant):
    if direct_to_reverberant is None:
        return 0.0
    value = _finite(direct_to_reverberant, 'direct_to_reverberant')
    if abs(value) > 200:
        raise RoomRT60TreatmentError('direct_to_reverberant: must be from -200 to 200 dB')
    return 10 ** (value / 10)


def clarity_db(rt60_s, early_ms, direct_to_reverberant=None):
    """The early to late energy ratio in dB: C50 for ``early_ms`` 50, C80 for 80.

    ``direct_to_reverberant`` in dB adds the direct sound; None is the reverberant sound alone.
    """
    x = DECAY * _positive(early_ms, 'early_ms') / 1000 / _positive(rt60_s, 'rt60_s')
    return 10 * math.log10(_direct_energy(direct_to_reverberant) - math.expm1(-x)) + 10 * x / math.log(10)


def early_decay_time(rt60_s, direct_to_reverberant=None):
    """T max(0, 1 - log10(1 + d)) in s: short near the speaker, where the direct sound alone gives the first 10 dB."""
    return _positive(rt60_s, 'rt60_s') * max(0.0, 1 - math.log10(1 + _direct_energy(direct_to_reverberant)))


def flutter_echo(alphas_a, alphas_b, span_m, sound_speed_mps=343.2):
    """The flutter echo between two facing surfaces, from their absorption at 1000, 2000 and 4000 Hz."""
    pairs = []
    for name, values in (('alphas_a', alphas_a), ('alphas_b', alphas_b)):
        if type(values) not in (list, tuple) or len(values) != len(FLUTTER_BANDS_HZ):
            raise RoomRT60TreatmentError(f'{name}: must have three values, for 1000, 2000 and 4000 Hz')
        pairs.append([_alpha(value, name) for value in values])
    lost = sum(a + b - a * b for a, b in zip(*pairs)) / len(FLUTTER_BANDS_HZ)   # 1 - (1 - a)(1 - b)
    trip = 2 * _positive(span_m, 'span_m') / _positive(sound_speed_mps, 'sound_speed_mps')
    loss = -10 * math.log1p(-lost) / math.log(10)       # exact also where 1 - lost rounds to 1
    decay = 60 * trip / loss
    return {'span_m': float(span_m), 'reflection_product': 1 - lost, 'round_trip_ms': 1000 * trip,
            'loss_per_round_trip_db': loss, 'flutter_decay_s': decay,
            'severity': SEVERITIES[sum(decay >= limit for limit in FLUTTER_DECAY_S)]}


# ---- room ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class RoomSpec:
    """The checked room. ``overrides`` are partial areas: dicts with surface, material, area_m2 and maybe label."""

    length_m: float
    width_m: float
    height_m: float
    surfaces: dict
    overrides: tuple = ()
    listening_distance_m: float = 2.5
    speaker_directivity_q: float = 2.0
    temperature_c: float = 20.0
    relative_humidity_pct: float = 50.0

    def __post_init__(self):
        for field in dataclasses.fields(self):
            if field.name in LIMITS:
                object.__setattr__(self, field.name, _number(getattr(self, field.name), field.name))
        given = _object(self.surfaces, 'surfaces', SURFACES)
        for name in SURFACES:
            if name not in given:
                raise RoomRT60TreatmentError(f'surfaces.{name}: is required', 'missing_field')
        object.__setattr__(self, 'surfaces', {name: _choice(given[name], f'surfaces.{name}', MATERIALS)
                                              for name in SURFACES})
        object.__setattr__(self, 'overrides', tuple(
            self._override(value, f'overrides[{index}]')
            for index, value in enumerate(_list(self.overrides, 'overrides', MAX_OVERRIDES))))
        for name in SURFACES:
            if self.covered_area(name) > self.area(name) + 1e-9:
                raise RoomRT60TreatmentError(f'overrides: take {self.covered_area(name):.2f} m2 of the {name}, which '
                                             f'has only {self.area(name):.2f} m2')
        diagonal = math.hypot(self.length_m, self.width_m, self.height_m)
        if self.listening_distance_m > diagonal:
            raise RoomRT60TreatmentError(f'listening_distance_m: is longer than the diagonal of {diagonal:.2f} m')

    @staticmethod
    def _override(value, name):
        fields = ('surface', 'material', 'area_m2', 'label')
        for field in fields[:3]:
            if field not in _object(value, name, fields):
                raise RoomRT60TreatmentError(f'{name}.{field}: is required', 'missing_field')
        label = value.get('label', 'opening')
        if type(label) is not str or not label.isprintable() or not 0 < len(label) <= MAX_NAME:
            raise RoomRT60TreatmentError(f'{name}.label: must be a printable text of at most {MAX_NAME} characters')
        return {'surface': _choice(value['surface'], f'{name}.surface', SURFACES),
                'material': _choice(value['material'], f'{name}.material', MATERIALS),
                'area_m2': _number(value['area_m2'], 'area_m2', label=f'{name}.area_m2'), 'label': label}

    @property
    def volume(self):
        """In m3."""
        return self.length_m * self.width_m * self.height_m

    def width_of(self, surface):
        """The horizontal size of a wall in m."""
        return self.width_m if surface in AXES['y'] else self.length_m

    def area(self, surface):
        """The whole area of a surface in m2."""
        return self.length_m * self.width_m if surface in AXES['z'] else self.width_of(surface) * self.height_m

    def covered_area(self, surface):
        """The area of a surface that the overrides take, in m2."""
        return math.fsum(item['area_m2'] for item in self.overrides if item['surface'] == surface)

    @property
    def surface_area(self):
        """All six surfaces in m2."""
        return sum(map(self.area, SURFACES))

    @property
    def wall_area(self):
        """All four walls in m2, with their openings."""
        return sum(map(self.area, WALLS))

    def span(self, axis):
        """The distance between the two surfaces of an axis in m."""
        return {'x': self.width_m, 'y': self.length_m, 'z': self.height_m}[axis]

    def absorption(self):
        """The absorption area in m2 of each surface, per band."""
        found = {}
        for name in SURFACES:
            rest = max(0.0, self.area(name) - self.covered_area(name))
            parts = [(rest, self.surfaces[name]), *((item['area_m2'], item['material']) for item in self.overrides
                                                    if item['surface'] == name)]
            found[name] = [math.fsum(area * _alphas(material)[index] for area, material in parts)
                           for index in range(len(BANDS_HZ))]
        return found

    def to_dict(self):
        """The inputs as plain JSON, not rounded; ``load_room`` takes it again."""
        return copy.deepcopy({**{field.name: getattr(self, field.name) for field in dataclasses.fields(self)},
                              'overrides': list(self.overrides)})


ROOM_FIELDS = tuple(field.name for field in dataclasses.fields(RoomSpec))


def load_room(spec=None, preset=None):
    """The RoomSpec of a dict, of a preset, or of a preset with the values of the dict over it.

    ``surfaces`` may then name only some of the six; ``overrides`` replace all those of the preset.
    """
    values = {}
    if preset is not None:
        values = copy.deepcopy(PRESETS[_choice(preset, 'preset', PRESETS)]['room'])
    elif spec is None:
        raise RoomRT60TreatmentError('room: needs a preset or a specification', 'missing_field')
    if spec is not None:
        given = _object(check_depth(spec, 'room'), 'room', ROOM_FIELDS)
        surfaces = {**values.get('surfaces', {}), **_object(given.get('surfaces', {}), 'surfaces', SURFACES)}
        values = {**values, **given, 'surfaces': surfaces}
    for name in ROOM_FIELDS[:3]:
        if name not in values:
            raise RoomRT60TreatmentError(f'{name}: is required without a preset', 'missing_field')
    return RoomSpec(**values)


def _as_room(room):
    if isinstance(room, RoomSpec):
        return room
    return load_room(preset=room) if type(room) is str else load_room(room)


# ---- safety --------------------------------------------------------------------------------------
def assert_cut_only(filters):
    """True if no gain is above 0.0 dB; raises RoomRT60TreatmentError otherwise.

    ``filters`` is one gain in dB, one filter as a dict with ``gain_db``, or a list of these.
    """
    for index, item in enumerate(filters if type(filters) in (list, tuple) else (filters,)):
        if type(item) is dict:
            if 'gain_db' not in item:
                raise RoomRT60TreatmentError(f'gain_db: is missing in filter {index}', 'unsafe_gain')
            item = item['gain_db']
        if not _is_finite(item) or item > 0:
            raise RoomRT60TreatmentError(f'gain_db: filter {index} must have a finite gain of at most 0.0 dB; EQ only '
                                         'cuts', 'unsafe_gain')
    return True


@dataclasses.dataclass(frozen=True)
class SafetySettings:
    """The electrical limits that go with the handoff. A value outside of the bounds is refused, never clipped."""

    limiter_dbfs: float = -1.0
    sweep_dbfs: float = -12.0
    identify_dbfs: float = -20.0
    play_cap_min: float = PLAY_CAP_MIN
    delay_ms: float = 0.0
    peq_filters: tuple = ()

    def __post_init__(self):
        for name in SAFETY_LIMITS:
            object.__setattr__(self, name, _number(getattr(self, name), name, SAFETY_LIMITS))
        if not _is_finite(self.play_cap_min) or not 0 < self.play_cap_min <= PLAY_CAP_MIN:
            raise RoomRT60TreatmentError(
                f'play_cap_min: must be a finite number above 0 and up to {PLAY_CAP_MIN:g} min')
        object.__setattr__(self, 'play_cap_min', float(self.play_cap_min))
        filters = []
        for index, value in enumerate(_list(self.peq_filters, 'peq_filters', MAX_PEQ_FILTERS)):
            name = f'peq_filters[{index}]'
            for field in PEQ_LIMITS:
                if field not in _object(value, name, tuple(PEQ_LIMITS)):
                    raise RoomRT60TreatmentError(f'{name}.{field}: is required', 'missing_field')
            filters.append({field: _number(value[field], field, PEQ_LIMITS, f'{name}.{field}') for field in PEQ_LIMITS})
        assert_cut_only(filters)
        object.__setattr__(self, 'peq_filters', tuple(filters))

    def to_dict(self):
        """The settings as plain JSON; ``load_safety`` takes it again."""
        return {**{field.name: getattr(self, field.name) for field in dataclasses.fields(self)},
                'peq_filters': [dict(item) for item in self.peq_filters]}


SAFETY_FIELDS = tuple(field.name for field in dataclasses.fields(SafetySettings))


def load_safety(values=None):
    """The SafetySettings of a dict; None gives the defaults."""
    if isinstance(values, SafetySettings):
        return values
    return SafetySettings(**_object(check_depth({} if values is None else values, 'safety'), 'safety', SAFETY_FIELDS))


def _yaml_number(value):
    """Without an exponent: some YAML parsers read 1e-05 as a text. A tiny cut becomes 0.0 and never a boost."""
    if 'e' not in repr(value):
        return repr(value)
    text = f'{round(value, 6) + 0.0:.6f}'.rstrip('0')
    return text + '0' if text.endswith('.') else text


def render_camilladsp_yaml(filters, limiter_dbfs=-1.0, delay_ms=0.0):
    """A CamillaDSP snippet: cutting Peaking filters, a delay if there is one, and the limiter as the last filter."""
    safety = SafetySettings(limiter_dbfs=limiter_dbfs, delay_ms=delay_ms, peq_filters=filters)
    names, lines = [], ['filters:']

    def add(name, kind, **parameters):
        names.append(name)
        lines.extend([f'  {name}:', f'    type: {kind}', '    parameters:'])
        lines.extend(f'      {key}: {_yaml_number(value) if type(value) is float else value}'
                     for key, value in parameters.items())

    for index, item in enumerate(safety.peq_filters, 1):
        add(f'room_mode_{index}', 'Biquad', type='Peaking', freq=item['freq_hz'], gain=item['gain_db'], q=item['q'])
    if safety.delay_ms > 0:
        add('room_delay', 'Delay', delay=safety.delay_ms, unit='ms')
    add('room_limiter', 'Limiter', clip_limit=safety.limiter_dbfs, soft_clip='false')
    lines += ['pipeline:', '  - type: Filter', '    channels: [0]  # the outputs that play in this room',
              f"    names: [{', '.join(names)}]"]
    return '\n'.join(lines) + '\n'


def _axial_modes(room, limit_hz):
    speed = speed_of_sound(room.temperature_c)
    modes = sorted({_tidy(order * speed / (2 * room.span(axis)), 1) for axis in AXES for order in range(1, 20)})
    return [mode for mode in modes if 20 <= mode < limit_hz][:8]


def dsp_handoff(room, schroeder_hz, safety=None):
    """What is left for the cut-only EQ below the Schroeder frequency, with a checked block for it.

    Stated filters below the Schroeder frequency are passed on, those above it are listed as withheld. Without any
    stated filter the block has neutral ones of 0.0 dB at the axial modes, as a place for cuts after a measurement.
    """
    safety, limit = load_safety(safety), _positive(schroeder_hz, 'schroeder_hz')
    modes = _axial_modes(room, limit)
    kept = [dict(item) for item in safety.peq_filters if item['freq_hz'] < limit]
    withheld = [dict(item) for item in safety.peq_filters if item['freq_hz'] >= limit]
    stated = bool(safety.peq_filters)
    filters = kept if stated else [{'freq_hz': mode, 'gain_db': 0.0, 'q': 5.0} for mode in modes]
    assert_cut_only(filters)
    text = render_camilladsp_yaml(filters, safety.limiter_dbfs, safety.delay_ms)
    return {'boundary_hz': limit, 'above_boundary': {'solved_by': 'physical treatment', 'scope': list(PHYSICAL_SCOPE)},
            'below_boundary': {'solved_by': 'cut-only PEQ', 'scope': list(DSP_SCOPE)}, 'never': list(NEVER),
            'axial_modes_hz': modes,
            'peq': {'cut_only': True, 'max_gain_db': 0.0, 'source': 'stated' if stated else 'neutral_placeholders',
                    'filters': filters, 'withheld_above_boundary': withheld,
                    'note': 'Lower a gain only where a measurement shows a peak, and leave dips alone.'},
            'camilladsp': {'validated': True, 'applied': False, 'limiter_dbfs': safety.limiter_dbfs,
                           'delay_ms': safety.delay_ms, 'yaml': text}}


# ---- acoustics -----------------------------------------------------------------------------------
class _Field:
    """The sound field of a room for given absorption areas. The planner changes those and asks again."""

    def __init__(self, room):
        self.room, self.volume, self.surface = room, room.volume, room.surface_area
        self.areas = {name: room.area(name) for name in SURFACES}
        self.axis_areas = tuple(sum(self.areas[name] for name in pair) for pair in AXES.values())
        self.air = [air_attenuation(band, room.temperature_c, room.relative_humidity_pct) for band in BANDS_HZ]
        self.speed = speed_of_sound(room.temperature_c)

    def axis_alphas(self, absorption, index):
        return tuple(min(ALPHA[1], sum(absorption[name][index] for name in pair) / area)
                     for pair, area in zip(AXES.values(), self.axis_areas))

    def arau(self, absorption):
        return [arau_puchades_rt60(self.volume, self.axis_areas, self.axis_alphas(absorption, index), self.air[index])
                for index in range(len(BANDS_HZ))]

    def band(self, absorption, index):
        alphas, air = self.axis_alphas(absorption, index), self.air[index]
        mean = min(ALPHA[1], sum(values[index] for values in absorption.values()) / self.surface)
        eyring = eyring_rt60(self.volume, self.surface, mean, air)
        fitzroy = fitzroy_rt60(self.volume, self.axis_areas, alphas, air)
        arau = arau_puchades_rt60(self.volume, self.axis_areas, alphas, air)
        contrast = absorption_contrast(alphas)
        model, effective, reason = select_model(eyring, fitzroy, arau, contrast)
        return {'mean_absorption': mean, 'axis_absorption': dict(zip(AXES, alphas)), 'air_attenuation_per_m': air,
                'sabine_rt60_s': sabine_rt60(self.volume, self.surface, mean, air), 'eyring_rt60_s': eyring,
                'fitzroy_rt60_s': fitzroy, 'arau_puchades_rt60_s': arau, 'effective_rt60_s': effective,
                'absorption_contrast': contrast, 'model_selected': model, 'model_reason': reason}

    def mid(self, absorption):
        return sum(self.band(absorption, BANDS_HZ.index(band))['effective_rt60_s'] for band in MID_BANDS_HZ) / 2

    def treble(self, absorption, name):
        """The mean absorption of one surface at 1000, 2000 and 4000 Hz."""
        return [min(ALPHA[1], absorption[name][BANDS_HZ.index(band)] / self.areas[name]) for band in FLUTTER_BANDS_HZ]

    def flutter(self, absorption):
        axes = {axis: {'surfaces': list(pair), **flutter_echo(*(self.treble(absorption, name) for name in pair),
                                                              self.room.span(axis), self.speed)}
                for axis, pair in AXES.items()}
        overall = max((item['severity'] for item in axes.values()), key=SEVERITIES.index)
        return {'axes': axes, 'overall_severity': overall}

    def _at_listener(self, rt60):
        distance = critical_distance(self.room.speaker_directivity_q, self.volume, rt60)
        ratio = direct_to_reverberant_db(distance, self.room.listening_distance_m)
        return {'edt_s': early_decay_time(rt60, ratio), 'critical_distance_m': distance,
                'direct_to_reverberant_db': ratio, 'c50_db': clarity_db(rt60, 50, ratio),
                'c80_db': clarity_db(rt60, 80, ratio)}

    def report(self, absorption):
        """All results, not rounded."""
        bands = {}
        for index, frequency in enumerate(BANDS_HZ):
            band = self.band(absorption, index)
            bands[frequency] = {**band, **self._at_listener(band['effective_rt60_s'])}
        pair = [bands[frequency] for frequency in MID_BANDS_HZ]
        mid = {name: (pair[0][name] + pair[1][name]) / 2
               for name in ('mean_absorption', 'sabine_rt60_s', 'eyring_rt60_s', 'fitzroy_rt60_s',
                            'arau_puchades_rt60_s', 'effective_rt60_s')}
        mid['model_selected'] = '+'.join(dict.fromkeys(item['model_selected'] for item in pair))
        mid.update(self._at_listener(mid['effective_rt60_s']))
        bass = (bands[125]['effective_rt60_s'] + bands[250]['effective_rt60_s']) / 2 / mid['effective_rt60_s']
        return {'bands': bands, 'mid_band': mid, 'bass_ratio': bass,
                'schroeder_hz': schroeder_frequency(mid['effective_rt60_s'], self.volume),
                'flutter_echo': self.flutter(absorption)}


def _judge(acoustics, target):
    """(verdict, target_met, findings) of the results against a target profile."""
    mid, (low, high) = acoustics['mid_band'], target['rt60_s']
    rt60, findings = mid['effective_rt60_s'], []

    def add(code, severity, message):
        findings.append({'code': code, 'severity': severity, 'message': message})

    text = f'The mid-band RT60 is {rt60:.2f} s for a target of {low:.2f} to {high:.2f} s'
    if rt60 > FAIL_FACTOR * high:
        add('RT60_FAR_TOO_LONG', 'FAIL', f'{text}: more than 25 % too long.')
    elif rt60 > high:
        add('RT60_TOO_LONG', 'WARN', f'{text}: a little too long.')
    elif rt60 < low:
        add('RT60_TOO_SHORT', 'WARN', f'{text}: the room is dry, and more absorption makes it worse.')
    else:
        add('RT60_OK', 'PASS', f'{text}.')
    clear = True
    for name, title in (('c50_db', 'C50'), ('c80_db', 'C80')):
        least, most = target[name]
        text = f'{title} at the listening position is {mid[name]:.1f} dB for a target of {least:g} to {most:g} dB'
        if mid[name] < least:
            clear = False
            add(f'{title}_LOW', 'WARN', f'{text}: sit closer or absorb more.')
        else:
            add(f'{title}_OK', 'PASS', text + ('.' if mid[name] <= most else ', above the band, which does no harm.'))
    flutter = acoustics['flutter_echo']
    severe = SEVERITIES.index(flutter['overall_severity']) >= 2
    axes = ', '.join(axis.upper() for axis, item in flutter['axes'].items()
                     if item['severity'] == flutter['overall_severity'])
    add('FLUTTER_ECHO' if severe else 'FLUTTER_OK', 'WARN' if severe else 'PASS',
        f"The flutter echo risk is {flutter['overall_severity']} (axis {axes}).")
    verdict = max((item['severity'] for item in findings), key=('PASS', 'WARN', 'FAIL').index)
    return verdict, low <= rt60 <= high and clear, findings


def _notes(acoustics):
    if acoustics['bass_ratio'] <= BASS_RATIO_NOTE:
        return []
    return [f"The decay at 125 and 250 Hz is {acoustics['bass_ratio']:.1f} times as long as in the mid band. More "
            'depth in the corners helps there; EQ does not shorten it.']


def _target(name):
    return {'name': _choice(name, 'target', TARGETS), **TARGETS[name]}


def _room_view(room):
    return {**room.to_dict(), 'volume_m3': _tidy(room.volume), 'surface_area_m2': _tidy(room.surface_area),
            'wall_area_m2': _tidy(room.wall_area)}


def _safety_view(safety):
    return {**safety.to_dict(), 'bounds': {
        **{name: list(limits[:2]) for name, limits in SAFETY_LIMITS.items()}, 'play_cap_min': [0.0, PLAY_CAP_MIN],
        'peq_gain_db': list(PEQ_LIMITS['gain_db'][:2])}}


def _document(kind, verdict, met, room, target, **parts):
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': verdict != 'FAIL', 'verdict': verdict, 'target_met': met, 'room': _room_view(room),
            'target': _plain(target), **parts, 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def analyze_room(room, target=DEFAULT_TARGET, safety=None):
    """Judge a room as it is. ``room`` is a RoomSpec, a dict for ``load_room`` or the name of a preset."""
    room, target, safety = _as_room(room), _target(target), load_safety(safety)
    acoustics = _Field(room).report(room.absorption())
    verdict, met, findings = _judge(acoustics, target)
    return _document(KIND_ANALYSIS, verdict, met, room, target, acoustics=_plain(acoustics), findings=findings,
                     notes=_notes(acoustics), safety=_safety_view(safety),
                     dsp_handoff=_plain(dsp_handoff(room, acoustics['schroeder_hz'], safety)))


# ---- planner -------------------------------------------------------------------------------------
def _grid(width, height):
    """How many panels fit into a rectangle, all upright or all lying."""
    short, long = PANEL_SIZE_M

    def fit(size, unit):
        return max(0, math.floor(size / unit + 1e-9))

    return max(fit(width, short) * fit(height, long), fit(width, long) * fit(height, short))


class _Plan:
    """The treatment so far. ``options`` gives the next pieces that fit, ``add`` puts one up."""

    def __init__(self, room, budget, coverage_pct, tier, corner_priority):
        self.room, self.budget, self.tier, self.corner_priority = room, budget, tier, corner_priority
        self.field, self.absorption = _Field(room), room.absorption()
        self.wall_allowance = coverage_pct / 100 * room.wall_area
        self.panels, self.clouds, self.traps = dict.fromkeys(WALLS, 0), 0, {name: 0 for name, *_ in CORNERS}
        self.free = {name: 0.0 if MATERIALS[room.surfaces[name]]['category'] in NOT_MOUNTABLE
                     else max(0.0, room.area(name) - room.covered_area(name)) for name in SURFACES}
        self.modules = math.floor(room.height_m / TRAP_HEIGHT_M + 1e-9)
        self.blocked = set()

    def counts(self):
        return {'corner_bass_trap': sum(self.traps.values()), 'wall_panel': sum(self.panels.values()),
                'ceiling_cloud': self.clouds}

    def cost(self, tier):
        """The low and the high end of the price."""
        return [sum(count * PRODUCTS[name][f'{tier}_usd'][end] for name, count in self.counts().items())
                for end in (0, 1)]

    def wall_used(self):
        counts = self.counts()
        return sum(counts[name] * PRODUCTS[name]['mounted_area_m2'] for name in ('corner_bass_trap', 'wall_panel'))

    def _wall_fits(self, wall, panels, traps):
        """Whether these panels and traps have a place on the wall, by area and by the grid beside the traps."""
        corners = [traps[name] for name, *walls in CORNERS if wall in walls]
        free = self.free[wall] - sum(corners) * TRAP_LEG_M * TRAP_HEIGHT_M
        width = self.room.width_of(wall) - TRAP_LEG_M * sum(count > 0 for count in corners)
        return (free >= panels * PANEL_M2 - 1e-9 and width >= 0
                and panels <= _grid(width, self.room.height_m))

    def _allowed(self, product):
        """Whether the budget and the wall coverage leave room for one more."""
        good = True
        if self.budget is not None:
            if self.cost(self.tier)[1] + PRODUCTS[product][f'{self.tier}_usd'][1] > self.budget + 1e-9:
                self.blocked.add('budget')
                good = False
        if product != 'ceiling_cloud':
            if self.wall_used() + PRODUCTS[product]['mounted_area_m2'] > self.wall_allowance + 1e-9:
                self.blocked.add('wall_coverage')
                good = False
        return good

    def options(self):
        """[(product, place)] with at most one wall of each axis: the one that reflects more, so that both fill up."""
        self.blocked = set()
        found = []
        corners = [name for name, front, side in CORNERS if self.traps[name] < self.modules and all(
            self._wall_fits(wall, self.panels[wall], {**self.traps, name: self.traps[name] + 1})
            for wall in (front, side))]
        if not corners:
            self.blocked.add('corners')
        elif self._allowed('corner_bass_trap'):
            found.append(('corner_bass_trap', corners[0]))
        walls = [wall for wall in WALLS if self._wall_fits(wall, self.panels[wall] + 1, self.traps)]
        if not walls:
            self.blocked.add('walls')
        elif self._allowed('wall_panel'):
            for axis in ('x', 'y'):
                pair = [wall for wall in AXES[axis] if wall in walls]
                if pair:
                    found.append(('wall_panel', min(pair, key=lambda wall: _tidy(
                        sum(self.field.treble(self.absorption, wall)), 9))))
        area = (self.clouds + 1) * PANEL_M2
        if (area > min(self.free['ceiling'], MAX_CEILING_COVERAGE_PCT / 100 * self.room.area('ceiling')) + 1e-9
                or self.clouds >= _grid(self.room.length_m, self.room.width_m)):
            self.blocked.add('ceiling')
        elif self._allowed('ceiling_cloud'):
            found.append(('ceiling_cloud', 'ceiling'))
        return found

    def with_piece(self, product, place):
        """The absorption with one more piece. The surface keeps its size, so a trap counts with its open face."""
        item = PRODUCTS[product]
        surfaces = next((walls for name, *walls in CORNERS if name == place), [place])
        changed = dict(self.absorption)
        face, mounted = (item[name] / len(surfaces) for name in ('effective_area_m2', 'mounted_area_m2'))
        for name in surfaces:
            base = _alphas(self.room.surfaces[name])
            changed[name] = [value + face * new - mounted * old
                             for value, new, old in zip(self.absorption[name], _alphas(item['material']), base)]
        return changed

    def add(self, product, place, absorption):
        self.absorption = absorption
        if product == 'corner_bass_trap':
            self.traps[place] += 1
        elif product == 'wall_panel':
            self.panels[place] += 1
        else:
            self.clouds += 1

    def score(self, product, place, absorption, before, longest):
        """The weighted relative drop of the decay for a dollar. Arau-Puchades always falls, without a model change."""
        after = self.field.arau(absorption)
        filled = sum(self.traps.values()) / (len(CORNERS) * self.modules) if self.modules else 1.0
        benefit = 0.0
        for index, band in enumerate(BANDS_HZ):
            weight = BAND_WEIGHTS[index] * max(0.1, before[index] / longest - 1)
            if product == 'corner_bass_trap' and band <= 250:
                weight *= 1 + (self.corner_priority - 1) * (1 - filled)
            benefit += weight * (1 - after[index] / before[index])
        if product != 'corner_bass_trap':
            axis = next(name for name, pair in AXES.items() if place in pair)
            severity = self.field.flutter(self.absorption)['axes'][axis]['severity']
            benefit *= 1 + FLUTTER_PRIORITY * SEVERITIES.index(severity)
        return benefit / (sum(PRODUCTS[product][f'{self.tier}_usd']) / 2)

    def step(self, target, axes=None, longest=math.inf):
        """Put up the best piece, on one of the ``axes`` if given. False if there is none.

        No piece may leave the mid-band RT60 above ``longest``.
        """
        low, high = target['rt60_s']
        options = [(product, place) for product, place in self.options()
                   if axes is None or any(place in AXES[axis] for axis in axes)]
        before, best, dry = self.field.arau(self.absorption), None, False
        for product, place in options:
            absorption = self.with_piece(product, place)
            mid = self.field.mid(absorption)
            if mid < low:
                dry = True
                continue
            if mid > longest:
                self.blocked.add('model')
                continue
            score = self.score(product, place, absorption, before, high)
            if best is None or score > best[0] * (1 + 1e-9):
                best = (score, product, place, absorption)
        if best is None:
            if dry:
                self.blocked.add('too_dry')
            return False
        self.add(*best[1:])
        return True

    def run(self, target):
        """First the decay, down into the upper part of the target, then the axes on which flutter echo is left.

        A piece can make the room so uneven that a longer model is selected. A plan that ends above the untreated room
        for that reason is dropped, so that the mid-band RT60 of a plan is never longer than before.
        """
        start, untreated = self.field.mid(self.absorption), self.absorption
        low, high = target['rt60_s']
        aim = high - (high - low) / 4
        reached = True
        while reached and self.field.mid(self.absorption) > aim:
            reached = self.step(target)
        limits = set() if reached else set(self.blocked)
        if self.field.mid(self.absorption) > start:
            self.absorption, self.clouds = untreated, 0
            self.panels, self.traps = dict.fromkeys(self.panels, 0), dict.fromkeys(self.traps, 0)
            limits.add('model')
        while True:
            axes = [axis for axis, item in self.field.flutter(self.absorption)['axes'].items()
                    if SEVERITIES.index(item['severity']) >= 2]
            if not axes:
                return limits
            if not self.step(target, axes, start):
                return limits | self.blocked

    def bill(self):
        """The bill of materials with exact areas."""
        places = {'corner_bass_trap': self.traps, 'wall_panel': self.panels, 'ceiling_cloud': {'ceiling': self.clouds}}
        items = []
        for name, count in self.counts().items():
            item = PRODUCTS[name]
            items.append({'product': name, 'display_name': item['display_name'], 'count': count,
                          'dimensions_m': item['dimensions_m'], 'effective_area_m2': count * item['effective_area_m2'],
                          'mounted_area_m2': count * item['mounted_area_m2'],
                          'placement': {place: number for place, number in places[name].items() if number},
                          **{f'{tier}_usd': [count * price for price in item[f'{tier}_usd']] for tier in COST_TIERS},
                          'guidance': item['guidance']})
        clouds = items[2]['mounted_area_m2']
        return {'items': items, 'total_count': sum(item['count'] for item in items),
                'total_effective_area_m2': sum(item['effective_area_m2'] for item in items),
                'wall_area_used_m2': self.wall_used(),
                'wall_coverage_pct': 100 * self.wall_used() / self.room.wall_area,
                'ceiling_area_used_m2': clouds, 'ceiling_coverage_pct': 100 * clouds / self.room.area('ceiling'),
                'corners_used': sum(count > 0 for count in self.traps.values()),
                **{f'{tier}_usd': self.cost(tier) for tier in COST_TIERS}}


def _best_plan(room, target, budget, coverage, tier):
    """(plan, limits). If the traps use up what the decay needs, a plan without a preference for corners can win."""
    found = []
    for priority in (CORNER_BASS_PRIORITY, 1.0):
        plan = _Plan(room, budget, coverage, tier, priority)
        limits = plan.run(target)
        found.append((plan.field.mid(plan.absorption), plan, limits))
        if found[-1][0] <= target['rt60_s'][1]:
            break
    return min(found, key=lambda item: item[0])[1:]


_LIMIT_TEXTS = {
    'budget': 'The budget has no room for the next piece at the high end of its price.',
    'wall_coverage': 'The largest wall coverage is reached.',
    'walls': 'The walls have no place for another panel.',
    'corners': 'The corners have no place for another bass trap.',
    'ceiling': 'The ceiling has no place for another cloud, or it reached its limit of '
               f'{MAX_CEILING_COVERAGE_PCT:g} %.',
    'too_dry': 'Another piece would make the decay shorter than the target.',
    'model': 'The few pieces that are possible would only make the room more uneven, without a shorter RT60.'}


def plan_room_treatment(room, target=DEFAULT_TARGET, max_budget_usd=None, max_wall_coverage_pct=35.0, cost_tier='diy',
                        safety=None):
    """Plan the treatment of a room for a target and return it with the results before and after.

    One piece after the other is added, always the one with the largest benefit for its price, so the same input always
    gives the same plan. Bass traps in the corners are preferred, unless the target is then missed. The high end of the
    price in the ``cost_tier`` stays within ``max_budget_usd``. The wall coverage counts the new panels and traps
    against all four walls with their openings. Nothing goes on doors, windows or absorbers, and clouds take at
    most 60 % of the ceiling.
    """
    room, target, safety = _as_room(room), _target(target), load_safety(safety)
    budget = None if max_budget_usd is None else _number(max_budget_usd, 'max_budget_usd')
    coverage = _number(max_wall_coverage_pct, 'max_wall_coverage_pct')
    _choice(cost_tier, 'cost_tier', COST_TIERS)
    before = _Field(room).report(room.absorption())
    plan, limits = _best_plan(room, target, budget, coverage, cost_tier)
    after = plan.field.report(plan.absorption)
    verdict, met, findings = _judge(after, target)
    notes = _notes(after)
    if not any(plan.counts().values()):
        notes.append('Nothing is added.')
    if plan.clouds and room.height_m < 2.3:
        notes.append('The ceiling is low: check the head clearance under the clouds.')
    change = {name: after['mid_band'][name] - before['mid_band'][name]
              for name in ('effective_rt60_s', 'c50_db', 'c80_db', 'direct_to_reverberant_db', 'critical_distance_m')}
    return _document(
        KIND_PLAN, verdict, met, room, target,
        constraints={'max_budget_usd': budget, 'max_wall_coverage_pct': coverage, 'cost_tier': cost_tier,
                     'max_ceiling_coverage_pct': MAX_CEILING_COVERAGE_PCT},
        before=_plain(before), after=_plain(after), change=_plain(change), treatment=_plain(plan.bill()),
        limited_by=[name for name in _LIMIT_TEXTS if name in limits],
        constraint_notes=[text for name, text in _LIMIT_TEXTS.items() if name in limits], findings=findings,
        notes=notes, safety=_safety_view(safety), dsp_handoff=_plain(dsp_handoff(room, after['schroeder_hz'], safety)))


# ---- command line --------------------------------------------------------------------------------
def _band_table(acoustics):
    lines = ['  Band Hz   Sabine   Eyring  Fitzroy     Arau      Eff.      EDT     C50     C80   Model']
    rows = [*acoustics['bands'].items(), ('mid', acoustics['mid_band'])]
    return lines + [f"  {name:>7} " + ' '.join(f"{row[key + '_rt60_s']:8.2f}" for key in (
        'sabine', 'eyring', 'fitzroy', 'arau_puchades', 'effective'))
        + f"  {row['edt_s']:7.2f} {row['c50_db']:7.1f} {row['c80_db']:7.1f}   {row['model_selected']}"
        for name, row in rows]


def _acoustics_text(acoustics):
    mid, flutter = acoustics['mid_band'], acoustics['flutter_echo']
    axes = ', '.join(f"{axis.upper()} {item['severity']} ({item['flutter_decay_s']:.1f} s)"
                     for axis, item in flutter['axes'].items())
    return [*_band_table(acoustics),
            f"  Schroeder frequency  {acoustics['schroeder_hz']:.0f} Hz",
            f"  Critical distance    {mid['critical_distance_m']:.2f} m, direct to reverberant "
            f"{mid['direct_to_reverberant_db']:.1f} dB",
            f"  Flutter echo         {flutter['overall_severity']}: {axes}"]


def _head_text(title, report):
    room, target = report['room'], report['target']
    return [f"{title}: {report['verdict']}",
            f"  Room    {room['length_m']:g} x {room['width_m']:g} x {room['height_m']:g} m, {room['volume_m3']:.1f} "
            f"m3, listener at {room['listening_distance_m']:g} m",
            f"  Target  {target['name']}: RT60 {target['rt60_s'][0]:g} to {target['rt60_s'][1]:g} s, "
            f"{'met' if report['target_met'] else 'not met'}"]


def _tail_text(report):
    handoff, safety = report['dsp_handoff'], report['safety']
    lines = ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Limited by:', report.get('constraint_notes')), ('Notes:', report['notes'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    lines += [f"DSP handoff at {handoff['boundary_hz']:.0f} Hz:",
              f"  Above: physical treatment ({', '.join(handoff['above_boundary']['scope'])})",
              f"  Below: cut-only PEQ ({', '.join(handoff['below_boundary']['scope'])})",
              *(f'  {text}' for text in handoff['never']), f"  {handoff['peq']['note']}"]
    if handoff['peq']['withheld_above_boundary']:
        lines.append('  Withheld, as they are above: '
                     + ', '.join(f"{item['freq_hz']:g} Hz" for item in handoff['peq']['withheld_above_boundary']))
    lines += [f"  Safety: limiter {safety['limiter_dbfs']:g} dBFS, sweep {safety['sweep_dbfs']:g} dBFS, identify "
              f"{safety['identify_dbfs']:g} dBFS, play cap {safety['play_cap_min']:g} min, delay "
              f"{safety['delay_ms']:g} ms",
              'CamillaDSP snippet (cut-only, not applied):',
              *(f'  {line}' for line in handoff['camilladsp']['yaml'].splitlines()),
              'Assumptions:', *(f'  - {text}' for text in report['assumptions']), report['safety_note']]
    return lines


def _analysis_text(report):
    return '\n'.join([*_head_text('Room reverberation', report), *_acoustics_text(report['acoustics']),
                      *_tail_text(report)])


def _plan_text(report):
    treatment = report['treatment']
    lines = [*_head_text('Room treatment plan', report), 'Before:', *_acoustics_text(report['before']), 'After:',
             *_acoustics_text(report['after']), 'Bill of materials:']
    for item in treatment['items']:
        if item['count']:
            places = ', '.join(f'{place} {count}' for place, count in item['placement'].items())
            lines += [f"  {item['count']:>4} x {item['display_name']}, {item['effective_area_m2']:.1f} m2: {places}",
                      f"         {item['guidance']}"]
    lines += [f"  Coverage  walls {treatment['wall_coverage_pct']:.1f} %, ceiling "
              f"{treatment['ceiling_coverage_pct']:.1f} %",
              *(f"  {title:<9} {treatment[key][0]:.0f} to {treatment[key][1]:.0f} USD"
                for title, key in (('DIY', 'diy_usd'), ('Bought', 'commercial_usd')))]
    return '\n'.join([*lines, *_tail_text(report)])


def _materials_text(materials):
    lines = [f"{'Material':<32}" + ''.join(f'{band:>7}' for band in BANDS_HZ) + '    NRC  Category']
    return '\n'.join(lines + [f'{name:<32}' + ''.join(f'{alpha:7.3f}' for alpha in item['alpha_by_band'].values())
                              + f"  {item['nrc']:5.2f}  {item['category']}: {item['display_name']}, "
                              + item['typical_use']
                              for name, item in materials.items()])


def _presets_text(presets, targets):
    lines = ['Presets:']
    for name, item in presets.items():
        room = item['room']
        lines += [f"  {name:<30} {room['length_m']:g} x {room['width_m']:g} x {room['height_m']:g} m, {item['target']}",
                  f"  {'':<30} {item['description']}"]
    lines.append('Targets:')
    return '\n'.join(lines + [f"  {name:<30} {item['rt60_s'][0]:g} to {item['rt60_s'][1]:g} s, {item['description']}"
                              for name, item in targets.items()])


def _discard(stream):
    """Send what is still buffered nowhere, so that the flush at the end of Python does not fail again."""
    try:
        sink = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(sink, stream.fileno())
        finally:
            os.close(sink)
    except (AttributeError, OSError, ValueError):  # a stream without a file descriptor
        pass


def _emit(text, error=False):
    """Print a text. If the reader, like head, has left, that is no error, and the exit status stays the same."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:                      # closed before Python started
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        _discard(stream)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", error=True)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_ROOM_NUMBERS = {
    'length_m': 'front to back', 'width_m': 'left to right', 'height_m': 'floor to ceiling',
    'listening_distance_m': 'speaker to listener', 'speaker_directivity_q': 'directivity Q of the speaker (default 2)',
    'temperature_c': 'default 20', 'relative_humidity_pct': 'default 50'}
_SAFETY_NUMBERS = {
    'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1 (default -1)', 'sweep_dbfs': 'measurement sweep, at most -12',
    'identify_dbfs': 'speaker identification, at most -20', 'play_cap_min': 'at most 240 (default)',
    'delay_ms': '0 to 20 (default 0)'}


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.room_rt60_treatment_engine', allow_abbrev=False,
                     description='Reverberation of a garage and a treatment plan for it. Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values, JSON or arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, text):
        added = commands.add_parser(name, help=text, description=text, allow_abbrev=False, epilog=parser.epilog)
        added.add_argument('--json', action='store_true', help='print JSON')
        return added

    for name, text in (('analyze', 'judge a room as it is'), ('plan', 'plan the treatment of a room')):
        added = command(name, text)
        added.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other values replace its values")
        which = added.add_mutually_exclusive_group()
        which.add_argument('--spec-json', metavar='JSON', help=f"object with {', '.join(ROOM_FIELDS)}")
        which.add_argument('--spec-file', metavar='FILE', help='the same from a file')
        added.add_argument('--target', metavar='NAME',
                           help=f"{', '.join(TARGETS)} (default: that of the preset, or {DEFAULT_TARGET})")
        for option, text in _ROOM_NUMBERS.items():
            added.add_argument('--' + option.replace('_', '-'), type=float, metavar='N', help=text)
        for surface in SURFACES:
            added.add_argument('--' + surface.replace('_', '-'), metavar='MATERIAL', help='see the command materials')
        added.add_argument('--override', action='append', metavar='SURFACE:MATERIAL:M2',
                           help='a door, window or mat on a part of a surface; replaces all of the preset; repeatable')
        added.add_argument('--safety-json', metavar='JSON', help=f"object with {', '.join(SAFETY_FIELDS)}")
        for option, text in _SAFETY_NUMBERS.items():
            added.add_argument('--' + option.replace('_', '-'), type=float, metavar='N', help=text)
        added.add_argument('--peq', action='append', metavar='HZ:DB:Q', help='a cut for the handoff; repeatable')
        if name == 'plan':
            added.add_argument('--max-budget-usd', type=float, metavar='N', help='default: no limit')
            added.add_argument('--max-wall-coverage-pct', type=float, default=35.0, metavar='N',
                               help='of all four walls, 0 to 100 (default 35)')
            added.add_argument('--cost-tier', default='diy', metavar='NAME', help='diy (default) or commercial')
    command('materials', 'print the absorption of all materials')
    command('presets', 'print all rooms and targets')
    return parser


def _split(text, name, pattern):
    parts = text.split(':')
    if len(parts) != 3:
        raise RoomRT60TreatmentError(f'{name}: must look like {pattern}')
    return parts


def _to_number(text, name):
    try:
        return float(text)
    except ValueError:
        raise RoomRT60TreatmentError(f'{name}: must be a finite number') from None


def _room_from(options):
    spec = {}
    if options['spec_json'] is not None:
        spec = parse_json(options['spec_json'], 'spec_json')
    elif options['spec_file'] is not None:
        spec = read_json_file(options['spec_file'], 'spec_file')
    spec.update({name: options[name] for name in _ROOM_NUMBERS if options[name] is not None})
    surfaces = {name: options[name] for name in SURFACES if options[name] is not None}
    if surfaces:
        spec['surfaces'] = {**_object(spec.get('surfaces', {}), 'surfaces', SURFACES), **surfaces}
    if options['override']:
        spec['overrides'] = []
        for text in options['override']:
            surface, material, area = _split(text, 'override', 'SURFACE:MATERIAL:M2')
            spec['overrides'].append({'surface': surface, 'material': material,
                                      'area_m2': _to_number(area, 'override')})
    return load_room(spec or None, options['preset'])


def _safety_from(options):
    values = {} if options['safety_json'] is None else parse_json(options['safety_json'], 'safety_json')
    values.update({name: options[name] for name in _SAFETY_NUMBERS if options[name] is not None})
    if options['peq']:
        values['peq_filters'] = [
            dict(zip(PEQ_LIMITS, (_to_number(part, 'peq') for part in _split(text, 'peq', 'HZ:DB:Q'))))
            for text in options['peq']]
    return load_safety(values)


def _run(options):
    """(exit status, JSON value, text)"""
    if options['command'] == 'materials':
        materials = list_materials()
        return 0, {'schema_version': SCHEMA_VERSION, 'bands_hz': BANDS_HZ, 'materials': materials}, \
            _materials_text(materials)
    if options['command'] == 'presets':
        presets, targets = list_presets(), list_targets()
        return 0, {'schema_version': SCHEMA_VERSION, 'presets': presets, 'targets': targets}, \
            _presets_text(presets, targets)
    room, safety, target = _room_from(options), _safety_from(options), options['target']
    if target is None:
        target = DEFAULT_TARGET if options['preset'] is None else PRESETS[options['preset']]['target']
    if options['command'] == 'analyze':
        report = analyze_room(room, target, safety)
        text = _analysis_text(report)
    else:
        report = plan_room_treatment(room, target, options['max_budget_usd'], options['max_wall_coverage_pct'],
                                     options['cost_tier'], safety)
        text = _plan_text(report)
    report['preset'] = options['preset']
    return 0 if report['ok'] else 1, report, text


def main(argv=None):
    """Run a command and print its report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    try:
        status, value, text = _run(options)
    except RoomRT60TreatmentError as error:
        if options['json']:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        else:
            _emit(f'error: {error.message}', error=True)
        return 2
    _emit(json.dumps(value, indent=2, allow_nan=False) if options['json'] else text)
    return status


if __name__ == '__main__':
    sys.exit(main())
