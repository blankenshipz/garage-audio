"""3D room modes, boundary (SBIR) nulls and a keep-out-aware speaker and subwoofer placement search (stdlib only).

``optimize_placement(preset=None, **values)`` takes the fields of ``OptimizerConfig`` as plain JSON-like values and
returns a frozen ``PlacementReport``; ``to_dict()`` is plain JSON. The parts are also there on their own, among them
``mode_frequency``, ``room_modes``, ``bonello_check``, ``modal_coupling``, ``modal_response_db``, ``sbir_nulls``,
``blocking_reason``, ``check_safety`` and ``list_presets``.

Every invalid value raises ``PlacementOptimizerError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers. A value that is valid but unsafe is a FAIL finding instead.

Axes, everywhere in this module:

* x in [0, width_m] from the left wall, y in [0, length_m] from the front wall, z in [0, height_m] from the floor. So
  left = x, right = W - x, front = y, rear = L - y, floor = z and ceiling = H - z.
* The mode order (nx, ny, nz) counts half waves along the LENGTH, the WIDTH and the HEIGHT, in this order. nx therefore
  belongs to the coordinate y and ny to the coordinate x.

Modes:

* f(nx, ny, nz) = (c / 2) * sqrt((nx / L)^2 + (ny / W)^2 + (nz / H)^2), from 20 to 250 Hz.
* RT60 = 0.161 V / A, with A = S * mean alpha (Sabine) or -S * ln(1 - mean alpha) (Eyring). The Eyring value sets the
  damping and the Schroeder frequency 2000 * sqrt(RT60 / V).
* Response, in dB against the free field at 1 m: 20 log10(4 pi |G|) with
  G = (1 / V) * sum(e * psi(source) * psi(listener) / (k_n^2 - k^2 + 2j k d / c)), d = 6.908 / RT60, e = 2 for each
  order that is not zero, over all modes up to 300 Hz and the pressure mode (0, 0, 0).
* Bonello: modes are counted in whole 1/3-octave bands (20 to 250 Hz nominal), so the count of the outer bands is not
  cut off. ``decreases`` lists every lower count. A single lost mode is normal in a good room, and a mode next to a band
  edge can fall on either side, so MODAL_CLUSTER_WARN needs a drop of 2 or more that is left after the modes within 1 %
  of the shared edge are moved up. It also comes from clusters in a band with fewer than 5 modes: 2 modes within 1 %, or
  3 within 5 %.

Boundaries:

* A boundary at the distance d cancels at c / (4 d) and reinforces at c / (2 d). The estimated notch is
  20 log10(1 - sqrt(1 - alpha)), the worst case with the listener on the axis of that boundary.
* A main speaker has a severe null when a WALL cancels by 10 dB or more from crossover_hz to 250 Hz. Floor and ceiling
  are listed but not judged: their path difference depends on the height of the listener and is not 2 d.

Search: a fixed grid of mains, mirrored at x = W / 2, and of subwoofer positions, without keep-outs, clearances and
places close to a listener. The subwoofer is judged up to crossover_hz and the mains above. Ranked by the number of
severe nulls, then by score = std_db + 0.25 * |worst_null_db| + 0.1 * delay_ms, then by the coordinates. A usable
current placement takes part, so that the result never ranks below it. The nearer source is delayed, so the delay is
never negative, and more than 20 ms rules a pair out. Without a region of its own, the search keeps the mains in the
first 1.5 m from the front wall and the subwoofer within 0.6 m of a wall. Only when nothing is free there, it takes the
front half of the room and the whole floor.

EQ is cut-only. A null is a cancellation: a boost there only costs headroom and excursion.

Read-only: nothing here opens a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import heapq
import json
import math
import os
import statistics
import sys
from typing import Optional

SCHEMA_VERSION = 1
KIND = 'placement_optimization'

MODE_MIN_HZ, MODE_MAX_HZ = 20.0, 250.0
MODAL_SUM_MAX_HZ = 300.0
# Exact centres of the nominal 1/3-octave bands from 20 to 250 Hz.
THIRD_OCTAVES = tuple((nominal, 1000 * 10 ** (index / 10)) for nominal, index in zip(
    (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0), range(-17, -5)))
HALF_BAND = 10 ** 0.05
BAND_EDGE_TOLERANCE = 0.01
MIN_BONELLO_DROP = 2
DENSE_BAND_MODES = 5
PAIR_TOLERANCE, PILE_TOLERANCE, PILE_MODES = 0.01, 0.05, 3

BOUNDARIES = ('front', 'rear', 'left', 'right', 'floor', 'ceiling')
WALLS = BOUNDARIES[:4]
SEVERE_NULL_DB = -10.0
DEEPEST_NULL_DB = -60.0
FLUSH_M = 0.25

LIMITER_DBFS = (-12.0, -0.1)
DELAY_CAP_MS = 20.0
SWEEP_MAX_DBFS, IDENTIFY_MAX_DBFS = -12.0, -20.0
PLAY_CAP_MIN = 240.0

# The smallest and the largest value, both allowed.
LIMITS = {'length_m': (1.5, 20.0), 'width_m': (1.5, 20.0), 'height_m': (1.5, 20.0),
          'speed_of_sound_mps': (300.0, 400.0), 'crossover_hz': (40.0, 200.0), 'wall_clearance_m': (0.0, 2.0),
          'speaker_margin_m': (0.0, 2.0), 'grid_step_m': (0.1, 1.0)}
ALPHAS = ('wall_alpha', 'floor_alpha', 'ceiling_alpha')
SAFETY_NUMBERS = ('limiter_dbfs', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs')
MAX_VOLUME_M3 = 500.0                       # keeps the number of modes and the run time small
MAX_LISTENERS, MAX_KEEP_OUTS, MAX_GAINS, MAX_TOP, MAX_NAME = 8, 32, 32, 10, 64
MAX_JSON_BYTES, MAX_JSON_DEPTH = 256 * 1024, 12

MIN_MAIN_SPACING_M, MIN_SUB_SPACING_M, MIN_LISTENER_M = 0.8, 0.3, 0.5
MAIN_HEIGHT_M, SUB_HEIGHT_M = (1.1, 1.4), 0.25
FRONT_ZONE_M, WALL_ZONE_M = 1.5, 0.6        # where the mains and the subwoofer are looked for first
FINEST_STEP_M, MAX_CANDIDATES = 0.1, 400
GRID_PER_OCTAVE = 24
NULL_WEIGHT, DELAY_WEIGHT = 0.25, 0.1

MIN_PEAK_DB, MAX_CUT_DB, MAX_PEAKS, PEAK_Q = 3.0, 12.0, 6, (1.0, 10.0)

SEVERITIES = ('PASS', 'WARN', 'FAIL')
EPS = 1e-9

ASSUMPTIONS = (
    'The room is an empty box with parallel walls. Vehicles, shelves, open doors and light panels change the modes.',
    'Speakers are points at their acoustic centre and radiate evenly in the bass.',
    'Only the first quarter-wave null of each boundary is listed; odd multiples of it follow above.',
    'The delay covers the path difference only. Crossover, DSP and amplifier latency come on top; measure them.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values; measure at the listening '
               'positions before you apply any filter or delay.')
SBIR_ADVICE = ('Mount the speaker flush (< 0.25 m), pull it further out, or put a porous acoustic absorption panel on '
               'that wall. Do not boost the null with EQ.')


class PlacementOptimizerError(ValueError):
    """An invalid value. The message starts with the name of the parameter."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- data ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True, order=True)
class Point:
    x: float
    y: float
    z: float


