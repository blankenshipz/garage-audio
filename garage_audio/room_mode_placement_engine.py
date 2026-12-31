"""3D rectangular room modes, and where to put subwoofers and seats before any EQ (stdlib only).

``analyze(profile)`` takes a plain dict, as ``--input`` does, and returns plain JSON data. ``dsp_config(profile)`` adds a
linted cut-only CamillaDSP configuration. An unsafe or invalid value raises ``RoomModeError`` with a ``code``; the command
then ends with exit code 2.

Axes: x runs along the length from the front wall (x = 0), y along the width, z up from the floor. All in metres.

Model:

* c = 331.3 + 0.606 T m/s, and f_n = (c / 2) sqrt((nx / L)^2 + (ny / W)^2 + (nz / H)^2) for every mode up to 300 Hz.
* Mode shape: psi_n(x, y, z) = cos(nx pi x / L) cos(ny pi y / W) cos(nz pi z / H), the one of rigid walls.
* Response: H(f) = sum over subs s and modes n of eps_n psi_n(s) psi_n(seat) / (f_n^2 - f^2 + j f f_n / Q).
  eps_n = 2^(number of nonzero indices) is the normalization 1 / mean(psi_n^2): 1, 2, 4 or 8. The subs are equal, in phase and
  added coherently. Each has a constant volume acceleration, which a closed box has above its resonance.
* The mode (0, 0, 0) is included. It is the pressure zone, -1 / f^2, which carries the bass below the first mode.
* Q is 12 for every mode unless ``modal_q`` says otherwise. Bare concrete is nearer 20, a treated room nearer 10.

An odd axial length mode has a pressure node at x = L / 2: a seat there does not hear it and a sub there does not excite
it. Two subs in phase at mirrored places in front of opposing walls drive the odd modes between them with opposite signs,
so those cancel for every seat.

Metrics, over 20 to 150 Hz in steps of 0.5 Hz, from the level of each seat in dB:

* ``std_db`` standard deviation; ``peak_to_dip_db`` highest minus lowest level;
* ``worst_null_db`` lowest level minus the median of that seat, never above 0;
* ``seat_spread_db`` mean over frequency of the loudest minus the quietest seat, 0 for one seat.

For all seats together, ``std_db`` is the mean, and ``peak_to_dip_db`` and ``worst_null_db`` are those of the worst seat.
Score = std_db + 0.5 seat_spread_db + 0.25 abs(worst_null_db). Lower is better; equal scores are ordered by name.

Not modeled: the garage door and other soft or leaking walls, cars and benches, sloped ceilings, modes above 300 Hz, the
subs' own response and the direct sound. Measure before and after moving anything.

Read-only: nothing here plays sound, opens a device, writes a file or applies a setting.
"""
import argparse
import copy
from decimal import Decimal
import json
import math
from operator import mul
import os
import statistics
import sys

from .dsp_linter import analyze_chain_response, lint_dsp_config

SCHEMA_VERSION = 1
MAX_MODE_HZ = 300.0
CLUSTER_HZ = 2.0
BAND_HZ, STEP_HZ = (20.0, 150.0), 0.5
FREQUENCIES_HZ = tuple(BAND_HZ[0] + STEP_HZ * index for index in range(int((BAND_HZ[1] - BAND_HZ[0]) / STEP_HZ) + 1))
DEFAULT_TEMP_C, DEFAULT_MODAL_Q = 20.0, 12.0
SPREAD_WEIGHT, NULL_WEIGHT = 0.5, 0.25
SEVERE_NULL_DB = -15.0
MIDPOINT_SHARE = 0.05                       # of the dimension: this close to the middle counts as in the node

# Hard safety limits.
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
MAX_GAIN_DB, MIN_GAIN_DB = 0.0, -24.0
MAX_SHELF_Q = 0.7071                        # above 1 / sqrt(2) a cut-only shelf overshoots into a boost
MIN_TEMP_C, MAX_TEMP_C = -40.0, 70.0
MAX_SUBS, MAX_SEATS = 4, 6
# These keep the number of modes, and so the work, small.
MIN_DIMENSION_M, MAX_DIMENSION_M, MAX_VOLUME_M3 = 0.5, 30.0, 1000.0
MAX_EQ, MAX_LABEL, MAX_INPUT_BYTES = 8, 80, 64 * 1024

