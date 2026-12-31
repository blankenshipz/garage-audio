"""Room modes, how long they ring, where they boom or cancel, and a cut-only CamillaDSP draft (stdlib only).

``python3 -m garage_audio.room_mode_modal_ringing_engine`` predicts from the size of the room, the temperature, the
surfaces and the positions. It is an idealised rectangular room: nothing is measured, played, read or applied.

The safety rule: a filter only cuts. A null (a listener on a node) gets no filter and never a boost, only a distance
to move. Values outside the safety bounds are refused, never clamped.
"""
import argparse
import json
import math
import os
import sys

from . import dsp_linter, room_acoustics

PROG = 'python3 -m garage_audio.room_mode_modal_ringing_engine'
METERS_PER_FOOT = room_acoustics.METERS_PER_FOOT
AXES = ('x', 'y', 'z')                      # length, width, height
MAX_ORDER = 4                               # the highest index of a mode along one axis
SAMPLE_RATE_HZ = 48000
# Rough absorption coefficients at low frequencies. Real constructions differ a lot.
MATERIALS = {'concrete': 0.02, 'drywall': 0.15, 'steel-door': 0.20, 'treated': 0.50, 'open-bay': 1.0}
# name: (axis it is perpendicular to)
SURFACES = {'front': 0, 'back': 0, 'left': 1, 'right': 1, 'floor': 2, 'ceiling': 2}
DEFAULT_SURFACES = {'front': 'drywall', 'back': 'steel-door', 'left': 'drywall', 'right': 'drywall',
                    'floor': 'concrete', 'ceiling': 'drywall'}
LAYOUTS = ('stereo', '2.1', 'bi-amp')
SUB_BOXES = ('sealed', 'ported')

NULL_PRESSURE = 0.2                         # |pressure| at or below this is a node (about -14 dB)
BOOM_COUPLING = 0.5                         # |source x listener pressure| at or above this booms
RING_T60_S = 0.4                            # a mode that rings at least this long is worth a cut
CEILING_HZ = (80.0, 200.0)                  # dominant modes are those below the Schroeder frequency, within these
MAX_NOTCH_DB, MIN_NOTCH_DB, FULL_NOTCH_T60_S = 9.0, 1.0, 1.2
MERGE_SHARE, SAME_MODE_SHARE, CLOSE = 0.04, 0.01, room_acoustics.CLOSE
MAX_NOTCHES = 8                             # per output
NOTCH_Q = (0.5, 30.0)
SUM_GAIN_DB = -6.1                          # two full-scale channels summed stay at or below 0 dB
BUTTERWORTH_Q = 0.7071

# Safety bounds: (low, high). Outside them a value is refused.
BOUNDS = {
    'limiter_dbfs': (-12.0, -0.1),
    'sweep_ceiling_dbfs': (-60.0, -12.0),
    'identify_ceiling_dbfs': (-60.0, -20.0),
    'play_cap_min': (1.0, 240.0),
    'sub_delay_ms': (0.0, 20.0),
    'tweeter_hpf_hz': (800.0, 8000.0),
    'crossover_hz': (40.0, 200.0),
    'port_tuning_hz': (15.0, 80.0),
    'subsonic_hz': (10.0, 80.0),
}
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.7
EQ_GAIN_DB, EQ_Q, EQ_HZ = (-24.0, 0.0), (0.1, 30.0), (10.0, 20000.0)
ROOM_M = (1.0, 30.0)
TEMP_C = (-30.0, 55.0)
DEFAULTS = {'temp_c': 20.0, 'order': MAX_ORDER, 'crossover_hz': 80.0, 'sub_delay_ms': 0.0, 'limiter_dbfs': -1.0,
            'sweep_ceiling_dbfs': -20.0, 'identify_ceiling_dbfs': -30.0, 'play_cap_min': 60.0, **DEFAULT_SURFACES}
LENGTHS = ('length', 'width', 'height')
POSITIONS = ('speaker', 'sub', 'listener')
SUB_FIELDS = ('sub', 'sub_box', 'port_tuning_hz', 'subsonic_hz', 'sub_delay_ms', 'crossover_hz')
FIELDS = (*LENGTHS, *POSITIONS, *DEFAULTS, 'layout', 'tweeter_hpf_hz', 'sub_box', 'port_tuning_hz', 'subsonic_hz',
          'peq', 'low_shelf', 'high_shelf')

SAFETY_NOTE = ('Predictions for an idealised rectangular room, not measurements. Nothing was applied and no sound was '
               'played. Filters only cut; a null is never boosted.')
OPEN_NOTE = ('An open bay is not a rigid wall. It is modelled only as a fully absorbing surface, so the frequencies and '
             'positions of the modes along that axis are not trusted and get no filter.')

PRESETS = {
    'two-car-standard-concrete': {
        'description': 'Two-car garage, concrete floor, steel door, 2.1 with a sealed sub',
        'length': 6.7, 'width': 6.1, 'height': 2.7, 'layout': '2.1', 'sub_box': 'sealed',
        'speaker': (0.4, 1.6, 1.1), 'sub': (0.4, 0.5, 0.3), 'listener': (4.1, 3.0, 1.1)},
    'one-car-narrow-tunnel': {
        'description': 'Narrow one-car garage, bi-amped speakers',
        'length': 6.7, 'width': 3.2, 'height': 2.6, 'layout': 'bi-amp', 'tweeter_hpf_hz': 2500.0,
        'speaker': (0.4, 0.6, 1.1), 'listener': (4.2, 1.6, 1.1)},
    'cube-worst-case-clustering': {
        'description': 'Cube-shaped room, every axial mode coincides, stereo',
        'length': 3.0, 'width': 3.0, 'height': 3.0, 'layout': 'stereo', 'back': 'drywall',
        'speaker': (0.3, 0.5, 1.0), 'listener': (2.1, 1.1, 1.1)},
    'three-car-shop-treated': {
        'description': 'Three-car workshop with treated walls and ceiling, 2.1',
        'length': 9.0, 'width': 7.0, 'height': 3.2, 'layout': '2.1', 'sub_box': 'sealed', 'front': 'treated',
        'back': 'treated', 'left': 'treated', 'right': 'treated', 'ceiling': 'treated',
        'speaker': (0.5, 1.9, 1.1), 'sub': (0.5, 0.6, 0.3), 'listener': (3.4, 2.65, 1.2)},
    'open-bay-door-garage': {
        'description': 'Two-car garage used with the door open, stereo',
        'length': 6.5, 'width': 5.8, 'height': 2.7, 'layout': 'stereo', 'back': 'open-bay',
        'speaker': (0.4, 1.2, 1.1), 'listener': (3.6, 2.2, 1.1)},
    'corner-loaded-sub-boom': {
        'description': 'Ported sub in a front corner of a bare garage, 2.1',
        'length': 6.0, 'width': 4.6, 'height': 2.6, 'layout': '2.1', 'sub_box': 'ported', 'port_tuning_hz': 32.0,
        'speaker': (0.4, 1.0, 1.1), 'sub': (0.0, 0.0, 0.0), 'listener': (5.3, 0.6, 1.0)},
    'center-room-null-warn': {
        'description': 'Listener in the middle of the floor, on the nodes of the first modes',
        'length': 6.2, 'width': 4.8, 'height': 2.7, 'layout': 'stereo',
        'speaker': (0.4, 1.2, 1.1), 'listener': (3.1, 2.4, 1.1)},
    'unsafe-null-boost-fail': {
        'description': 'The same seat with a +6 dB boost asked for on its first null: refused',
        'length': 6.2, 'width': 4.8, 'height': 2.7, 'layout': 'stereo',
        'speaker': (0.4, 1.2, 1.1), 'listener': (3.1, 2.4, 1.1), 'peq': ((27.7, 4.0, 6.0),)},
}


