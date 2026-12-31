"""Surface absorption budget of a garage: Sabine/Eyring RT60 in 6 octave bands, treatment area and cost (stdlib only).

``audit`` takes a preset name, or a dict with the fields in FIELDS, and returns a report of plain JSON types.
``emit_camilladsp_yaml`` returns the cut-only CamillaDSP configuration of the same request.

Room model:

* V = L * W * H and S = 2 * (L*W + L*H + W*H).
* ``surfaces`` is a list of {material, area_m2}. The areas must add up to S within 0.5 %, and are then scaled to exactly
  S. Entries of the same material are added together.
* Without ``surfaces``: floor bare_concrete, ceiling exposed_joist_ceiling, a garage door insulated_garage_door of
  10.4 m2 (at most 70 % of one W * H wall), and painted_drywall on all other walls.
* ``treatments`` is a list of {material, area_m2, covers, cost_per_m2}. A treatment replaces the surface that it covers,
  so the total stays S. ``covers`` names a base material, which must have enough area left. These are placed first. A
  treatment without ``covers`` takes the largest remaining base surface, and then the next largest.
* ``custom_materials`` is {name: {alpha: [6 numbers], cost_per_m2}}. Its materials can be a surface or a treatment.

Per band: A = sum(area * alpha), alpha_bar = A / S, Sabine RT60 = 0.161 * V / A, Eyring RT60 =
0.161 * V / (-S * ln(1 - alpha_bar)). A room without any absorption has an infinite RT60, shown as null.

Audit, on the Eyring RT60 after treatment (without treatments, that is the untreated room):

* Window 0.35 to 0.65 s, per band: ``below_window``, ``in_window`` or ``above_window``.
* OVER_REVERBERANT_BAND: any band above 0.75 s.
* OVER_DAMPED_DEAD_TREBLE: 2000 and 4000 Hz both below 0.25 s, while 125 and 250 Hz are both above 0.80 s.
* BASS_TREBLE_TILT_IMBALANCE: RT60 at 125 Hz / RT60 at 2000 Hz above 2.2.
* Midband = mean of the Eyring RT60 at 500 and 1000 Hz. Cost per 100 ms = cost / (midband reduction in ms / 100), or
  null if the reduction is not above 0.

The absorption coefficients and costs are typical planning values, no measurement of a product. Laboratory values of
1.0 and more, which come from edge diffraction, are capped below 1. Both formulas assume a diffuse sound field, which a
garage does not have at 125 Hz. Measure before and after.

CamillaDSP: a high shelf at 3000 Hz that only cuts, by 3 dB per second of treble RT60 above 0.65 s and at most 4 dB, and
a limiter as the last step. The equalizer does not change the RT60. The YAML is read back and must pass ``dsp_linter``
without a violation or warning.

Refused with a SurfaceAbsorptionError, and with exit status 2 by the command: every value outside the limits below, an
unknown field, material or preset, and ``allow_thin_foam_only``. The command prints refusals as one JSON object, on
stdout with ``--json`` and otherwise on stderr. Exit status 0 is an audited room, also one with flags.

Read-only: nothing here writes a file, uses the network, plays sound or applies a setting. Only ``--input`` reads a file.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys

from .crossover_designer_engine import dump_yaml
from .dsp_linter import lint_dsp_config
from .dynamic_range_compressor_engine import DynamicRangeCompressorError
from .dynamic_range_compressor_engine import parse_yaml as _parse_yaml

SCHEMA_VERSION = 1
KIND = 'surface_absorption_budget'
BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)
SABINE_CONSTANT = 0.161                             # s/m, metric

TARGET_WINDOW_S = (0.35, 0.65)
OVER_REVERBERANT_S = 0.75
DEAD_TREBLE_S, BOOMY_BASS_S = 0.25, 0.80
MAX_TILT = 2.2

ROOM_DIM_M = (0.1, 100.0)
MAX_COST_PER_M2 = 100_000.0
AREA_TOLERANCE = 0.005                              # of S, for the sum of the surfaces
MAX_ENTRIES = 64
MAX_INPUT_BYTES = 65536
MAX_GAIN_DB, MIN_GAIN_DB = 0.0, -40.0
SHELF_Q = (0.1, 0.7071)
LIMITER_DBFS = (-12.0, -0.1)
SHELF_FREQ_HZ, SHELF_DB_PER_S, MAX_SHELF_CUT_DB = 3000.0, 3.0, 4.0

OVER_REVERBERANT_BAND = 'OVER_REVERBERANT_BAND'
OVER_DAMPED_DEAD_TREBLE = 'OVER_DAMPED_DEAD_TREBLE'
BASS_TREBLE_TILT_IMBALANCE = 'BASS_TREBLE_TILT_IMBALANCE'

# 15 materials: 8 base surfaces and 7 treatments. Absorption coefficients at BANDS_HZ.
BASE_SURFACES = {
    'bare_concrete': (0.01, 0.01, 0.015, 0.02, 0.02, 0.02),
    'epoxy_concrete': (0.01, 0.01, 0.01, 0.01, 0.02, 0.02),
    'painted_drywall': (0.29, 0.10, 0.05, 0.04, 0.07, 0.09),
    'bare_steel_door': (0.10, 0.07, 0.05, 0.04, 0.03, 0.03),
    'insulated_garage_door': (0.20, 0.12, 0.08, 0.06, 0.05, 0.05),
    'glass_window': (0.35, 0.25, 0.18, 0.12, 0.07, 0.04),
    'wood_shelving': (0.18, 0.16, 0.15, 0.14, 0.14, 0.15),
    'exposed_joist_ceiling': (0.20, 0.17, 0.14, 0.12, 0.11, 0.11)}
# (absorption coefficients, estimated USD per m2 for material, frame and fabric)
TREATMENTS = {
    'rubber_gym_mat': ((0.02, 0.03, 0.05, 0.08, 0.08, 0.10), 22.0),
    'mineral_wool_2in_panel': ((0.20, 0.75, 0.95, 0.97, 0.97, 0.97), 45.0),
    'mineral_wool_4in_panel': ((0.65, 0.92, 0.97, 0.97, 0.97, 0.97), 75.0),
    'mineral_wool_4in_airgap': ((0.82, 0.96, 0.98, 0.98, 0.98, 0.98), 82.0),
    'corner_superchunk_bass_trap': ((0.90, 0.97, 0.98, 0.98, 0.98, 0.98), 140.0),
    'acoustic_ceiling_cloud': ((0.35, 0.80, 0.95, 0.97, 0.97, 0.97), 95.0),
    'thin_1in_eggcrate_foam': ((0.08, 0.13, 0.30, 0.68, 0.92, 0.96), 30.0)}
THIN_FOAM = 'thin_1in_eggcrate_foam'
MATERIALS = {
    **{name: {'kind': 'base', 'alpha': alpha, 'cost_per_m2': None} for name, alpha in BASE_SURFACES.items()},
    **{name: {'kind': 'treatment', 'alpha': alpha, 'cost_per_m2': cost} for name, (alpha, cost) in TREATMENTS.items()}}

FIELDS = ('room', 'surfaces', 'treatments', 'custom_materials', 'allow_thin_foam_only', 'camilladsp_gain_db', 'shelf_q',
          'limiter_dbfs')
DEFAULTS = {'camilladsp_gain_db': 0.0, 'shelf_q': 0.7, 'limiter_dbfs': -1.0}
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'

_GARAGE = {'length_m': 6.0, 'width_m': 6.0, 'height_m': 2.7}        # S = 136.8 m2
_CONCRETE_SHELL = [
    {'material': 'bare_concrete', 'area_m2': 90.4}, {'material': 'exposed_joist_ceiling', 'area_m2': 36.0},
    {'material': 'bare_steel_door', 'area_m2': 10.4}]
DEFAULT_PRESET = 'balanced_mineral_wool_and_traps_target'
PRESETS = {
    'bare_2car_concrete_garage_untreated': (
        'Empty 2-car garage: concrete floor and walls, steel door, open joists, no treatment.',
        {'room': _GARAGE, 'surfaces': _CONCRETE_SHELL}),
    'balanced_mineral_wool_and_traps_target': (
        'Drywall garage with a ceiling cloud, 4-inch mineral wool panels and corner traps.',
        {'room': _GARAGE, 'surfaces': [
            {'material': 'epoxy_concrete', 'area_m2': 36.0}, {'material': 'exposed_joist_ceiling', 'area_m2': 36.0},
            {'material': 'painted_drywall', 'area_m2': 54.4}, {'material': 'insulated_garage_door', 'area_m2': 10.4}],
         'treatments': [
            {'material': 'acoustic_ceiling_cloud', 'area_m2': 10.0, 'covers': 'exposed_joist_ceiling'},
            {'material': 'mineral_wool_4in_panel', 'area_m2': 7.0, 'covers': 'painted_drywall'},
            {'material': 'corner_superchunk_bass_trap', 'area_m2': 4.0, 'covers': 'painted_drywall'}]}),
    'thin_foam_dead_treble_trap_warning': (
        'The concrete garage with 1-inch foam on nearly every wall: dead treble, boomy bass.',
        {'room': _GARAGE, 'surfaces': _CONCRETE_SHELL, 'treatments': [
            {'material': THIN_FOAM, 'area_m2': 54.0, 'covers': 'bare_concrete'}]}),
    'workshop_ceiling_cloud_roi_upgrade': (
        'Drywall workshop that gets only a ceiling cloud: what does each 100 ms cost?',
        {'room': {'length_m': 7.0, 'width_m': 6.0, 'height_m': 3.0}, 'surfaces': [
            {'material': 'bare_concrete', 'area_m2': 42.0}, {'material': 'exposed_joist_ceiling', 'area_m2': 42.0},
            {'material': 'painted_drywall', 'area_m2': 55.6}, {'material': 'insulated_garage_door', 'area_m2': 10.4},
            {'material': 'wood_shelving', 'area_m2': 10.0}, {'material': 'glass_window', 'area_m2': 2.0}],
         'treatments': [
            {'material': 'acoustic_ceiling_cloud', 'area_m2': 18.0, 'covers': 'exposed_joist_ceiling'}]}),
    'unsafe_alpha_above_1': (
        'A laboratory coefficient of 1.14 used as it is. Refused with exit status 2.',
        {'room': _GARAGE, 'custom_materials': {
            'uncapped_lab_panel': {'alpha': [0.17, 0.86, 1.14, 1.07, 1.02, 0.98], 'cost_per_m2': 45.0}},
         'treatments': [{'material': 'uncapped_lab_panel', 'area_m2': 10.0}]}),
    'unsafe_treatment_exceeds_room_area': (
        'More panel area than the room has surface. Refused with exit status 2.',
        {'room': _GARAGE, 'treatments': [{'material': 'mineral_wool_2in_panel', 'area_m2': 150.0}]})}


class SurfaceAbsorptionError(ValueError):
    """A refusal with a stable ``code``."""
    exit_code = 2

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, code='invalid_input'):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0               # no -0.0
    except OverflowError:                           # an int that is too large for a float
        pass
    raise SurfaceAbsorptionError(f'{name}: must be a finite number', code)


def _between(value, name, limits, code):
    number, (low, high) = _number(value, name, code), limits
    if not low <= number <= high:
        raise SurfaceAbsorptionError(f'{name}: must be from {low:g} to {high:g}', code)
    return number


def _area(value, name):
    number = _number(value, name)
    if number < 0:
        raise SurfaceAbsorptionError(f'{name}: must not be negative', 'negative_area')
    return number


def _cost(value, name):
    number = _number(value, name)
    if number < 0:
        raise SurfaceAbsorptionError(f'{name}: must not be negative', 'negative_cost')
    return _between(number, name, (0.0, MAX_COST_PER_M2), 'invalid_input')


def _alpha(value, name='alpha'):
    number = _number(value, name, 'alpha_out_of_range')
    if not 0 <= number < 1:
        raise SurfaceAbsorptionError(f'{name}: must be at least 0 and below 1', 'alpha_out_of_range')
    return number


def _object(value, name, allowed, needed=()):
    if type(value) is not dict:
        raise SurfaceAbsorptionError(f'{name}: must be an object')
    for key in value:
        if key not in allowed:
            raise SurfaceAbsorptionError(f'{name}: {ascii(key)[:60]} is not a known field', 'unknown_field')
    for key in needed:
        if key not in value:
            raise SurfaceAbsorptionError(f'{name}: {key} is needed')
    return value


def _entries(value, name, allowed):
    if type(value) is not list or len(value) > MAX_ENTRIES:
        raise SurfaceAbsorptionError(f'{name}: must be a list of at most {MAX_ENTRIES} objects')
    return [_object(item, f'{name}[{index}]', allowed, ('material', 'area_m2')) for index, item in enumerate(value)]


def _coefficients(values, name):
    if type(values) not in (list, tuple) or len(values) != len(BANDS_HZ):
        raise SurfaceAbsorptionError(f'{name}: must be {len(BANDS_HZ)} numbers')
    return tuple(_alpha(value, f'{name} at {band} Hz') for band, value in zip(BANDS_HZ, values))


def _library(custom):
    """The built-in materials and the checked custom ones."""
    if type(custom) is not dict or len(custom) > MAX_ENTRIES:
        raise SurfaceAbsorptionError(f'custom_materials: must be an object with at most {MAX_ENTRIES} materials')
    library = dict(MATERIALS)
    for name, item in custom.items():
        if type(name) is not str or not 0 < len(name) <= 60 or not (name.isascii() and name.isprintable()):
            raise SurfaceAbsorptionError('custom_materials: a name must be 1 to 60 printable ASCII characters')
        if name in MATERIALS:
            raise SurfaceAbsorptionError(f'custom_materials: {name} is a built-in material')
        _object(item, name, ('alpha', 'cost_per_m2'), ('alpha',))
        library[name] = {'kind': 'custom', 'alpha': _coefficients(item['alpha'], f'{name}: alpha'),
                         'cost_per_m2': _cost(item.get('cost_per_m2', 0.0), f'{name}: cost_per_m2')}
    return library


def _material(name, library, field):
    if type(name) is not str or name not in library:
        raise SurfaceAbsorptionError(f'{field}: {ascii(name)[:60]} is not a known material', 'unknown_material')
    return name


# ---- acoustics -----------------------------------------------------------------------------------
def room_volume_m3(length_m, width_m, height_m):
    return length_m * width_m * height_m


def room_surface_m2(length_m, width_m, height_m):
    return 2 * (length_m * width_m + length_m * height_m + width_m * height_m)


def sabine_rt60_s(volume_m3, sabins_m2):
    """Infinite without absorption."""
    return SABINE_CONSTANT * volume_m3 / sabins_m2 if sabins_m2 > 0 else math.inf


def eyring_rt60_s(volume_m3, surface_m2, alpha_bar):
    """Infinite without absorption, and 0 if everything is absorbed."""
    if alpha_bar <= 0:
        return math.inf
    if alpha_bar >= 1:
        return 0.0
    return SABINE_CONSTANT * volume_m3 / (-surface_m2 * math.log1p(-alpha_bar))


def cost_per_100ms(cost_usd, reduction_ms):
    """USD for each 100 ms less midband RT60, or None if it did not get shorter."""
    if reduction_ms is None or not math.isfinite(reduction_ms) or reduction_ms <= 0:
        return None
    result = cost_usd / (reduction_ms / 100)
    return result if math.isfinite(result) else None


def _bands(areas, library, volume, surface):
    """The unrounded results per band of {material: m2}."""
    found = []
    for index, band in enumerate(BANDS_HZ):
        sabins = math.fsum(area * library[name]['alpha'][index] for name, area in areas.items())
        found.append({'band_hz': band, 'sabins': sabins, 'alpha_bar': sabins / surface,
                      'sabine_rt60_s': sabine_rt60_s(volume, sabins),
                      'eyring_rt60_s': eyring_rt60_s(volume, surface, sabins / surface)})
    return found


def _midband_s(bands):
    return sum(item['eyring_rt60_s'] for item in bands if item['band_hz'] in (500, 1000)) / 2


def band_status(rt60_s):
    low, high = TARGET_WINDOW_S
    return 'below_window' if rt60_s < low else 'above_window' if rt60_s > high else 'in_window'


def tilt_ratio(rt60_s):
    """RT60 at 125 Hz / RT60 at 2000 Hz of six values. None if it is not defined."""
    bass, treble = rt60_s[0], rt60_s[4]
    if treble == 0 or math.isinf(treble):
        return None
    return bass / treble


def find_flags(rt60_s):
    """The flags for the six Eyring RT60 in s, in the order of BANDS_HZ."""
    flags, tilt = [], tilt_ratio(rt60_s)
    if max(rt60_s) > OVER_REVERBERANT_S:
        flags.append(OVER_REVERBERANT_BAND)
    if max(rt60_s[4:]) < DEAD_TREBLE_S and min(rt60_s[:2]) > BOOMY_BASS_S:
        flags.append(OVER_DAMPED_DEAD_TREBLE)
    if tilt is not None and tilt > MAX_TILT:
        flags.append(BASS_TREBLE_TILT_IMBALANCE)
    return flags


# ---- room model ----------------------------------------------------------------------------------
def default_surfaces(length_m, width_m, height_m):
    """The surfaces of a room for which none are stated, as {material: m2}."""
    floor, door = length_m * width_m, min(10.4, 0.7 * width_m * height_m)
    return {'bare_concrete': floor, 'exposed_joist_ceiling': floor, 'insulated_garage_door': door,
            'painted_drywall': room_surface_m2(length_m, width_m, height_m) - 2 * floor - door}


def _base_areas(stated, library, dims, surface):
    if stated is None:
        return default_surfaces(*dims)
    areas = {}
    for index, item in enumerate(_entries(stated, 'surfaces', ('material', 'area_m2'))):
        name = _material(item['material'], library, f'surfaces[{index}]')
        areas[name] = areas.get(name, 0.0) + _area(item['area_m2'], f'surfaces[{index}]: area_m2')
    total = math.fsum(areas.values())
    if abs(total - surface) > AREA_TOLERANCE * surface:
        raise SurfaceAbsorptionError(f'surfaces: the areas add up to {total:.2f} m2, but the room has {surface:.2f} m2',
                                     'surface_area_mismatch')
    return {name: area * surface / total for name, area in areas.items()}


def _treatments(stated, library, surface):
    found = []
    for index, item in enumerate(_entries(stated, 'treatments', ('material', 'area_m2', 'covers', 'cost_per_m2'))):
        field = f'treatments[{index}]'
        name = _material(item['material'], library, field)
        if library[name]['kind'] == 'base':
            raise SurfaceAbsorptionError(f'{field}: {name} is a base surface, no treatment', 'not_a_treatment')
        covers = item.get('covers')
        found.append({
            'material': name, 'area_m2': _area(item['area_m2'], f'{field}: area_m2'),
            'covers': None if covers is None else _material(covers, library, f'{field}: covers'),
            'cost_per_m2': _cost(item.get('cost_per_m2', library[name]['cost_per_m2']), f'{field}: cost_per_m2')})
    total = math.fsum(item['area_m2'] for item in found)
    if total > surface * (1 + 1e-9):
        raise SurfaceAbsorptionError(f'treatments: {total:.2f} m2 is more than the {surface:.2f} m2 of the room',
                                     'treatment_area_exceeds_room')
    return found


def _cover(base, treatments):
    """{material: m2} with the treatments in place of what they cover. The total does not change."""
    left, placed = dict(base), {}
    for item in sorted(treatments, key=lambda entry: entry['covers'] is None):      # stable: stated places first
        area, covers = item['area_m2'], item['covers']
        placed[item['material']] = placed.get(item['material'], 0.0) + area
        if covers is not None:
            if area > left.get(covers, 0.0) + 1e-9:
                raise SurfaceAbsorptionError(f"treatments: {area:.2f} m2 of {item['material']} do not fit on the "
                                             f'{left.get(covers, 0.0):.2f} m2 left of {covers}', 'covered_area_too_small')
            left[covers] = max(left.get(covers, 0.0) - area, 0.0)
            continue
        for name in sorted(left, key=lambda key: (-left[key], key)):
            taken = min(area, left[name])
            left[name] -= taken
            area -= taken
    for name, area in placed.items():
        left[name] = left.get(name, 0.0) + area
    return {name: area for name, area in left.items() if area > 0}


def _recommend(flags, rt60_s, treated, reduction_ms):
    parts = []
    if OVER_DAMPED_DEAD_TREBLE in flags:
        parts.append('The treble is dead while the bass still booms. Replace part of the thin foam by 4-inch mineral wool '
                     'with an air gap and by corner bass traps; do not add more thin foam.')
    elif BASS_TREBLE_TILT_IMBALANCE in flags:
        parts.append('The bass rings much longer than the treble. Add corner bass traps or 4-inch mineral wool with an air '
                     'gap before any thinner absorber.')
    elif OVER_REVERBERANT_BAND in flags:
        slow = ', '.join(str(band) for band, value in zip(BANDS_HZ, rt60_s) if value > OVER_REVERBERANT_S)
        parts.append(f'Too reverberant at {slow} Hz. '
                     + ('Add more' if treated else 'Start with a ceiling cloud,')
                     + ' 4-inch mineral wool panels and corner bass traps.')
    elif min(rt60_s) < TARGET_WINDOW_S[0]:
        parts.append('Some bands are drier than the window. Do not add absorption that works there.')
    elif max(rt60_s) > TARGET_WINDOW_S[1]:
        parts.append('Close to the window. A few more m2 of broadband absorption are enough.')
    else:
        parts.append('Every band is in the window. No more absorption is needed.')
    if treated and (reduction_ms is None or reduction_ms <= 0):
        parts.append('The treatment does not shorten the midband RT60, so its cost buys no control there.')
    parts.append('Measure the RT60 before and after.')
    return ' '.join(parts)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def glare_shelf_gain_db(rt60_s):
    """The gain of the high shelf for six RT60: 0 or a cut, never a boost."""
    treble = (rt60_s[4] + rt60_s[5]) / 2
    cut = min(max(treble - TARGET_WINDOW_S[1], 0.0) * SHELF_DB_PER_S, MAX_SHELF_CUT_DB)
    return -round(cut, 1) + 0.0


def _gain(value, name='camilladsp_gain_db'):
    number = _number(value, name, 'gain_boost_refused')
    if number > MAX_GAIN_DB:
        raise SurfaceAbsorptionError(f'{name}: a boost above 0 dB is refused', 'gain_boost_refused')
    return _between(number, name, (MIN_GAIN_DB, MAX_GAIN_DB), 'invalid_input')


def build_camilladsp_config(shelf_gain_db=0.0, gain_db=0.0, shelf_q=0.7, limiter_dbfs=-1.0):
    """The stereo configuration as a dict. Every value is checked here again."""
    shelf, gain = _gain(shelf_gain_db, 'shelf_gain_db'), _gain(gain_db)
    q = _between(shelf_q, 'shelf_q', SHELF_Q, 'shelf_q_out_of_range')
    limit = _between(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'limiter_out_of_range')
    filters = {
        'trim': {'type': 'Gain', 'parameters': {'gain': gain}},
        'glare_shelf': {'type': 'Biquad', 'parameters': {
            'type': 'Highshelf', 'freq': SHELF_FREQ_HZ, 'gain': shelf, 'q': q}},
        'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limit, 'soft_clip': False}}}
    return {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': list(filters)} for channel in range(2)]}


def parse_yaml(text):
    """Read back the YAML of ``render_yaml``. This is only the subset that it writes, no general reader."""
    try:
        return _parse_yaml(text)
    except (DynamicRangeCompressorError, ValueError, IndexError) as error:
        raise SurfaceAbsorptionError(f'the YAML cannot be read back: {error}', 'unsafe_config') from None


def render_yaml(config):
    """The YAML of a configuration. The text itself is read back and must pass the DSP linter without a warning."""
    text = dump_yaml(config)
    again = parse_yaml(text)
    report = lint_dsp_config(again, max_gain_db=0.0)
    if again != config or report['violations'] or report['warnings']:
        raise SurfaceAbsorptionError('the configuration does not pass the DSP linter', 'unsafe_config')
    return text


# ---- audit ---------------------------------------------------------------------------------------
def preset_request(name):
    """A copy of the request of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise SurfaceAbsorptionError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name][1])