@dataclasses.dataclass(frozen=True)
class Listener:
    name: str
    x: float
    y: float
    z: float


@dataclasses.dataclass(frozen=True)
class Box:
    """Used for keep-outs, and for the regions that candidates must be in."""
    name: str
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    z_min: float
    z_max: float


@dataclasses.dataclass(frozen=True)
class Baseline:
    left: Point
    right: Point
    sub: Point


@dataclasses.dataclass(frozen=True)
class OptimizerConfig:
    length_m: float
    width_m: float
    height_m: float
    listening_positions: tuple[Listener, ...]           # the first one is the primary position
    wall_alpha: float = 0.12
    floor_alpha: float = 0.05
    ceiling_alpha: float = 0.15
    speed_of_sound_mps: float = 343.0
    crossover_hz: float = 80.0
    keep_outs: tuple[Box, ...] = ()
    wall_clearance_m: float = 0.1                       # from the four walls
    speaker_margin_m: float = 0.1                       # around every keep-out
    main_region: Optional[Box] = None                   # of the left speaker; the right one is its mirror image
    sub_region: Optional[Box] = None
    baseline: Optional[Baseline] = None
    alignment_reference: str = 'primary'                # or 'average', the mean of all listening positions
    grid_step_m: float = 0.4
    top_n: int = 3
    delay_ms: Optional[float] = None
    requested_peq_gains_db: tuple[float, ...] = ()
    requested_null_boost_db: Optional[float] = None
    requested_null_boost_hz: Optional[float] = None
    limiter_dbfs: float = -1.0
    sweep_ceiling_dbfs: float = -12.0
    identify_ceiling_dbfs: float = -20.0
    play_cap_minutes: float = 240.0


@dataclasses.dataclass(frozen=True)
class Mode:
    frequency_hz: float
    order: tuple[int, int, int]                         # along length, width, height
    kind: str


@dataclasses.dataclass(frozen=True)
class Reverberation:
    volume_m3: float
    surface_m2: float
    mean_alpha: float
    rt60_sabine_s: float
    rt60_s: float
    schroeder_hz: float


@dataclasses.dataclass(frozen=True)
class BandCount:
    nominal_hz: float
    low_hz: float
    high_hz: float
    count: int


@dataclasses.dataclass(frozen=True)
class Bonello:
    bands: tuple[BandCount, ...]
    decreases: tuple[float, ...]                        # nominal bands with fewer modes than the band below
    significant_decreases: tuple[float, ...]
    clusters: tuple[tuple[Mode, ...], ...]

    @property
    def flagged(self):
        return bool(self.significant_decreases or self.clusters)


@dataclasses.dataclass(frozen=True)
class BoundaryNull:
    boundary: str
    distance_m: float
    null_hz: Optional[float]                            # None directly at the boundary
    reinforce_hz: Optional[float]
    alpha: float
    depth_db: float
    in_passband: bool
    severe: bool


@dataclasses.dataclass(frozen=True)
class Placement:
    left: Point
    right: Point
    sub: Point
    std_db: float
    worst_null_db: float
    path_difference_m: float                            # sub minus mains; positive when the sub is further away
    delay_ms: float
    delayed: str                                        # 'sub', 'mains' or 'none'
    severe_nulls: int
    score: float
    sbir_left: tuple[BoundaryNull, ...]
    sbir_right: tuple[BoundaryNull, ...]


@dataclasses.dataclass(frozen=True)
class PeakCut:
    frequency_hz: float
    q: float
    gain_db: float
    nearest_mode: tuple[int, int, int]


@dataclasses.dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    message: str


@dataclasses.dataclass(frozen=True)
class PlacementReport:
    preset: Optional[str]
    config: OptimizerConfig
    reverberation: Reverberation
    modes: tuple[Mode, ...]
    bonello: Bonello
    candidates: dict
    placements: tuple[Placement, ...]
    baseline: Optional[Placement]
    baseline_feasible: Optional[bool]
    peak_cuts: tuple[PeakCut, ...]
    response: dict
    findings: tuple[Finding, ...]
    recommendations: tuple[str, ...]

    @property
    def status(self):
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        return self.status != 'FAIL'

    @property
    def exit_code(self):
        return 0 if self.ok else 1

    @property
    def best(self):
        return self.placements[0] if self.placements else None

    @property
    def codes(self):
        return tuple(item.code for item in self.findings)

    @property
    def variance_improvement_db(self):
        """How much the spread between the seats falls; None without a baseline or a result."""
        return self.baseline.std_db - self.best.std_db if self.baseline and self.best else None

    @property
    def null_improvement_db(self):
        """How much shallower the deepest null gets; None without a baseline or a result."""
        return self.best.worst_null_db - self.baseline.worst_null_db if self.baseline and self.best else None

    def to_dict(self):
        kinds = [mode.kind for mode in self.modes]
        return _plain({
            'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
            'ok': self.ok, 'status': self.status, 'preset': self.preset, 'inputs': self.config,
            'reverberation': self.reverberation,
            'modes': {'total': len(kinds), **{kind: kinds.count(kind) for kind in ('axial', 'tangential', 'oblique')},
                      'list': self.modes},
            'bonello': {**_shallow(self.bonello), 'flagged': self.bonello.flagged},
            'candidates': self.candidates, 'best': self.best, 'placements': self.placements,
            'baseline': self.baseline, 'baseline_feasible': self.baseline_feasible,
            'variance_improvement_db': self.variance_improvement_db,
            'null_improvement_db': self.null_improvement_db,
            'peak_cuts': self.peak_cuts, 'response': self.response, 'findings': self.findings,
            'recommendations': self.recommendations, 'assumptions': ASSUMPTIONS, 'safety_note': SAFETY_NOTE})


def _shallow(item):
    return {field.name: getattr(item, field.name) for field in dataclasses.fields(item)}


def _plain(value):
    """JSON types only, floats with 4 decimals and without a negative zero."""
    if dataclasses.is_dataclass(value):
        value = _shallow(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 4) + 0.0 if isinstance(value, float) else value


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


# ---- presets -------------------------------------------------------------------------------------
def _box(name, *bounds):
    return dict(zip(('name', 'x_min', 'x_max', 'y_min', 'y_max', 'z_min', 'z_max'), (name, *bounds)))


def _seat(name, x, y, z):
    return {'name': name, 'x': x, 'y': y, 'z': z}


def _current(left, right, sub):
    return {name: dict(zip('xyz', point)) for name, point in (('left', left), ('right', right), ('sub', sub))}


_TWO_CAR = {
    'length_m': 6.4, 'width_m': 6.1, 'height_m': 2.8,
    'listening_positions': [_seat('workbench', 3.05, 3.2, 1.6), _seat('car_bay', 1.6, 4.4, 1.2),
                            _seat('hangout', 4.6, 4.2, 1.1)],
    'keep_outs': [_box('parked_vehicle_bay', 0.4, 2.6, 1.9, 6.4, 0.0, 1.6),
                  _box('overhead_door_travel', 0.3, 5.8, 3.4, 6.4, 2.2, 2.8)]}

