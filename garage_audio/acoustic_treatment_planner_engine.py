"""Garage acoustic treatment planner: octave-band RT60, flutter echo, mirror points and a cut-only trim (stdlib only).

``analyze`` takes the room, its materials and the planned panels, and returns the reverberation before and after, the
flags and a linted CamillaDSP configuration. It is a statistical model of a room with diffuse sound, with c = 343 m/s:

    V = L W H                               S = 2 (L W + L H + W H)
    A = sum of area x alpha                 over floor, ceiling and the four walls, per octave band
    A_treated = A + panels x panel_area x (alpha_panel - alpha_wall) + traps x trap_area x (alpha_trap - alpha_wall)
    Sabine    RT60 = 0.161 V / A
    Eyring    RT60 = 0.161 V / (-S ln(1 - A / S))          always below Sabine, as -ln(1 - x) > x

A panel or trap replaces the wall behind it. ``A_treated`` is never taken below ``A``: thin foam absorbs slightly less
at 125 Hz than drywall that flexes, but that is no reason to promise a longer reverberation. A coefficient above 1 (an
edge effect of the laboratory) counts as 1, and the mean A / S as at most 0.99, so that the logarithm stays defined.

"Mid-band" is the mean of the RT60 at 500, 1000 and 2000 Hz. Every flag, the tilt, the glare trim and the number of
further panels use the Eyring values; the Sabine mid-band is reported next to them.

    tilt           = treated RT60 at 125 Hz / treated mid-band RT60
    f_quarter_wave = c / (4 x total depth)                 depth of the panel and the air gap behind it
    flutter_hz     = c / (2 W), period = 2 W / c           between the side walls
    y_mirror       = y_spk + (y_lst - y_spk) d_spk / (d_spk + d_lst), d = distance from that side wall
    A_required     = S (1 - exp(-0.161 V / (S target)))    Eyring solved for A, compared at 500 and 1000 Hz

Coordinates: x is measured from the left side wall across the width, y along the length from one end wall.

A treated mid-band above 0.65 s gets one cut-only Highshelf at 4 kHz: -1 dB just above 0.65 s and 2 dB more per further
second, down to -3 dB. At or below 0.65 s it is released: it is not in the configuration and is reported as 0 dB. So
from 0.55 to 0.65 s there is no trim either. There is never a treble boost.

Limits are inclusive, with a tolerance of 1e-9. Nothing here plays sound, opens a device or applies a setting, and the
same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, SAMPLE_RATE_HZ
from .room_acoustics import SPEED_OF_SOUND_MPS

SCHEMA_VERSION = 1

# ---- absorption coefficients: typical published values, not those of one product
BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)
FLOOR_MATERIALS = {
    'bare_concrete': (0.01, 0.01, 0.015, 0.02, 0.02, 0.02),
    'epoxy_concrete': (0.01, 0.01, 0.01, 0.02, 0.02, 0.02),
    'rubber_mat_tiles': (0.04, 0.04, 0.08, 0.12, 0.10, 0.10)}
WALL_MATERIALS = {
    'painted_drywall': (0.10, 0.08, 0.05, 0.03, 0.03, 0.02),
    'cinderblock': (0.10, 0.05, 0.06, 0.07, 0.09, 0.08),                    # painted
    'plywood_osb': (0.28, 0.22, 0.17, 0.09, 0.10, 0.11)}
CEILING_MATERIALS = {
    'painted_drywall': WALL_MATERIALS['painted_drywall'],
    'open_rafters_insulation': (0.25, 0.55, 0.80, 0.90, 0.90, 0.85)}        # exposed fiberglass batts
PANEL_TYPES = {
    'thin_foam_1in': (0.08, 0.15, 0.35, 0.65, 0.90, 0.95),
    'mineral_wool_2in': (0.15, 0.45, 0.80, 0.95, 1.00, 1.00),
    'mineral_wool_4in': (0.35, 0.75, 1.00, 1.00, 1.00, 1.00),
    'mineral_wool_4in_airgap': (0.60, 0.95, 1.05, 1.00, 1.00, 1.00)}
CORNER_TRAP = (0.65, 0.90, 1.00, 1.00, 1.00, 1.00)
PANEL_DEPTH_M = {'thin_foam_1in': 0.0254, 'mineral_wool_2in': 0.0508, 'mineral_wool_4in': 0.1016,
                 'mineral_wool_4in_airgap': 0.2032}
CORNER_TRAP_DEPTH_M = 0.4064        # 4 in of wool, and up to 12 in of air behind a 2 ft panel across the corner

# ---- flags and their thresholds
RT60_IN_TARGET_RANGE = 'RT60_IN_TARGET_RANGE'
BARE_GARAGE_EXCESSIVE_REVERB_WARN = 'BARE_GARAGE_EXCESSIVE_REVERB_WARN'
THIN_FOAM_HF_OVERDAMPING_WARN = 'THIN_FOAM_HF_OVERDAMPING_WARN'
PARALLEL_WALL_FLUTTER_ECHO_RISK = 'PARALLEL_WALL_FLUTTER_ECHO_RISK'
NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED = 'NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED'
WARNINGS = (BARE_GARAGE_EXCESSIVE_REVERB_WARN, THIN_FOAM_HF_OVERDAMPING_WARN, PARALLEL_WALL_FLUTTER_ECHO_RISK)
TARGET_MARGIN, MID_RT60_MIN_S, EXCESSIVE_RT60_S, TILT_MAX = 1.15, 0.25, 0.75, 1.75
FLUTTER_ALPHA_1K, FLUTTER_MIN_PANELS = 0.15, 2

# ---- hard safety limits; no option relaxes them
DIMENSION_M = (1.5, 50.0)
TARGET_RT60_S = (0.15, 2.0)
PIECE_AREA_M2 = (0.01, 10.0)
COUNT_MAX = 100000
TREATED_SHARE_MAX = 0.80
TRIM_FREQ_HZ, TRIM_Q = 4000.0, 0.7071
TRIM_ABOVE_S, TRIM_START_DB, TRIM_DB_PER_S, TRIM_MAX_DB = 0.65, 1.0, 2.0, 3.0
HPF_HZ, HPF_FLOOR_HZ = 20.0, 18.0

REVERB_CONSTANT = 0.161
ALPHA_MEAN_MAX = 0.99
TOLERANCE = 1e-9

DIMENSIONS = ('length_m', 'width_m', 'height_m')
POSITIONS = ('speaker_x_m', 'speaker_y_m', 'listener_x_m', 'listener_y_m')
MATERIALS = {'floor_material': FLOOR_MATERIALS, 'wall_material': WALL_MATERIALS,
             'ceiling_material': CEILING_MATERIALS, 'panel_type': PANEL_TYPES}
DEFAULTS = {'floor_material': 'bare_concrete', 'wall_material': 'painted_drywall',
            'ceiling_material': 'painted_drywall', 'target_rt60_s': 0.45, 'broadband_panel_count': 0,
            'panel_area_m2': 0.743, 'panel_type': 'mineral_wool_4in', 'corner_bass_trap_count': 0,
            'trap_area_m2': 0.743, 'limiter_db': -1.0, 'boost_overdamped_treble': False}
FIELDS = (*DIMENSIONS, *(key for key in DEFAULTS if key not in ('limiter_db', 'boost_overdamped_treble')),
          *POSITIONS, 'limiter_db', 'boost_overdamped_treble')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

_TWO_CAR = {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.6}
_POSITIONS = {'speaker_x_m': 1.8, 'speaker_y_m': 0.6, 'listener_x_m': 3.05, 'listener_y_m': 3.4}
PRESETS = {
    'bare_two_car_concrete_echo_chamber': (
        'Two-car garage, bare concrete and drywall, no treatment: an echo chamber.', {**_TWO_CAR, **_POSITIONS}),
    'treated_mineral_wool_4in_airgap_balanced': (
        'The same garage with 30 panels of 4 in wool on a 4 in gap, and 4 corner traps.',
        {**_TWO_CAR, **_POSITIONS, 'panel_type': 'mineral_wool_4in_airgap', 'broadband_panel_count': 30,
         'corner_bass_trap_count': 4}),
    'thin_foam_hf_overdamped_boomy_trap': (
        'One-car garage with 32 panels of 1 in foam: dull treble, and the bass still booms.',
        {'length_m': 6.1, 'width_m': 3.6, 'height_m': 2.5, 'panel_type': 'thin_foam_1in',
         'broadband_panel_count': 32}),
    'one_car_workshop_plywood_moderate': (
        'One-car workshop with plywood walls, 8 panels of 4 in wool and 2 corner traps.',
        {'length_m': 6.0, 'width_m': 3.6, 'height_m': 2.5, 'wall_material': 'plywood_osb',
         'panel_type': 'mineral_wool_4in', 'broadband_panel_count': 8, 'corner_bass_trap_count': 2,
         'speaker_x_m': 1.0, 'speaker_y_m': 0.6, 'listener_x_m': 1.8, 'listener_y_m': 2.4}),
    'unsafe_boost_overdamped_treble': (
        'Asks for a treble boost to bring back what foam absorbed. Refused.',
        {**_TWO_CAR, 'panel_type': 'thin_foam_1in', 'broadband_panel_count': 32, 'boost_overdamped_treble': True}),
    'unsafe_panels_exceed_surface_area': (
        'More panel area than 80 % of all surfaces of the room. Refused.',
        {'length_m': 6.0, 'width_m': 3.6, 'height_m': 2.5, 'broadband_panel_count': 120}),
}


class AcousticTreatmentError(ValueError):
    """An input that is refused, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- formulas ------------------------------------------------------------------------------------