def _round(value, digits):
    return None if value is None or not math.isfinite(value) else round(value, digits) + 0.0


def _shown_bands(bands):
    return {str(item['band_hz']): {
        'sabins': _round(item['sabins'], 4), 'alpha_bar': _round(item['alpha_bar'], 6),
        'sabine_rt60_s': _round(item['sabine_rt60_s'], 4), 'eyring_rt60_s': _round(item['eyring_rt60_s'], 4),
        'status': band_status(item['eyring_rt60_s'])} for item in bands}


def _shown_areas(areas):
    return [{'material': name, 'area_m2': _round(area, 4)} for name, area in areas.items()]


def audit(request=None):
    """The report for a preset name or a request dict. None is the default preset."""
    preset = None
    if request is None or type(request) is str:
        preset = DEFAULT_PRESET if request is None else request
        request = preset_request(preset)
    _object(request, 'request', FIELDS, ('room',))
    foam_only = request.get('allow_thin_foam_only', False)
    if foam_only is not False:
        if foam_only is not True:
            raise SurfaceAbsorptionError('allow_thin_foam_only: must be false')
        raise SurfaceAbsorptionError('allow_thin_foam_only: treating a room with thin foam only is refused',
                                     'thin_foam_only_refused')
    names = ('length_m', 'width_m', 'height_m')
    room = _object(request['room'], 'room', names, names)
    dims = [_between(room[name], f'room: {name}', ROOM_DIM_M, 'invalid_room') for name in names]
    volume, surface = room_volume_m3(*dims), room_surface_m2(*dims)
    library = _library(request.get('custom_materials', {}))
    base = _base_areas(request.get('surfaces'), library, dims, surface)
    treatments = _treatments(request.get('treatments', []), library, surface)
    treated_areas = _cover(base, treatments)

    area = math.fsum(item['area_m2'] for item in treatments)
    cost = math.fsum(item['area_m2'] * item['cost_per_m2'] for item in treatments)
    before = _bands(base, library, volume, surface)
    after = _bands(treated_areas, library, volume, surface) if area > 0 else before
    rt_before, rt_after = ([item['eyring_rt60_s'] for item in bands] for bands in (before, after))
    midband = _midband_s(before), _midband_s(after)
    reduction = (midband[0] - midband[1]) * 1000 if all(map(math.isfinite, midband)) else None
    flags = find_flags(rt_after)
    settings = {name: request.get(name, value) for name, value in DEFAULTS.items()}
    shelf = glare_shelf_gain_db(rt_after)
    text = render_yaml(build_camilladsp_config(
        shelf, settings['camilladsp_gain_db'], settings['shelf_q'], settings['limiter_dbfs']))
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset,
        'room': {**dict(zip(names, dims)), 'volume_m3': _round(volume, 4), 'surface_area_m2': _round(surface, 4)},
        'bands_hz': list(BANDS_HZ), 'before': _shown_bands(before), 'after': _shown_bands(after),
        'surfaces_before': _shown_areas(base), 'surfaces_after': _shown_areas(treated_areas),
        'treatments': treatments, 'audited_state': 'after' if area > 0 else 'before',
        'flags_before': find_flags(rt_before), 'flags': flags, 'target_window_s': list(TARGET_WINDOW_S),
        'bass_treble_ratio': _round(tilt_ratio(rt_after), 3), 'treatment_area_m2': _round(area, 4),
        'estimated_cost_usd': _round(cost, 2), 'midband_rt60_before_s': _round(midband[0], 4),
        'midband_rt60_after_s': _round(midband[1], 4), 'midband_rt60_reduction_ms': _round(reduction, 1),
        'cost_per_100ms_usd': _round(cost_per_100ms(cost, reduction), 2),
        'recommendation': _recommend(flags, rt_after, area > 0, reduction),
        'camilladsp': {'glare_shelf_gain_db': shelf, 'yaml': text}, 'read_only': True, 'safety_note': SAFETY_NOTE}