PRESETS = {
    'standard-2car-garage-21': {
        'description': '2.1 system in a 6.4 x 6.1 x 2.8 m two-car garage with one bay kept free', **_TWO_CAR,
        'baseline': _current((0.6, 0.6, 1.2), (5.5, 0.6, 1.2), (3.05, 1.5, 0.25))},
    'single-car-woodshop': {
        'description': 'narrow 6.0 x 3.4 x 2.6 m woodshop with a workbench and a table saw',
        'length_m': 6.0, 'width_m': 3.4, 'height_m': 2.6,
        'listening_positions': [_seat('table_saw_operator', 1.7, 4.4, 1.6), _seat('workbench', 2.3, 2.6, 1.6)],
        'keep_outs': [_box('workbench', 2.7, 3.4, 1.6, 4.2, 0.0, 1.0), _box('table_saw', 0.9, 2.3, 3.0, 4.0, 0.0, 1.1)],
        'baseline': _current((0.5, 0.6, 1.2), (2.9, 0.6, 1.2), (1.7, 1.5, 0.25))},
    'flush-wall-mains-sbir-fix': {
        'description': 'mains moved from 0.70 m, with a null at 122.5 Hz, to less than 0.20 m from the front wall',
        'length_m': 6.5, 'width_m': 4.2, 'height_m': 2.7,
        'listening_positions': [_seat('workbench', 2.1, 3.6, 1.5), _seat('hangout', 1.4, 4.6, 1.1)],
        'main_region': _box('flush_mount', 0.1, 1.7, 0.12, 0.18, 1.2, 1.2),
        'baseline': _current((1.2, 0.70, 1.2), (3.0, 0.70, 1.2), (2.1, 0.4, 0.25))},
    'cube-garage-modal-cluster': {
        'description': 'nearly cubic 4.0 x 4.0 x 3.9 m garage with stacked modes',
        'length_m': 4.0, 'width_m': 4.0, 'height_m': 3.9,
        'listening_positions': [_seat('workbench', 2.0, 2.6, 1.5), _seat('hangout', 1.2, 3.2, 1.1)],
        'baseline': _current((0.6, 0.6, 1.2), (3.4, 0.6, 1.2), (2.0, 0.4, 0.25))},
    'trapped-sbir-midbass-null': {
        'description': 'mains tied to a shelf 0.65 m from the front wall, with a null at 131.9 Hz',
        'length_m': 6.5, 'width_m': 4.2, 'height_m': 2.7,
        'listening_positions': [_seat('workbench', 2.1, 3.6, 1.5), _seat('hangout', 1.4, 4.6, 1.1)],
        'main_region': _box('fixed_shelf', 1.1, 1.7, 0.65, 0.65, 1.3, 1.3)},
    'boost-to-fill-null-refused': {
        'description': 'a request for +6 dB of EQ in a null at 95 Hz', **_TWO_CAR,
        'requested_null_boost_db': 6.0, 'requested_null_boost_hz': 95.0},
    'impossible-keepout-zones': {
        'description': 'keep-outs that fill the whole room',
        'length_m': 6.0, 'width_m': 5.5, 'height_m': 2.6,
        'listening_positions': [_seat('workbench', 2.75, 3.0, 1.5)],
        'keep_outs': [_box('vehicle_bays', 0.0, 5.5, 2.0, 6.0, 0.0, 2.6),
                      _box('tool_storage', 0.0, 5.5, 0.0, 2.0, 0.0, 2.6)]},
    'unsafe-limiter-and-playcap': {
        'description': 'a limiter at 0 dBFS and 300 minutes of playing', **_TWO_CAR,
        'limiter_dbfs': 0.0, 'play_cap_minutes': 300.0}}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=None, high=None):
    """A finite float in [low, high]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PlacementOptimizerError(f'{name}: must be a number')
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise PlacementOptimizerError(f'{name}: must be finite')
    if low is not None and number < low or high is not None and number > high:
        raise PlacementOptimizerError(f'{name}: must be ' + (f'at least {low:g}' if high is None else
                                                             f'from {low:g} to {high:g}'))
    return number


def _positive(value, name):
    number = _number(value, name)
    if number <= 0:
        raise PlacementOptimizerError(f'{name}: must be greater than 0')
    return number


def _alpha(value, name):
    number = _number(value, name)
    if not 0 < number <= 1:
        raise PlacementOptimizerError(f'{name}: must be greater than 0 and at most 1')
    return number


def _order(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PlacementOptimizerError(f'{name}: must be a whole number of at least 0')
    return value


def _label(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise PlacementOptimizerError(f'{name}: must be a printable text of 1 to {MAX_NAME} characters')
    return value


def _mapping(value, name, keys):
    """A dict with exactly these keys."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = _shallow(value)
    if not isinstance(value, dict):
        raise PlacementOptimizerError(f'{name}: must be an object')
    for key in keys:
        if key not in value:
            raise PlacementOptimizerError(f'{name}.{key}: is required', 'missing_field')
    if len(value) != len(keys):
        raise PlacementOptimizerError(f'{name}: allows only the keys {", ".join(keys)}', 'unknown_field')
    return value


def _sequence(value, name, most, least=0):
    if not isinstance(value, (list, tuple)):
        raise PlacementOptimizerError(f'{name}: must be a list')
    if not least <= len(value) <= most:
        raise PlacementOptimizerError(f'{name}: must have {least} to {most} items')
    return value


def _coordinates(value, name, room):
    return [_number(value[axis], f'{name}.{axis}', 0.0, size) for axis, size in zip('xyz', room)]


def _make_box(value, name, room, *, flat=False):
    """A box in the room. Only a region may be flat, because a shelf can fix a coordinate."""
    keys = ('x_min', 'x_max', 'y_min', 'y_max', 'z_min', 'z_max')
    if flat and isinstance(value, dict) and 'name' not in value:
        value = {'name': name, **value}
    value = _mapping(value, name, ('name', *keys))
    label = _label(value['name'], f'{name}.name')
    bounds = {}
    for axis, size in zip('xyz', room):
        low, high = (_number(value[f'{axis}_{end}'], f'{name}.{axis}_{end}', 0.0, size) for end in ('min', 'max'))
        if low > high or low == high and not flat:
            raise PlacementOptimizerError(f'{name}.{axis}_min: must be less than {axis}_max')
        bounds[f'{axis}_min'], bounds[f'{axis}_max'] = low, high
    return Box(label, **bounds)