# The automatic cuts.
MAX_CUTS, MIN_PEAK_DB, MAX_CUT_DB, CUT_Q = 3, 3.0, 9.0, (1.0, 10.0)
CUT_SPACING = 2 ** (1 / 6)

SHELF_TYPES = ('Lowshelf', 'Highshelf')
EQ_TYPES = ('Peaking', *SHELF_TYPES)
SAMPLE_RATE_HZ = 48000
SUB_HEIGHT_M = 0.3                          # the centre of the driver of a sub on the floor
WALL_OFFSET_M = 0.3                         # the same, from the wall behind it

DEGENERATE = 'DEGENERATE_MODAL_CLUSTER_WARN'
DEEP_NULL = 'DEEP_MODAL_NULL_WARN'
MIDPOINT = 'SEAT_AT_ROOM_MIDPOINT_WARN'
NULL_NOTE = ('A modal null cannot be fixed by EQ: a boost there only burns headroom and excursion, so it is refused. Move '
             'the sub or the seat, or add a sub, and use cut-only EQ last.')
SAFETY_NOTE = 'Prediction only: nothing was played or applied. Measure at the seats before and after a change.'


def _room(length, width, height):
    return {'length_m': length, 'width_m': width, 'height_m': height}


def _at(x, y, z, label=None):
    return {'x': x, 'y': y, 'z': z, **({'label': label} if label else {})}


PRESETS = {
    'square_2car_6x6x3_degenerate_modes': {
        'label': 'Square two-car garage, one sub in the corner', 'room': _room(6.0, 6.0, 3.0),
        'subs': [_at(0.3, 0.3, 0.3)],
        'seats': [_at(4.0, 3.0, 1.2, 'couch'), _at(4.0, 4.5, 1.2, 'stool')]},
    'rectangular_3car_workbench_and_lounge': {
        'label': 'Three-car garage with a workbench and a lounge', 'room': _room(9.0, 6.5, 2.8), 'temp_c': 15.0,
        'subs': [_at(0.3, 1.6, 0.3)],
        'seats': [_at(3.0, 5.7, 1.6, 'workbench'), _at(6.0, 2.4, 1.1, 'lounge left'),
                  _at(6.0, 4.0, 1.1, 'lounge right')]},
    'dual_sub_opposing_midpoints_smooth': {
        'label': 'Two subs at the midpoints of the front and back wall', 'room': _room(6.8, 5.6, 2.6),
        'subs': [_at(0.3, 2.8, 0.3), _at(6.5, 2.8, 0.3)],
        'seats': [_at(4.8, 1.7, 1.2, 'left'), _at(4.8, 3.9, 1.2, 'right')]},
    'center_room_null_trap_warning': {
        'label': 'One seat in the exact middle of the room', 'room': _room(7.0, 5.5, 2.7),
        'subs': [_at(0.3, 0.3, 0.3)], 'seats': [_at(3.5, 2.75, 1.2, 'middle')]},
    'unsafe_null_boost_eq': {
        'label': 'Refused: asks for a boost of a null', 'room': _room(6.0, 6.0, 3.0), 'subs': [_at(0.3, 0.3, 0.3)],
        'seats': [_at(3.0, 3.0, 1.2)], 'allow_null_boost_eq': True},
    'unsafe_sub_outside_room': {
        'label': 'Refused: the sub is behind the wall', 'room': _room(6.0, 6.0, 3.0), 'subs': [_at(7.0, 3.0, 0.3)],
        'seats': [_at(4.0, 3.0, 1.2)]},
}
DEFAULT_PRESET = 'square_2car_6x6x3_degenerate_modes'


class RoomModeError(ValueError):
    """An unsafe or invalid request. The message starts with the name of the parameter."""

    def __init__(self, message, code='INVALID_INPUT'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value, low=-math.inf, high=math.inf, code='OUT_OF_RANGE'):
    """A finite float from low to high. Bools and texts are no numbers."""
    if type(value) not in (int, float):
        raise RoomModeError(f'{name}: must be a number', 'INVALID_NUMBER')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise RoomModeError(f'{name}: must be finite', 'NON_FINITE_NUMBER')
    if not low <= value <= high:
        limits = (f'{high:g} or less' if low == -math.inf else f'from {low:g} to {high:g}')
        raise RoomModeError(f'{name}: must be {limits}, not {value:g}', code)
    return value + 0.0                      # no negative zero