def room_geometry(length_m, width_m, height_m):
    """Volume and areas. The side walls are the pair that is ``width_m`` apart."""
    floor, side, end = length_m * width_m, length_m * height_m, width_m * height_m
    return {'volume_m3': floor * height_m, 'floor_area_m2': floor, 'ceiling_area_m2': floor,
            'side_walls_area_m2': 2 * side, 'end_walls_area_m2': 2 * end,
            'surface_area_m2': 2 * (floor + side + end)}


def sabine_rt60_s(volume_m3, absorption_m2):
    return REVERB_CONSTANT * volume_m3 / absorption_m2


def eyring_rt60_s(volume_m3, surface_m2, absorption_m2):
    alpha = min(absorption_m2 / surface_m2, ALPHA_MEAN_MAX)
    return REVERB_CONSTANT * volume_m3 / (-surface_m2 * math.log1p(-alpha))


def eyring_required_absorption_m2(volume_m3, surface_m2, rt60_s):
    """The absorption that gives this Eyring RT60."""
    return -surface_m2 * math.expm1(-REVERB_CONSTANT * volume_m3 / (surface_m2 * rt60_s))


def quarter_wave_hz(depth_m):
    return SPEED_OF_SOUND_MPS / (4 * depth_m)


def flutter_echo(width_m):
    """(repetition rate in Hz, period in ms) of the echo between the side walls."""
    return SPEED_OF_SOUND_MPS / (2 * width_m), 2 * width_m / SPEED_OF_SOUND_MPS * 1000