def build_config(preset=None, **values):
    """Check the values, which replace those of the ``preset``, and return an ``OptimizerConfig``.

    None stands for a value that is not given.
    """
    fields = {field.name: field for field in dataclasses.fields(OptimizerConfig)}
    for name in values:
        if name not in fields:
            raise PlacementOptimizerError(f'{str(name)[:MAX_NAME]!a}: is not a known argument', 'unknown_field')
    merged = {}
    if preset is not None:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise PlacementOptimizerError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
        merged = {name: value for name, value in PRESETS[preset].items() if name != 'description'}
    merged.update((name, value) for name, value in values.items() if value is not None)
    for name, field in fields.items():
        if name not in merged:
            if field.default is dataclasses.MISSING:
                raise PlacementOptimizerError(f'{name}: is required without a preset', 'missing_field')
            merged[name] = field.default

    checked = dict(merged)
    for name in ('length_m', 'width_m', 'height_m'):
        _positive(merged[name], name)
    for name, (low, high) in LIMITS.items():
        checked[name] = _number(merged[name], name, low, high)
    for name in ALPHAS:
        checked[name] = _alpha(merged[name], name)
    for name in SAFETY_NUMBERS:
        checked[name] = _number(merged[name], name)
    for name in ('delay_ms', 'requested_null_boost_db'):
        checked[name] = None if merged[name] is None else _number(merged[name], name)
    if merged['requested_null_boost_hz'] is not None:
        checked['requested_null_boost_hz'] = _positive(merged['requested_null_boost_hz'], 'requested_null_boost_hz')
    checked['play_cap_minutes'] = _positive(merged['play_cap_minutes'], 'play_cap_minutes')
    checked['requested_peq_gains_db'] = tuple(
        _number(gain, f'requested_peq_gains_db[{index}]') for index, gain in enumerate(
            _sequence(merged['requested_peq_gains_db'], 'requested_peq_gains_db', MAX_GAINS)))
    if _order(merged['top_n'], 'top_n') not in range(1, MAX_TOP + 1):
        raise PlacementOptimizerError(f'top_n: must be from 1 to {MAX_TOP}')
    if merged['alignment_reference'] not in ('primary', 'average'):
        raise PlacementOptimizerError('alignment_reference: must be primary or average')

    room = checked['width_m'], checked['length_m'], checked['height_m']
    if math.prod(room) > MAX_VOLUME_M3:
        raise PlacementOptimizerError(f'length_m: the room must not exceed {MAX_VOLUME_M3:g} m3')
    listeners = []
    for index, item in enumerate(_sequence(merged['listening_positions'], 'listening_positions', MAX_LISTENERS, 1)):
        name = f'listening_positions[{index}]'
        item = _mapping(item, name, ('name', *'xyz'))
        listeners.append(Listener(_label(item['name'], f'{name}.name'), *_coordinates(item, name, room)))
    if len({item.name for item in listeners}) != len(listeners):
        raise PlacementOptimizerError('listening_positions: names must be different')
    checked['listening_positions'] = tuple(listeners)
    checked['keep_outs'] = tuple(_make_box(item, f'keep_outs[{index}]', room) for index, item in enumerate(
        _sequence(merged['keep_outs'], 'keep_outs', MAX_KEEP_OUTS)))
    for name in ('main_region', 'sub_region'):
        checked[name] = None if merged[name] is None else _make_box(merged[name], name, room, flat=True)
    if merged['baseline'] is not None:
        parts = _mapping(merged['baseline'], 'baseline', ('left', 'right', 'sub'))
        checked['baseline'] = Baseline(*(
            Point(*_coordinates(_mapping(parts[part], f'baseline.{part}', 'xyz'), f'baseline.{part}', room))
            for part in ('left', 'right', 'sub')))
    return OptimizerConfig(**checked)


# ---- modes ---------------------------------------------------------------------------------------
def mode_frequency(nx, ny, nz, length_m, width_m, height_m, speed_of_sound_mps=343.0):
    """The frequency of the mode with nx, ny and nz half waves along length, width and height."""
    orders = _order(nx, 'nx'), _order(ny, 'ny'), _order(nz, 'nz')
    sizes = _positive(length_m, 'length_m'), _positive(width_m, 'width_m'), _positive(height_m, 'height_m')
    return _positive(speed_of_sound_mps, 'speed_of_sound_mps') / 2 * math.hypot(*(
        order / size for order, size in zip(orders, sizes)))


def classify_mode(nx, ny, nz):
    count = sum(1 for order in (_order(nx, 'nx'), _order(ny, 'ny'), _order(nz, 'nz')) if order)
    if not count:
        raise PlacementOptimizerError('nx: one order must be greater than 0')
    return ('axial', 'tangential', 'oblique')[count - 1]


def room_modes(length_m, width_m, height_m, speed_of_sound_mps=343.0, low_hz=MODE_MIN_HZ, high_hz=MODE_MAX_HZ):
    """All modes from low_hz to high_hz, both included, by frequency and then by order."""
    sizes = [_positive(size, name) for size, name in
             ((length_m, 'length_m'), (width_m, 'width_m'), (height_m, 'height_m'))]
    speed = _positive(speed_of_sound_mps, 'speed_of_sound_mps')
    low, high = _number(low_hz, 'low_hz', 0.0), _positive(high_hz, 'high_hz')
    if 8 * math.prod(sizes) * (high / speed) ** 3 > 1e6:
        raise PlacementOptimizerError('high_hz: gives too many modes for this room')
    tops = [int(2 * high * size / speed + EPS) + 1 for size in sizes]
    found = []
    for nx in range(tops[0] + 1):
        for ny in range(tops[1] + 1):
            for nz in range(tops[2] + 1):
                frequency = speed / 2 * math.hypot(nx / sizes[0], ny / sizes[1], nz / sizes[2])
                if frequency > high:
                    break
                if frequency >= low and (nx or ny or nz):
                    found.append(Mode(frequency, (nx, ny, nz), classify_mode(nx, ny, nz)))
    return tuple(sorted(found, key=lambda mode: (mode.frequency_hz, mode.order)))


def reverberation(length_m, width_m, height_m, wall_alpha=0.12, floor_alpha=0.05, ceiling_alpha=0.15):
    """Volume, surface, absorption, RT60 after Sabine and Eyring, and the Schroeder frequency."""
    length, width, height = (_positive(size, name) for size, name in
                             ((length_m, 'length_m'), (width_m, 'width_m'), (height_m, 'height_m')))
    walls, floor = 2 * (length + width) * height, length * width
    volume, surface = floor * height, walls + 2 * floor
    absorption = (walls * _alpha(wall_alpha, 'wall_alpha') + floor * _alpha(floor_alpha, 'floor_alpha')
                  + floor * _alpha(ceiling_alpha, 'ceiling_alpha'))
    mean = min(1.0, absorption / surface)
    eyring = 0.161 * volume / (-surface * math.log1p(-mean)) if mean < 1 else 0.0
    return Reverberation(volume, surface, mean, 0.161 * volume / absorption, eyring,
                         schroeder_frequency(eyring, volume))


def schroeder_frequency(rt60_s, volume_m3):
    return 2000 * math.sqrt(_number(rt60_s, 'rt60_s', 0.0) / _positive(volume_m3, 'volume_m3'))


def bonello_check(length_m, width_m, height_m, speed_of_sound_mps=343.0):
    """The number of modes in each 1/3-octave band, the bands where it falls, and clusters in sparse bands."""
    edges = [(nominal, centre / HALF_BAND, centre * HALF_BAND) for nominal, centre in THIRD_OCTAVES]
    modes = room_modes(length_m, width_m, height_m, speed_of_sound_mps, edges[0][1], edges[-1][2])
    members = [[mode for mode in modes if low <= mode.frequency_hz < high] for _, low, high in edges]
    decreases, significant, clusters = [], [], []
    for (_, _, edge), (nominal, _, _), lower, upper in zip(edges, edges[1:], members, members[1:]):
        if len(upper) < len(lower):
            decreases.append(nominal)
            near = sum(1 for mode in lower if mode.frequency_hz >= edge * (1 - BAND_EDGE_TOLERANCE))
            if len(lower) - len(upper) - 2 * near >= MIN_BONELLO_DROP:
                significant.append(nominal)
    for band in members:
        if len(band) < DENSE_BAND_MODES:
            clusters += _clusters(band)
    return Bonello(tuple(BandCount(*edge, len(band)) for edge, band in zip(edges, members)), tuple(decreases),
                   tuple(significant), tuple(clusters))


def _clusters(band):
    """Groups of modes that are not part of a larger group: a pile within 5 %, otherwise a pair within 1 %."""
    found, start = [], 0
    while start < len(band):
        reach = [mode for mode in band[start:]
                 if mode.frequency_hz <= band[start].frequency_hz * (1 + PILE_TOLERANCE)]
        if len(reach) < PILE_MODES:
            reach = [mode for mode in reach if mode.frequency_hz <= band[start].frequency_hz * (1 + PAIR_TOLERANCE)]
        if len(reach) > 1:
            found.append(tuple(reach))
        start += len(reach)
    return found


def mode_shape(order, point, length_m, width_m, height_m):
    """cos * cos * cos at the point. The first order runs along the length, which is y."""
    nx, ny, nz = order
    return (math.cos(nx * math.pi * point.y / length_m) * math.cos(ny * math.pi * point.x / width_m)
            * math.cos(nz * math.pi * point.z / height_m))