def _fields(name, value, needed, optional=()):
    if type(value) is not dict:
        raise RoomModeError(f'{name}: must be an object')
    for key in value:
        if key not in needed and key not in optional:
            raise RoomModeError(f'{name}: unknown field {ascii(key)[:60]}', 'UNKNOWN_FIELD')
    for key in needed:
        if key not in value:
            raise RoomModeError(f'{name}: {key} is missing', 'MISSING_FIELD')
    return value


def _label(name, value):
    if type(value) is not str or not 1 <= len(value) <= MAX_LABEL or not value.isprintable():
        raise RoomModeError(f'{name}: must be a printable text of 1 to {MAX_LABEL} characters')
    return value


def validate_room(room):
    """The dimensions as a tuple (length, width, height)."""
    _fields('room', room, ('length_m', 'width_m', 'height_m'))
    dims = []
    for name in ('length_m', 'width_m', 'height_m'):
        value = _number(f'room.{name}', room[name])
        if value <= 0:
            raise RoomModeError(f'room.{name}: must be above 0 m', 'ROOM_DIMENSION_INVALID')
        dims.append(_number(f'room.{name}', value, MIN_DIMENSION_M, MAX_DIMENSION_M, 'ROOM_SIZE_UNSUPPORTED'))
    if math.prod(dims) > MAX_VOLUME_M3:
        raise RoomModeError(f'room: must have {MAX_VOLUME_M3:g} m3 or less', 'ROOM_SIZE_UNSUPPORTED')
    return tuple(dims)


def _places(name, items, room, most):
    kind = name[:-1].upper()
    if type(items) is not list:
        raise RoomModeError(f'{name}: must be a list')
    if not 1 <= len(items) <= most:
        raise RoomModeError(f'{name}: must have 1 to {most} entries, not {len(items)}', f'{kind}_COUNT_INVALID')
    places = []
    for index, item in enumerate(items):
        where = f'{name}[{index}]'
        _fields(where, item, ('x', 'y', 'z'), ('label',))
        place = {axis: _number(f'{where}.{axis}', item[axis], 0.0, size, f'{kind}_OUTSIDE_ROOM')
                 for axis, size in zip('xyz', room)}
        place['label'] = _label(f'{where}.label', item.get('label', f'{name[:-1]} {index + 1}'))
        places.append(place)
    return places


def _eq(items):
    if type(items) is not list or len(items) > MAX_EQ:
        raise RoomModeError(f'eq: must be a list of {MAX_EQ} filters or fewer')
    result = []
    for index, item in enumerate(items):
        name = f'eq[{index}]'
        _fields(name, item, ('type', 'freq_hz', 'q', 'gain_db'))
        if item['type'] not in EQ_TYPES:
            raise RoomModeError(f"{name}.type: must be one of {', '.join(EQ_TYPES)}")
        shelf = item['type'] in SHELF_TYPES
        result.append({
            'type': item['type'], 'freq_hz': _number(f'{name}.freq_hz', item['freq_hz'], 10.0, 20_000.0),
            'q': _number(f'{name}.q', item['q'], 0.1, MAX_SHELF_Q if shelf else 10.0,
                         'SHELF_Q_TOO_HIGH' if shelf and _number(f'{name}.q', item['q']) > MAX_SHELF_Q else 'OUT_OF_RANGE'),
            'gain_db': _gain(f'{name}.gain_db', item['gain_db'])})
    return result


def _gain(name, value):
    if _number(name, value) > MAX_GAIN_DB:
        raise RoomModeError(f'{name}: must be 0 dB or less, a boost is refused', 'POSITIVE_GAIN_REFUSED')
    return _number(name, value, MIN_GAIN_DB, MAX_GAIN_DB)