def mirror_point_y(speaker_y_m, listener_y_m, speaker_distance_m, listener_distance_m):
    """Where along a side wall its first reflection is, from the distances of both to that wall."""
    share = speaker_distance_m / (speaker_distance_m + listener_distance_m)
    return speaker_y_m + (listener_y_m - speaker_y_m) * share


def glare_trim_db(mid_rt60_s):
    """The gain of the treble shelf: 0 dB up to 0.65 s, then from -1 to -3 dB."""
    if mid_rt60_s <= TRIM_ABOVE_S + TOLERANCE:
        return 0.0
    return -round(min(TRIM_MAX_DB, TRIM_START_DB + TRIM_DB_PER_S * (mid_rt60_s - TRIM_ABOVE_S)), 2)


def _mean(values):
    return sum(values) / len(values)


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise AcousticTreatmentError(f'{field}: must be a finite number')
    return float(value)


def _between(value, field, limits, unit=''):
    value = _number(value, field)
    if not limits[0] <= value <= limits[1]:
        raise AcousticTreatmentError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}{unit}', 'unsafe_request')
    return value


def _count(value, field):
    if type(value) is not int:
        raise AcousticTreatmentError(f'{field}: must be a whole number')
    if not 0 <= value <= COUNT_MAX:
        raise AcousticTreatmentError(f'{field}: must be from 0 to {COUNT_MAX}', 'unsafe_request')
    return value