def emit_camilladsp_yaml(request=None):
    """The checked CamillaDSP YAML for a preset name or a request dict."""
    return audit(request)['camilladsp']['yaml']


def list_presets():
    """Every preset with its description, and its flags or the code with which it is refused."""
    found = []
    for name, (description, _) in PRESETS.items():
        entry = {'name': name, 'description': description, 'default': name == DEFAULT_PRESET, 'refused': None, 'flags': []}
        try:
            entry['flags'] = audit(name)['flags']
        except SurfaceAbsorptionError as error:
            entry['refused'] = error.code
        found.append(entry)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': found, 'read_only': True}


# ---- command -------------------------------------------------------------------------------------
def _seconds(value):
    return 'inf' if value is None else f'{value:.2f}'


def format_report(report):
    room = report['room']
    lines = [f"Surface absorption budget: {report['preset'] or 'own room'}",
             f"Room {room['length_m']:g} x {room['width_m']:g} x {room['height_m']:g} m, V = {room['volume_m3']:.1f} m3, "
             f"S = {room['surface_area_m2']:.1f} m2", '',
             '           ------- before -------   ------- after --------',
             'Band Hz    sabins  Sabine  Eyring   sabins  Sabine  Eyring  status']
    for band in map(str, report['bands_hz']):
        cells = '   '.join(f"{state['sabins']:6.1f}  {_seconds(state['sabine_rt60_s']):>6}  "
                           f"{_seconds(state['eyring_rt60_s']):>6}"
                           for state in (report['before'][band], report['after'][band]))
        lines.append(f"{band:>7}    {cells}  {report['after'][band]['status']}")
    reduction, price = report['midband_rt60_reduction_ms'], report['cost_per_100ms_usd']
    low, high = report['target_window_s']
    lines += ['', f'Target window: {low:g} to {high:g} s (Eyring)',
              f"Flags: {', '.join(report['flags']) or 'none'}",
              f"Treatment: {report['treatment_area_m2']:.1f} m2, about {report['estimated_cost_usd']:.0f} USD",
              'Midband RT60 reduction: ' + ('n/a' if reduction is None else f'{reduction:.0f} ms'),
              'Cost per 100 ms: ' + ('n/a' if price is None else f'{price:.2f} USD'),
              f"Recommendation: {report['recommendation']}", report['safety_note']]
    return '\n'.join(lines)