def validate_profile(profile):
    """The profile with every default filled in."""
    _fields('profile', profile, ('room', 'subs', 'seats'), (
        'label', 'temp_c', 'modal_q', 'limiter_dbfs', 'gain_db', 'eq', 'allow_null_boost_eq'))
    boost = profile.get('allow_null_boost_eq', False)
    if type(boost) is not bool:
        raise RoomModeError('allow_null_boost_eq: must be true or false')
    if boost:
        raise RoomModeError('allow_null_boost_eq: refused. ' + NULL_NOTE, 'NULL_BOOST_REFUSED')
    room = validate_room(profile['room'])
    return {
        'label': _label('label', profile.get('label', 'custom garage')), 'room': room,
        'temp_c': _number('temp_c', profile.get('temp_c', DEFAULT_TEMP_C), MIN_TEMP_C, MAX_TEMP_C,
                          'TEMPERATURE_OUT_OF_RANGE'),
        'modal_q': _number('modal_q', profile.get('modal_q', DEFAULT_MODAL_Q), 5.0, 30.0),
        'subs': _places('subs', profile['subs'], room, MAX_SUBS),
        'seats': _places('seats', profile['seats'], room, MAX_SEATS),
        'limiter_dbfs': _number('limiter_dbfs', profile.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), LIMITER_MIN_DBFS,
                                LIMITER_MAX_DBFS, 'LIMITER_OUT_OF_RANGE'),
        'gain_db': _gain('gain_db', profile.get('gain_db', 0.0)), 'eq': _eq(profile.get('eq', []))}


# ---- modes ---------------------------------------------------------------------------------------
def speed_of_sound(temp_c=DEFAULT_TEMP_C):
    return 331.3 + 0.606 * _number('temp_c', temp_c, MIN_TEMP_C, MAX_TEMP_C, 'TEMPERATURE_OUT_OF_RANGE')


def classify(index):
    """axial, tangential or oblique, for one, two or three nonzero indices."""
    return ('pressure_zone', 'axial', 'tangential', 'oblique')[sum(1 for n in index if n)]


def room_modes(room, temp_c=DEFAULT_TEMP_C):
    """Every mode up to 300 Hz, from the lowest. ``room`` is (length, width, height) in metres."""
    half = speed_of_sound(temp_c) / 2
    counts = [range(int(MAX_MODE_HZ * size / half) + 2) for size in room]
    modes = []
    for nx in counts[0]:
        for ny in counts[1]:
            for nz in counts[2]:
                freq = half * math.sqrt(sum((n / size) ** 2 for n, size in zip((nx, ny, nz), room)))
                if 0 < freq <= MAX_MODE_HZ:
                    modes.append({'index': (nx, ny, nz), 'freq_hz': freq, 'type': classify((nx, ny, nz))})
    return sorted(modes, key=lambda mode: (round(mode['freq_hz'], 9), mode['index']))


def find_clusters(modes, width_hz=CLUSTER_HZ):
    """Groups of two or more modes that lie within ``width_hz`` of the lowest one of the group.

    The groups do not overlap. If any two modes are that close, there is at least one group.
    """
    groups = []
    for mode in modes:
        if groups and mode['freq_hz'] - groups[-1][0]['freq_hz'] <= width_hz + 1e-9:
            groups[-1].append(mode)
        else:
            groups.append([mode])
    return [{'low_hz': _tidy(group[0]['freq_hz']), 'high_hz': _tidy(group[-1]['freq_hz']),
             'modes': [_name(mode['index']) for mode in group],
             'axial_modes': sum(mode['type'] == 'axial' for mode in group)} for group in groups if len(group) > 1]


def mode_shape(index, place, room):
    """The relative pressure of a mode at a place, from -1 to 1, and exactly 0 in a node."""
    value = math.prod(math.cos(n * math.pi * place[axis] / size) for n, axis, size in zip(index, 'xyz', room))
    return 0.0 if abs(value) < 1e-12 else value