def modal_coupling(order, source, listener, length_m, width_m, height_m):
    """How strongly the mode carries sound from the source to the listener, from -1 to 1."""
    return (mode_shape(order, source, length_m, width_m, height_m)
            * mode_shape(order, listener, length_m, width_m, height_m))


def frequency_grid(low_hz=MODE_MIN_HZ, high_hz=MODE_MAX_HZ, per_octave=GRID_PER_OCTAVE):
    """Evenly spaced on a logarithmic scale from low_hz; the last point is high_hz."""
    low, high = _positive(low_hz, 'low_hz'), _positive(high_hz, 'high_hz')
    if low >= high:
        raise PlacementOptimizerError('low_hz: must be less than high_hz')
    count = math.ceil(math.log2(high / low) * per_octave - EPS)
    return tuple(low * 2 ** (index / per_octave) for index in range(count)) + (high,)


def _source_levels(config, groups, frequencies):
    """levels[group][frequency][listener] in dB. A group is a tuple of sources that share the signal."""
    size = config.length_m, config.width_m, config.height_m
    speed, volume = config.speed_of_sound_mps, math.prod(size)
    rt60 = max(0.05, reverberation(*size, config.wall_alpha, config.floor_alpha, config.ceiling_alpha).rt60_s)
    damping = 2 * 6.908 / rt60 / speed
    modes = [((0, 0, 0), 0.0, 1.0)] + [
        (mode.order, (2 * math.pi * mode.frequency_hz / speed) ** 2, float(2 ** sum(map(bool, mode.order))))
        for mode in room_modes(*size, speed, 0.0, MODAL_SUM_MAX_HZ)]
    sources = [[sum(mode_shape(order, point, *size) for point in group) / len(group) for order, _, _ in modes]
               for group in groups]
    receivers = [[weight * mode_shape(order, seat, *size) for order, _, weight in modes]
                 for seat in config.listening_positions]
    levels = [[] for _ in groups]
    for frequency in frequencies:
        wave = 2 * math.pi * frequency / speed
        loss = wave * damping
        real, imaginary = [], []
        for _, square, _ in modes:
            distance = square - wave ** 2
            scale = distance ** 2 + loss ** 2
            real.append(distance / scale)
            imaginary.append(loss / scale)
        seats = [([a * b for a, b in zip(seat, real)], [a * b for a, b in zip(seat, imaginary)]) for seat in receivers]
        for source, rows in zip(sources, levels):
            rows.append(tuple(20 * math.log10(max(1e-6, 4 * math.pi / volume * math.hypot(
                math.sumprod(source, first), math.sumprod(source, second)))) for first, second in seats))
    return levels


def modal_response_db(config, sources, frequencies=None):
    """The level of the sources together (as their mean) at every listening position: {name: (dB, ...)}."""
    rows = _source_levels(config, [tuple(sources)], frequencies or frequency_grid())[0]
    return {seat.name: tuple(row[index] for row in rows) for index, seat in enumerate(config.listening_positions)}


# ---- boundaries ----------------------------------------------------------------------------------
def boundary_distances(point, length_m, width_m, height_m):
    return {'front': point.y, 'rear': length_m - point.y, 'left': point.x, 'right': width_m - point.x,
            'floor': point.z, 'ceiling': height_m - point.z}


def quarter_wave_null_hz(distance_m, speed_of_sound_mps=343.0):
    return _positive(speed_of_sound_mps, 'speed_of_sound_mps') / (4 * _positive(distance_m, 'distance_m'))


def half_wave_reinforcement_hz(distance_m, speed_of_sound_mps=343.0):
    return _positive(speed_of_sound_mps, 'speed_of_sound_mps') / (2 * _positive(distance_m, 'distance_m'))


def notch_depth_db(alpha):
    """The level at the null against the direct sound: 0 for a full absorber, never below -60 dB."""
    remainder = 1 - math.sqrt(1 - _alpha(alpha, 'alpha'))
    return max(DEEPEST_NULL_DB, 20 * math.log10(remainder)) if remainder > 0 else DEEPEST_NULL_DB


def sbir_nulls(point, config):
    """The first null and reinforcement of all six boundaries, for a main speaker at the point."""
    alphas = {'floor': config.floor_alpha, 'ceiling': config.ceiling_alpha}
    result = []
    for name, distance in boundary_distances(point, config.length_m, config.width_m, config.height_m).items():
        alpha = alphas.get(name, config.wall_alpha)
        depth, null, reinforce, inside = notch_depth_db(alpha), None, None, False
        if distance > 1e-6:
            null = quarter_wave_null_hz(distance, config.speed_of_sound_mps)
            reinforce = half_wave_reinforcement_hz(distance, config.speed_of_sound_mps)
            inside = config.crossover_hz - EPS <= null <= MODE_MAX_HZ + EPS
        result.append(BoundaryNull(name, max(0.0, distance), null, reinforce, alpha, depth, inside,
                                   inside and name in WALLS and depth <= SEVERE_NULL_DB))
    return tuple(result)


# ---- candidates ----------------------------------------------------------------------------------
def in_box(point, box, margin_m=0.0):
    """Whether the point is in the box or less than the margin away on every axis. The surface belongs to the box."""
    reach = margin_m + EPS
    return (box.x_min - reach <= point.x <= box.x_max + reach and box.y_min - reach <= point.y <= box.y_max + reach
            and box.z_min - reach <= point.z <= box.z_max + reach)


def blocking_reason(point, config):
    """Why no speaker can be here: 'room', 'wall_clearance', 'keep_out:NAME', 'listener:NAME', or None if it can."""
    distances = boundary_distances(point, config.length_m, config.width_m, config.height_m)
    if min(distances.values()) < -EPS:
        return 'room'
    if min(distances[wall] for wall in WALLS) < config.wall_clearance_m - EPS:
        return 'wall_clearance'
    for box in config.keep_outs:
        if in_box(point, box, config.speaker_margin_m):
            return f'keep_out:{box.name}'
    for seat in config.listening_positions:
        if _distance(point, seat) < MIN_LISTENER_M - EPS:
            return f'listener:{seat.name}'
    return None


def _distance(first, second):
    return math.dist((first.x, first.y, first.z), (second.x, second.y, second.z))


def _axis(low, high, step):
    """low, low + step, ... and high."""
    if low > high + EPS:
        return []
    values = [low + index * step for index in range(int((high - low) / step + EPS) + 1)]
    if high - values[-1] > 1e-6:
        values.append(high)
    return [min(high, round(value, 9)) if index else low for index, value in enumerate(values)]


def _mirror(point, config):
    return Point(config.width_m - point.x, point.y, point.z)


def _search(config, region, usable):
    """All usable grid points of the region. Without any, the grid gets finer, so that a small gap is not missed."""
    considered, step = 0, config.grid_step_m
    while True:
        points = [Point(x, y, z) for x in _axis(region.x_min, region.x_max, step)
                  for y in _axis(region.y_min, region.y_max, step) for z in _axis(region.z_min, region.z_max, step)]
        considered += len(points)
        found = [point for point in points if usable(point)]
        if found or step <= FINEST_STEP_M:
            break
        step = max(FINEST_STEP_M, step / 2)
    every = math.ceil(len(found) / MAX_CANDIDATES) or 1
    return found[::every], considered