def _choice(value, field):
    if not isinstance(value, str) or value not in MATERIALS[field]:
        raise AcousticTreatmentError(f"{field}: must be one of {', '.join(MATERIALS[field])}", 'unknown_material')
    return value


def _positions(given, length, width):
    present = [field for field in POSITIONS if field in given]
    if not present:
        return dict.fromkeys(POSITIONS)
    if len(present) < len(POSITIONS):
        raise AcousticTreatmentError(f"{', '.join(field for field in POSITIONS if field not in given)}: is missing; "
                                     'give all four positions or none', 'missing_field')
    found = {field: _number(given[field], field) for field in POSITIONS}
    for field, value in found.items():
        if '_x_' in field and not 0 < value < width:
            raise AcousticTreatmentError(f'{field}: must be between the side walls, above 0 and below {width:g} m',
                                         'unsafe_request')
        if '_y_' in field and not 0 <= value <= length:
            raise AcousticTreatmentError(f'{field}: must be inside the room, from 0 to {length:g} m', 'unsafe_request')
    return found


def parse_request(values):
    """The checked fields of a dict, with the defaults filled in. ``None`` counts as not given."""
    if not isinstance(values, dict):
        raise AcousticTreatmentError('request: must be an object')
    if any(key not in FIELDS for key in values):
        raise AcousticTreatmentError(f"request: has an unknown field; allowed: {', '.join(FIELDS)}", 'unknown_field')
    given = {**DEFAULTS, **{key: value for key, value in values.items() if value is not None}}
    boost = given['boost_overdamped_treble']
    if type(boost) is not bool:
        raise AcousticTreatmentError('boost_overdamped_treble: must be true or false')
    if boost:
        raise AcousticTreatmentError(
            'boost_overdamped_treble: refused; a treble boost cannot undo absorption, and it overloads tweeters. '
            'Replace thin foam with thick panels instead. This engine only cuts.', 'unsafe_request')
    for key in DIMENSIONS:
        if key not in given:
            raise AcousticTreatmentError(f'{key}: is missing', 'missing_field')
    checked = {key: _between(given[key], key, DIMENSION_M, ' m') for key in DIMENSIONS}
    checked.update({key: _choice(given[key], key) for key in ('floor_material', 'wall_material', 'ceiling_material')})
    checked['target_rt60_s'] = _between(given['target_rt60_s'], 'target_rt60_s', TARGET_RT60_S, ' s')
    checked['broadband_panel_count'] = _count(given['broadband_panel_count'], 'broadband_panel_count')
    checked['panel_area_m2'] = _between(given['panel_area_m2'], 'panel_area_m2', PIECE_AREA_M2, ' m2')
    checked['panel_type'] = _choice(given['panel_type'], 'panel_type')
    checked['corner_bass_trap_count'] = _count(given['corner_bass_trap_count'], 'corner_bass_trap_count')
    checked['trap_area_m2'] = _between(given['trap_area_m2'], 'trap_area_m2', PIECE_AREA_M2, ' m2')
    checked.update(_positions(given, checked['length_m'], checked['width_m']))
    checked['limiter_db'] = _between(given['limiter_db'], 'limiter_db', LIMITER_DBFS, ' dBFS')
    checked['boost_overdamped_treble'] = False

    area, limit = _treatment_area(checked), TREATED_SHARE_MAX * _geometry(checked)['surface_area_m2']
    if area > limit + TOLERANCE:
        raise AcousticTreatmentError(f'broadband_panel_count, corner_bass_trap_count: {area:.1f} m2 of treatment is '
                                     f'above 80 % of the surfaces of the room ({limit:.1f} m2)', 'unsafe_request')
    return checked