# ---- response and metrics ------------------------------------------------------------------------
class _Room:
    """The modes and resonance terms of a room, which every placement shares."""

    def __init__(self, room, temp_c, modal_q):
        self.room, self.modes = room, room_modes(room, temp_c)
        indexes = [((0, 0, 0), 0.0)] + [(mode['index'], mode['freq_hz']) for mode in self.modes]
        self.indexes = [index for index, _ in indexes]
        self.weights = [2 ** sum(1 for n in index if n) for index in self.indexes]
        self.terms = [[1 / complex(fn * fn - f * f, f * fn / modal_q) for _, fn in indexes] for f in FREQUENCIES_HZ]

    def drive(self, subs):
        """What the subs give to each mode, added in phase."""
        return [weight * math.fsum(mode_shape(index, sub, self.room) for sub in subs)
                for index, weight in zip(self.indexes, self.weights)]

    def levels(self, subs, seats):
        """The level in dB of each seat at each of FREQUENCIES_HZ. The reference is arbitrary."""
        drive, result = self.drive(subs), []
        for seat in seats:
            pairs = [value * mode_shape(index, seat, self.room) for index, value in zip(self.indexes, drive)]
            result.append([20 * math.log10(max(abs(sum(map(mul, pairs, row))), 1e-15)) for row in self.terms])
        return result


def seat_metrics(levels):
    """The metrics of one seat."""
    low = min(levels)
    return {'std_db': statistics.pstdev(levels), 'peak_to_dip_db': max(levels) - low,
            'worst_null_db': low - statistics.median(levels), 'worst_null_hz': FREQUENCIES_HZ[levels.index(low)]}


def combined_metrics(per_seat, curves):
    """The metrics of all seats together, and the score."""
    result = {'std_db': statistics.fmean(item['std_db'] for item in per_seat),
              'peak_to_dip_db': max(item['peak_to_dip_db'] for item in per_seat),
              'worst_null_db': min(item['worst_null_db'] for item in per_seat),
              'seat_spread_db': statistics.fmean(max(row) - min(row) for row in zip(*curves))}
    result['score'] = (result['std_db'] + SPREAD_WEIGHT * result['seat_spread_db']
                       + NULL_WEIGHT * abs(result['worst_null_db']))
    return result


def candidate_placements(room):
    """The places that are compared, by name. Subs stand on the floor, 0.3 m from the wall to the centre."""
    length, width, height = room
    dx, dy = min(WALL_OFFSET_M, length / 4), min(WALL_OFFSET_M, width / 4)
    z = min(SUB_HEIGHT_M, height / 4)
    return {name: [_at(x, y, z) for x, y in places] for name, places in {
        'front_corner': [(dx, dy)], 'front_wall_quarter': [(dx, width / 4)], 'front_wall_midpoint': [(dx, width / 2)],
        'side_wall_midpoint': [(length / 2, dy)],
        'opposing_midpoints_dual': [(dx, width / 2), (length - dx, width / 2)],
        'diagonal_corners_dual': [(dx, dy), (length - dx, width - dy)]}.items()}


def _evaluate(acoustics, subs, seats):
    curves = acoustics.levels(subs, seats)
    per_seat = [seat_metrics(levels) for levels in curves]
    return curves, per_seat, combined_metrics(per_seat, curves)


def _rank(acoustics, seats):
    rows = [{'name': name, 'sub_count': len(subs), **_tidy(_evaluate(acoustics, subs, seats)[2]), 'subs': _tidy(subs)}
            for name, subs in candidate_placements(acoustics.room).items()]
    rows.sort(key=lambda row: (row['score'], row['name']))
    return [{'rank': index, **row} for index, row in enumerate(rows, 1)]


# ---- EQ ------------------------------------------------------------------------------------------
def _eq_curve(items):
    """The gain in dB of the filters at each of FREQUENCIES_HZ."""
    if not items:
        return [0.0] * len(FREQUENCIES_HZ)
    report = analyze_chain_response(_config(items, 0.0, DEFAULT_LIMITER_DBFS), frequencies_hz=list(FREQUENCIES_HZ))
    return report['channels'][0]['magnitude_db']


def _cut_q(curve, peak):
    """Q of the part around a peak that is above half of its height."""
    low = high = peak
    while low > 0 and curve[low - 1] > curve[peak] / 2:
        low -= 1
    while high < len(curve) - 1 and curve[high + 1] > curve[peak] / 2:
        high += 1
    width = (high - low + 1) * STEP_HZ
    return round(min(max(FREQUENCIES_HZ[peak] / width, CUT_Q[0]), CUT_Q[1]), 2)