def main_candidates(config):
    """(left speaker positions, number of grid points looked at). The mirror image is usable, too."""
    clear, height = config.wall_clearance_m, config.height_m
    region = config.main_region or Box('front_half', clear, config.width_m / 2, clear, config.length_m / 2,
                                       min(MAIN_HEIGHT_M[0], height / 2), min(MAIN_HEIGHT_M[1], height / 2 + 0.3))
    region = dataclasses.replace(region, x_min=max(clear, region.x_min), y_min=max(clear, region.y_min),
                                 x_max=min(region.x_max, (config.width_m - MIN_MAIN_SPACING_M) / 2),
                                 y_max=min(region.y_max, config.length_m - clear))

    def usable(point):
        return not blocking_reason(point, config) and not blocking_reason(_mirror(point, config), config)

    first = 0
    if config.main_region is None:
        found, first = _search(config, dataclasses.replace(region, y_max=min(region.y_max, FRONT_ZONE_M)), usable)
        if found:
            return found, first
    found, total = _search(config, region, usable)
    return found, first + total


def sub_candidates(config):
    """(subwoofer positions, number of grid points looked at)."""
    clear = config.wall_clearance_m
    region = config.sub_region or Box('floor', clear, config.width_m - clear, clear, config.length_m - clear,
                                      SUB_HEIGHT_M, SUB_HEIGHT_M)
    region = dataclasses.replace(region, x_min=max(clear, region.x_min), y_min=max(clear, region.y_min),
                                 x_max=min(region.x_max, config.width_m - clear),
                                 y_max=min(region.y_max, config.length_m - clear))

    def usable(point):
        return not blocking_reason(point, config)

    def by_the_wall(point):
        distances = boundary_distances(point, config.length_m, config.width_m, config.height_m)
        return min(distances[wall] for wall in WALLS) <= max(clear, WALL_ZONE_M) + EPS and usable(point)

    first = 0
    if config.sub_region is None:
        found, first = _search(config, region, by_the_wall)
        if found:
            return found, first
    found, total = _search(config, region, usable)
    return found, first + total


# ---- ranking -------------------------------------------------------------------------------------
def alignment_delay(main_path_m, sub_path_m, speed_of_sound_mps=343.0):
    """(delay in ms, which source to delay). The nearer source waits, so the delay is never negative."""
    difference = _number(sub_path_m, 'sub_path_m', 0.0) - _number(main_path_m, 'main_path_m', 0.0)
    delay = abs(difference) / _positive(speed_of_sound_mps, 'speed_of_sound_mps') * 1000
    return delay, 'none' if delay < 1e-6 else 'mains' if difference > 0 else 'sub'


def _reference(config):
    seats = config.listening_positions
    if config.alignment_reference == 'primary':
        return Point(seats[0].x, seats[0].y, seats[0].z)
    return Point(*(statistics.fmean(getattr(seat, axis) for seat in seats) for axis in 'xyz'))


def _band_score(rows):
    """(sum of the standard deviations between the seats, deepest level under the median of its seat)."""
    seats = list(zip(*rows))
    null = min(min(seat) - statistics.median(seat) for seat in seats)
    return math.fsum(statistics.pstdev(row) for row in rows), min(0.0, null)


@dataclasses.dataclass(frozen=True)
class _Mains:
    left: Point
    right: Point
    spread: float
    null: float
    path: float
    sbir: tuple
    severe: int


@dataclasses.dataclass(frozen=True)
class _Sub:
    point: Point
    spread: float
    null: float
    path: float


def _bands(config):
    grid = frequency_grid()
    return ([item for item in grid if item <= config.crossover_hz],
            [item for item in grid if item > config.crossover_hz])


def _judge_mains(config, pairs):
    reference, result = _reference(config), []
    for (left, right), rows in zip(pairs, _source_levels(config, pairs, _bands(config)[1])):
        spread, null = _band_score(rows)
        sbir = sbir_nulls(left, config), sbir_nulls(right, config)
        depths = [item.depth_db for side in sbir for item in side if item.in_passband and item.boundary in WALLS]
        result.append(_Mains(left, right, spread, min([null, *depths]),
                             (_distance(left, reference) + _distance(right, reference)) / 2, sbir,
                             sum(item.severe for side in sbir for item in side)))
    return result


def _judge_subs(config, points):
    reference = _reference(config)
    return [_Sub(point, *_band_score(rows), _distance(point, reference)) for point, rows in zip(
        points, _source_levels(config, [(point,) for point in points], _bands(config)[0]))]


def _score(config, mains, sub, count):
    """(rank, std, null, delay, delayed) of one pair."""
    spread, null = (mains.spread + sub.spread) / count, min(mains.null, sub.null)
    delay = abs(sub.path - mains.path) / config.speed_of_sound_mps * 1000
    score = spread + NULL_WEIGHT * abs(null) + DELAY_WEIGHT * delay
    return (mains.severe, round(score, 9), mains.left, sub.point), spread, null, delay


def _placement(config, mains, sub, count):
    rank, spread, null, _ = _score(config, mains, sub, count)
    delay, delayed = alignment_delay(mains.path, sub.path, config.speed_of_sound_mps)
    return Placement(mains.left, mains.right, sub.point, spread, null, sub.path - mains.path, delay, delayed,
                     mains.severe, rank[1], *mains.sbir)


def _fits(point, region):
    return region is None or in_box(point, region)


def _rank(config):
    """(best placements, baseline or None, whether the baseline is usable, counts)."""
    lefts, main_total = main_candidates(config)
    points, sub_total = sub_candidates(config)
    pairs = [(left, _mirror(left, config)) for left in lefts]
    base, feasible = config.baseline, None
    counts = {'mains_considered': main_total, 'mains_usable': len(pairs), 'subs_considered': sub_total,
              'subs_usable': len(points)}
    if base:
        feasible = (all(blocking_reason(point, config) is None for point in (base.left, base.right, base.sub))
                    and _distance(_mirror(base.left, config), base.right) < 1e-6
                    and base.right.x - base.left.x >= MIN_MAIN_SPACING_M - EPS
                    and _fits(base.left, config.main_region) and _fits(base.sub, config.sub_region)
                    and _far_enough(base.left, base.right, base.sub))
        pairs, points = pairs + [(base.left, base.right)], points + [base.sub]
    grid = len(frequency_grid())
    mains = _judge_mains(config, pairs) if pairs else []
    subs = _judge_subs(config, points) if points else []
    current = _placement(config, mains[-1], subs[-1], grid) if base else None
    if base and not feasible:
        mains, subs = mains[:-1], subs[:-1]
    ranked = {}
    for main in mains:
        for sub in subs:
            if _far_enough(main.left, main.right, sub.point):
                rank, _, _, delay = _score(config, main, sub, grid)
                if delay <= DELAY_CAP_MS:
                    ranked[rank] = main, sub
    best = tuple(_placement(config, *ranked[rank], grid) for rank in heapq.nsmallest(config.top_n, ranked))
    return best, current, feasible, {**counts, 'pairs_usable': len(ranked)}


def _far_enough(left, right, sub):
    return min(_distance(left, sub), _distance(right, sub)) >= MIN_SUB_SPACING_M - EPS


# ---- cuts and safety -----------------------------------------------------------------------------
def assert_cut_only(gains_db):
    """Return the gains as floats; raise for one above 0 dB."""
    gains = tuple(_number(gain, 'gain_db') for gain in gains_db)
    if any(gain > 0 for gain in gains):
        raise PlacementOptimizerError('gain_db: must not be above 0 dB', 'positive_gain')
    return gains


