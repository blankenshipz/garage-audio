"""Where the sound of aimed speakers goes in a garage: off-axis loss, reverberation and overlap (stdlib only).

``evaluate_coverage`` judges 1 to 8 speakers for 1 to 12 named work zones, ``build_coverage_map`` the whole floor on a
grid, and ``audit_coverage_plan`` checks a proposed plan with its claims and never raises.

Coordinates are metres from one floor corner: x along the length, y along the width, z up. ``azimuth_deg`` 0 looks
along x and 90 along y; ``elevation_deg`` is above the horizontal, so a speaker tilted down has a negative one.
Levels are relative: 0 dB is what a speaker without a cut gives at 1 m on its axis.

The models, all at the centre of an octave band:

* piston: ``20 log10 |2 J1(ka sin t) / (ka sin t)|``, for the woofer below the crossover and the tweeter from it up.
  That holds in front of the baffle. Behind it, up to 20 dB more is taken off for the shadow of the box.
* waveguide and horn: -6 dB at half the nominal angle, growing with the square of the angle, horizontal and vertical
  added. Below ``pattern_control_hz`` the pattern gets wider in proportion to the wavelength.
* room: Sabine, ``R = S a / (1 - a)``, critical distance ``0.141 sqrt(Q R)`` and direct to reverberant
  ``10 log10(Q R / (16 pi d^2))``, with the Q towards the listener.

Not covered: reflections one by one, things in the way, bass below 250 Hz, noise, and the absorption of air. A single
frequency shows sharper notches than music does. The speakers are taken to play the same signal, which is the worst
case for comb filtering. These are estimates to aim speakers by; listen and measure afterwards.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import json
import math
import statistics
import sys

from .room_acoustics import SPEED_OF_SOUND_MPS
from .room_decay import OCTAVE_BANDS_HZ, SABINE, SURFACES
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
BANDS_HZ = (250, 500, 1000, 2000, 4000, 8000)
SPEECH_BANDS_HZ = (500, 1000, 2000, 4000)   # single numbers are means over these
HF_BAND_HZ = 4000

SPEAKER_TYPES = ('piston', 'waveguide', 'horn')
SURFACE_CLASSES = tuple(SURFACES)
DEFAULT_SURFACE = 'concrete'

# Limits of the input values.
MAX_SPEAKERS, MAX_ZONES, MAX_NAME = 8, 12, 64
SIDE_M, HEIGHT_M, RT60_S = (1.0, 50.0), (1.8, 12.0), (0.1, 15.0)
POSITION_M, EAR_HEIGHT_M = (0.0, 50.0), (0.2, 3.0)
AZIMUTH_DEG, ELEVATION_DEG = (-180.0, 180.0), (-90.0, 90.0)
WOOFER_MM, TWEETER_MM, CROSSOVER_HZ = (50.0, 500.0), (10.0, 200.0), (300.0, 8000.0)
DISPERSION_DEG, DI_DB, Q_FACTOR = (10.0, 180.0), (0.0, 25.0), (1.0, 316.0)
PATTERN_CONTROL_HZ = (250.0, 8000.0)
LEVEL_DB, DELAY_MS = (-40.0, 0.0), (0.0, 50.0)      # a speaker can be turned down here, never up
GRID_CELLS, DEFAULT_GRID = (2, 20), 10
DEFAULT_LISTENER_M = 1.2
DEFAULT_PATTERN_CONTROL_HZ = 1000.0
EQ_FREQ_HZ, EQ_GAIN_DB, EQ_Q, MAX_EQ = (20.0, 20_000.0), (-40.0, 40.0), (0.1, 20.0), 32
MAX_REASONS, MAX_REASON = 8, 1200
MAX_INPUT_BYTES = 1024 * 1024
MAX_VALUES, MAX_NESTING, MAX_TEXT = 20_000, 12, 512 * 1024      # of a payload, with its claims

MIN_SEPARATION_M = 0.1                      # nearer than this, two positions are the same place
MAP_MIN_DISTANCE_M = 0.3                    # a cell is never counted as nearer to a speaker
MAX_ABSORPTION = 0.95                       # an RT60 that needs more is not possible in the room
FLOOR_DB = -30.0                            # reflections fill the nulls of a pattern
EDGE_DB = -6.0
SHADOW_DB, SHADOW_FULL_HZ = -20.0, 2000.0   # straight behind a box, and from where it is complete
CRITICAL_DISTANCE = 0.141

# Judgements. A value exactly on a limit is still on the better side, except where two arrivals interfere.
HF_WARN_DB, HF_FAIL_DB = -6.0, -12.0
COMB_MS, COMB_LEVEL_DB, SEVERE_LEVEL_DB = (1.0, 35.0), 10.0, 3.0
PRECEDENCE_MS, FILL_OFFSET_MS = (5.0, 20.0), 10.0
EARLY_MS = 50.0
INTELLIGIBILITY = (('high', 2.0), ('moderate', -2.0), ('reverberant', -7.0), ('poor', -math.inf))  # lowest C50 in dB
CEILING_CLEARANCE_M, FLOOR_WARN_M, FLOOR_FAIL_M = 0.10, 0.45, 0.15
HEAD_CLEARANCE_M, BODY_RADIUS_M = 2.1, 0.3
OVERHEAD_M = 1.8
AIM_TOLERANCE_DEG, AIM_GAIN_DEG = 15.0, 5.0
SPOT_DB, MAX_SPREAD_DB = 6.0, 12.0
MAX_DELAY_STEPS, MAX_DELAY_CANDIDATES = 3, 64
MAX_RECOMMENDED_GAIN_DB = 0.0
CLAIM_TOLERANCE = 0.0011                    # results have three digits
TOLERANCE = 1e-9

ROOM_FIELDS = ('length_m', 'width_m', 'height_m', 'rt60_s', 'surface_class')
_PLACE_FIELDS = ('name', 'type', 'x_m', 'y_m', 'z_m', 'azimuth_deg', 'elevation_deg', 'level_db', 'delay_ms')
_PISTON_FIELDS = ('woofer_diameter_mm', 'tweeter_diameter_mm', 'crossover_hz')
_HORN_FIELDS = ('horizontal_deg', 'vertical_deg', 'di_db', 'q', 'pattern_control_hz')
SPEAKER_FIELDS = (*_PLACE_FIELDS, *_PISTON_FIELDS, *_HORN_FIELDS)
ZONE_FIELDS = ('name', 'x_m', 'y_m', 'ear_height_m', 'primary')
EVALUATE_FIELDS = ('room', 'speakers', 'zones')
MAP_FIELDS = ('room', 'speakers', 'zones', 'grid_x', 'grid_y', 'listener_height_m')
ADJUSTMENT_FIELDS = ('speaker', 'toe_in_delta_deg', 'downward_tilt_delta_deg', 'mounting_height_m', 'delay_fill_ms',
                     'reasons')
EQ_FIELDS = ('speaker', 'freq_hz', 'gain_db', 'q')
_MARKS = ('schema_version', 'applied', 'live_sound_changed')
PLAN_FIELDS = (*EVALUATE_FIELDS, 'adjustments', 'eq', 'claimed')
REPORT_FIELDS = (*_MARKS, 'ok', 'verdict', 'inputs', 'room', 'speakers', 'zones', 'adjustments', 'projected',
                 'max_recommended_gain_db', 'checks', 'violations', 'warnings', 'recommendations')
EVALUATE_CHECKS = ('mounting', 'room_acoustics', 'hf_coverage', 'interference', 'intelligibility')
CHECKS = ('structure', 'claims', 'eq_cut_only', *EVALUATE_CHECKS)

SAFETY_RULE = ('Read-only: nothing was changed and no sound was played. Aim, move or delay speakers; never boost to '
               'fill a gap, and leave every limiter on.')
# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class CoverageAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a CoverageAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise CoverageAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise CoverageAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise CoverageAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _name(value, field, limit=MAX_NAME):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise CoverageAdvisorError(f'{field}: must be printable text of at most {limit} characters')
    return value.strip()


def _object(value, field, allowed, required=()):
    """The given values of a dict. None stands for a value that is not given; an unknown name is refused."""
    if not isinstance(value, dict):
        raise CoverageAdvisorError(f'{field}: must be an object')
    if any(not isinstance(key, str) or key not in allowed for key in value):
        raise CoverageAdvisorError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}")
    given = {key: item for key, item in value.items() if item is not None}
    for name in required:
        if name not in given:
            raise CoverageAdvisorError(f'{field}: {name} is missing', 'missing_parameter')
    return given


def _entries(value, field, limits):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        raise CoverageAdvisorError(f'{field}: must be a list of {limits[0]} to {limits[1]} entries')
    return value


def _check_size(payload):
    """Refuse a payload that is too large, too deep, or holds something that is not plain, finite JSON."""
    left, text, waiting = MAX_VALUES, 0, [(payload, 0)]
    while waiting:
        value, depth = waiting.pop()
        left -= 1
        if isinstance(value, str):
            text += len(value)
        elif isinstance(value, (dict, list, tuple)):
            if len(value) > left or depth >= MAX_NESTING:
                left = -1
            elif isinstance(value, dict):
                text += sum(len(key) for key in value if isinstance(key, str))
                waiting += ((item, depth + 1) for item in value.values())
            else:
                waiting += ((item, depth + 1) for item in value)
        elif type(value) is float and not math.isfinite(value):
            raise CoverageAdvisorError('the payload: has a number that is not finite')
        elif value is not None and type(value) not in (bool, int, float):
            raise CoverageAdvisorError('the payload: has a value that is not JSON')
        if left < 0 or text > MAX_TEXT:
            raise CoverageAdvisorError('the payload: is too large or nested too deeply')


def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


def _room(value):
    given = _object(value, 'room', ROOM_FIELDS, ('length_m', 'width_m', 'height_m'))
    room = {'length_m': _number(given['length_m'], 'room.length_m', SIDE_M, ' m'),
            'width_m': _number(given['width_m'], 'room.width_m', SIDE_M, ' m'),
            'height_m': _number(given['height_m'], 'room.height_m', HEIGHT_M, ' m'),
            'rt60_s': None, 'surface_class': None}
    if 'rt60_s' in given and 'surface_class' in given:
        raise CoverageAdvisorError('room: give either rt60_s or surface_class')
    if 'rt60_s' in given:
        room['rt60_s'] = _number(given['rt60_s'], 'room.rt60_s', RT60_S, ' s')
    if 'surface_class' in given:
        room['surface_class'] = _choice(given['surface_class'], 'room.surface_class', SURFACE_CLASSES)
    return room


def _inside(item, field, room, height):
    for name, limit in (('x_m', room['length_m']), ('y_m', room['width_m'])):
        if item[name] > limit:
            raise CoverageAdvisorError(f'{field}.{name}: is outside the room, which ends at {limit:g} m')
    if not 0 < item[height] < room['height_m']:
        raise CoverageAdvisorError(f"{field}.{height}: must be above the floor and below the ceiling at "
                                   f"{room['height_m']:g} m")


def _speaker(value, field, room):
    given = _object(value, field, SPEAKER_FIELDS, _PLACE_FIELDS[:7])
    kind = _choice(given['type'], f'{field}.type', SPEAKER_TYPES)
    own, other = (_PISTON_FIELDS, _HORN_FIELDS) if kind == 'piston' else (_HORN_FIELDS, _PISTON_FIELDS)
    wrong = [name for name in other if name in given]
    if wrong:
        raise CoverageAdvisorError(f"{field}: {', '.join(wrong)} does not belong to the type {kind}")
    for name in own if kind == 'piston' else own[:2]:
        if name not in given:
            raise CoverageAdvisorError(f'{field}: {name} is missing', 'missing_parameter')
    item = {'name': _name(given['name'], f'{field}.name'), 'type': kind,
            **{name: _number(given[name], f'{field}.{name}', POSITION_M, ' m') for name in ('x_m', 'y_m', 'z_m')},
            'azimuth_deg': _number(given['azimuth_deg'], f'{field}.azimuth_deg', AZIMUTH_DEG),
            'elevation_deg': _number(given['elevation_deg'], f'{field}.elevation_deg', ELEVATION_DEG),
            'level_db': _number(given.get('level_db', 0.0), f'{field}.level_db', LEVEL_DB, ' dB; a boost is refused'),
            'delay_ms': _number(given.get('delay_ms', 0.0), f'{field}.delay_ms', DELAY_MS, ' ms')}
    _inside(item, field, room, 'z_m')
    if kind == 'piston':
        for name, limits, unit in zip(_PISTON_FIELDS, (WOOFER_MM, TWEETER_MM, CROSSOVER_HZ), (' mm', ' mm', ' Hz')):
            item[name] = _number(given[name], f'{field}.{name}', limits, unit)
        if item['tweeter_diameter_mm'] >= item['woofer_diameter_mm']:
            raise CoverageAdvisorError(f'{field}: the tweeter must be smaller than the woofer')
        return item
    if ('di_db' in given) == ('q' in given):
        raise CoverageAdvisorError(f'{field}: give either di_db or q')
    for name in ('horizontal_deg', 'vertical_deg'):
        item[name] = _number(given[name], f'{field}.{name}', DISPERSION_DEG)
    name, limits = ('di_db', DI_DB) if 'di_db' in given else ('q', Q_FACTOR)
    item[name] = _number(given[name], f'{field}.{name}', limits)
    item['pattern_control_hz'] = _number(given.get('pattern_control_hz', DEFAULT_PATTERN_CONTROL_HZ),
                                         f'{field}.pattern_control_hz', PATTERN_CONTROL_HZ, ' Hz')
    return item


def _zone(value, field, room):
    given = _object(value, field, ZONE_FIELDS, ZONE_FIELDS[:4])
    item = {'name': _name(given['name'], f'{field}.name'),
            **{name: _number(given[name], f'{field}.{name}', POSITION_M, ' m') for name in ('x_m', 'y_m')},
            'ear_height_m': _number(given['ear_height_m'], f'{field}.ear_height_m', EAR_HEIGHT_M, ' m'),
            'primary': given.get('primary')}
    if item['primary'] not in (None, True, False) or type(item['primary']) in (int, float):
        raise CoverageAdvisorError(f'{field}.primary: must be true or false')
    _inside(item, field, room, 'ear_height_m')
    return item


def _place(item):
    return item['x_m'], item['y_m'], item['z_m'] if 'z_m' in item else item['ear_height_m']


def _layout(room, speakers, zones):
    """The checked (room, speakers, zones); ``zones`` can be None."""
    room = _room(room)
    speakers = [_speaker(value, f'speakers[{index}]', room)
                for index, value in enumerate(_entries(speakers, 'speakers', (1, MAX_SPEAKERS)))]
    zones = [] if zones is None else [_zone(value, f'zones[{index}]', room)
                                      for index, value in enumerate(_entries(zones, 'zones', (1, MAX_ZONES)))]
    for field, items in (('speakers', speakers), ('zones', zones)):
        if len({item['name'] for item in items}) != len(items):
            raise CoverageAdvisorError(f'{field}: every name must be different')
    items = [*speakers, *zones]
    for index, first in enumerate(items):
        for second in items[index + 1:]:
            if math.dist(_place(first), _place(second)) < MIN_SEPARATION_M:
                raise CoverageAdvisorError(f"{first['name']} and {second['name']}: are at the same place, less than "
                                           f'{MIN_SEPARATION_M:g} m apart')
    return room, speakers, zones


# ---- acoustics -----------------------------------------------------------------------------------
def _j1(x):
    """The Bessel function J1 for x >= 0: its power series, and from 12 up the asymptotic one of Hankel."""
    if x < 12:
        term = total = x / 2
        square, index = x * x / 4, 1
        while abs(term) > 1e-17:
            term *= -square / (index * (index + 1))
            total += term
            index += 1
        return total
    term, parts = 1.0, [1.0, 0.0]
    for index in range(1, 11):
        term *= (4 - (2 * index - 1) ** 2) / (index * 8 * x)
        parts[index % 2] += term * (-1) ** (index // 2)
    phase = x - 0.75 * math.pi
    return math.sqrt(2 / (math.pi * x)) * (parts[0] * math.cos(phase) - parts[1] * math.sin(phase))


def _ka(speaker, frequency):
    """(wavenumber times radius, name of the driver) of a piston speaker."""
    source = 'woofer' if frequency < speaker['crossover_hz'] else 'tweeter'
    return math.pi * frequency * speaker[f'{source}_diameter_mm'] / 1000 / SPEED_OF_SOUND_MPS, source


def _axis_q(speaker, frequency):
    """The directivity factor on the axis; for a piston that of one in a large baffle, which is at least 2."""
    if speaker['type'] == 'piston':
        ka = _ka(speaker, frequency)[0]
        return ka * ka / (1 - _j1(2 * ka) / ka)
    q = speaker['q'] if 'q' in speaker else 10 ** (speaker['di_db'] / 10)
    return max(q * min(frequency / speaker['pattern_control_hz'], 1.0) ** 2, 1.0)


def _off_axis_db(speaker, frequency, angles):
    """The level at (horizontal, vertical, total) degrees off the axis, relative to the axis: 0 or less."""
    horizontal, vertical, total = angles
    if speaker['type'] == 'piston':
        x = _ka(speaker, frequency)[0] * math.sin(math.radians(min(total, 90.0)))
        ratio = abs(2 * _j1(x) / x) if x > 1e-6 else 1.0
        level = 20 * math.log10(ratio) if ratio > 1e-6 else FLOOR_DB
        if total > 90:
            level += SHADOW_DB * -math.cos(math.radians(total)) * min(frequency / SHADOW_FULL_HZ, 1.0)
    else:
        wider = max(speaker['pattern_control_hz'] / frequency, 1.0)
        level = EDGE_DB * ((2 * horizontal / (speaker['horizontal_deg'] * wider)) ** 2
                           + (2 * vertical / (speaker['vertical_deg'] * wider)) ** 2)
    return min(max(level, FLOOR_DB), 0.0)


def _angles(speaker, point):
    """(horizontal, vertical, total) degrees of a point off the axis; to the left and upwards are positive."""
    azimuth, elevation = math.radians(speaker['azimuth_deg']), math.radians(speaker['elevation_deg'])
    dx, dy, dz = (b - a for a, b in zip(_place(speaker), point))
    ahead = dx * math.cos(azimuth) + dy * math.sin(azimuth)
    left = dy * math.cos(azimuth) - dx * math.sin(azimuth)
    front = ahead * math.cos(elevation) + dz * math.sin(elevation)
    up = dz * math.cos(elevation) - ahead * math.sin(elevation)
    return (math.degrees(math.atan2(left, front)), math.degrees(math.atan2(up, math.hypot(front, left))),
            math.degrees(math.atan2(math.hypot(left, up), front)))


def _acoustics(room):
    """The size of the room and per band its absorption, RT60 and room constant."""
    length, width, height = room['length_m'], room['width_m'], room['height_m']
    volume, floor, walls = length * width * height, length * width, 2 * (length + width) * height
    area = 2 * floor + walls
    surface = room['surface_class'] or DEFAULT_SURFACE
    rows = []
    for band in BANDS_HZ:
        if room['rt60_s'] is None:
            index = OCTAVE_BANDS_HZ.index(band)
            of_floor, of_walls, of_ceiling = (values[index] for values in SURFACES[surface])
            alpha = (floor * (of_floor + of_ceiling) + walls * of_walls) / area
        else:
            alpha = SABINE * volume / (area * room['rt60_s'])
            if alpha > MAX_ABSORPTION:
                raise CoverageAdvisorError('room.rt60_s: is too short to be possible in a room of this size; it must '
                                           f'be at least {SABINE * volume / (area * MAX_ABSORPTION):.2f} s')
        rows.append({'center_hz': band, 'mean_absorption': alpha, 'rt60_s': SABINE * volume / (area * alpha),
                     'room_constant_m2': area * alpha / (1 - alpha)})
    return {'volume_m3': volume, 'surface_area_m2': area,
            'source': 'rt60' if room['rt60_s'] is not None else 'surface_class' if room['surface_class'] else 'assumed',
            'bands': rows}


def _power(level):
    return 10 ** (level / 10)


def _level(power):
    return 10 * math.log10(power)


_SPEECH = tuple(BANDS_HZ.index(band) for band in SPEECH_BANDS_HZ)
_HF = BANDS_HZ.index(HF_BAND_HZ)


def _speech(values):
    return math.fsum(values[index] for index in _SPEECH) / len(_SPEECH)


class _Scene:
    """Speakers in a room, and what they give at a point."""

    def __init__(self, room, speakers):
        self.room, self.speakers = _acoustics(room), speakers
        self.constants = [row['room_constant_m2'] for row in self.room['bands']]
        self.axis_q = [[_axis_q(speaker, band) for band in BANDS_HZ] for speaker in speakers]
        # The part of the reverberant sound that comes later than EARLY_MS.
        self.late = [math.exp(-math.log(1e6) * EARLY_MS / 1000 / row['rt60_s']) for row in self.room['bands']]

    def path(self, index, point, nearest=0.0):
        speaker = self.speakers[index]
        distance = max(math.dist(_place(speaker), point), nearest)
        angles = _angles(speaker, point)
        off_axis = [_off_axis_db(speaker, band, angles) for band in BANDS_HZ]
        spread = -20 * math.log10(distance)
        direct = [speaker['level_db'] + spread + value for value in off_axis]
        ratio = [_level(q * _power(value) * constant / (16 * math.pi * distance ** 2))
                 for q, value, constant in zip(self.axis_q[index], off_axis, self.constants)]
        return {'speaker': speaker['name'], 'distance_m': distance, 'distance_level_db': spread,
                'arrival_ms': 1000 * distance / SPEED_OF_SOUND_MPS + speaker['delay_ms'], 'off_axis_deg': angles[2],
                'horizontal_deg': angles[0], 'vertical_deg': angles[1], 'off_axis_db': off_axis, 'direct_db': direct,
                'level_db': _level(_speech([_power(value) for value in direct])),
                'direct_to_reverberant_db': ratio}

    def point(self, point, nearest=0.0):
        """All paths to a point, and per band their sum. The powers are added, as those of different signals."""
        paths = [self.path(index, point, nearest) for index in range(len(self.speakers))]
        first = min(path['arrival_ms'] for path in paths)
        rows = []
        for band, late_share in enumerate(self.late):
            direct = [_power(path['direct_db'][band]) for path in paths]
            on_axis = math.fsum(_power(path['direct_db'][band] - path['off_axis_db'][band]) for path in paths)
            reverberant = math.fsum(power / _power(path['direct_to_reverberant_db'][band])
                                    for power, path in zip(direct, paths))
            early = math.fsum(power for power, path in zip(direct, paths) if path['arrival_ms'] <= first + EARLY_MS)
            total = math.fsum(direct)
            rows.append({'direct': total, 'reverberant': reverberant, 'off_axis_db': min(_level(total / on_axis), 0.0),
                         'ratio_db': _level(total / reverberant),
                         'c50_db': _level((early + reverberant * (1 - late_share))
                                          / (total - early + reverberant * late_share))})
        return {'paths': paths, 'bands': rows, 'direct_db': _level(_speech([row['direct'] for row in rows])),
                'spl_db': _level(_speech([row['direct'] + row['reverberant'] for row in rows])),
                'hf_drop_db': rows[_HF]['off_axis_db'], 'ratio_db': _speech([row['ratio_db'] for row in rows]),
                'c50_db': _speech([row['c50_db'] for row in rows])}


def _intelligibility(c50):
    return next(name for name, lowest in INTELLIGIBILITY if c50 >= lowest - TOLERANCE)


def _overlap(first, second):
    """What two arrivals, each (ms, level in dB, ms of delay in it), do: None, 'aligned', 'comb' or 'severe'."""
    if first[0] > second[0]:
        first, second = second, first
    gap, difference = second[0] - first[0], abs(first[1] - second[1])
    if not COMB_MS[0] - TOLERANCE <= gap <= COMB_MS[1] + TOLERANCE or difference > COMB_LEVEL_DB + TOLERANCE:
        return None
    # A fill that is nearer, and delayed so that the other speaker is heard first (Haas).
    if second[0] - second[2] < first[0] - first[2] \
            and PRECEDENCE_MS[0] - TOLERANCE <= gap <= PRECEDENCE_MS[1] + TOLERANCE:
        return 'aligned'
    return 'severe' if difference <= SEVERE_LEVEL_DB + TOLERANCE else 'comb'


# ---- judgement -----------------------------------------------------------------------------------
class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def advise(self, advice):
        if advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def verdict(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'

    def lists(self):
        return {'checks': self.checks, 'violations': self.violations, 'warnings': self.warnings,
                'recommendations': self.recommendations}


def _report(findings, **parts):
    verdict = findings.verdict()
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': verdict != 'fail',
            'verdict': verdict, **parts, **findings.lists()}


def _in_the_way(speaker, zones):
    """The first zone whose listener would hit the speaker, or None."""
    return next((zone for zone in zones if speaker['z_m'] < HEAD_CLEARANCE_M - TOLERANCE and math.dist(
        _place(speaker)[:2], _place(zone)[:2]) < BODY_RADIUS_M - TOLERANCE), None)


def _check_mounting(room, speakers, zones, findings):
    found = []
    for speaker in speakers:
        name, height = speaker['name'], speaker['z_m']
        if room['height_m'] - height < CEILING_CLEARANCE_M - TOLERANCE:
            found.append(('fail', f'{name}: is less than {CEILING_CLEARANCE_M:g} m below the ceiling.',
                          'Mount the speaker lower, so that its bracket fits and can be reached.'))
        if height < FLOOR_WARN_M - TOLERANCE:
            found.append(('fail' if height < FLOOR_FAIL_M - TOLERANCE else 'warn',
                          f'{name}: is only {height:g} m above the garage floor.',
                          f'Mount electrical equipment at least {FLOOR_WARN_M:g} m above a garage floor, away from '
                          'water, fuel vapor and tires.'))
        zone = _in_the_way(speaker, zones)
        if zone:
            found.append(('fail', f"{name}: is in the way of a person at {zone['name']}.",
                          f'Keep a speaker {BODY_RADIUS_M:g} m away from a person, or above {HEAD_CLEARANCE_M:g} m.'))
    findings.add('mounting', found, 'Every speaker has clearance to the floor, the ceiling and the zones.')
    if any(speaker['z_m'] > OVERHEAD_M for speaker in speakers):
        findings.advise('Fix a speaker above head height to the structure with a bracket rated for its weight and a '
                        'separate safety cable.')


def _check_room(scene, findings):
    findings.add('room_acoustics', [] if scene.room['source'] != 'assumed' else [(
        'warn', 'Neither an RT60 nor the surfaces are stated; bare concrete was assumed.',
        'Measure the RT60 of the room or state its surface_class.')], 'The reverberation of the room is stated.')


def _judge(room, speakers, zones):
    """(scene, points, whether each zone is primary, overlaps per zone, findings) of a checked layout."""
    scene = _Scene(room, speakers)
    points = [scene.point(_place(zone)) for zone in zones]
    # Without a zone marked as primary every zone is one: nothing is judged mildly by mistake.
    primary = [bool(zone['primary']) for zone in zones]
    if not any(primary):
        primary = [True] * len(zones)
    findings = _Findings()
    _check_mounting(room, speakers, zones, findings)
    _check_room(scene, findings)
    dull, combs, unclear, overlaps = [], [], [], []
    for zone, point, main in zip(zones, points, primary):
        name, drop = zone['name'], point['hf_drop_db']
        if drop < HF_WARN_DB - TOLERANCE:
            dull.append(('fail' if main and drop < HF_FAIL_DB - TOLERANCE else 'warn',
                         f'{name}: loses {-drop:.1f} dB at {HF_BAND_HZ} Hz because it is off the axis of the speakers.',
                         'Aim a speaker at the zone; do not boost the treble.'))
        rows = []
        for i, first in enumerate(point['paths']):
            for j in range(i + 1, len(speakers)):
                second = point['paths'][j]
                status = _overlap(*((path['arrival_ms'], path['level_db'], speaker['delay_ms'])
                                    for path, speaker in ((first, speakers[i]), (second, speakers[j]))))
                if status is None:
                    continue
                gap = abs(first['arrival_ms'] - second['arrival_ms'])
                difference = abs(first['level_db'] - second['level_db'])
                rows.append({'speakers': [first['speaker'], second['speaker']], 'status': status,
                             'arrival_difference_ms': _tidy(gap), 'level_difference_db': _tidy(difference),
                             'first_notch_hz': _tidy(500 / gap, 1)})
                if status != 'aligned':
                    combs.append(('fail' if main and status == 'severe' else 'warn',
                                  f"{name}: {first['speaker']} and {second['speaker']} arrive {gap:.1f} ms apart and "
                                  f'{difference:.1f} dB different, which causes '
                                  + ('severe ' if status == 'severe' else '') + 'comb filtering.',
                                  'Delay the nearer speaker, or serve the zone with only one speaker.'))
        overlaps.append(rows)
        rating = _intelligibility(point['c50_db'])
        if rating == 'poor' or main and rating == 'reverberant':
            unclear.append(('warn', f"{name}: speech is hard to follow (clarity C50 about {point['c50_db']:.1f} dB).",
                            'Move a speaker nearer to the zone or add absorption to the room; more level does not '
                            'help.'))
    findings.add('hf_coverage', dull, f'Every zone gets {HF_BAND_HZ} Hz within {-HF_WARN_DB:g} dB of the axis.')
    findings.add('interference', combs, 'No two speakers comb in a zone.')
    findings.add('intelligibility', unclear, 'The direct sound is clear enough in every zone.')
    return scene, points, primary, overlaps, findings


# ---- adjustments ---------------------------------------------------------------------------------
def _wrap(degrees):
    """An angle as -180 to 180 degrees."""
    return math.remainder(degrees, 360.0) + 0.0


def _better_height(room, speaker, zones):
    """(height, reason) for a speaker that is mounted badly, or None."""
    highest = room['height_m'] - CEILING_CLEARANCE_M
    height, reason = speaker['z_m'], None
    if height > highest + TOLERANCE:
        height, reason = math.floor(highest * 100 + TOLERANCE) / 100, 'clearance to the ceiling'
    elif _in_the_way(speaker, zones):
        height, reason = HEAD_CLEARANCE_M, 'clear of heads'
    elif height < FLOOR_WARN_M - TOLERANCE:
        height, reason = FLOOR_WARN_M, 'clear of the garage floor'
    moved = {**speaker, 'z_m': height}
    if reason is None or height > highest + TOLERANCE or _in_the_way(moved, zones) \
            or any(math.dist(_place(moved), _place(zone)) < MIN_SEPARATION_M for zone in zones):
        return None
    return height, reason


def _better_aim(index, speaker, points, zones, primary):
    """(toe-in, downward tilt, reason) towards the zones that the speaker serves, or None."""
    served = [k for k, point in enumerate(points) if point['paths'][index]['level_db']
              >= max(path['level_db'] for path in point['paths']) - COMB_LEVEL_DB]
    served = [k for k in served if primary[k]] or served
    if not served:
        return None
    here, directions = _place(speaker), []
    for k in served:
        there = _place(zones[k])
        distance = math.dist(here, there)
        directions.append([(b - a) / distance for a, b in zip(here, there)])
    x, y, z = (math.fsum(values) for values in zip(*directions))
    flat = math.hypot(x, y)
    if math.hypot(flat, z) < 0.1 * len(served):     # zones all around: there is no better direction
        return None
    azimuth = math.degrees(math.atan2(y, x)) if flat > 1e-3 else speaker['azimuth_deg']
    toe = _tidy(_wrap(azimuth - speaker['azimuth_deg']), 1)
    tilt = _tidy(speaker['elevation_deg'] - math.degrees(math.atan2(z, flat)), 1)
    aimed = _turned(speaker, toe, tilt)
    before, after = (max(_angles(item, _place(zones[k]))[2] for k in served) for item in (speaker, aimed))
    if before <= AIM_TOLERANCE_DEG or before - after < AIM_GAIN_DEG:
        return None
    return toe, tilt, (f"aims at {', '.join(zones[k]['name'] for k in served)}: at most {after:.0f} instead of "
                       f'{before:.0f} degrees off the axis')


def _turned(speaker, toe, tilt):
    low, high = ELEVATION_DEG
    return {**speaker, 'azimuth_deg': _tidy(_wrap(speaker['azimuth_deg'] + toe), 6),
            'elevation_deg': _tidy(min(max(speaker['elevation_deg'] - tilt, low), high), 6)}


def _better_delays(speakers, points, primary):
    """{index of a speaker: its new delay in ms}, each step with less comb filtering over all zones than before."""
    delays = [speaker['delay_ms'] for speaker in speakers]
    travel = [[(path['arrival_ms'] - speaker['delay_ms'], path['level_db'])
               for path, speaker in zip(point['paths'], speakers)] for point in points]
    count = range(len(speakers))

    def combs(trial):
        """The zones and pairs that comb, and how bad that is: severe ones in primary zones count first."""
        pairs, cost = [], [0, 0, 0, 0]
        for zone, arrivals in enumerate(travel):
            heard = [(ms + trial[i], level, trial[i]) for i, (ms, level) in enumerate(arrivals)]
            for i in count:
                for j in range(i + 1, len(heard)):
                    status = _overlap(heard[i], heard[j])
                    if status in ('comb', 'severe'):
                        pairs.append((not primary[zone], status != 'severe', zone, i, j))
                        cost[(status != 'severe') * 2 + (not primary[zone])] += 1
        return sorted(pairs), cost

    pairs, cost = combs(delays)
    for _ in range(MAX_DELAY_STEPS):
        best = None
        for _, _, zone, i, j in pairs[:MAX_DELAY_CANDIDATES // 2]:
            gap = travel[zone][i][0] + delays[i] - travel[zone][j][0] - delays[j]
            early = j if gap > 0 else i
            for extra in (0.0, FILL_OFFSET_MS):
                trial = list(delays)
                trial[early] = _tidy(delays[early] + abs(gap) + extra, 2)
                if trial[early] <= DELAY_MS[1]:
                    rated = (combs(trial)[1], trial[early], trial)
                    best = rated if best is None or rated < best else best
        if best is None or best[0] >= cost:
            break
        delays = best[2]
        pairs, cost = combs(delays)
    return {i: delays[i] for i in count if delays[i] != speakers[i]['delay_ms']}


def _dulls(room, before, after, zones):
    """Whether a zone loses too much treble with the speakers ``after``, and more than with those ``before``."""
    old, new = _Scene(room, before), _Scene(room, after)
    drops = [[scene.point(_place(zone))['hf_drop_db'] for scene in (old, new)] for zone in zones]
    return any(late < HF_FAIL_DB - TOLERANCE and late < early - TOLERANCE for early, late in drops)


def _adjustments(room, speakers, zones, points, primary, aiming=True):
    """(what to change, the speakers after that). Heights come first, then the aim from there, then the delays."""
    changes, moved = [{} for _ in speakers], list(speakers)
    reasons = [[] for _ in speakers]
    for i, speaker in enumerate(speakers):
        height = _better_height(room, speaker, zones)
        if height and all(math.dist((*_place(speaker)[:2], height[0]), _place(other)) >= MIN_SEPARATION_M
                          for j, other in enumerate(moved) if j != i):
            changes[i]['mounting_height_m'] = height[0]
            moved[i] = {**speaker, 'z_m': height[0]}
            reasons[i].append(height[1])
        aim = _better_aim(i, moved[i], points, zones, primary) if aiming else None
        aimed = [_turned(item, *aim[:2]) if j == i else item for j, item in enumerate(moved)] if aim else moved
        if aim and not _dulls(room, moved, aimed, zones):
            changes[i].update(toe_in_delta_deg=aim[0], downward_tilt_delta_deg=aim[1])
            moved = aimed
            reasons[i].append(aim[2])
    scene = _Scene(room, moved)
    for i, delay in _better_delays(moved, [scene.point(_place(zone)) for zone in zones], primary).items():
        changes[i]['delay_fill_ms'] = delay
        moved[i] = {**moved[i], 'delay_ms': delay}
        reasons[i].append('less comb filtering with the other speakers')
    return [{**dict.fromkeys(ADJUSTMENT_FIELDS), 'speaker': speaker['name'], **change, 'reasons': why}
            for speaker, change, why in zip(speakers, changes, reasons) if change], moved


# ---- reports -------------------------------------------------------------------------------------
def _room_view(scene):
    return {'volume_m3': _tidy(scene.room['volume_m3']), 'surface_area_m2': _tidy(scene.room['surface_area_m2']),
            'source': scene.room['source'],
            'bands': [{'center_hz': row['center_hz'], 'mean_absorption': _tidy(row['mean_absorption'], 4),
                       'rt60_s': _tidy(row['rt60_s']), 'room_constant_m2': _tidy(row['room_constant_m2'])}
                      for row in scene.room['bands']]}


def _speaker_view(scene, index):
    speaker = scene.speakers[index]
    return {'name': speaker['name'], 'type': speaker['type'], 'bands': [
        {'center_hz': band, 'source': _ka(speaker, band)[1] if speaker['type'] == 'piston' else speaker['type'],
         'directivity_q': _tidy(q), 'directivity_index_db': _tidy(_level(q)),
         'critical_distance_m': _tidy(CRITICAL_DISTANCE * math.sqrt(q * constant))}
        for band, q, constant in zip(BANDS_HZ, scene.axis_q[index], scene.constants)]}


def _path_view(path):
    return {'speaker': path['speaker'],
            **{name: _tidy(path[name]) for name in ('distance_m', 'distance_level_db', 'arrival_ms', 'off_axis_deg',
                                                    'horizontal_deg', 'vertical_deg', 'level_db')},
            'direct_to_reverberant_db': _tidy(_speech(path['direct_to_reverberant_db'])),
            'bands': [{'center_hz': band, 'off_axis_db': _tidy(off_axis), 'direct_db': _tidy(direct),
                       'direct_to_reverberant_db': _tidy(ratio)} for band, off_axis, direct, ratio in zip(
                BANDS_HZ, path['off_axis_db'], path['direct_db'], path['direct_to_reverberant_db'])]}


def _zone_view(zone, point, primary, overlaps):
    strongest = max(point['paths'], key=lambda path: path['level_db'])
    return {'name': zone['name'], 'primary': primary, 'strongest_speaker': strongest['speaker'],
            'direct_db': _tidy(point['direct_db']), 'spl_db': _tidy(point['spl_db']),
            'hf_drop_4khz_db': _tidy(point['hf_drop_db']), 'direct_to_reverberant_db': _tidy(point['ratio_db']),
            'clarity_c50_db': _tidy(point['c50_db']), 'intelligibility': _intelligibility(point['c50_db']),
            'bands': [{'center_hz': band, 'direct_db': _tidy(_level(row['direct'])),
                       'off_axis_db': _tidy(row['off_axis_db']), 'direct_to_reverberant_db': _tidy(row['ratio_db'])}
                      for band, row in zip(BANDS_HZ, point['bands'])],
            'paths': [_path_view(path) for path in point['paths']], 'interference': overlaps}


def _combing(overlaps):
    return sum(row['status'] != 'aligned' for rows in overlaps for row in rows)


def _evaluate(room, speakers, zones):
    """The report about a checked layout."""
    scene, points, primary, overlaps, findings = _judge(room, speakers, zones)
    changes, moved = _adjustments(room, speakers, zones, points, primary)
    after = _judge(room, moved, zones)
    if len(after[4].violations) > len(findings.violations):     # a better aim can make two speakers interfere
        changes, moved = _adjustments(room, speakers, zones, points, primary, aiming=False)
        after = _judge(room, moved, zones)
    if len(after[4].violations) > len(findings.violations):
        changes = []
    projected = None
    if changes:
        projected = {'verdict': after[4].verdict(), 'interference_before': _combing(overlaps),
                     'interference_after': _combing(after[3]),
                     'worst_hf_drop_before_db': _tidy(min(point['hf_drop_db'] for point in points)),
                     'worst_hf_drop_after_db': _tidy(min(point['hf_drop_db'] for point in after[1]))}
        findings.advise('Look at the adjustments, change one thing at a time by hand, and listen.')
    return _report(
        findings, inputs={'room': dict(room), 'speakers': [dict(speaker) for speaker in speakers],
                          'zones': [dict(zone) for zone in zones]},
        room=_room_view(scene), speakers=[_speaker_view(scene, index) for index in range(len(speakers))],
        zones=[_zone_view(*parts) for parts in zip(zones, points, primary, overlaps)], adjustments=changes,
        projected=projected, max_recommended_gain_db=MAX_RECOMMENDED_GAIN_DB)


def evaluate_coverage(payload):
    """What every speaker gives in every zone, what speaks against the layout, and what to change.

    ``payload`` is ``{'room', 'speakers', 'zones'}``:

    * room: ``length_m``, ``width_m``, ``height_m``, and either a measured ``rt60_s`` or ``surface_class`` (one of
      SURFACE_CLASSES). Without both, bare concrete is assumed, with a warning.
    * speakers: 1 to 8, each with ``name``, ``type``, ``x_m``, ``y_m``, ``z_m``, ``azimuth_deg``, ``elevation_deg`` and
      optionally ``level_db`` (0 or less) and ``delay_ms``. A ``piston`` has ``woofer_diameter_mm``,
      ``tweeter_diameter_mm`` (of the part that moves) and ``crossover_hz``. A ``waveguide`` or ``horn`` has
      ``horizontal_deg`` and ``vertical_deg``, the full nominal angles, either ``di_db`` or ``q``, and optionally
      ``pattern_control_hz`` (default 1000).
    * zones: 1 to 12, each with ``name``, ``x_m``, ``y_m``, ``ear_height_m`` and optionally ``primary``. If no zone is
      primary, all are.

    A layout that is unsafe or fails a primary zone has the verdict ``fail``; it is a result, not an error.
    ``intelligibility`` follows from the clarity C50, which counts the sound of the first 50 ms as useful:
    ``high`` from 2 dB, ``moderate`` from -2 dB, ``reverberant`` from -7 dB, otherwise ``poor``.

    ``toe_in_delta_deg`` has the sign of ``azimuth_deg``, positive is counter-clockwise from above;
    ``downward_tilt_delta_deg`` is positive for further down; ``delay_fill_ms`` replaces ``delay_ms``. The adjustments
    belong together, and ``projected`` says what they give. No gain is ever recommended.
    """
    _check_size(payload)
    given = _object(payload, 'the payload', EVALUATE_FIELDS, EVALUATE_FIELDS)
    return _evaluate(*_layout(given['room'], given['speakers'], given['zones']))


def build_coverage_map(payload):
    """Level, treble and direct sound on a grid over the floor, and where the dead and the hot spots are.

    ``payload`` has ``room`` and ``speakers`` as in ``evaluate_coverage``, and optionally ``grid_x`` and ``grid_y``
    (2 to 20 cells along the length and the width, default 10), ``listener_height_m`` (default 1.2) and ``zones``,
    which are only located on the grid. ``cells`` are ordered by row, that is y, then by column, that is x; each stands
    for its centre. A dead spot has 6 dB less direct sound than the median cell, or loses more than 12 dB at 4 kHz; a
    hot spot has 6 dB more direct sound than the median.
    """
    _check_size(payload)
    given = _object(payload, 'the payload', MAP_FIELDS, ('room', 'speakers'))
    room, speakers, zones = _layout(given['room'], given['speakers'], given.get('zones'))
    columns, rows = (_whole(given.get(name, DEFAULT_GRID), name, GRID_CELLS) for name in ('grid_x', 'grid_y'))
    height = _number(given.get('listener_height_m', DEFAULT_LISTENER_M), 'listener_height_m', EAR_HEIGHT_M, ' m')
    if height >= room['height_m']:
        raise CoverageAdvisorError('listener_height_m: must be below the ceiling')
    scene, cells = _Scene(room, speakers), []
    step_x, step_y = room['length_m'] / columns, room['width_m'] / rows
    for row in range(rows):
        for column in range(columns):
            x, y = (column + 0.5) * step_x, (row + 0.5) * step_y
            cells.append((row, column, x, y, scene.point((x, y, height), MAP_MIN_DISTANCE_M)))
    direct = [cell[4]['direct_db'] for cell in cells]
    levels, drops, ratios = ([cell[4][name] for cell in cells] for name in ('spl_db', 'hf_drop_db', 'ratio_db'))
    middle, views = statistics.median(direct), []
    for row, column, x, y, point in cells:
        dead = point['direct_db'] < middle - SPOT_DB - TOLERANCE or point['hf_drop_db'] < HF_FAIL_DB - TOLERANCE
        hot = point['direct_db'] > middle + SPOT_DB + TOLERANCE
        views.append({'row': row, 'column': column, 'x_m': _tidy(x), 'y_m': _tidy(y),
                      'spl_db': _tidy(point['spl_db']), 'direct_db': _tidy(point['direct_db']),
                      'hf_drop_4khz_db': _tidy(point['hf_drop_db']),
                      'direct_to_reverberant_db': _tidy(point['ratio_db']),
                      'spot': 'dead' if dead else 'hot' if hot else None})
    spots = {name: [[view['row'], view['column']] for view in views if view['spot'] == name]
             for name in ('dead', 'hot')}

    findings, spread = _Findings(), max(direct) - min(direct)
    _check_mounting(room, speakers, zones, findings)
    _check_room(scene, findings)
    findings.add('uniformity', [(
        'warn', f'The direct sound differs by {spread:.1f} dB over the floor.',
        'Turn down or aim away the speaker at the hot spots, or add one near the dead spots; do not boost.')]
        if spread > MAX_SPREAD_DB + TOLERANCE else [], f'The direct sound differs by {spread:.1f} dB over the floor.')
    findings.add('dead_spots', [(
        'warn', f"{len(spots['dead'])} of {len(cells)} cells are dead spots.",
        'Aim a speaker at the dead spots that matter, or add a delayed fill there.')] if spots['dead'] else [],
        'There are no dead spots.')
    located = [{'name': zone['name'], 'row': min(int(zone['y_m'] / step_y), rows - 1),
                'column': min(int(zone['x_m'] / step_x), columns - 1)} for zone in zones]
    return _report(
        findings, inputs={'room': room, 'speakers': speakers, 'zones': zones or None, 'grid_x': columns,
                          'grid_y': rows, 'listener_height_m': height},
        grid={'columns': columns, 'rows': rows, 'cell_length_m': _tidy(step_x), 'cell_width_m': _tidy(step_y),
              'listener_height_m': height},
        cells=views, zones=located,
        summary={'spl_spread_db': _tidy(max(levels) - min(levels)), 'direct_spread_db': _tidy(spread),
                 'median_direct_db': _tidy(middle), 'worst_hf_drop_4khz_db': _tidy(min(drops)),
                 'mean_hf_drop_4khz_db': _tidy(math.fsum(drops) / len(drops)),
                 'min_direct_to_reverberant_db': _tidy(min(ratios)),
                 'max_direct_to_reverberant_db': _tidy(max(ratios)),
                 'dead_spot_count': len(spots['dead']), 'hot_spot_count': len(spots['hot']),
                 'dead_spots': spots['dead'], 'hot_spots': spots['hot']},
        max_recommended_gain_db=MAX_RECOMMENDED_GAIN_DB)


# ---- audit ---------------------------------------------------------------------------------------
def _difference(claimed, actual, field):
    """The name of the first value that is not what was worked out, or None. True is not 1 here."""
    if isinstance(actual, dict):
        if not isinstance(claimed, dict) or claimed.keys() != actual.keys():
            return field
        pairs = [(claimed[key], actual[key], f'{field}.{key}') for key in actual]
    elif isinstance(actual, (list, tuple)):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(actual):
            return field
        pairs = [(one, two, f'{field}[{index}]') for index, (one, two) in enumerate(zip(claimed, actual))]
    elif type(actual) in (int, float):
        same = type(claimed) in (int, float) and abs(claimed - actual) <= CLAIM_TOLERANCE
        return None if same else field
    else:
        return None if type(claimed) is type(actual) and claimed == actual else field
    return next((name for name in (_difference(*pair) for pair in pairs) if name), None)


def _adjusted(speakers, adjustments):
    """The speakers with the proposed adjustments, still to be checked."""
    speakers, seen = {speaker['name']: dict(speaker) for speaker in speakers}, set()
    for index, value in enumerate(_entries(adjustments, 'adjustments', (0, MAX_SPEAKERS))):
        field = f'adjustments[{index}]'
        given = _object(value, field, ADJUSTMENT_FIELDS, ('speaker',))
        name = _known(given['speaker'], f'{field}.speaker', speakers)
        if name in seen:
            raise CoverageAdvisorError(f'{field}.speaker: has two adjustments')
        seen.add(name)
        for number, reason in enumerate(_entries(given.pop('reasons', ()), f'{field}.reasons', (0, MAX_REASONS))):
            _name(reason, f'{field}.reasons[{number}]', MAX_REASON)
        if len(given) == 1:
            raise CoverageAdvisorError(f'{field}: changes nothing')
        speaker = speakers[name]
        toe = _number(given.get('toe_in_delta_deg', 0.0), f'{field}.toe_in_delta_deg', AZIMUTH_DEG)
        tilt = _number(given.get('downward_tilt_delta_deg', 0.0), f'{field}.downward_tilt_delta_deg',
                       (-180.0, 180.0))
        # A suggested tilt is rounded and may pass the limit by that much; anything more is a mistake.
        if not ELEVATION_DEG[0] - 0.1 <= speaker['elevation_deg'] - tilt <= ELEVATION_DEG[1] + 0.1:
            raise CoverageAdvisorError(f'{field}.downward_tilt_delta_deg: tilts the speaker past the vertical')
        speaker = _turned(speaker, toe, tilt)
        if 'mounting_height_m' in given:
            speaker['z_m'] = _number(given['mounting_height_m'], f'{field}.mounting_height_m', POSITION_M, ' m')
        if 'delay_fill_ms' in given:
            speaker['delay_ms'] = _number(given['delay_fill_ms'], f'{field}.delay_fill_ms', DELAY_MS, ' ms')
        speakers[name] = speaker
    return list(speakers.values())


def _known(value, field, names):
    name = _name(value, field)
    if name not in names:
        raise CoverageAdvisorError(f'{field}: is not the name of a speaker')
    return name


def _boosts(eq, speakers):
    """The findings about proposed filters: every gain above 0 dB is a violation."""
    found, names = [], [speaker['name'] for speaker in speakers]
    for index, value in enumerate(_entries(eq, 'eq', (0, MAX_EQ))):
        field = f'eq[{index}]'
        given = _object(value, field, EQ_FIELDS, ('freq_hz', 'gain_db'))
        frequency = _number(given['freq_hz'], f'{field}.freq_hz', EQ_FREQ_HZ, ' Hz')
        gain = _number(given['gain_db'], f'{field}.gain_db', EQ_GAIN_DB, ' dB')
        if 'q' in given:
            _number(given['q'], f'{field}.q', EQ_Q)
        if 'speaker' in given:
            _known(given['speaker'], f'{field}.speaker', names)
        if gain > MAX_RECOMMENDED_GAIN_DB:
            found.append(('fail', f'{field}: boosts {frequency:g} Hz by {gain:g} dB.',
                          'Remove every boost: aim or move the speaker instead. EQ stays at or below 0 dB.'))
    return found


def _audit(plan):
    """(findings, verdict of the evaluation) of a plan. CoverageAdvisorError if it cannot be evaluated."""
    _check_size(plan)
    if not isinstance(plan, dict) or not plan:
        raise CoverageAdvisorError('the plan: must be an object with room, speakers and zones')
    is_report = 'inputs' in plan
    _object(plan, 'the plan', REPORT_FIELDS if is_report else (*_MARKS, *PLAN_FIELDS))
    for name in ('applied', 'live_sound_changed'):
        if plan.get(name, False) is not False:
            raise CoverageAdvisorError(f'{name}: must be false; a plan is only a proposal')
    version = plan.get('schema_version', SCHEMA_VERSION)
    if type(version) is not int or version != SCHEMA_VERSION:
        raise CoverageAdvisorError(f'schema_version: must be {SCHEMA_VERSION}')
    given = _object(plan['inputs'], 'inputs', EVALUATE_FIELDS, EVALUATE_FIELDS) if is_report else \
        _object({key: plan[key] for key in PLAN_FIELDS if key in plan}, 'the plan', PLAN_FIELDS, EVALUATE_FIELDS)
    layout = room, speakers, zones = _layout(*(given[name] for name in EVALUATE_FIELDS))
    if 'adjustments' in given:     # an empty object is not an empty list: _adjusted refuses it
        layout = _layout(room, _adjusted(speakers, given['adjustments']), zones)
    report = _evaluate(*layout)

    claimed = {key: value for key, value in plan.items() if key != 'inputs'} if is_report else given.get('claimed')
    findings = _Findings()
    findings.add('structure', [], 'The plan is complete.')
    if claimed is None:
        findings.skip('claims', 'The plan claims no result.')
    else:
        # Not through _object: a claimed null must be one in the result too.
        if not isinstance(claimed, dict) or not claimed or any(key not in REPORT_FIELDS for key in claimed):
            raise CoverageAdvisorError('claimed: must be an object with parts of a result of evaluate')
        wrong = [name for name in (_difference(value, report[key], key) for key, value in claimed.items()
                                   if key != 'inputs') if name]
        if 'inputs' in claimed and _layout(*(_object(
                claimed['inputs'], 'claimed.inputs', EVALUATE_FIELDS, EVALUATE_FIELDS)[name]
                for name in EVALUATE_FIELDS)) != layout:
            wrong.append('inputs')
        findings.add('claims', [('fail', f'{name}: does not match what the plan gives.',
                                 'Evaluate the plan again and use that result unchanged.') for name in wrong],
                     'The claimed results are those of the plan.')
    findings.add('eq_cut_only', _boosts(given.get('eq', ()), speakers), 'The plan boosts nothing.')
    for name, items in findings.lists().items():
        items += [item for item in report[name] if item not in items]
    return findings, report['verdict']


def audit_coverage_plan(payload):
    """Check a proposed coverage plan. This never raises: what cannot be read is a violation.

    The plan has ``room``, ``speakers`` and ``zones`` as in ``evaluate_coverage``, and optionally:

    * adjustments: at most one for each speaker, as ``evaluate_coverage`` suggests them. They are made first, and the
      result is what gets judged.
    * eq: proposed filters ``{'speaker', 'freq_hz', 'gain_db', 'q'}``; a gain above 0 dB fails.
    * claimed: parts of a result of ``evaluate_coverage`` for the plan with its adjustments, such as ``verdict`` and
      ``zones``. Everything is worked out again, and a claim that differs fails.

    A result of ``evaluate_coverage`` can be audited as it is; its adjustments are then only suggestions.
    ``evaluation_verdict`` is that of the layout alone, or None if it could not be evaluated.
    """
    try:
        findings, verdict = _audit(payload)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, CoverageAdvisorError)
                  else f'the plan could not be read completely ({type(error).__name__})')
        findings, verdict = _Findings(), None
        findings.add('structure', [('fail', reason, 'Correct the plan and audit it again before moving anything.')],
                     '')
        for name in CHECKS[1:]:
            findings.skip(name, 'The plan could not be evaluated.')
    return _report(findings, evaluation_verdict=verdict)


# ---- command line --------------------------------------------------------------------------------
def _read(path, name):
    """The JSON value in a regular file of limited size, or on the standard input for ``-``."""
    if path != '-':
        try:
            return read_json_file(path, name, MAX_INPUT_BYTES)
        except TargetCurveError as error:
            raise CoverageAdvisorError(str(error), error.code) from None
    try:
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise CoverageAdvisorError(f'{name}: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    if len(data) > MAX_INPUT_BYTES:
        raise CoverageAdvisorError(f'{name}: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise CoverageAdvisorError(f'{name}: not valid JSON', 'invalid_file') from None


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio coverage`` action, or CoverageAdvisorError."""
    if (args.input_file is None) == (args.input is None):
        raise CoverageAdvisorError('INPUT: give one file, either as INPUT or with --input; - is the standard input',
                                   'missing_parameter')
    payload = _read(args.input if args.input_file is None else args.input_file, 'INPUT')
    return {'evaluate': evaluate_coverage, 'map': build_coverage_map, 'audit': audit_coverage_plan}[action](payload)