def find_cuts(curves, modes, eq=()):
    """Up to three cuts at the highest peaks that every seat has.

    The height at a frequency is that of the seat with the least above its own median, so no cut is centred where another
    seat has a null. After each cut the rest is examined again, 1/6 octave or more from the cuts before.
    """
    medians = [statistics.median(levels) for levels in curves]
    common = [min(level - median for level, median in zip(row, medians)) for row in zip(*curves)]
    rest, cuts = [level + gain for level, gain in zip(common, _eq_curve(eq))], []
    while len(cuts) < MAX_CUTS:
        peaks = [index for index in range(1, len(rest) - 1)
                 if rest[index] >= MIN_PEAK_DB and rest[index - 1] < rest[index] >= rest[index + 1]
                 and all(max(FREQUENCIES_HZ[index] / cut['freq_hz'], cut['freq_hz'] / FREQUENCIES_HZ[index])
                         >= CUT_SPACING for cut in cuts)]
        if not peaks:
            break
        peak = max(peaks, key=lambda index: (rest[index], -index))
        freq = FREQUENCIES_HZ[peak]
        near = min(modes, key=lambda mode: abs(mode['freq_hz'] - freq), default=None)
        cut = {'type': 'Peaking', 'freq_hz': freq, 'q': _cut_q(rest, peak),
               'gain_db': -round(min(rest[peak], MAX_CUT_DB), 1)}
        rest = [level + gain for level, gain in zip(rest, _eq_curve([cut]))]
        cuts.append({**cut, 'nearest_mode': _name(near['index']) if near else None})
    return cuts


def _config(eq, gain_db, limiter_dbfs):
    filters = {}
    if gain_db < 0:
        filters['output_trim'] = {'type': 'Gain', 'parameters': {
            'gain': _gain('gain_db', gain_db), 'inverted': False, 'mute': False}}
    for index, item in enumerate(eq, 1):
        filters[f'mode_cut_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': _gain('gain_db', item['gain_db'])}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _number('limiter_dbfs', limiter_dbfs, LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'LIMITER_OUT_OF_RANGE'),
        'soft_clip': True}}
    return {'devices': {
        'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def _scalar(value):
    # A JSON string is a YAML string as well. Some YAML readers take 1e-05 for a text, so no exponent is written.
    if isinstance(value, (str, bool)):
        return json.dumps(value)
    if not math.isfinite(value):
        raise RoomModeError('yaml: a number must be finite', 'NON_FINITE_NUMBER')
    return format(Decimal(repr(value)), 'f')


def to_yaml(value, indent=0):
    """Block YAML of dicts, lists, texts, bools and numbers, in the order given."""
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) or isinstance(item, list) and any(isinstance(part, dict) for part in item):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 2)]
            elif isinstance(item, list):
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        lines += [f'{pad}- {to_yaml(item, indent + 2).lstrip()}' for item in value]
    return '\n'.join(lines)


# ---- reports -------------------------------------------------------------------------------------
def _name(index):
    return ','.join(map(str, index))


def _tidy(value):
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tidy(item) for item in value]
    return round(value, 3) + 0.0 if isinstance(value, float) else value


def _warnings(day, clusters, per_seat):
    found = []
    if clusters:
        paired = [item for item in clusters if item['axial_modes'] > 1 and item['low_hz'] <= BAND_HZ[1]]
        text = f'{len(clusters)} groups of modes lie within {CLUSTER_HZ:g} Hz up to {MAX_MODE_HZ:g} Hz'
        if paired:
            text += ('; axial modes coincide near ' + ', '.join(f"{item['low_hz']:.1f}" for item in paired)
                     + ' Hz, where the boom is strongest')
        found.append({'code': DEGENERATE, 'message': text + '.'})
    for seat, metrics in zip(day['seats'], per_seat):
        axes = [name for name, axis, size in zip(('length', 'width'), 'xy', day['room'])
                if abs(seat[axis] - size / 2) <= MIDPOINT_SHARE * size]
        if axes:
            found.append({'code': MIDPOINT, 'message': f"{seat['label']}: in or near the middle of the {' and the '.join(axes)}, "
                                                       'where the odd axial modes have their node.'})
        if metrics['worst_null_db'] <= SEVERE_NULL_DB:
            found.append({'code': DEEP_NULL, 'message': f"{seat['label']}: {metrics['worst_null_db']:.1f} dB at "
                                                        f"{metrics['worst_null_hz']:g} Hz. EQ cannot fix it."})
    return found