def _peak_cuts(config, placement, room, modes):
    """Cuts for modal peaks that every seat has. Each band is judged against its own median."""
    grid = [float(item) for item in range(int(MODE_MIN_HZ), int(MODE_MAX_HZ) + 1)]
    top = min(MODE_MAX_HZ, room.schroeder_hz)
    excess = {}
    for group, band in (((placement.sub,), [item for item in grid if item <= config.crossover_hz]),
                        ((placement.left, placement.right), [item for item in grid if item > config.crossover_hz])):
        rows = _source_levels(config, [group], band)[0]
        medians = [statistics.median(seat) for seat in zip(*rows)]
        excess.update((frequency, min(level - median for level, median in zip(row, medians)))
                      for frequency, row in zip(band, rows))
    cuts = []
    for frequency, value in excess.items():
        around = [excess.get(frequency + step, -math.inf) for step in (-1.0, 1.0)]
        if frequency <= top and modes and value >= MIN_PEAK_DB and value > around[0] and value >= around[1]:
            nearest = min(modes, key=lambda mode: (abs(mode.frequency_hz - frequency), mode.order))
            quality = min(PEAK_Q[1], max(PEAK_Q[0], frequency * room.rt60_s / 2.2))
            cuts.append(PeakCut(frequency, quality, -min(MAX_CUT_DB, value), nearest.order))
    cuts = sorted(sorted(cuts, key=lambda cut: (cut.gain_db, cut.frequency_hz))[:MAX_PEAKS],
                  key=lambda cut: cut.frequency_hz)
    assert_cut_only(cut.gain_db for cut in cuts)
    return tuple(cuts)


def check_safety(config):
    """FAIL findings for every value outside the safety limits."""
    found = []

    def fail(code, message):
        found.append(Finding('FAIL', code, message))

    boost = config.requested_null_boost_db
    if boost is not None and boost > 0:
        place = f' at {config.requested_null_boost_hz:g} Hz' if config.requested_null_boost_hz else ''
        fail('NULL_BOOST_FORBIDDEN', f'A boost of {boost:+g} dB{place} was requested. A null is a cancellation, so a '
                                     'boost only costs headroom and excursion. Move the source or treat the wall.')
    positive = [gain for gain in config.requested_peq_gains_db if gain > 0]
    if positive:
        fail('POSITIVE_GAIN_FORBIDDEN', f'{len(positive)} requested EQ gain(s) above 0 dB, up to {max(positive):+g} '
                                        'dB. EQ is cut-only.')
    if not LIMITER_DBFS[0] <= config.limiter_dbfs <= LIMITER_DBFS[1]:
        fail('UNSAFE_LIMITER_CEILING', f'The limiter is at {config.limiter_dbfs:g} dBFS and must be from '
                                       f'{LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.')
    if config.delay_ms is not None and config.delay_ms < 0:
        fail('NEGATIVE_DELAY_FORBIDDEN', f'The delay of {config.delay_ms:g} ms is negative. Delay the other source.')
    if config.delay_ms is not None and config.delay_ms > DELAY_CAP_MS:
        fail('DELAY_CAP_EXCEEDED', f'The delay of {config.delay_ms:g} ms is above the cap of {DELAY_CAP_MS:g} ms.')
    for name, value, most in (('sweep', config.sweep_ceiling_dbfs, SWEEP_MAX_DBFS),
                              ('identify', config.identify_ceiling_dbfs, IDENTIFY_MAX_DBFS)):
        if value > most:
            fail('UNSAFE_MEASUREMENT_LEVEL', f'The {name} ceiling is {value:g} dBFS and must be at most {most:g} dBFS.')
    if config.play_cap_minutes > PLAY_CAP_MIN:
        fail('PLAY_CAP_EXCEEDED', f'The play cap is {config.play_cap_minutes:g} min and must be at most '
                                  f'{PLAY_CAP_MIN:g} min.')
    return tuple(found)


def _severe(placement):
    """Each severe null once, as the pair is symmetric for the front and the rear wall."""
    found = {}
    for side, nulls in (('left', placement.sbir_left), ('right', placement.sbir_right)):
        for item in nulls:
            if item.severe:
                found.setdefault((item.boundary, round(item.null_hz, 3)), (item, []))[1].append(side)
    return [(item, sides) for item, sides in found.values()]


def _null_text(item, sides):
    return (f"{' and '.join(sides)} main, {item.boundary} wall at {item.distance_m:.2f} m: null at "
            f'{item.null_hz:.1f} Hz, about {item.depth_db:.0f} dB')


def _at(point):
    return f'({point.x:.2f}, {point.y:.2f}, {point.z:.2f})'


def _findings(config, bonello, best, baseline, counts):
    found = list(check_safety(config)) or [Finding('PASS', 'SAFETY_LIMITS_OK', 'All stated levels, gains, delays and '
                                                   'times are inside the safety limits.')]
    if bonello.flagged:
        parts = []
        if bonello.significant_decreases:
            parts.append('fewer modes than in the band below at '
                         + ', '.join(f'{band:g}' for band in bonello.significant_decreases) + ' Hz')
        if bonello.clusters:
            parts.append('stacked modes at ' + ', '.join(
                f'{group[0].frequency_hz:.1f} Hz ({len(group)})' for group in bonello.clusters))
        found.append(Finding('WARN', 'MODAL_CLUSTER_WARN', f"Uneven modal spacing: {'; '.join(parts)}."))
    else:
        found.append(Finding('PASS', 'MODAL_SPACING_OK', 'No stacked modes and no marked gap in the 1/3-octave count.'))
    if not best:
        found.append(Finding('FAIL', 'NO_VALID_PLACEMENT_FAIL',
                             f"No usable placement: {counts['mains_usable']} of {counts['mains_considered']} positions "
                             f"for the mains, {counts['subs_usable']} of {counts['subs_considered']} for the subwoofer "
                             f"and {counts['pairs_usable']} pairs with at most {DELAY_CAP_MS:g} ms of delay. Free some "
                             'floor or change the regions.'))
        return tuple(found)
    found.append(Finding('PASS', 'PLACEMENT_FOUND', f'{counts["pairs_usable"]} usable placements were compared.'))
    severe = _severe(best)
    if severe:
        found.append(Finding('WARN', 'SEVERE_SBIR_PASSBAND_NULL_WARN',
                             '; '.join(_null_text(*item) for item in severe) + f'. {SBIR_ADVICE}'))
    else:
        found.append(Finding('PASS', 'SBIR_PASSBAND_CLEAR', 'No wall puts a deep null between '
                             f'{config.crossover_hz:g} and {MODE_MAX_HZ:g} Hz.'))
        if baseline and baseline.severe_nulls:
            found.append(Finding('PASS', 'BASELINE_SBIR_NULL_REMOVED', 'Gone after the move: '
                                 + '; '.join(_null_text(*item) for item in _severe(baseline)) + '.'))
    return tuple(found)


def _recommendations(best, cuts):
    if not best:
        return ('Free some floor, or allow other regions, and run this again.',)
    texts = [f'Put the mains at {_at(best.left)} and {_at(best.right)} and the subwoofer at {_at(best.sub)}, in metres '
             'from the left wall, the front wall and the floor.']
    if best.delayed != 'none':
        texts.append(f'Start with {best.delay_ms:.2f} ms of delay on the {best.delayed} and check it by measurement.')
    texts += [f'{item.boundary.capitalize()} wall null at {item.null_hz:.1f} Hz: {SBIR_ADVICE}'
              for item, _ in _severe(best)]
    if cuts:
        texts.append('Measure first, then cut what is left of the peaks: ' + ', '.join(
            f'{cut.frequency_hz:g} Hz {cut.gain_db:.1f} dB Q {cut.q:.1f}' for cut in cuts) + '. Never boost a null.')
    return tuple(texts)