def _format_presets(listing):
    return '\n'.join(f"{item['name']}{' (default)' if item['default'] else ''}\n    {item['description']}\n    "
                     + (f"refused: {item['refused']}" if item['refused'] else f"flags: {', '.join(item['flags']) or 'none'}")
                     for item in listing['presets'])


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise SurfaceAbsorptionError('input: has a key twice')
    return found


def read_request(path):
    """The request in a JSON file, or on stdin for ``-``."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError):
        raise SurfaceAbsorptionError('input: cannot be read') from None
    if len(data) > MAX_INPUT_BYTES:
        raise SurfaceAbsorptionError(f'input: must be at most {MAX_INPUT_BYTES} bytes')
    try:
        request = json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except SurfaceAbsorptionError:
        raise
    except (ValueError, RecursionError):
        raise SurfaceAbsorptionError('input: is not valid JSON') from None
    return _object(request, 'request', FIELDS)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SurfaceAbsorptionError(message, 'invalid_arguments')


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.surface_absorption_budget_engine', allow_abbrev=False,
        description='Sabine/Eyring RT60, treatment area and cost of a garage in 6 octave bands. Read-only.',
        epilog='Exit status: 0 audited, also with flags; 2 refused or invalid.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=f'a built-in room (default: {DEFAULT_PRESET})')
    source.add_argument('--input', metavar='FILE', help='a JSON request, - for stdin')
    source.add_argument('--list-presets', action='store_true', help='list the built-in rooms')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print one JSON object')
    output.add_argument('--emit-yaml', action='store_true', help='print the cut-only CamillaDSP YAML')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        if options.emit_yaml:
            raise SurfaceAbsorptionError('--emit-yaml: not allowed with --list-presets', 'invalid_arguments')
        listing = list_presets()
        return json.dumps(listing, indent=2) if options.json else _format_presets(listing)
    report = audit(options.preset if options.input is None else read_request(options.input))
    if options.emit_yaml:
        return report['camilladsp']['yaml'].rstrip('\n')
    return json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report)


def main(argv=None):
    """Run the command. 0 is an audited room, also with flags; 2 is a refusal, printed as JSON."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        print(_run(argv))
    except SurfaceAbsorptionError as error:
        refusal = {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'refused': True, 'exit_code': error.exit_code,
                   'error': {'code': error.code, 'message': error.message}, 'read_only': True}
        print(json.dumps(refusal, indent=2), file=sys.stdout if '--json' in argv else sys.stderr)
        return error.exit_code
    return 0


if __name__ == '__main__':
    sys.exit(main())