def _advice(ranking, current):
    best = ranking[0]
    if best['score'] >= current['score']:
        text = (f"Keep the subs where they are: score {current['score']:.2f}, and the best standard placement, "
                f"{best['name']}, has {best['score']:.2f}.")
        keep = True
    else:
        text = (f"Use {best['name']}: score {current['score']:.2f} -> {best['score']:.2f}, worst null "
                f"{current['worst_null_db']:.1f} -> {best['worst_null_db']:.1f} dB.")
        keep = False
    if (current if keep else best)['worst_null_db'] <= SEVERE_NULL_DB:
        text += ' A deep null remains, so try another seat as well.'
    return keep, text


def analyze(profile):
    """Modes, metrics, ranked placements and cuts for a garage."""
    day = validate_profile(profile)
    acoustics = _Room(day['room'], day['temp_c'], day['modal_q'])
    modes, clusters = acoustics.modes, find_clusters(acoustics.modes)
    curves, per_seat, current = _evaluate(acoustics, day['subs'], day['seats'])
    current, ranking = _tidy(current), _rank(acoustics, day['seats'])
    cuts = find_cuts(curves, modes, day['eq'])
    gains = _eq_curve([*day['eq'], *cuts])
    after = statistics.fmean(statistics.pstdev(map(sum, zip(levels, gains))) for levels in curves)
    keep, text = _advice(ranking, current)
    counts = {kind: sum(mode['type'] == kind for mode in modes) for kind in ('axial', 'tangential', 'oblique')}
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'label': day['label'],
        'room': {**_room(*day['room']), 'volume_m3': _tidy(math.prod(day['room']))},
        'temp_c': day['temp_c'], 'speed_of_sound': _tidy(speed_of_sound(day['temp_c'])), 'modal_q': day['modal_q'],
        'mode_counts': {**counts, 'total': len(modes)}, 'modes_listed_to_hz': BAND_HZ[1],
        'modes': [{'index': list(mode['index']), 'freq_hz': _tidy(mode['freq_hz']), 'type': mode['type']}
                  for mode in modes if mode['freq_hz'] <= BAND_HZ[1]],
        'degenerate_clusters': clusters, 'warnings': _warnings(day, clusters, per_seat), 'subs': day['subs'],
        'seats': [{**seat, **_tidy(metrics)} for seat, metrics in zip(day['seats'], per_seat)],
        **current, 'placement_ranking': ranking, 'recommended_placement': ranking[0]['name'], 'keep_current': keep,
        'recommendation': text, 'user_eq': day['eq'], 'eq_cuts': cuts, 'std_db_after_eq': _tidy(after),
        'gain_db': day['gain_db'], 'limiter_dbfs': day['limiter_dbfs'], 'null_note': NULL_NOTE, 'note': SAFETY_NOTE}


def dsp_config(profile):
    """The report of ``analyze`` with a linted configuration for the subs where they are now, as dict and as YAML."""
    report = analyze(profile)
    config = _config([*report['user_eq'], *report['eq_cuts']], report['gain_db'], report['limiter_dbfs'])
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        reason = [*lint['violations'], *lint['warnings']][:1]
        raise RoomModeError(f'dsp: the configuration is not safe: {ascii(reason)[:300]}', 'UNSAFE_CONFIG')
    text = '\n'.join(['# Cut-only modal EQ by garage_audio.room_mode_placement_engine. Nulls are not boosted.',
                      '# For the subs where they are now: place them first, then run this again.',
                      '# Replace the device placeholders. Start with the volume down.', '---', to_yaml(config), ''])
    return {**report, 'lint': {'verdict': lint['verdict'], 'violations': 0, 'warnings': 0}, 'config': config,
            'yaml': text}