def optimize_placement(preset=None, **values):
    """Search the best placement and return a ``PlacementReport``.

    The arguments are the fields of ``OptimizerConfig``; they replace those of the ``preset``. The status is the worst
    severity of all findings. Raises PlacementOptimizerError for invalid values.
    """
    config = build_config(preset, **values)
    size = config.length_m, config.width_m, config.height_m
    room = reverberation(*size, config.wall_alpha, config.floor_alpha, config.ceiling_alpha)
    modes = room_modes(*size, config.speed_of_sound_mps)
    bonello = bonello_check(*size, config.speed_of_sound_mps)
    placements, baseline, feasible, counts = _rank(config)
    best = placements[0] if placements else None
    cuts, response = (), {'frequency_hz': (), 'level_db': {}}
    if best:
        cuts = _peak_cuts(config, best, room, modes)
        low, high = _bands(config)
        parts = (modal_response_db(config, (best.sub,), low),
                 modal_response_db(config, (best.left, best.right), high))
        response = {'frequency_hz': (*low, *high), 'level_db': {
            seat.name: parts[0][seat.name] + parts[1][seat.name] for seat in config.listening_positions}}
    return PlacementReport(preset, config, room, modes, bonello, counts, placements, baseline, feasible, cuts, response,
                           _findings(config, bonello, best, baseline, counts), _recommendations(best, cuts))


# ---- JSON input ----------------------------------------------------------------------------------
def _check_depth(text):
    """Before parsing, so that a deep document cannot exhaust the parser."""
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
                raise PlacementOptimizerError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'json_depth')
        elif character in ']}':
            depth -= 1


def _refuse_constant(name):
    raise PlacementOptimizerError(f'input: {name} is not allowed', 'invalid_json')


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PlacementOptimizerError('input: has the same key twice in one object', 'invalid_json')
    return result


def parse_json(data):
    """The object in the bytes or the text, within the limits on size and depth."""
    raw = data.encode('utf-8', 'surrogatepass') if isinstance(data, str) else bytes(data)
    if len(raw) > MAX_JSON_BYTES:
        raise PlacementOptimizerError(f'input: is larger than {MAX_JSON_BYTES} bytes', 'json_size')
    try:
        text = raw.decode('utf-8')
        _check_depth(text)
        value = json.loads(text, parse_constant=_refuse_constant, object_pairs_hook=_unique)
    except PlacementOptimizerError:
        raise
    except (ValueError, RecursionError):
        raise PlacementOptimizerError('input: is not valid JSON', 'invalid_json') from None
    if not isinstance(value, dict):
        raise PlacementOptimizerError('input: must be a JSON object', 'invalid_json')
    return value


def _read_input(path):
    try:
        if path == '-':
            data = getattr(sys.stdin, 'buffer', sys.stdin).read(MAX_JSON_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_JSON_BYTES + 1)
    except (OSError, ValueError, AttributeError) as error:
        raise PlacementOptimizerError(f'input: cannot be read ({type(error).__name__})', 'unreadable') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': False,
            'status': 'ERROR', 'error': {'code': error.code, 'message': error.message}}


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _placement_line(name, item):
    return (f'  {name:<10} mains {_at(item.left)} {_at(item.right)}, sub {_at(item.sub)}: spread {item.std_db:.2f} dB, '
            f'null {item.worst_null_db:.1f} dB, delay {item.delay_ms:.2f} ms'
            + (f' on the {item.delayed}' if item.delayed != 'none' else ''))


def _report_text(report):
    config, room = report.config, report.reverberation
    lines = [f'Placement: {report.status}' + (f' ({report.preset})' if report.preset else ''),
             f'  Room       {config.length_m:g} x {config.width_m:g} x {config.height_m:g} m (length, width, height), '
             f'{room.volume_m3:.0f} m3, RT60 {room.rt60_s:.2f} s, Schroeder {room.schroeder_hz:.0f} Hz',
             f'  Modes      {len(report.modes)} from {MODE_MIN_HZ:g} to {MODE_MAX_HZ:g} Hz; per 1/3 octave '
             + ' '.join(str(band.count) for band in report.bonello.bands)]
    lines += [_placement_line(f'Rank {index}', item) for index, item in enumerate(report.placements, 1)]
    if report.baseline:
        lines.append(_placement_line('Current', report.baseline))
    if report.variance_improvement_db is not None:
        lines.append(f'  Change     spread {report.variance_improvement_db:+.2f} dB better, null '
                     f'{report.null_improvement_db:+.1f} dB shallower')
    if report.best:
        lines.append('  Boundaries of the left main:')
        lines += [f'    {item.boundary:<8} {item.distance_m:5.2f} m  ' + (
            'at the boundary' if item.null_hz is None else
            f'null {item.null_hz:7.1f} Hz  {item.depth_db:6.1f} dB' + ('  SEVERE' if item.severe else ''))
            for item in report.best.sbir_left]
    lines += ['Checks:', *(f'  [{item.severity}] {item.code}: {item.message}' for item in report.findings)]
    for title, texts in (('Recommendations:', report.recommendations), ('Assumptions:', ASSUMPTIONS)):
        lines += [title, *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, SAFETY_NOTE])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise PlacementOptimizerError(f"arguments: {' '.join(message.split())}", 'invalid_arguments')


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.placement_optimizer_engine', allow_abbrev=False,
                     description='Find speaker and subwoofer positions in a garage. Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong '
                            'arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='run every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--input', metavar='PATH', help='JSON file with the fields of OptimizerConfig, or - for stdin; '
                                                       'a "preset" in it gives the other values')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run(argv):
    """(text for stdout, exit code)."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        return (_json(list_presets()) if options.json else '\n'.join(
            ['Presets:', *(f"  {name:<28} {values['description']}" for name, values in PRESETS.items())])), 0
    if options.all:
        reports = [optimize_placement(name) for name in PRESETS]
        status = _worst(report.status for report in reports)
        if options.json:
            text = _json({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                          'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status,
                          'reports': [report.to_dict() for report in reports]})
        else:
            text = '\n\n'.join(map(_report_text, reports)) + '\n\nSummary:\n' + '\n'.join(
                f'  {report.status}  {report.preset:<28} ' + (', '.join(
                    item.code for item in report.findings if item.severity == report.status != 'PASS') or 'ok')
                for report in reports)
        return text, 1 if status == 'FAIL' else 0
    report = optimize_placement(**({'preset': options.preset} if options.input is None else _read_input(options.input)))
    return _json(report.to_dict()) if options.json else _report_text(report), report.exit_code


def _emit(stream, text):
    """Print and flush. When the reader left, keep the flush at exit from failing again."""
    if stream is None:                      # closed before the start
        return
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    try:
        stream.write(text.encode(encoding, 'backslashreplace').decode(encoding))
        stream.flush()
    except BrokenPipeError:
        try:
            target = stream.fileno()
        except (AttributeError, OSError, ValueError):
            return                          # not a real file, so nothing is flushed at exit
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, target)
        os.close(null)


def main(argv=None):
    """Run the command line and return 0 for pass or warn, 1 for fail and 2 for invalid values.

    The code is the verdict, also when the reader of the output left early.
    """
    arguments = sys.argv[1:] if argv is None else list(argv)
    try:
        text, code = _run(arguments)
    except PlacementOptimizerError as error:
        if '--json' in arguments:
            _emit(sys.stdout, _json(error_payload(error)) + '\n')
        _emit(sys.stderr, f'error: {error.message}\n')
        return 2
    except SystemExit as stop:              # --help
        text, code = '', stop.code or 0
    _emit(sys.stdout, text and text + '\n')
    return code


if __name__ == '__main__':
    sys.exit(main())