def _format_evaluate(report):
    yield f"Coverage of {len(report['speakers'])} speakers in {len(report['zones'])} zones (levels in dB, relative)"
    for zone in report['zones']:
        yield (f"  {zone['name']}{' (primary)' if zone['primary'] else ''}: direct {zone['direct_db']:+.1f}, "
               f"4 kHz {zone['hf_drop_4khz_db']:+.1f} off axis, direct to reverberant "
               f"{zone['direct_to_reverberant_db']:+.1f}, intelligibility {zone['intelligibility']}")
        yield from (f"    {path['speaker']}: {path['distance_m']:.2f} m, {path['off_axis_deg']:.0f} degrees off the "
                    f"axis, {path['level_db']:+.1f}, after {path['arrival_ms']:.1f} ms" for path in zone['paths'])
    if report['adjustments']:
        yield 'Adjustments:'
    for item in report['adjustments']:
        parts = []
        if item['mounting_height_m'] is not None:
            parts.append(f"mount at {item['mounting_height_m']:g} m")
        if item['toe_in_delta_deg']:
            parts.append(f"turn {abs(item['toe_in_delta_deg']):g} degrees "
                         f"{'counter-clockwise' if item['toe_in_delta_deg'] > 0 else 'clockwise'} seen from above")
        if item['downward_tilt_delta_deg']:
            parts.append(f"tilt {abs(item['downward_tilt_delta_deg']):g} degrees "
                         f"{'down' if item['downward_tilt_delta_deg'] > 0 else 'up'}")
        if item['delay_fill_ms'] is not None:
            parts.append(f"set the delay to {item['delay_fill_ms']:g} ms")
        yield f"  {item['speaker']}: {', '.join(parts)} ({'; '.join(item['reasons'])})"
    if report['projected']:
        yield f"  Verdict with all of them: {report['projected']['verdict'].upper()}"