def get_preset(name):
    """A copy of the profile of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise RoomModeError(f"preset: unknown preset {ascii(name)[:80]}; use one of {', '.join(PRESETS)}",
                            'UNKNOWN_PRESET')
    return copy.deepcopy(PRESETS[name])


# ---- command line --------------------------------------------------------------------------------
def _read_input(path):
    def pairs(items):
        if len(dict(items)) != len(items):
            raise RoomModeError('input: a name is there twice in one object')
        return dict(items)
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError, AttributeError) as error:
        reason = getattr(error, 'strerror', None) or 'not readable'
        raise RoomModeError(f'input: cannot be read ({reason})', 'INPUT_UNREADABLE') from None
    if len(data) > MAX_INPUT_BYTES:
        raise RoomModeError(f'input: must be {MAX_INPUT_BYTES} bytes or less')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs)
    except RoomModeError:
        raise
    except (ValueError, RecursionError):
        raise RoomModeError('input: is not valid JSON in UTF-8') from None


def _text(report):
    room, counts = report['room'], report['mode_counts']
    lines = [f"{report['label']}: {room['length_m']:g} x {room['width_m']:g} x {room['height_m']:g} m, "
             f"{report['temp_c']:g} C, c = {report['speed_of_sound']:.1f} m/s",
             f"Modes up to {MAX_MODE_HZ:g} Hz: {counts['axial']} axial, {counts['tangential']} tangential, "
             f"{counts['oblique']} oblique", '', f"{'seat':<26}{'std':>7}{'peak-dip':>10}{'null':>8}{'at Hz':>8}"]
    lines += [f"{seat['label']:<26}{seat['std_db']:>7.2f}{seat['peak_to_dip_db']:>10.1f}{seat['worst_null_db']:>8.1f}"
              f"{seat['worst_null_hz']:>8g}" for seat in report['seats']]
    lines += ['', f"{'placement':<26}{'std':>7}{'peak-dip':>10}{'null':>8}{'spread':>8}{'score':>8}"]
    lines += [f"{name:<26}{row['std_db']:>7.2f}{row['peak_to_dip_db']:>10.1f}{row['worst_null_db']:>8.1f}"
              f"{row['seat_spread_db']:>8.2f}{row['score']:>8.2f}" for name, row in (
                  ('(now)', report), *((f"{row['rank']} {row['name']}", row) for row in report['placement_ranking']))]
    lines += ['', *(f"{item['code']}: {item['message']}" for item in report['warnings']),
              f"Recommendation: {report['recommendation']}",
              'Cuts for the subs where they are now: ' + (', '.join(
                  f"{cut['gain_db']:g} dB at {cut['freq_hz']:g} Hz (Q {cut['q']:g})" for cut in report['eq_cuts']) or 'none'),
              report['null_note'], report['note']]
    return '\n'.join(lines)


def _silence(stream):
    """Send what is left in a broken stream to nowhere, so that the flush at the end of the interpreter is silent."""
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, stream.fileno())
    os.close(sink)


def _emit(text):
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    try:
        print(text.encode(encoding, 'backslashreplace').decode(encoding), flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped
        _silence(sys.stdout)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        print(f"error: INVALID_ARGUMENT: {' '.join(message.split())}", file=sys.stderr)
        self.exit(2)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.room_mode_placement_engine', allow_abbrev=False,
                     description='Room modes, and where to put subs and seats before any EQ. Read-only.',
                     epilog='Exit codes: 0 done, also with warnings; 2 refused or invalid.')
    what = parser.add_mutually_exclusive_group()
    what.add_argument('--preset', metavar='NAME', help=f'a built-in garage; default {DEFAULT_PRESET}')
    what.add_argument('--input', metavar='FILE', help='a garage as JSON, or - for stdin')
    what.add_argument('--list-presets', action='store_true', help='print the names of the built-in garages')
    how = parser.add_mutually_exclusive_group()
    how.add_argument('--json', action='store_true', help='print one JSON object')
    how.add_argument('--emit-yaml', action='store_true', help='print a cut-only CamillaDSP configuration')
    return parser


def main(argv=None):
    """Run the command. 0 is done, also with warnings, and 2 refused or invalid."""
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            _emit(json.dumps({'presets': list(PRESETS)}, indent=2) if options.json else '\n'.join(PRESETS))
            return 0
        if options.input is not None:
            name, profile = None, _read_input(options.input)
        else:
            name = DEFAULT_PRESET if options.preset is None else options.preset
            profile = get_preset(name)
        if options.emit_yaml:
            _emit(dsp_config(profile)['yaml'].rstrip('\n'))
        else:
            report = {'preset': name, **analyze(profile)}
            _emit(json.dumps(report, indent=2, allow_nan=False) if options.json else _text(report))
        return 0
    except RoomModeError as error:
        if options.json:
            _emit(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.code}: {error.message}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