class RoomModeError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.code, self.message = code, message


# ---- validation -----------------------------------------------------------------------------------
def _number(value, field, limits, code='invalid_argument'):
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:    # NaN and infinity fail the comparison
        raise RoomModeError(f'{field}: must be a number from {low:g} to {high:g}', code)
    return float(value)


def _choice(value, field, choices):
    if not isinstance(value, str) or value not in choices:
        raise RoomModeError(f"{field}: must be one of {', '.join(choices)}")
    return value


def _sequence(value, field, sizes):
    if not isinstance(value, (list, tuple)) or len(value) not in sizes:
        raise RoomModeError(f"{field}: must have {' or '.join(map(str, sizes))} numbers")
    return value


def _metres(value, field, unit, limits):
    scale = 1.0 if unit == 'm' else METERS_PER_FOOT
    number = _number(value, field, (limits[0] / scale, limits[1] / scale * (1 + 1e-12)))
    return number * scale


def speed_of_sound(temp_c):
    """Speed of sound in dry air, m/s."""
    return 331.3 * math.sqrt(1 + _number(temp_c, 'temp_c', TEMP_C) / 273.15)


def subsonic_floor_hz(port_tuning_hz):
    """The lowest allowed subsonic high-pass corner of a ported box: max(18, 0.7 Fb)."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * _number(port_tuning_hz, 'port_tuning_hz', BOUNDS['port_tuning_hz']))


def _eq_cut(value, field, sizes):
    """A shelf as (freq, gain, q). A shelf may never boost or resonate."""
    items = _sequence(value, field, sizes)
    freq = _number(items[0], f'{field} frequency', EQ_HZ)
    gain = _number(items[1], f'{field} gain', EQ_GAIN_DB, 'boost_refused')
    q = _number(items[2] if len(items) > 2 else BUTTERWORTH_Q, f'{field} Q', (EQ_Q[0], BUTTERWORTH_Q))
    return freq, gain, q


def normalize(values=None, *, preset=None, units='m'):
    """A validated setup in metres. ``values`` are in ``units`` and replace those of the preset (stored in metres)."""
    _choice(units, 'units', ('m', 'ft'))
    stated = {name: value for name, value in (values or {}).items() if value is not None}
    for name in stated:
        if name not in FIELDS:
            raise RoomModeError(f'{name}: is not a known argument', 'unknown_field')
    base = {}
    if preset is not None:
        base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
        del base['description']
        if stated.get('layout', base['layout']) != '2.1':       # the preset's subwoofer is not part of another layout
            for name in SUB_FIELDS:
                base.pop(name, None)
    for name in LENGTHS:
        if name in stated:
            stated[name] = _metres(stated[name], name, units, ROOM_M)
    raw = {**DEFAULTS, **base, **stated}
    setup = {'units': units, 'preset': preset}
    for name in LENGTHS:
        if name not in raw:
            raise RoomModeError(f'{name}: is required (or choose a preset)', 'missing')
        setup[name] = _number(raw[name], name, ROOM_M)
    room = tuple(setup[name] for name in LENGTHS)
    for name in POSITIONS:
        setup[name] = None
        if name in stated:
            point = _sequence(stated[name], name, (3,))
            setup[name] = tuple(_metres(value, f'{name} {axis}', units, (0.0, size))
                                for value, axis, size in zip(point, AXES, room))
        elif name in base:
            setup[name] = tuple(_number(value, f'{name} {axis} (inside the room)', (0.0, size))
                                for value, axis, size in zip(base[name], AXES, room))
    setup['temp_c'] = _number(raw['temp_c'], 'temp_c', TEMP_C)
    order = raw['order']
    if type(order) is not int or not 1 <= order <= MAX_ORDER:
        raise RoomModeError(f'order: must be a whole number from 1 to {MAX_ORDER}')
    setup['order'] = order
    for name in SURFACES:
        setup[name] = _choice(raw[name], name, MATERIALS)
    layout = raw.get('layout', '2.1' if setup['sub'] is not None else 'stereo')
    setup['layout'] = _choice(layout, 'layout', LAYOUTS)
    for name in ('limiter_dbfs', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs', 'play_cap_min'):
        setup[name] = _number(raw[name], name, BOUNDS[name], 'unsafe')
    setup['tweeter_hpf_hz'] = None
    if 'tweeter_hpf_hz' in raw:
        if layout != 'bi-amp':
            raise RoomModeError('tweeter_hpf_hz: only the bi-amp layout has a tweeter output')
        setup['tweeter_hpf_hz'] = _number(raw['tweeter_hpf_hz'], 'tweeter_hpf_hz', BOUNDS['tweeter_hpf_hz'], 'unsafe')
    _normalize_sub(setup, raw, stated)
    peq = raw.get('peq', ())
    if not isinstance(peq, (list, tuple)) or len(peq) > MAX_NOTCHES:
        raise RoomModeError(f'peq: at most {MAX_NOTCHES} filters')
    # A positive gain is kept here: the report refuses it and says what to move instead.
    setup['peq'] = tuple((_number(freq, 'peq frequency', EQ_HZ), _number(q, 'peq Q', EQ_Q),
                          _number(gain, 'peq gain', (EQ_GAIN_DB[0], 60.0)))
                         for freq, q, gain in (_sequence(item, 'peq', (3,)) for item in peq))
    for name in ('low_shelf', 'high_shelf'):
        setup[name] = _eq_cut(raw[name], name, (2, 3)) if name in raw else None
    return setup


def _normalize_sub(setup, raw, stated):
    """The subwoofer settings. Without a subwoofer output, stated settings are refused, not silently dropped.

    A ``sub`` position is the exception: in any layout its pressure is reported, so a spot can be tried first.
    """
    setup.update(sub_box=None, port_tuning_hz=None, subsonic_hz=None, crossover_hz=None, sub_delay_ms=0.0)
    if setup['layout'] != '2.1':
        wrong = [name for name in SUB_FIELDS if name in stated and name != 'sub']
        if wrong:
            raise RoomModeError(f"{wrong[0]}: the {setup['layout']} layout has no subwoofer output")
        return
    setup['crossover_hz'] = _number(raw['crossover_hz'], 'crossover_hz', BOUNDS['crossover_hz'])
    setup['sub_delay_ms'] = _number(raw['sub_delay_ms'], 'sub_delay_ms', BOUNDS['sub_delay_ms'], 'unsafe')
    setup['sub_box'] = _choice(raw.get('sub_box', 'sealed'), 'sub_box', SUB_BOXES)
    if 'subsonic_hz' in raw:
        setup['subsonic_hz'] = _number(raw['subsonic_hz'], 'subsonic_hz', BOUNDS['subsonic_hz'], 'unsafe')
    if setup['sub_box'] == 'ported':
        if 'port_tuning_hz' not in raw:
            raise RoomModeError('port_tuning_hz: is required for a ported subwoofer', 'unsafe')
        setup['port_tuning_hz'] = _number(raw['port_tuning_hz'], 'port_tuning_hz', BOUNDS['port_tuning_hz'])
        floor = subsonic_floor_hz(setup['port_tuning_hz'])
        if setup['subsonic_hz'] is None:
            setup['subsonic_hz'] = math.ceil(floor * 10 - 1e-6) / 10
        elif setup['subsonic_hz'] < floor - 1e-9:
            raise RoomModeError(f'subsonic_hz: must be at least {floor:g} Hz for a port tuned to '
                                f"{setup['port_tuning_hz']:g} Hz", 'unsafe')
    elif 'port_tuning_hz' in raw:
        raise RoomModeError('port_tuning_hz: only a ported subwoofer has one')
    if setup['subsonic_hz'] is not None and setup['subsonic_hz'] >= setup['crossover_hz']:
        raise RoomModeError('subsonic_hz: must be below crossover_hz', 'unsafe')


# ---- physics --------------------------------------------------------------------------------------
def modal_q(freq_hz, t60_s):
    """Q of a mode from its decay time: pi f T60 / ln(1000)."""
    return math.pi * freq_hz * t60_s / math.log(1000)


def _absorption_area(setup, indices=None):
    """Absorbing area in m2. For one mode, a surface the wave only grazes counts half."""
    length, width, height = (setup[name] for name in LENGTHS)
    areas = (width * height, length * height, length * width)
    return sum(areas[axis] * MATERIALS[setup[name]] * (1.0 if indices is None or indices[axis] else 0.5)
               for name, axis in SURFACES.items())


def modal_density(setup, freq_hz, speed):
    """Modes per hertz near a frequency in a rectangular room."""
    length, width, height = (setup[name] for name in LENGTHS)
    volume, surface = length * width * height, 2 * (length * width + length * height + width * height)
    edges = 4 * (length + width + height)
    return (4 * math.pi * volume * freq_hz ** 2 / speed ** 3 + math.pi * surface * freq_hz / (2 * speed ** 2)
            + edges / (8 * speed))


def pressure(indices, point, room):
    """Relative pressure (-1 to 1) of a rigid-wall mode at a point."""
    value = 1.0
    for index, position, size in zip(indices, point, room):
        value *= math.cos(index * math.pi * position / size)
    return value


def _round(value, digits=2):
    return None if value is None else round(value, digits) + 0.0


def room_modes(setup):
    """Every mode up to the order limit, sorted by frequency."""
    room = tuple(setup[name] for name in LENGTHS)
    speed, volume = speed_of_sound(setup['temp_c']), room[0] * room[1] * room[2]
    open_axes = {axis for name, axis in SURFACES.items() if setup[name] == 'open-bay'}
    found = []
    span = range(setup['order'] + 1)
    for indices in ((n, m, p) for n in span for m in span for p in span if n or m or p):
        freq = speed / 2 * math.sqrt(sum((index / size) ** 2 for index, size in zip(indices, room)))
        t60 = 4 * math.log(1000) * volume / (speed * _absorption_area(setup, indices))
        q = modal_q(freq, t60)
        density = modal_density(setup, freq, speed)
        found.append({
            'label': '({},{},{})'.format(*indices), 'indices': list(indices),
            'kind': room_acoustics.KINDS[sum(1 for index in indices if index)], 'order': max(indices),
            'frequency_hz': _round(freq), 't60_s': _round(t60, 3), 'rt_m_s': _round(t60, 3),
            't30db_s': _round(t60 / 2, 3), 'q': _round(q), 'bandwidth_hz': _round(freq / q, 3),
            'modal_overlap': _round(density * freq / q, 3),
            'uncertain': any(indices[axis] for axis in open_axes)})
    return sorted(found, key=lambda mode: (mode['frequency_hz'], mode['indices']))


def room_summary(setup, modes):
    """Schroeder frequency, density, proportions, Bonello and close modes."""
    room = tuple(setup[name] for name in LENGTHS)
    speed, volume = speed_of_sound(setup['temp_c']), room[0] * room[1] * room[2]
    t60 = 8 * math.log(1000) * volume / (speed * _absorption_area(setup))
    schroeder = 2000 * math.sqrt(t60 / volume)
    ceiling = min(max(schroeder, CEILING_HZ[0]), CEILING_HZ[1])
    every = sorted(freq for freq, _ in room_acoustics._modes(room, CEILING_HZ[1], speed))
    low = [mode for mode in modes if mode['frequency_hz'] <= ceiling]
    close = [{'modes': [first['label'], second['label']],
              'frequencies_hz': [first['frequency_hz'], second['frequency_hz']],
              'difference_pct': _round(100 * (second['frequency_hz'] / first['frequency_hz'] - 1))}
             for first, second in zip(low, low[1:])
             if second['frequency_hz'] / first['frequency_hz'] - 1 <= CLOSE + 1e-9]
    axial = [mode for mode in low if mode['kind'] == 'axial' and mode['order'] <= 2]
    clusters = [[first['label'], second['label'], first['frequency_hz'], second['frequency_hz']]
                for number, first in enumerate(axial) for second in axial[number + 1:]
                if second['frequency_hz'] / first['frequency_hz'] - 1 <= CLOSE + 1e-9
                and [bool(n) for n in first['indices']] != [bool(n) for n in second['indices']]]
    bonello = room_acoustics._bonello(every, CEILING_HZ[1])
    ratios = room_acoustics._ratios(room)
    return {'volume_m3': _round(volume), 'speed_of_sound_mps': _round(speed), 'diffuse_t60_s': _round(t60, 3),
            'schroeder_hz': _round(schroeder), 'dominant_ceiling_hz': _round(ceiling),
            'modes_per_hz_at_schroeder': _round(modal_density(setup, schroeder, speed), 3),
            'ratios': {'normalized': ratios['normalized'], 'in_bolt_area': ratios['in_bolt_area']},
            'bonello': {'passes': bonello['passes'],
                        'failing_hz': [band['center_hz'] for band in bonello['failing_bands']]},
            'close_modes': close, 'axial_clusters': clusters}


# ---- positions ------------------------------------------------------------------------------------
def _source(setup, mode):
    """(name, position) of what mainly plays a mode."""
    if setup['layout'] == '2.1' and setup['sub'] is not None and mode['frequency_hz'] <= setup['crossover_hz']:
        return 'sub', setup['sub']
    return 'speaker', setup['speaker']


def classify(source_pressure, listener_pressure):
    """What a mode does for a listener, from the pressure at the source and at the seat."""
    if abs(listener_pressure) <= NULL_PRESSURE:
        return 'cancellation_null'
    if abs(source_pressure * listener_pressure) >= BOOM_COUPLING:
        return 'booming_peak'
    return 'not_excited' if abs(source_pressure) <= NULL_PRESSURE else 'partial'


def _move(who, point, delta, setup):
    scale = 1.0 if setup['units'] == 'm' else 1 / METERS_PER_FOOT

    def inside(value, size):
        # Rounding must not put the point outside the room: this output has to be accepted as input again.
        limit = size * scale * (1 + 1e-12)
        return _round(value * scale) if _round(value * scale) <= limit else math.floor(limit * 100) / 100

    return {'move': who, 'units': setup['units'],
            'delta': {axis: _round(value * scale) for axis, value in zip(AXES, delta) if value},
            'new_position': [inside(value + change, setup[name])
                             for value, change, name in zip(point, delta, LENGTHS)]}


def reposition_null(setup, mode, nulls_of):
    """Move the listener off every node of this mode, staying inside the room.

    An axial mode gets |cos| = 0.5, a sixth of the node spacing from a node: a quarter of the spacing (|cos| = 0.707)
    is exactly a node of the mode of twice the order on that axis. Tangential and oblique modes go a quarter of the
    spacing on each axis, because their pressures multiply and 0.5 on each could still be a null.
    """
    room = tuple(setup[name] for name in LENGTHS)
    point, delta = list(setup['listener']), [0.0, 0.0, 0.0]
    axial = sum(1 for index in mode['indices'] if index) == 1
    for axis, (index, size) in enumerate(zip(mode['indices'], room)):
        if not index or abs(math.cos(index * math.pi * point[axis] / size)) > math.sqrt(0.5) - 1e-9:
            continue
        # Positions along this axis with that |cos|; take the nearest one that leaves the fewest nulls.
        if axial:
            targets = [size * number / (3 * index) for number in range(1, 3 * index) if number % 3]
        else:
            targets = [size * (2 * number + 1) / (4 * index) for number in range(2 * index)]
        best = min(targets, key=lambda value: (abs(value - point[axis]) > size / (2 * index) + 1e-9,
                                               nulls_of((*point[:axis], value, *point[axis + 1:])),
                                               abs(value - point[axis]), value))
        delta[axis], point[axis] = best - point[axis], best
    return _move('listener', setup['listener'], delta, setup)


def reposition_boom(setup, mode):
    """Move the source to the nearest node of a booming mode, so that it no longer excites it."""
    room = tuple(setup[name] for name in LENGTHS)
    who, point = _source(setup, mode)
    options = []
    for axis, (index, size) in enumerate(zip(mode['indices'], room)):
        for number in range(index):
            node = size * (2 * number + 1) / (2 * index)
            options.append((abs(node - point[axis]), axis, node))
    _, axis, node = min(options)
    delta = [node - point[axis] if number == axis else 0.0 for number in range(3)]
    return _move(who, point, delta, setup)


def positions(setup, modes, ceiling_hz):
    """Pressure and classification of every dominant mode, or an empty list without positions."""
    if setup['listener'] is None or setup['speaker'] is None:
        return []
    room = tuple(setup[name] for name in LENGTHS)
    dominant = [mode for mode in modes if mode['frequency_hz'] <= ceiling_hz]
    primary = [mode for mode in dominant if mode['kind'] == 'axial' and mode['order'] <= 2]

    def nulls_of(point):
        return sum(abs(pressure(mode['indices'], point, room)) <= NULL_PRESSURE for mode in primary)

    found = []
    for mode in dominant:
        who, point = _source(setup, mode)
        source = pressure(mode['indices'], point, room)
        listener = pressure(mode['indices'], setup['listener'], room)
        kind = 'uncertain' if mode['uncertain'] else classify(source, listener)
        item = {'label': mode['label'], 'frequency_hz': mode['frequency_hz'], 't60_s': mode['t60_s'],
                'primary': mode in primary, 'source': who,
                'pressure': {name: _round(pressure(mode['indices'], setup[name], room), 3)
                             for name in POSITIONS if setup[name] is not None},
                'coupling': _round(abs(source * listener), 3), 'class': kind, 'reposition': None}
        if kind == 'cancellation_null':
            item['reposition'] = reposition_null(setup, mode, nulls_of)
        elif kind == 'booming_peak':
            item['reposition'] = reposition_boom(setup, mode)
        found.append(item)
    return found


def move_text(move):
    """'move listener x +0.78 m'."""
    changes = ', '.join(f"{axis} {value:+.2f} {move['units']}" for axis, value in move['delta'].items())
    return f"move {move['move']} {changes}"


# ---- filters --------------------------------------------------------------------------------------
def notch_for(mode, coupling):
    """(freq, Q, gain_dB) of the cut for one mode, or None.

    The depth grows with the coupling and the decay time up to 9 dB. With A = 10^(gain/40) the zeros of an RBJ peaking
    filter have Q_filter / A, so Q_filter = A x Q_mode puts them on the poles of the mode.
    """
    depth = round(MAX_NOTCH_DB * min(coupling, 1.0) * min(mode['t60_s'] / FULL_NOTCH_T60_S, 1.0), 1)
    if depth < MIN_NOTCH_DB:
        return None
    q = 10 ** (-depth / 40) * modal_q(mode['frequency_hz'], mode['t60_s'])
    return mode['frequency_hz'], _round(min(max(q, NOTCH_Q[0]), NOTCH_Q[1]), 3), -depth


def notches(setup, modes, ceiling_hz, why=None):
    """The cuts per output group ('main' and, for 2.1, 'sub'). Only modes that boom and ring at the listener.

    ``why`` receives, per (group, mode label) of a booming and ringing mode, None when a cut covers it (its own or
    a neighbour it was merged into) and otherwise the reason it has none.
    """
    why = {} if why is None else why
    groups = {'main': []}
    if setup['layout'] == '2.1':
        groups['sub'] = []
    if setup['listener'] is None or setup['speaker'] is None:
        return groups
    room = tuple(setup[name] for name in LENGTHS)
    dominant = [mode for mode in modes if mode['frequency_hz'] <= ceiling_hz]
    # Nulls are looked for up to the highest order, so a lower --order cannot put a cut on one.
    nulled = [mode['frequency_hz'] for mode in room_modes({**setup, 'order': MAX_ORDER})
              if abs(pressure(mode['indices'], setup['listener'], room)) <= NULL_PRESSURE]
    for group, chosen in groups.items():
        point = setup['sub'] if group == 'sub' else setup['speaker']
        if point is None:
            continue
        candidates = []
        for mode in dominant:
            freq = mode['frequency_hz']
            if setup['layout'] == '2.1':        # an octave around the crossover is played by both
                edge = setup['crossover_hz']
                if group == 'sub' and freq > edge * math.sqrt(2) or group == 'main' and freq < edge / math.sqrt(2):
                    continue
            source = pressure(mode['indices'], point, room)
            listener = pressure(mode['indices'], setup['listener'], room)
            if mode['uncertain'] or classify(source, listener) != 'booming_peak' or mode['t60_s'] < RING_T60_S:
                continue
            key = group, mode['label']
            if any(abs(other / freq - 1) <= SAME_MODE_SHARE for other in nulled):
                why[key] = f'a null at the seat is within {SAME_MODE_SHARE * 100:g}% of it'
                continue
            item = notch_for(mode, abs(source * listener))
            if item:
                candidates.append((item, key))
            else:
                why[key] = f'it would be shallower than {MIN_NOTCH_DB:g} dB'
        for item, _ in sorted(candidates, key=lambda pair: (pair[0][2], pair[0][0])):      # the deepest first
            if len(chosen) < MAX_NOTCHES and all(abs(item[0] / other[0] - 1) > MERGE_SHARE for other in chosen):
                chosen.append(item)
        chosen.sort()
        for item, key in candidates:
            merged = any(abs(item[0] / other[0] - 1) <= MERGE_SHARE for other in chosen)
            why[key] = None if merged else f'the {MAX_NOTCHES} cuts per output went to deeper ones'
    return groups


# ---- report ---------------------------------------------------------------------------------------
def _findings(setup, summary, found, cuts, why):
    result = []

    def add(severity, code, message):
        result.append({'severity': severity, 'code': code, 'message': message})

    for first, second, one, two in summary['axial_clusters']:
        add('warn', 'AXIAL_CLUSTER', f'Axial modes {first} at {one:g} Hz and {second} at {two:g} Hz are within 5%: '
                                     'that note booms harder.')
    if any(setup[name] == 'open-bay' for name in SURFACES):
        add('warn', 'OPEN_BOUNDARY', OPEN_NOTE)
    for item in found:
        if item['class'] == 'cancellation_null' and item['primary']:
            add('warn', 'MODE_NULL', f"Null at the seat: {item['label']} at {item['frequency_hz']:g} Hz. Do not boost; "
                                     f"{move_text(item['reposition'])}.")
        elif item['class'] == 'booming_peak' and item['primary'] and item['t60_s'] >= RING_T60_S:
            key = 'sub' if item['source'] == 'sub' else 'main', item['label']
            # No entry: only the subwoofer's range is left out of the main cuts, and there is no subwoofer position.
            reason = why.get(key, 'the subwoofer plays it and no subwoofer position is given')
            move = move_text(item['reposition'])
            output = ''
            if setup['layout'] == '2.1':        # the reason is about one output; the other may well have a cut
                output = 'subwoofer ' if key[0] == 'sub' else 'main speaker '
            without = f'No {output}cut is made for it: {reason}. Instead, {move}'
            advice = f'Cut it, or {move}' if reason is None else without
            add('warn', 'MODE_BOOM', f"Booming at the seat: {item['label']} at {item['frequency_hz']:g} Hz rings "
                                     f"{item['t60_s']:g} s. {advice}.")
    quiet = [item for item in found if item['class'] == 'cancellation_null' and not item['primary']]
    if quiet:
        add('info', 'OTHER_NULLS', f"Nulls at the seat that raise no warning: {len(quiet)}, the lowest "
                                   f"{quiet[0]['label']} at {quiet[0]['frequency_hz']:g} Hz. Counted up to "
                                   f"{summary['dominant_ceiling_hz']:g} Hz and order {setup['order']}; only 1st and 2nd "
                                   'order axial modes warn. The position command lists them.')
    wide = sorted({freq for items in cuts.values() for freq, q, _ in items if q >= NOTCH_Q[1]})
    if wide:
        add('info', 'CUT_Q_LIMITED', f'Cuts held at the Q limit of {NOTCH_Q[1]:g}, so wider than their mode: '
                                     + ', '.join(f'{freq:g} Hz' for freq in wide)
                                     + '. They cancel its ringing less exactly and also lower nearby notes.')
    for freq, _, gain in setup['peq']:
        if gain <= 0:
            continue
        near = [item for item in found
                if item['class'] == 'cancellation_null' and abs(item['frequency_hz'] / freq - 1) <= CLOSE]
        if near:
            advice = (f"it sits on the null of {near[0]['label']} at {near[0]['frequency_hz']:g} Hz, which no power "
                      f"fills; {move_text(near[0]['reposition'])}")
        else:
            advice = 'only cuts are allowed; move the speaker or the seat instead'
        add('fail', 'BOOST_REFUSED', f'A boost of {gain:+g} dB at {freq:g} Hz is refused: {advice}.')
    if not found:
        add('info', 'NO_POSITIONS', 'Give a speaker and a listener position to see peaks, nulls and filters.')
    if not summary['ratios']['in_bolt_area']:
        add('info', 'BOLT_AREA', 'The room proportions are outside the approximate Bolt area.')
    if summary['bonello']['failing_hz']:
        add('info', 'BONELLO', 'The mode count per 1/3 octave falls at '
                               + ', '.join(f'{value:g} Hz' for value in summary['bonello']['failing_hz']) + '.')
    return result


def _verdict(findings):
    severities = {item['severity'] for item in findings}
    return 'fail' if 'fail' in severities else 'warn' if 'warn' in severities else 'pass'


def analyze(setup):
    """The whole JSON-ready report of a normalized setup."""
    modes = room_modes(setup)
    summary = room_summary(setup, modes)
    found = positions(setup, modes, summary['dominant_ceiling_hz'])
    why = {}
    cuts = notches(setup, modes, summary['dominant_ceiling_hz'], why)
    findings = _findings(setup, summary, found, cuts, why)
    return {'verdict': _verdict(findings), 'applied': False, 'live_sound_changed': False,
            'inputs': {**setup, 'peq': [list(item) for item in setup['peq']]},
            'room': summary, 'modes': modes, 'positions': found,
            'notches': {group: [list(item) for item in items] for group, items in cuts.items()},
            'findings': findings, 'safety_note': SAFETY_NOTE}


# ---- CamillaDSP -----------------------------------------------------------------------------------
def _biquad(kind, freq, **parameters):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, **parameters}}


def _combo(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _mixer(name, rows):
    """{name: mixer} for two capture channels; ``rows`` lists the (channel, gain) sources of every output."""
    return {name: {'channels': {'in': 2, 'out': len(rows)},
                   'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'scale': 'dB'}
                                                          for channel, gain in sources]}
                               for dest, sources in enumerate(rows)]}}


def build_config(setup, report):
    """The CamillaDSP configuration as a dict. Refuses a boost and everything that would leave a driver unprotected."""
    refused = [item['message'] for item in report['findings'] if item['code'] == 'BOOST_REFUSED']
    if refused:
        raise RoomModeError(' '.join(refused), 'boost_refused')
    if setup['listener'] is None or setup['speaker'] is None:
        raise RoomModeError('dsp-config: needs a speaker and a listener position', 'missing')
    layout = setup['layout']
    if layout == 'bi-amp' and setup['tweeter_hpf_hz'] is None:
        raise RoomModeError('tweeter_hpf_hz: is mandatory for bi-amp (800 Hz or higher, as the tweeter needs)', 'unsafe')
    if layout == '2.1' and setup['sub'] is None:
        raise RoomModeError('sub: the 2.1 layout needs a subwoofer position', 'missing')

    filters = {'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_dbfs'], 'soft_clip': False}}}
    shared = []
    for number, (freq, q, gain) in enumerate(setup['peq'], 1):
        filters[f'eq_{number}'] = _biquad('Peaking', freq, q=q, gain=gain)
        shared.append(f'eq_{number}')
    for name, kind in (('low_shelf', 'Lowshelf'), ('high_shelf', 'Highshelf')):
        if setup[name]:
            freq, gain, q = setup[name]
            filters[name] = _biquad(kind, freq, q=q, gain=gain)
            shared.append(name)

    modal = {}
    for group, items in report['notches'].items():
        modal[group] = []
        for number, (freq, q, gain) in enumerate(items, 1):
            name = f'{group}_mode_{number}'
            filters[name] = _biquad('Peaking', freq, q=q, gain=gain)
            modal[group].append(name)

    pipeline, mixers = [], {}

    def chain(channels, names):
        pipeline.append({'type': 'Filter', 'channels': channels, 'names': [*names, 'limiter']})

    if layout == 'stereo':
        playback = 2
        chain([0, 1], modal['main'] + shared)
    elif layout == '2.1':
        playback = 3
        mixers = _mixer('split', [[(0, 0.0)], [(1, 0.0)], [(0, SUM_GAIN_DB), (1, SUM_GAIN_DB)]])
        pipeline.append({'type': 'Mixer', 'name': 'split'})
        filters['main_highpass'] = _combo('LinkwitzRileyHighpass', setup['crossover_hz'])
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', setup['crossover_hz'])
        sub = ['sub_lowpass']
        if setup['subsonic_hz'] is not None:
            filters['subsonic_highpass'] = _combo('ButterworthHighpass', setup['subsonic_hz'])
            sub.insert(0, 'subsonic_highpass')
        delay = _number(setup['sub_delay_ms'], 'sub_delay_ms', BOUNDS['sub_delay_ms'], 'unsafe')
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms'}}
        chain([0, 1], ['main_highpass', *modal['main'], *shared])
        chain([2], [*sub, *modal['sub'], *shared, 'sub_delay'])
    else:
        playback = 4
        mixers = _mixer('split', [[(0, 0.0)], [(1, 0.0)], [(0, 0.0)], [(1, 0.0)]])
        pipeline.append({'type': 'Mixer', 'name': 'split'})
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', setup['tweeter_hpf_hz'])
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', setup['tweeter_hpf_hz'])
        chain([0, 1], ['woofer_lowpass', *modal['main'], *shared])
        chain([2, 3], ['tweeter_highpass', *shared])

    def device(channels):
        return {'type': 'Alsa', 'channels': channels, 'device': 'hw:CHANGE_ME', 'format': 'S32_LE'}

    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'capture': device(2),
                          'playback': device(playback)},
              'filters': filters}
    if mixers:
        config['mixers'] = mixers
    config['pipeline'] = pipeline
    # The last gate, and it fails closed: anything but a clean pass from the linter is refused.
    verdict = dsp_linter.lint_dsp_config(config, **lint_options(setup))
    if verdict['verdict'] != 'pass':
        raise RoomModeError('The configuration does not pass the DSP safety check: '
                            + ' '.join((*verdict['violations'], *verdict['warnings'])),
                            'unsafe')
    return config


def lint_options(setup):
    """The keyword arguments for ``dsp_linter.lint_dsp_config`` that describe this setup."""
    options = {'speaker_mode': 'biamp' if setup['layout'] == 'bi-amp' else setup['layout']}
    if setup['layout'] == 'bi-amp':
        options['tweeter_channels'] = (2, 3)
    if setup['sub_box'] == 'ported':
        options.update(ported_sub_channels=(2,), port_tuning_hz=setup['port_tuning_hz'])
    return options


def _scalar(value):
    if value == {}:
        return '{}'
    if value == []:
        return '[]'
    return json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """Block-style YAML of dicts, lists, text and numbers."""
    pad = ' ' * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines += [f'{pad}{key}:', to_yaml(item, indent + 2)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    elif all(not isinstance(item, (dict, list)) for item in value):
        lines += [f'{pad}- {_scalar(item)}' for item in value]
    else:
        for item in value:
            inner = to_yaml(item, indent + 2)
            lines.append(f'{pad}- {inner[indent + 2:]}')
    return '\n'.join(lines)


def yaml_text(setup, report):
    """The YAML file, with the verdict and the playback limits as comments."""
    header = [
        '# Draft CamillaDSP configuration from predicted room modes. Cut-only. Not applied, not measured.',
        f"# Room verdict: {report['verdict']}. Layout: {setup['layout']}.",
        '# Set both devices (hw:CHANGE_ME) and check the output wiring before any sound is played.',
        f"# Playback limits, kept by you and not by this file: sweep ceiling {setup['sweep_ceiling_dbfs']:g} dBFS, "
        f"identify ceiling {setup['identify_ceiling_dbfs']:g} dBFS, play cap {setup['play_cap_min']:g} min.",
        *(f"# {item['message']}" for item in report['findings']
          if item['code'] in ('OTHER_NULLS', 'CUT_Q_LIMITED')),
    ]
    return '\n'.join([*header, '---', to_yaml(build_config(setup, report))])


# ---- text -----------------------------------------------------------------------------------------
def _room_lines(report):
    room, inputs = report['room'], report['inputs']
    return [f"  Room               {inputs['length']:.2f} x {inputs['width']:.2f} x {inputs['height']:.2f} m, "
            f"{room['volume_m3']:g} m3, {inputs['temp_c']:g} C ({room['speed_of_sound_mps']:g} m/s)",
            f"  Schroeder          {room['schroeder_hz']:g} Hz (diffuse T60 {room['diffuse_t60_s']:g} s)",
            f"  Proportions        {'inside' if room['ratios']['in_bolt_area'] else 'outside'} the Bolt area, Bonello "
            + {True: 'passes', False: 'fails', None: 'not judged'}[room['bonello']['passes']],
            f"  Close mode pairs   {len(room['close_modes'])} within 5% below "
            f"{room['dominant_ceiling_hz']:g} Hz"]


def _finding_lines(report):
    return ['Findings:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])] \
        if report['findings'] else ['Findings: none']


def _mode_lines(report):
    ceiling = report['room']['dominant_ceiling_hz']
    lines = ['  mode     kind             Hz    T60 s  -30 dB s      Q   overlap']
    lines += [f"  {item['label']:<8} {item['kind']:<10} {item['frequency_hz']:8.2f} {item['t60_s']:8.3f} "
              f"{item['t30db_s']:9.3f} {item['q']:6.1f} {item['modal_overlap']:9.3f}"
              + (' uncertain' if item['uncertain'] else '')
              for item in report['modes'] if item['frequency_hz'] <= ceiling]
    return lines


def _position_lines(report):
    if not report['positions']:
        return []
    lines = [f"  mode           Hz  speaker  {'sub':>7}  listener  class"]

    def shown(values, name):
        return f'{values[name]:+.2f}' if name in values else '-'

    lines += [f"  {item['label']:<8} {item['frequency_hz']:8.2f} {shown(item['pressure'], 'speaker'):>8} "
              f"{shown(item['pressure'], 'sub'):>8} {shown(item['pressure'], 'listener'):>9}  {item['class']}"
              for item in report['positions']]
    return lines


def _notch_lines(report):
    lines = [f"  {group} cut          {freq:8.2f} Hz  Q {q:g}  {gain:+.1f} dB"
             for group, items in report['notches'].items() for freq, q, gain in items]
    return ['Cuts:', *lines] if lines else ['Cuts: none']


def report_text(command, report):
    """The text of analyze, modes or position."""
    title = {'analyze': 'Room modes and ringing', 'modes': 'Room modes', 'position': 'Positions'}[command]
    lines = [f"{title}: {report['verdict'].upper()}", *_room_lines(report)]
    if command == 'modes':
        lines += _mode_lines(report)
    elif command == 'position':
        lines += _position_lines(report)
    else:
        lines += _position_lines(report) + _notch_lines(report)
    return '\n'.join([*lines, *_finding_lines(report), report['safety_note']])


def presets_report():
    """Every preset with its verdict."""
    return {name: {'description': values['description'], 'layout': values['layout'],
                   'verdict': analyze(normalize(preset=name))['verdict']} for name, values in PRESETS.items()}


def thresholds():
    """Every fixed number the engine judges or refuses with."""
    return {'bounds': {name: list(limits) for name, limits in BOUNDS.items()},
            'eq_and_shelf_gain_max_db': EQ_GAIN_DB[1], 'shelf_q_max': BUTTERWORTH_Q,
            'ported_subsonic_min_hz': f'max({SUBSONIC_FLOOR_HZ:g}, {SUBSONIC_SHARE:g} x port tuning)',
            'node_pressure_max': NULL_PRESSURE, 'boom_coupling_min': BOOM_COUPLING, 'ring_t60_min_s': RING_T60_S,
            'close_modes_share': CLOSE, 'mode_order_max': MAX_ORDER, 'notch_depth_max_db': MAX_NOTCH_DB,
            'notches_per_output_max': MAX_NOTCHES, 'absorption': dict(MATERIALS)}


def compare(first, second):
    """Two normalized setups side by side. The verdict is that of the second, the proposal."""
    sides = []
    for setup in (first, second):
        report = analyze(setup)
        count = {kind: sum(item['class'] == kind and item['primary'] for item in report['positions'])
                 for kind in ('cancellation_null', 'booming_peak')}
        sides.append({'preset': setup['preset'], 'verdict': report['verdict'],
                      'schroeder_hz': report['room']['schroeder_hz'], 'axial_clusters': len(report['room']['axial_clusters']),
                      'primary_nulls': count['cancellation_null'], 'primary_booms': count['booming_peak'],
                      'cuts': sum(map(len, report['notches'].values()))})
    return {'verdict': sides[1]['verdict'], 'applied': False, 'live_sound_changed': False,
            'first': sides[0], 'second': sides[1], 'safety_note': SAFETY_NOTE}


def _compare_text(result):
    first, second = result['first'], result['second']
    lines = [f"Comparison: second is {result['verdict'].upper()}", f"  {'':<18} {'first':>8} {'second':>8}"]
    lines += [f'  {name:<18} {first[name]!s:>8} {second[name]!s:>8}'
              for name in ('verdict', 'schroeder_hz', 'axial_clusters', 'primary_nulls', 'primary_booms', 'cuts')]
    return '\n'.join([*lines, result['safety_note']])


# ---- command line ---------------------------------------------------------------------------------
def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _numbers(separator, sizes, example):
    def parse(text):
        parts = text.split(separator)
        try:
            if len(parts) in sizes:
                return tuple(map(float, parts))
        except ValueError:
            pass
        raise argparse.ArgumentTypeError(f'must be like {example}, not {text!r}')
    return parse


_POINT = _numbers(',', (3,), '0.5,1.2,1.1')


def _setup_options(parser):
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    parser.add_argument('--units', default='m', help='m or ft, for the lengths and positions you type (default m)')
    for name in LENGTHS:
        parser.add_argument('--' + name, type=float, metavar='N', help=f'room {name}')
    temperature = parser.add_mutually_exclusive_group()
    temperature.add_argument('--temp-c', type=float, metavar='N', help='air temperature, Celsius (default 20)')
    temperature.add_argument('--temp-f', type=float, metavar='N', help='air temperature, Fahrenheit')
    for name in SURFACES:
        parser.add_argument('--' + name, metavar='MATERIAL',
                            help=f"{', '.join(MATERIALS)} (default {DEFAULT_SURFACES[name]})")
    for name in POSITIONS:
        parser.add_argument('--' + name, type=_POINT, metavar='X,Y,Z',
                            help=f'{name} from the front wall, the left wall and the floor')
    parser.add_argument('--order', type=int, metavar='N', help='highest mode index, 1 to 4 (default 4)')
    parser.add_argument('--layout', metavar='NAME', help=', '.join(LAYOUTS))
    parser.add_argument('--sub-box', metavar='NAME', help='sealed (default) or ported')
    for name, (low, high) in BOUNDS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N', help=f'{low:g} to {high:g}')
    parser.add_argument('--peq', action='append', type=_numbers(':', (3,), '45:4:-6'), metavar='HZ:Q:DB',
                        help='your own cut; a boost is refused')
    for name in ('low-shelf', 'high-shelf'):
        parser.add_argument('--' + name, type=_numbers(':', (2, 3), '80:-3'), metavar='HZ:DB[:Q]',
                            help='shelf that only cuts, Q 0.7071 or less')


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False,
                     description='Predict room modes, ringing, peaks and nulls in a garage. Read-only.',
                     epilog='Exit status: 0 pass, 1 warn, 2 fail, refused or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, parser_class=_Parser)
    for name, text in (('analyze', 'everything: room, positions, cuts and findings'), ('modes', 'the mode table'),
                       ('position', 'pressure at speaker, sub and seat'), ('compare', 'two setups side by side'),
                       ('dsp-config', 'a cut-only CamillaDSP YAML'), ('presets', 'the example rooms'),
                       ('thresholds', 'the limits and thresholds')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        if name not in ('presets', 'thresholds'):
            _setup_options(command)
        if name == 'compare':
            command.add_argument('--against', metavar='NAME', help='the preset to compare with')
            for point in POSITIONS:
                command.add_argument(f'--alt-{point}', type=_POINT, metavar='X,Y,Z', help=f'another {point} position')
        command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _run(options):
    """(text, exit status) of one command."""
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'presets':
        result = presets_report()
        text = '\n'.join(f"{name:<28} {item['verdict']:<5} {item['layout']:<7} {item['description']}"
                         for name, item in result.items())
        return _json(result) if as_json else text, 0
    if command == 'thresholds':
        result = thresholds()
        text = '\n'.join(f'{name}: {json.dumps(value)}' for name, value in result.items())
        return _json(result) if as_json else text, 0
    preset, units = options.pop('preset'), options.pop('units')
    against = options.pop('against', None)
    other = {name: options.pop(f'alt_{name}', None) for name in POSITIONS}
    fahrenheit = options.pop('temp_f')
    if fahrenheit is not None:
        options['temp_c'] = (_number(fahrenheit, 'temp_f', (-22.0, 131.0)) - 32) * 5 / 9
    setup = normalize(options, preset=preset, units=units)
    if command == 'compare':
        other = {name: value for name, value in other.items() if value is not None}
        if against is None and not other:
            raise RoomModeError('compare: needs --against or an --alt- position', 'missing')
        if against is None:
            second = normalize({**options, **other}, preset=preset, units=units)
        else:
            second = normalize(other, preset=against, units=units)
        result = compare(setup, second)
        status = result['verdict']
        text = _json(result) if as_json else _compare_text(result)
    else:
        report = analyze(setup)
        status = report['verdict']
        if command == 'dsp-config':
            text = yaml_text(setup, report)
            if as_json:
                text = _json({'verdict': status, 'applied': False, 'live_sound_changed': False, 'yaml': text,
                              'findings': report['findings']})
        else:
            if command == 'position' and not report['positions']:
                raise RoomModeError('position: needs a speaker and a listener position', 'missing')
            text = _json(report) if as_json else report_text(command, report)
    return text, {'pass': 0, 'warn': 1, 'fail': 2}[status]


def main(argv=None):
    """Run one subcommand. 0 is pass, 1 warn, 2 fail or refused."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text, status = _run(options)
    except RoomModeError as error:
        if as_json:
            _emit(_json({'verdict': 'fail', 'refused': True, 'applied': False, 'live_sound_changed': False,
                         'error': {'code': error.code, 'message': error.message}}))
        print(f'refused: {error.message}', file=sys.stderr)
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