def _format_map(report):
    grid, summary = report['grid'], report['summary']
    yield (f"Direct level in dB at {grid['listener_height_m']:g} m, cells of {grid['cell_length_m']:g} x "
           f"{grid['cell_width_m']:g} m; x to the right, y upwards; * dead spot, ! hot spot")
    columns = grid['columns']
    for start in range(len(report['cells']) - columns, -1, -columns):
        yield ' '.join(f"{cell['direct_db']:6.1f}" + {'dead': '*', 'hot': '!'}.get(cell['spot'], ' ')
                       for cell in report['cells'][start:start + columns]).rstrip()
    yield (f"Spread {summary['spl_spread_db']:.1f} dB with the reverberation, {summary['direct_spread_db']:.1f} dB "
           f"direct; worst 4 kHz loss {summary['worst_hf_drop_4khz_db']:.1f} dB; direct to reverberant "
           f"{summary['min_direct_to_reverberant_db']:.1f} to {summary['max_direct_to_reverberant_db']:.1f} dB")


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    lines = [] if action == 'audit' else [*{'evaluate': _format_evaluate, 'map': _format_map}[action](report)]
    lines.append(f"Verdict: {report['verdict'].upper()}")
    lines += [f"  {check['status']:<8} {check['name']}" + (
        f": {check['message']}" if check['status'] in ('pass', 'skipped') else '') for check in report['checks']]
    lines += [f'Violation: {text}' for text in report['violations']]
    lines += [f'Warning: {text}' for text in report['warnings']]
    if report['recommendations']:
        lines += ['Recommended:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, SAFETY_RULE])