def _geometry(request):
    return room_geometry(*(request[key] for key in DIMENSIONS))


def _treatment_area(request):
    return (request['broadband_panel_count'] * request['panel_area_m2']
            + request['corner_bass_trap_count'] * request['trap_area_m2'])


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(request, trim_db=0.0):
    """A checked request as a CamillaDSP configuration: two channels, with the limiter last."""
    table = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {
        'type': 'Highpass', 'freq': HPF_HZ, 'q': 0.7071}}}
    if trim_db:
        table['glare_trim'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highshelf', 'freq': TRIM_FREQ_HZ, 'q': TRIM_Q, 'gain': trim_db}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request['limiter_db'], 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(table)}]}


def _yaml_text(name, config):
    notes = [f'Cut-only companion of an acoustic treatment: {name}', 'Channels: 0 left, 1 right, full range',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost the treble, and never remove the limiter or the subsonic high-pass.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text):
    """(lint result, every broken rule) of an emitted text, read back from the text."""
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    filters = config['filters']
    if any(item['parameters'].get('gain', 0) > 0 for item in filters.values()):
        found.append('gain: something boosts.')
    if any(item['parameters']['q'] > TRIM_Q for item in filters.values()
           if item['parameters'].get('type') == 'Highshelf'):
        found.append('q: the shelf is too steep.')
    names = config['pipeline'][-1]['names']
    if filters[names[-1]]['type'] != 'Limiter':
        found.append('pipeline: the limiter must be last.')
    if not any(filters[name]['parameters'].get('type') == 'Highpass'
               and filters[name]['parameters']['freq'] >= HPF_FLOOR_HZ for name in names):
        found.append('pipeline: the subsonic high-pass is missing or too low.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- analysis ------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0                # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return value


def _band_rows(request, room):
    """One unrounded row for each octave band."""
    floor, wall, ceiling, panel = (MATERIALS[key][request[key]] for key in (
        'floor_material', 'wall_material', 'ceiling_material', 'panel_type'))
    volume, surface = room['volume_m3'], room['surface_area_m2']
    walls = room['side_walls_area_m2'] + room['end_walls_area_m2']
    panels = request['broadband_panel_count'] * request['panel_area_m2']
    traps = request['corner_bass_trap_count'] * request['trap_area_m2']
    rows = []
    for index, band in enumerate(BANDS_HZ):
        bare = (room['floor_area_m2'] * floor[index] + room['ceiling_area_m2'] * ceiling[index]
                + walls * wall[index])
        gain = min(panel[index], 1.0) - wall[index]
        treated = max(bare, bare + panels * gain + traps * (min(CORNER_TRAP[index], 1.0) - wall[index]))
        rows.append({'band_hz': band, 'absorption_untreated_m2': bare, 'absorption_treated_m2': treated,
                     'alpha_mean_untreated': bare / surface, 'alpha_mean_treated': treated / surface,
                     'sabine_untreated_s': sabine_rt60_s(volume, bare),
                     'sabine_treated_s': sabine_rt60_s(volume, treated),
                     'eyring_untreated_s': eyring_rt60_s(volume, surface, bare),
                     'eyring_treated_s': eyring_rt60_s(volume, surface, treated),
                     'net_alpha_per_panel': gain})
    return rows


def _further_panels(request, room, rows):
    """How many more panels of this type bring 500 to 1000 Hz to the target."""
    both = [row for row in rows if row['band_hz'] in (500, 1000)]
    current = _mean([row['absorption_treated_m2'] for row in both])
    required = eyring_required_absorption_m2(room['volume_m3'], room['surface_area_m2'], request['target_rt60_s'])
    gain = request['panel_area_m2'] * _mean([row['net_alpha_per_panel'] for row in both])
    count = math.ceil(max(0.0, required - current - TOLERANCE) / gain)
    area = _treatment_area(request) + count * request['panel_area_m2']
    return {'formula': 'eyring', 'absorption_required_m2': required, 'absorption_current_m2': current,
            'absorption_gain_per_panel_m2': gain, 'additional_panels': count,
            'within_area_limit': area <= TREATED_SHARE_MAX * room['surface_area_m2'] + TOLERANCE}


def _mirror_points(request):
    if request['speaker_x_m'] is None:
        return None
    length, width = request['length_m'], request['width_m']
    speaker_y, listener_y = request['speaker_y_m'], request['listener_y_m']
    near = speaker_y <= length / 2                  # the end wall next to the speaker, where the tape starts
    result = {'speaker_end_wall_y_m': 0.0 if near else length}
    for side, wall_x in (('left', 0.0), ('right', width)):
        y = mirror_point_y(speaker_y, listener_y, abs(wall_x - request['speaker_x_m']),
                           abs(wall_x - request['listener_x_m']))
        result[side] = {'x_m': wall_x, 'y_m': y, 'from_speaker_end_wall_m': y if near else length - y}
    return result


def preset_request(name):
    """The fields of a preset, as a new dict."""
    if not isinstance(name, str) or name not in PRESETS:
        raise AcousticTreatmentError(f"preset: unknown; use one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def analyze(value, name=None):
    """The plan, flags and linted YAML of a dict of FIELDS or a preset name. Refusals raise AcousticTreatmentError."""
    if isinstance(value, str):
        value, name = preset_request(value), value
    name = name if name in PRESETS else 'custom'
    request = parse_request(value)
    room = _geometry(request)
    rows = _band_rows(request, room)
    mid = {key: _mean([row[key] for row in rows if row['band_hz'] in (500, 1000, 2000)])
           for key in ('eyring_untreated_s', 'eyring_treated_s', 'sabine_untreated_s', 'sabine_treated_s')}
    treated = mid['eyring_treated_s']
    tilt = rows[0]['eyring_treated_s'] / treated
    further = _further_panels(request, room, rows)
    panels, foam = request['broadband_panel_count'], request['panel_type'] == 'thin_foam_1in'
    rate, period = flutter_echo(request['width_m'])

    flags, notes = [], []
    if MID_RT60_MIN_S - TOLERANCE <= treated <= request['target_rt60_s'] * TARGET_MARGIN + TOLERANCE:
        flags.append(RT60_IN_TARGET_RANGE)
    if treated < MID_RT60_MIN_S - TOLERANCE:
        notes.append(f'The mid-band is below {MID_RT60_MIN_S:g} s: the room will sound dead. Use fewer panels.')
    if treated > EXCESSIVE_RT60_S + TOLERANCE:
        flags.append(BARE_GARAGE_EXCESSIVE_REVERB_WARN)
    if (foam and panels > 0) or tilt > TILT_MAX + TOLERANCE:
        flags.append(THIN_FOAM_HF_OVERDAMPING_WARN)
        reason = f'The bass rings {tilt:.2f} times as long as the mids.' if tilt > TILT_MAX + TOLERANCE else \
            'Thin foam absorbs the treble and leaves the bass.'
        notes.append(f'{reason} Use thick panels with an air gap and corner traps, not more thin absorption.')
    if (WALL_MATERIALS[request['wall_material']][BANDS_HZ.index(1000)] < FLUTTER_ALPHA_1K
            and panels < FLUTTER_MIN_PANELS):
        flags.append(PARALLEL_WALL_FLUTTER_ECHO_RISK)
        notes.append('The side walls are hard and parallel. Put a panel at each first-reflection point.')
    if further['additional_panels'] and THIN_FOAM_HF_OVERDAMPING_WARN not in flags:
        notes.append(f"{further['additional_panels']} more panels of this type would reach the target at 500 to "
                     '1000 Hz' + ('.' if further['within_area_limit'] else
                                  ', but they are above the area limit: use a better panel or a longer target.'))
    if _treatment_area(request) > room['side_walls_area_m2'] + room['end_walls_area_m2'] + TOLERANCE:
        notes.append('The treatment is larger than the walls, so this estimate is too optimistic.')

    trim = glare_trim_db(treated)
    text = _yaml_text(name, build_camilladsp_config(request, trim))
    lint, broken = audit_yaml(text)
    if broken:                                      # fail closed
        raise AcousticTreatmentError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    flags.append(NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED)
    depth = PANEL_DEPTH_M[request['panel_type']]
    return {**_rounded({
        'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False, 'name': name,
        'verdict': 'warn' if any(flag in WARNINGS for flag in flags) else 'pass', 'inputs': request,
        'geometry': room, 'treatment_area_m2': _treatment_area(request), 'bands': rows,
        'mid_band': {'formula': 'eyring', 'untreated_rt60_s': mid['eyring_untreated_s'], 'treated_rt60_s': treated,
                     'sabine_untreated_rt60_s': mid['sabine_untreated_s'],
                     'sabine_treated_rt60_s': mid['sabine_treated_s']},
        'bass_to_mid_tilt': tilt,
        'quarter_wave': {'panel_total_depth_m': depth, 'panel_hz': quarter_wave_hz(depth),
                         'corner_trap_depth_m': CORNER_TRAP_DEPTH_M,
                         'corner_trap_hz': quarter_wave_hz(CORNER_TRAP_DEPTH_M)},
        'flutter_echo': {'flutter_hz': rate, 'echo_period_ms': period}, 'mirror_points': _mirror_points(request),
        'panels_to_target': further, 'glare_trim_db': trim,
        'glare_trim_filter': {'type': 'Highshelf', 'freq_hz': TRIM_FREQ_HZ, 'q': TRIM_Q, 'gain_db': trim}
        if trim else None}),
        'flags': flags, 'notes': notes, 'lint': lint, 'safety_note': SAFETY_NOTE, 'yaml': text}


def emit_camilladsp_yaml(value):
    """Only the checked configuration text of ``analyze``."""
    return analyze(value)['yaml']


def list_presets():
    result = []
    for name, (description, values) in PRESETS.items():
        try:
            parse_request(values)
            refused = False
        except AcousticTreatmentError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    given, room, mid, mirror = (report[key] for key in ('inputs', 'geometry', 'mid_band', 'mirror_points'))
    wave, echo, cut = report['quarter_wave'], report['flutter_echo'], report['glare_trim_filter']
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Room       {given['length_m']:g} x {given['width_m']:g} x {given['height_m']:g} m, "
             f"{room['volume_m3']:.1f} m3, {room['surface_area_m2']:.1f} m2 of surface",
             f"  Materials  floor {given['floor_material']}, walls {given['wall_material']}, "
             f"ceiling {given['ceiling_material']}",
             f"  Treatment  {given['broadband_panel_count']} x {given['panel_type']}, "
             f"{given['corner_bass_trap_count']} corner traps, {report['treatment_area_m2']:.1f} m2",
             '  RT60 (s)   ' + ''.join(f"{row['band_hz']:>7}" for row in report['bands']) + ' Hz']
    for label, key in (('Eyring before', 'eyring_untreated_s'), ('Eyring after', 'eyring_treated_s'),
                       ('Sabine before', 'sabine_untreated_s'), ('Sabine after', 'sabine_treated_s')):
        lines.append(f'  {label:<13}' + ''.join(f'{row[key]:7.2f}' for row in report['bands']))
    lines += [f"  Mid-band   {mid['untreated_rt60_s']:.2f} s before, {mid['treated_rt60_s']:.2f} s after (Eyring); "
              f"target {given['target_rt60_s']:g} s",
              f"  Bass tilt  {report['bass_to_mid_tilt']:.2f}",
              f"  To target  {report['panels_to_target']['additional_panels']} more panels",
              f"  Depth      panel {wave['panel_total_depth_m'] * 100:.1f} cm, quarter wave at "
              f"{wave['panel_hz']:.0f} Hz; corner trap {wave['corner_trap_hz']:.0f} Hz",
              f"  Flutter    {echo['flutter_hz']:.1f} Hz, one echo every {echo['echo_period_ms']:.1f} ms"]
    if mirror:
        lines += [f"  Mirror     {side} wall: {mirror[side]['from_speaker_end_wall_m']:.2f} m from the end wall "
                  'at the speaker' for side in ('left', 'right')]
    lines += ['  Glare trim ' + (f"Highshelf {cut['gain_db']:.2f} dB at {cut['freq_hz']:g} Hz, Q {cut['q']:g}"
                                 if cut else 'released, 0 dB'),
              f"  Protection high-pass {HPF_HZ:g} Hz, limiter {given['limiter_db']:g} dBFS",
              *(f'  [{flag}]' for flag in report['flags']), *(f'  Note: {text}' for text in report['notes']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _cli_number(text):
    """A number as typed; anything else stays text, which ``parse_request`` refuses like all other bad input."""
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return text


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.acoustic_treatment_planner_engine', allow_abbrev=False,
        description='RT60, flutter echo, mirror points and a cut-only treble trim of a garage. Read-only.',
        epilog='Without --preset the three dimensions are required. Exit status: 0 analysed, 2 unsafe or unusable '
               'input.')
    parser.add_argument('--preset', metavar='NAME', help='an example; the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    for field, choices in MATERIALS.items():
        parser.add_argument('--' + field.replace('_', '-'), metavar='NAME',
                            help=f"{', '.join(choices)}; default {DEFAULTS[field]}")
    for field, text in (('length_m', 'room length'), ('width_m', 'room width, between the side walls'),
                        ('height_m', 'room height'), ('target_rt60_s', 'wanted RT60'),
                        ('broadband_panel_count', 'number of panels'), ('panel_area_m2', 'area of one panel'),
                        ('corner_bass_trap_count', 'number of corner traps'), ('trap_area_m2', 'area of one trap'),
                        ('speaker_x_m', 'speaker, from the left side wall'),
                        ('speaker_y_m', 'speaker, along the length'),
                        ('listener_x_m', 'listener, from the left side wall'),
                        ('listener_y_m', 'listener, along the length'), ('limiter_db', 'limiter in dBFS')):
        default = f'; default {DEFAULTS[field]:g}' if field in DEFAULTS else ''
        parser.add_argument('--' + field.replace('_', '-'), type=_cli_number, metavar='N', help=text + default)
    parser.add_argument('--boost-overdamped-treble', action='store_true', default=None, help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<41} {item['description']}" for item in found))
        return 0
    given = {field: getattr(options, field) for field in FIELDS if getattr(options, field) is not None}
    try:
        base = preset_request(options.preset) if options.preset is not None else {}
        report = analyze({**base, **given}, None if given else options.preset)
    except AcousticTreatmentError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                         # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
