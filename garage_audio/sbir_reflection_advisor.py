"""Speaker-boundary interference (SBIR) and workbench reflection advisor for garage speakers (stdlib only).

``audit_reflections(...)`` judges where one speaker stands: the walls, floor and ceiling around it, and the bench or
desk between speaker and listener. It takes the fields of ``ReflectionSetup`` and an optional ``preset``, and returns
a frozen ``ReflectionReport``; ``to_dict()`` is plain JSON. The parts are also there on their own: ``speed_of_sound``,
``quarter_wave_nulls_hz``, ``half_wave_peaks_hz``, ``distance_for_null_m``, ``absorber_for_null``, ``bench_geometry``,
``comb_notches_hz``, ``reflected_to_direct_db``, ``assert_cut_only``, ``camilladsp_filters`` and ``list_presets``.

Every invalid value raises ``SbirReflectionAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

At least one boundary distance or the bench is required. What is not given is listed in ``not_judged`` and never
counts as passed; a bench that is only half given is refused.

Speed of sound: c = 331.3 * sqrt(1 + T / 273.15) m/s for the air temperature T in C, 343.2 m/s at 20 C.

Boundaries, for a distance d from the acoustic center of the speaker to the surface:

* The reflection travels 2 d further than the direct sound. It cancels at (2k + 1) * c / (4 d), the quarter-wave null
  and its odd multiples, and adds up at k * c / (2 d), the half-wave peaks.
* This holds for a listener straight away from the surface. For a side wall, floor or ceiling the real path difference
  is smaller and the null higher, often by a factor of two or more. So ``pulled_out`` is not proven there, and the
  finding says so: measure before you build anything.
* The first null is judged. The 3rd and 5th are reported: they are narrower, and speakers beam and walls absorb more
  there. The critical band is 60 to 300 Hz, and with a subwoofer it begins at the crossover.
* ``crossover_overlap``: the null is within 25 % of the crossover, where speaker and subwoofer both play. Warns.
* ``mid_bass``: the null is in the critical band. Warns.
* ``flush``: at most 0.30 m. The null is at the top of the mid-bass or higher (286 Hz for 0.30 m at 20 C), where the
  speaker begins to beam. Passes.
* ``pulled_out``: the null is below the crossover region, or below 60 Hz without a subwoofer. Passes. For an 80 Hz
  crossover this takes 1.43 m at 20 C, as the null has to be below 0.75 of the crossover.
* ``above_mid_bass``: the null is above 300 Hz although the distance is more than 0.30 m, in hot air. Passes.
* Distances are coincident if |d1 - d2| / max(d1, d2) is at most 0.15. A group holds only surfaces that are all that
  close to each other. Two or more critical nulls in a group fail. A group with fewer warns, unless a subwoofer plays
  the range of all its nulls.

Absorption: the air moves most a quarter wavelength in front of a wall. A porous absorber flat on the wall has to be
lambda / 4 = c / (4 f) thick to reach that, which at the null is the distance d itself. A panel of lambda / 8 with an
air gap of lambda / 8 behind it reaches as far. Below 120 Hz this is more than 0.7 m and not practical; thin foam does
nothing.

Bench: for the heights hs of the speaker and he of the ears above the surface and the horizontal distance h:

* direct = hypot(h, he - hs), reflected = hypot(h, he + hs), delta = reflected - direct = 4 hs he / (reflected +
  direct).
* Delay = delta / c. Comb notches are at c / (2 delta) and its odd multiples, c / delta apart.
* The surface throws the sound back at h * hs / (hs + he) in front of the speaker.
* Reflected-to-direct level = -20 log10(reflected / direct) + surface loss, with the loss of ``SURFACES``: typical
  values for the midrange and not measurements. For a stated ``path_diff_m`` without ``direct_distance_m`` the
  distance costs nothing, which is cautious.
* Up to 10 ms after the direct sound, -6 dB or more fails and -10 dB or more warns. A comb whose first notch is above
  20 kHz passes.

Equalizer: only cuts. A null is a cancellation, and a boost feeds direct sound and reflection alike. So it cannot fill
the null and only costs headroom and excursion. There are two kinds of suggestions, to be used only where a
measurement shows too much level:

* A low shelf for surfaces at 0.30 m or less, at c / (8 d), where the gain of one full reflection is down to 3 dB. It
  is left out if that is not above the start of the critical band, as it would only cut what the subwoofer plays.
* A peaking cut at c / (2 d) between the start of the critical band and 500 Hz, but not within 10 % of one of
  the three reported nulls of another surface.

Both take 3 dB for one surface, 4.5 dB for two and 6 dB for more. A limiter from -12.0 to -0.1 dBFS goes with them.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are
taken as stated.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
from typing import Optional

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'front_wall_m': (0.02, 30.0, 'm'), 'side_wall_m': (0.02, 30.0, 'm'), 'floor_m': (0.02, 30.0, 'm'),
    'ceiling_m': (0.02, 30.0, 'm'), 'temperature_c': (-40.0, 60.0, 'C'), 'sub_crossover_hz': (40.0, 200.0, 'Hz'),
    'speaker_height_m': (0.01, 3.0, 'm'), 'ear_height_m': (0.01, 3.0, 'm'), 'horizontal_distance_m': (0.1, 10.0, 'm'),
    'path_diff_m': (0.00001, 15.0, 'm'), 'direct_distance_m': (0.1, 15.0, 'm'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'distance_m': (0.02, 30.0, 'm'), 'reflected_distance_m': (0.1, 30.0, 'm'), 'null_hz': (1.0, 20000.0, 'Hz'),
    'surface_loss_db': (-60.0, 0.0, 'dB')}
MAX_ORDERS = 100

BOUNDARIES = {'front_wall_m': 'front_wall', 'side_wall_m': 'side_wall', 'floor_m': 'floor', 'ceiling_m': 'ceiling'}
# Level lost in the reflection, typical for the midrange.
SURFACES = {'bare_steel': -0.5, 'concrete': -0.5, 'laminate': -1.0, 'hardwood': -1.0, 'plywood': -1.5,
            'rubber_mat': -4.5, 'padded_felt': -8.0, 'angled_absorber': -12.0}
DEFAULT_SURFACE = 'bare_steel'              # the strongest reflection, if none is stated
DEFAULT_TEMPERATURE_C, DEFAULT_LIMITER_DBFS = 20.0, -1.0

# Judgements. All limits are inclusive.
CRITICAL_BAND_HZ = (60.0, 300.0)
CROSSOVER_OVERLAP = 0.25
FLUSH_M = 0.30
COINCIDENT_RATIO, STAGGER_RATIO = 0.15, 1.3
MIN_ABSORBER_HZ = 120.0
MAX_ADVISED_CROSSOVER_HZ = 120.0            # above it a subwoofer can be located by ear
VERY_EARLY_MS, EARLY_MS = 5.0, 10.0
BENCH_FAIL_DB, BENCH_WARN_DB = -6.0, -10.0
AUDIBLE_HZ = 20000.0
CRITICAL_ZONES = ('crossover_overlap', 'mid_bass')

NULL_COUNT, PEAK_COUNT, NOTCH_COUNT = 3, 3, 5

# The bounds are those that audio_config.py has for a correction. A shelf of a higher Q rises above 0 dB.
FILTER_LIMITS = {'Peaking': {'freq_hz': (20.0, 1000.0), 'q': (0.5, 10.0), 'gain_db': (-12.0, 0.0)},
                 'Lowshelf': {'freq_hz': (20.0, 500.0), 'q': (0.4, 0.7071), 'gain_db': (-12.0, 0.0)}}
CUT_GAINS_DB = (-3.0, -4.5, -6.0)           # for one, two and more surfaces
PEAK_Q, SHELF_Q, MAX_CUT_HZ, NULL_GUARD = 2.0, 0.7, 500.0, 0.10

PRESETS = {
    'flush-wall-with-sub-pass': {
        'description': 'speakers high on the front wall of a tall garage, with a subwoofer up to 80 Hz',
        'front_wall_m': 0.20, 'side_wall_m': 2.60, 'floor_m': 1.50, 'ceiling_m': 2.00, 'temperature_c': 20.0,
        'sub_crossover_hz': 80.0},
    'mid-bass-wall-null-warn': {
        'description': 'speakers on stands 0.85 m in front of the wall, with a null near 100 Hz',
        'front_wall_m': 0.85, 'side_wall_m': 1.60, 'temperature_c': 20.0, 'sub_crossover_hz': 80.0},
    'coincident-corner-null-fail': {
        'description': 'speakers equally far from front wall, side wall and floor',
        'front_wall_m': 0.95, 'side_wall_m': 1.00, 'floor_m': 0.98, 'temperature_c': 20.0, 'sub_crossover_hz': 80.0},
    'bare-steel-workbench-comb-fail': {
        'description': 'monitors directly on a bare steel workbench',
        'front_wall_m': 0.25, 'side_wall_m': 1.60, 'temperature_c': 20.0, 'sub_crossover_hz': 80.0,
        'speaker_height_m': 0.12, 'ear_height_m': 0.42, 'horizontal_distance_m': 0.80, 'surface': 'bare_steel'},
    'angled-stands-front-edge-pass': {
        'description': 'monitors on tilted stands at the front edge of the bench, with an angled absorber',
        'front_wall_m': 0.25, 'side_wall_m': 1.70, 'temperature_c': 20.0, 'sub_crossover_hz': 80.0,
        'speaker_height_m': 0.35, 'ear_height_m': 0.45, 'horizontal_distance_m': 0.90, 'surface': 'angled_absorber'},
    'cold-garage-front-wall-warn': {
        'description': 'a garage at 0 C, where the null moves from 102 Hz down into the 80 Hz crossover region',
        'front_wall_m': 0.84, 'side_wall_m': 1.60, 'temperature_c': 0.0, 'sub_crossover_hz': 80.0},
}

SEVERITIES = ('PASS', 'WARN', 'FAIL')
EQ_WARNINGS = (
    'Never boost a quarter-wave null with an equalizer. The reflection gets the same boost as the direct sound, so '
    'they still cancel.',
    'A boost only wastes amplifier headroom and adds cone excursion and distortion. Move the speaker, change the '
    'crossover or absorb the reflection.',
    'Use a suggested cut only where a measurement at the seat shows too much level, and leave the limiter in place.')
ASSUMPTIONS = (
    'Every surface is large, flat and rigid, and the listener is straight away from it. For side walls, floor and '
    'ceiling the real null is higher, so one that is judged to be below the band can still be in it.',
    'Distances are from the acoustic center of the woofer, which is near the front of the cabinet.',
    'Only the first null of a surface is judged; the higher ones are narrower and weaker.',
    'Room modes, the baffle step and the directivity of the speaker are not counted.',
    'The surface losses are typical midrange values, not measurements.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and does not replace a '
               'measurement. Turn the amplifiers off before you move a speaker, secure stands and wall mounts against '
               'falling, and start again at a low volume.')


class SbirReflectionAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SbirReflectionAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise SbirReflectionAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _count(value):
    if type(value) is not int or not 1 <= value <= MAX_ORDERS:
        raise SbirReflectionAdvisorError(f'count: must be a whole number from 1 to {MAX_ORDERS}')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SbirReflectionAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _conflict(name, other):
    raise SbirReflectionAdvisorError(f'{name}: cannot be given together with {other}', 'conflict')


def _missing(name, reason=''):
    raise SbirReflectionAdvisorError(f'{name}: is required{reason}', 'missing_field')


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A dataclass value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _above(value, step):
    """The next multiple of ``step`` that is clearly above ``value``."""
    return _tidy((math.floor(value / step + 1e-3) + 1) * step)


def _names(boundaries):
    """'front wall, side wall and floor'."""
    names = [name.replace('_', ' ') for name in boundaries]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# ---- boundaries ----------------------------------------------------------------------------------
def speed_of_sound(temperature_c=DEFAULT_TEMPERATURE_C):
    """c = 331.3 * sqrt(1 + T / 273.15) in m/s, which is 343.2 at 20 C."""
    return 331.3 * math.sqrt(1 + _number(temperature_c, 'temperature_c') / 273.15)


def quarter_wave_nulls_hz(distance_m, temperature_c=DEFAULT_TEMPERATURE_C, count=NULL_COUNT):
    """The first nulls (2k + 1) * c / (4 d) of a surface."""
    first = speed_of_sound(temperature_c) / (4 * _number(distance_m, 'distance_m'))
    return tuple((2 * order + 1) * first for order in range(_count(count)))


def half_wave_peaks_hz(distance_m, temperature_c=DEFAULT_TEMPERATURE_C, count=PEAK_COUNT):
    """The first peaks k * c / (2 d) of a surface."""
    first = speed_of_sound(temperature_c) / (2 * _number(distance_m, 'distance_m'))
    return tuple(order * first for order in range(1, _count(count) + 1))


def distance_for_null_m(null_hz, temperature_c=DEFAULT_TEMPERATURE_C):
    """The distance c / (4 f) whose first null is at this frequency. A larger distance has a lower null."""
    return speed_of_sound(temperature_c) / (4 * _number(null_hz, 'null_hz'))


@dataclasses.dataclass(frozen=True)
class Absorber:
    """What a porous absorber needs for one null: lambda / 4 flat on the wall, or lambda / 8 with as much air behind."""

    null_hz: float
    quarter_wave_thickness_m: float
    spaced_panel_m: float
    spaced_air_gap_m: float
    practical: bool


def absorber_for_null(null_hz, temperature_c=DEFAULT_TEMPERATURE_C):
    """The Absorber for a null. It is not practical below 120 Hz."""
    depth = distance_for_null_m(null_hz, temperature_c)
    return Absorber(float(null_hz), depth, depth / 2, depth / 2, _tidy(null_hz) >= MIN_ABSORBER_HZ)


def coincident_groups(distances):
    """The largest groups of names whose distances are all within 15 % of each other, from ``{name: distance_m}``."""
    if type(distances) is not dict:
        raise SbirReflectionAdvisorError('distances: must be an object')
    ordered = sorted(((_number(value, 'distance_m'), name) for name, value in distances.items()),
                     key=lambda pair: pair[0])
    groups, reached = [], 0
    for start, (nearest, _) in enumerate(ordered):
        end = start
        while end < len(ordered) and _tidy((ordered[end][0] - nearest) / ordered[end][0]) <= COINCIDENT_RATIO:
            end += 1
        if end - start > 1 and end > reached:       # otherwise it is a part of the group before
            groups.append(tuple(name for _, name in ordered[start:end]))
            reached = end
    return tuple(groups)


# ---- bench ---------------------------------------------------------------------------------------
def bench_geometry(speaker_height_m, ear_height_m, horizontal_distance_m):
    """(direct, reflected, path difference, reflection point in front of the speaker), all in m."""
    speaker, ear = _number(speaker_height_m, 'speaker_height_m'), _number(ear_height_m, 'ear_height_m')
    across = _number(horizontal_distance_m, 'horizontal_distance_m')
    direct, reflected = math.hypot(across, ear - speaker), math.hypot(across, ear + speaker)
    # The same as reflected - direct, without the loss of digits for a small difference.
    return direct, reflected, 4 * speaker * ear / (reflected + direct), across * speaker / (speaker + ear)


def arrival_delay_ms(path_diff_m, temperature_c=DEFAULT_TEMPERATURE_C):
    """How much later the reflection arrives."""
    return 1000 * _number(path_diff_m, 'path_diff_m') / speed_of_sound(temperature_c)


def comb_notches_hz(path_diff_m, temperature_c=DEFAULT_TEMPERATURE_C, count=NOTCH_COUNT):
    """The first notches (2k + 1) * c / (2 delta) of the comb filter. They are c / delta apart."""
    first = speed_of_sound(temperature_c) / (2 * _number(path_diff_m, 'path_diff_m'))
    return tuple((2 * order + 1) * first for order in range(_count(count)))


def reflected_to_direct_db(direct_distance_m, reflected_distance_m, surface_loss_db=0.0):
    """-20 log10(reflected / direct) + surface loss. It is never above 0 dB."""
    direct = _number(direct_distance_m, 'direct_distance_m')
    reflected = _number(reflected_distance_m, 'reflected_distance_m')
    if reflected < direct:
        raise SbirReflectionAdvisorError('reflected_distance_m: must not be below direct_distance_m')
    return -20 * math.log10(reflected / direct) + _number(surface_loss_db, 'surface_loss_db')


# ---- cut-only filters ----------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class CutSuggestion:
    """One proposed equalizer cut and the surfaces it is for. It is never applied."""

    type: str
    freq_hz: float
    q: float
    gain_db: float
    boundaries: tuple = ()


def assert_cut_only(suggestions, limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """Return the suggestions as a tuple, or raise if one could raise a level or the limiter is out of bounds.

    A suggestion is a CutSuggestion or a dict with its ``type``, ``freq_hz``, ``q`` and ``gain_db``.
    """
    if type(suggestions) not in (list, tuple):
        raise SbirReflectionAdvisorError('suggestions: must be a list', 'unsafe_filter')
    for index, item in enumerate(suggestions):
        values = vars(item) if isinstance(item, CutSuggestion) else item
        if type(values) is not dict:
            raise SbirReflectionAdvisorError(f'suggestions[{index}]: must be an object', 'unsafe_filter')
        kind = values.get('type')
        if type(kind) is not str or kind not in FILTER_LIMITS:
            raise SbirReflectionAdvisorError(f"suggestions[{index}]: type must be one of {', '.join(FILTER_LIMITS)}",
                                             'unsafe_filter')
        for name, (low, high) in FILTER_LIMITS[kind].items():
            value = values.get(name)
            if not _is_finite(value) or not low <= value <= high:
                raise SbirReflectionAdvisorError(
                    f'suggestions[{index}]: {name} must be a finite number from {low:g} to {high:g}', 'unsafe_filter')
    _number(limiter_dbfs, 'limiter_dbfs')
    return tuple(suggestions)


def camilladsp_filters(suggestions, limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """The CamillaDSP filters of CutSuggestion objects, and the limiter that belongs after them."""
    filters = {}
    for number, item in enumerate(assert_cut_only(suggestions, limiter_dbfs), 1):
        values = vars(item) if isinstance(item, CutSuggestion) else item
        filters[f'sbir_cut_{number}'] = {'type': 'Biquad', 'parameters': {
            'type': values['type'], 'freq': _tidy(values['freq_hz'], 1), 'q': float(values['q']),
            'gain': float(values['gain_db'])}}
    filters['sbir_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _number(limiter_dbfs, 'limiter_dbfs'), 'soft_clip': False}}
    return filters


# ---- inputs and results --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class ReflectionSetup:
    """The stated values of one speaker position, validated. None stands for a value that is not given.

    Without ``sub_crossover_hz`` the speaker plays the bass alone. The bench is given either by the two heights above it
    and the horizontal distance, or by ``path_diff_m`` with an optional ``direct_distance_m``. Its ``surface`` is
    ``bare_steel``, the strongest reflection, unless given.
    """

    front_wall_m: Optional[float] = None
    side_wall_m: Optional[float] = None
    floor_m: Optional[float] = None
    ceiling_m: Optional[float] = None
    temperature_c: float = DEFAULT_TEMPERATURE_C
    sub_crossover_hz: Optional[float] = None
    speaker_height_m: Optional[float] = None
    ear_height_m: Optional[float] = None
    horizontal_distance_m: Optional[float] = None
    path_diff_m: Optional[float] = None
    direct_distance_m: Optional[float] = None
    surface: Optional[str] = None
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS

    def __post_init__(self):
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and not (value is None and field.default is None):
                object.__setattr__(self, field.name, _number(value, field.name))
        if self.surface is not None:
            _choice(self.surface, 'surface', SURFACES)
        heights = ('speaker_height_m', 'ear_height_m', 'horizontal_distance_m')
        given = [name for name in heights if getattr(self, name) is not None]
        for name in ('path_diff_m', 'direct_distance_m'):
            if given and getattr(self, name) is not None:
                _conflict(name, given[0])
        if 0 < len(given) < len(heights):
            _missing(next(name for name in heights if name not in given), f' together with {given[0]}')
        if self.path_diff_m is None:
            for name in ('direct_distance_m', 'surface'):
                if getattr(self, name) is not None and not given:
                    _missing('path_diff_m' if name == 'direct_distance_m' else 'speaker_height_m',
                             f' together with {name}' + (', or path_diff_m' if name == 'surface' else ''))
        if not self.has_bench and not self.distances:
            _missing('front_wall_m', ', or another boundary or a bench')

    @property
    def distances(self):
        """{boundary: distance in m} of all given boundaries."""
        return {name: getattr(self, field) for field, name in BOUNDARIES.items() if getattr(self, field) is not None}

    @property
    def has_bench(self):
        """Whether a bench is given."""
        return self.speaker_height_m is not None or self.path_diff_m is not None

    @property
    def critical_band_hz(self):
        """The lowest and highest first null that the speaker itself plays in the mid-bass."""
        return max(CRITICAL_BAND_HZ[0], self.sub_crossover_hz or 0.0), CRITICAL_BAND_HZ[1]

    @property
    def crossover_overlap_hz(self):
        """The range in which speaker and subwoofer both play, or None."""
        crossover = self.sub_crossover_hz
        return None if crossover is None else (crossover * (1 - CROSSOVER_OVERLAP), crossover * (1 + CROSSOVER_OVERLAP))

    @property
    def pullout_target_hz(self):
        """The first null has to be below this for a speaker that is pulled out."""
        return CRITICAL_BAND_HZ[0] if self.sub_crossover_hz is None else self.crossover_overlap_hz[0]


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement: ``severity`` is PASS, WARN or FAIL."""

    code: str
    category: str
    severity: str
    message: str
    recommendation: str


@dataclasses.dataclass(frozen=True)
class BoundaryReflection:
    """The interference of one surface. ``pullout_distance_m`` is the least distance that counts as pulled out."""

    boundary: str
    distance_m: float
    first_null_hz: float
    first_null_at_20c_hz: float
    nulls_hz: tuple
    peaks_hz: tuple
    zone: str
    critical: bool
    pullout_distance_m: float
    absorber: Absorber


@dataclasses.dataclass(frozen=True)
class CoincidentGroup:
    """Surfaces at nearly the same distance. ``spread`` is (longest - shortest) / longest."""

    boundaries: tuple
    distances_m: tuple
    first_nulls_hz: tuple
    spread: float
    severity: str


@dataclasses.dataclass(frozen=True)
class BenchReflection:
    """The reflection from the bench. Distances and the reflection point are None if only a path difference is given."""

    surface: str
    surface_loss_db: float
    direct_distance_m: Optional[float]
    reflected_distance_m: Optional[float]
    path_diff_m: float
    reflection_point_m: Optional[float]
    delay_ms: float
    window: str
    first_notch_hz: float
    notch_spacing_hz: float
    notches_hz: tuple
    reflected_to_direct_db: float
    notch_depth_db: float
    severity: str


@dataclasses.dataclass(frozen=True)
class EqGuidance:
    """The proposed cuts, why others were left out, and the limiter ceiling."""

    suggestions: tuple
    skipped: tuple
    limiter_dbfs: float


@dataclasses.dataclass(frozen=True)
class ReflectionReport:
    """The judged position. ``bench`` is None without one. Missing values are explained in ``not_judged``."""

    status: str
    preset: Optional[str]
    setup: ReflectionSetup
    speed_of_sound_mps: float
    boundaries: tuple
    coincident_groups: tuple
    bench: Optional[BenchReflection]
    eq: EqGuidance
    findings: tuple
    not_judged: tuple

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def recommendations(self):
        """What to do, the failures first and every text once."""
        return tuple(dict.fromkeys(item.recommendation for level in ('FAIL', 'WARN') for item in self.findings
                                   if item.severity == level))

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        eq = {**_plain(dataclasses.asdict(self.eq)),
              'camilladsp_filters': camilladsp_filters(self.eq.suggestions, self.eq.limiter_dbfs),
              'warnings': list(EQ_WARNINGS)}
        return {'schema_version': SCHEMA_VERSION, 'kind': 'sbir_reflection', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status, 'preset': self.preset,
                'inputs': dataclasses.asdict(self.setup), 'speed_of_sound_mps': _tidy(self.speed_of_sound_mps),
                'critical_band_hz': _plain(self.setup.critical_band_hz),
                'crossover_overlap_hz': _plain(self.setup.crossover_overlap_hz),
                'boundaries': [_plain(dataclasses.asdict(item)) for item in self.boundaries],
                'coincident_groups': [_plain(dataclasses.asdict(item)) for item in self.coincident_groups],
                'bench': None if self.bench is None else _plain(dataclasses.asdict(self.bench)), 'eq': eq,
                'findings': [dataclasses.asdict(item) for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- calculation ---------------------------------------------------------------------------------
def _zone(setup, distance, null):
    null, overlap = _tidy(null), setup.crossover_overlap_hz
    # LIMITS keep the null of a flush surface above every overlap, so flush can come first.
    if _tidy(distance) <= FLUSH_M:
        return 'flush'
    if overlap is not None and _tidy(overlap[0]) <= null <= _tidy(overlap[1]):
        return 'crossover_overlap'
    low, high = setup.critical_band_hz
    return 'pulled_out' if null < low else 'mid_bass' if null <= high else 'above_mid_bass'


def _boundary(setup, name, distance):
    air = setup.temperature_c
    nulls = quarter_wave_nulls_hz(distance, air)
    zone = _zone(setup, distance, nulls[0])
    return BoundaryReflection(
        boundary=name, distance_m=distance, first_null_hz=nulls[0],
        first_null_at_20c_hz=quarter_wave_nulls_hz(distance)[0], nulls_hz=nulls,
        peaks_hz=half_wave_peaks_hz(distance, air), zone=zone, critical=zone in CRITICAL_ZONES,
        pullout_distance_m=_above(distance_for_null_m(setup.pullout_target_hz, air), 0.01),
        absorber=absorber_for_null(nulls[0], air))


def _groups(setup, boundaries):
    by_name, groups = {item.boundary: item for item in boundaries}, []
    for names in coincident_groups(setup.distances):
        members = [by_name[name] for name in names]
        critical = sum(item.critical for item in members)
        if critical > 1:
            severity = 'FAIL'
        elif setup.sub_crossover_hz is not None and all(item.first_null_hz < setup.crossover_overlap_hz[0]
                                                        for item in members):
            severity = 'PASS'               # the subwoofer plays there, from another place
        else:
            severity = 'WARN'
        near, far = members[0].distance_m, members[-1].distance_m
        groups.append(CoincidentGroup(names, tuple(item.distance_m for item in members),
                                      tuple(item.first_null_hz for item in members), (far - near) / far, severity))
    return tuple(groups)


def _bench(setup):
    if not setup.has_bench:
        return None
    surface = setup.surface or DEFAULT_SURFACE
    loss, point = SURFACES[surface], None
    if setup.path_diff_m is None:
        direct, reflected, delta, point = bench_geometry(setup.speaker_height_m, setup.ear_height_m,
                                                         setup.horizontal_distance_m)
    else:
        direct, delta = setup.direct_distance_m, setup.path_diff_m
        reflected = None if direct is None else direct + delta
    level = loss if direct is None else reflected_to_direct_db(direct, reflected, loss)
    delay, notches = arrival_delay_ms(delta, setup.temperature_c), comb_notches_hz(delta, setup.temperature_c)
    window = ('very_early' if _tidy(delay) <= VERY_EARLY_MS else 'early' if _tidy(delay) <= EARLY_MS else 'late')
    severity = 'PASS'
    if window != 'late' and notches[0] <= AUDIBLE_HZ:
        severity = ('FAIL' if _tidy(level) >= BENCH_FAIL_DB else 'WARN' if _tidy(level) >= BENCH_WARN_DB else 'PASS')
    return BenchReflection(surface, loss, direct, reflected, delta, point, delay, window, notches[0], 2 * notches[0],
                           notches, level, 20 * math.log10(1 - 10 ** (level / 20)), severity)


def _cut_gain(count):
    return CUT_GAINS_DB[min(count, len(CUT_GAINS_DB)) - 1]


def _eq(setup, boundaries):
    """Cuts for the gain of close surfaces and for half-wave peaks, and never for a null."""
    suggestions, skipped, clusters = [], [], []
    flush = [item for item in boundaries if item.zone == 'flush']
    if flush:
        corner = min(MAX_CUT_HZ, min(item.first_null_hz for item in flush) / 2)
        names = tuple(item.boundary for item in flush)
        if corner > setup.critical_band_hz[0]:
            suggestions.append(CutSuggestion('Lowshelf', _tidy(corner, 1), SHELF_Q, _cut_gain(len(flush)), names))
        else:
            skipped.append(f'{_names(names)}: a low shelf at {corner:.0f} Hz would only cut below '
                           f'{setup.critical_band_hz[0]:g} Hz, where the subwoofer plays.')
    for item in sorted(boundaries, key=lambda item: item.peaks_hz[0]):
        peak, name = item.peaks_hz[0], item.boundary.replace('_', ' ')
        if item.zone == 'flush':
            continue
        if not setup.critical_band_hz[0] <= peak <= MAX_CUT_HZ:
            skipped.append(f'{name}: the peak at {peak:.0f} Hz is outside {setup.critical_band_hz[0]:g} to '
                           f'{MAX_CUT_HZ:g} Hz.')
            continue
        hit = next((other for other in boundaries if other is not item
                    and any(abs(peak - null) <= NULL_GUARD * null for null in other.nulls_hz)), None)
        if hit is not None:
            skipped.append(f'{name}: the peak at {peak:.0f} Hz is next to a null of the '
                           f"{hit.boundary.replace('_', ' ')}, where a cut would make the dip deeper.")
        elif clusters and _tidy((peak - clusters[-1][0].peaks_hz[0]) / peak) <= COINCIDENT_RATIO:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    for cluster in clusters:
        center = math.prod(item.peaks_hz[0] for item in cluster) ** (1 / len(cluster))
        suggestions.append(CutSuggestion('Peaking', _tidy(center, 1), PEAK_Q, _cut_gain(len(cluster)),
                                         tuple(item.boundary for item in cluster)))
    return EqGuidance(assert_cut_only(suggestions, setup.limiter_dbfs), tuple(skipped), setup.limiter_dbfs)


# ---- judgement -----------------------------------------------------------------------------------
class _Findings:
    """The judgements of one report, and what could not be judged."""

    def __init__(self):
        self.items, self.not_judged = [], []

    def add(self, category, severity, code, message, recommendation='No change is needed for this check.'):
        self.items.append(Finding(code, category, severity, message, recommendation))

    def status(self):
        return max((item.severity for item in self.items), key=SEVERITIES.index, default='PASS')


def _oblique(item):
    """What to add to a judgement that relies on a low null: only the front wall is behind the speaker."""
    if item.boundary == 'front_wall':
        return ''
    return (f" At a seat that is not straight away from the {item.boundary.replace('_', ' ')} the real null is higher, "
            'so measure it.')


def _null_advice(setup, item):
    """Placement first, then crossover, then absorption."""
    name = item.boundary.replace('_', ' ')
    move = 'Move the speaker' if item.boundary.endswith('wall') else 'Change the height of the speaker'
    advice = f'{move} to {FLUSH_M:.2f} m or less from the {name}, or to {item.pullout_distance_m:.2f} m or more.'
    advice += _oblique(item)
    crossover = _above(item.first_null_hz / (1 - CROSSOVER_OVERLAP), 1.0)
    if crossover <= MAX_ADVISED_CROSSOVER_HZ:
        change = ('add a subwoofer with a crossover at' if setup.sub_crossover_hz is None else
                  'raise the crossover to')
        advice += f' Or {change} {crossover:g} Hz or more, then judge again.'
    absorber = item.absorber
    if absorber.practical:
        advice += (f' Or absorb the reflection with {absorber.quarter_wave_thickness_m:.2f} m of porous material, or '
                   f'{absorber.spaced_panel_m:.2f} m with an air gap of {absorber.spaced_air_gap_m:.2f} m.')
    else:
        advice += (f' Absorption is not practical below {MIN_ABSORBER_HZ:g} Hz: it would have to be '
                   f'{absorber.quarter_wave_thickness_m:.2f} m deep, and thin foam does nothing.')
    return f'{advice} Never boost the null.'


def _judge_boundary(found, setup, item):
    name, null, low = item.boundary.replace('_', ' '), item.first_null_hz, setup.critical_band_hz[0]
    text = f'The {name} at {item.distance_m:g} m has its first null at {null:.0f} Hz'
    if abs(setup.temperature_c - DEFAULT_TEMPERATURE_C) >= 10:
        text += f' ({item.first_null_at_20c_hz:.0f} Hz at 20 C)'
    if item.zone == 'crossover_overlap':
        found.add('boundary', 'WARN', 'NULL_AT_CROSSOVER',
                  f'{text}, within {100 * CROSSOVER_OVERLAP:g} % of the crossover at {setup.sub_crossover_hz:g} Hz.',
                  _null_advice(setup, item))
    elif item.zone == 'mid_bass':
        found.add('boundary', 'WARN', 'NULL_IN_MID_BASS',
                  f'{text}, in the critical band from {low:g} to {CRITICAL_BAND_HZ[1]:g} Hz.',
                  _null_advice(setup, item))
    elif item.zone == 'pulled_out':
        found.add('boundary', 'PASS', 'NULL_BELOW_BAND',
                  f'{text}, below the critical band from {low:g} Hz. The next, narrower one is at '
                  f'{item.nulls_hz[1]:.0f} Hz.{_oblique(item)}')
    elif item.zone == 'flush':
        found.add('boundary', 'PASS', 'FLUSH_PLACEMENT',
                  f'{text}. At {FLUSH_M:.2f} m or less that is at the top of the mid-bass or higher.')
    else:
        found.add('boundary', 'PASS', 'NULL_ABOVE_MID_BASS', f'{text}, above the mid-bass.')


def _judge_groups(found, setup, groups):
    if len(setup.distances) < 2:
        if setup.distances:
            found.not_judged.append('coincident_nulls: this takes the distances of two or more boundaries.')
        return
    for group in groups:
        nulls = f'{min(group.first_nulls_hz):.0f} to {max(group.first_nulls_hz):.0f} Hz'
        text = (f'{_names(group.boundaries).capitalize()} are within {100 * group.spread:.1f} % of the same distance, '
                f'so {len(group.boundaries)} nulls stack up at {nulls}')
        if group.severity == 'PASS':
            found.add('coincidence', 'PASS', 'COINCIDENT_NULLS_BELOW_BAND',
                      f'{text}, which the subwoofer plays. Their next, narrower nulls stack up too, at '
                      f'{3 * min(group.first_nulls_hz):.0f} to {3 * max(group.first_nulls_hz):.0f} Hz.')
            continue
        fail = group.severity == 'FAIL'
        found.add('coincidence', group.severity, 'COINCIDENT_MID_BASS_NULLS' if fail else 'COINCIDENT_NULLS',
                  f'{text}{", in the band that matters most" if fail else ""}.',
                  f'Place the speaker asymmetrically: make each distance to {_names(group.boundaries)} at least '
                  f'{STAGGER_RATIO:g} times the next shorter one'
                  + (', and take at least one of them out of the mid-bass.' if fail else '.'))
    if not groups:
        found.add('coincidence', 'PASS', 'BOUNDARIES_STAGGERED',
                  f'No two boundaries are within {100 * COINCIDENT_RATIO:g} % of the same distance.')


def _bench_advice(bench):
    advice = ['Raise the speaker on an isolation stand and tilt it toward the ears.']
    if bench.reflection_point_m is None:
        advice.append('Pull it to the front edge of the bench, so that the reflection point falls off the bench.')
    else:
        advice.append('Pull it to the front edge of the bench: the reflection falls off if the bench ends less than '
                      f'{bench.reflection_point_m:.2f} m in front of the speaker.')
    spreading = bench.reflected_to_direct_db - bench.surface_loss_db
    enough = [name.replace('_', ' ') for name, loss in SURFACES.items() if _tidy(spreading + loss) < BENCH_WARN_DB]
    advice.append(f"Or cover the reflection point. Enough at this geometry: {', '.join(enough)}." if enough else
                  'A mat or felt helps, but is not enough alone at this geometry.')
    return ' '.join([*advice, 'An equalizer cannot remove a comb filter.'])


def _judge_bench(found, setup, bench):
    if bench is None:
        found.not_judged.append('workbench: no bench or desk is given.')
        return
    if setup.surface is None:
        found.not_judged.append('surface: not given, so the strongest reflection, bare_steel, is assumed.')
    if bench.direct_distance_m is None:
        found.not_judged.append('direct_distance: not given, so no loss over the longer path is counted.')
    text = (f'The bench reflection ({bench.surface}) arrives {bench.delay_ms:.2f} ms late at '
            f'{bench.reflected_to_direct_db:.1f} dB')
    notches = f'comb notches from {bench.first_notch_hz:.0f} Hz, every {bench.notch_spacing_hz:.0f} Hz'
    if bench.severity == 'FAIL':
        found.add('workbench', 'FAIL', 'STRONG_BENCH_REFLECTION',
                  f'{text}, with {notches}. This smears voices and the stereo image.', _bench_advice(bench))
    elif bench.severity == 'WARN':
        found.add('workbench', 'WARN', 'BENCH_REFLECTION', f'{text}, with {notches}.', _bench_advice(bench))
    elif bench.first_notch_hz > AUDIBLE_HZ:
        found.add('workbench', 'PASS', 'BENCH_COMB_INAUDIBLE', f'{text}, with the first notch above 20 kHz.')
    elif bench.window == 'late':
        found.add('workbench', 'PASS', 'BENCH_REFLECTION_LATE',
                  f'{text}, later than the {EARLY_MS:g} ms that are judged here.')
    else:
        found.add('workbench', 'PASS', 'BENCH_REFLECTION_WEAK', f'{text}, too weak for a clear comb filter.')


def _merge_preset(preset, stated):
    """The stated values over those of the preset. A stated path difference replaces the bench geometry there."""
    if preset is None:
        return stated
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    if 'path_diff_m' in stated:
        for name in ('speaker_height_m', 'ear_height_m', 'horizontal_distance_m'):
            base.pop(name, None)
    return {**base, **stated}


def audit_reflections(preset=None, **values):
    """Judge one speaker position and return a ReflectionReport.

    The arguments are the fields of ``ReflectionSetup``; they replace those of the ``preset``. None stands for a value
    that is not given. The status is the worst of all findings. Raises ValueError for invalid values.
    """
    fields = {field.name for field in dataclasses.fields(ReflectionSetup)}
    for name in values:
        if name not in fields:
            raise SbirReflectionAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    stated = {name: value for name, value in values.items() if value is not None}
    setup = ReflectionSetup(**_merge_preset(preset, stated))

    boundaries = tuple(_boundary(setup, name, distance) for name, distance in setup.distances.items())
    groups, bench = _groups(setup, boundaries), _bench(setup)
    found = _Findings()
    for item in boundaries:
        _judge_boundary(found, setup, item)
    for name in BOUNDARIES.values():
        if name not in setup.distances:
            found.not_judged.append(f'{name}: the distance is not given.')
    if boundaries and setup.sub_crossover_hz is None:
        found.not_judged.append('sub_crossover: not given, so the speaker is taken to play the bass alone.')
    _judge_groups(found, setup, groups)
    _judge_bench(found, setup, bench)
    return ReflectionReport(found.status(), preset, setup, speed_of_sound(setup.temperature_c), boundaries, groups,
                            bench, _eq(setup, boundaries), tuple(found.items), tuple(found.not_judged))


def list_presets():
    """The values of all presets by name."""
    return {name: dict(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<31} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    lines = [f"Boundary and bench reflections: {report['status']}",
             f"  Speed of sound     {report['speed_of_sound_mps']:.1f} m/s at {report['inputs']['temperature_c']:g} C"]
    for item in report['boundaries']:
        lines.append(f"  {item['boundary'].replace('_', ' ').capitalize():<18} {item['distance_m']:g} m, nulls "
                     f"{', '.join(f'{null:.0f}' for null in item['nulls_hz'])} Hz, peak {item['peaks_hz'][0]:.0f} Hz, "
                     f"{item['zone'].replace('_', ' ')}")
    bench = report['bench']
    if bench is not None:
        lines += [f"  Bench              {bench['surface']}, {bench['delay_ms']:.2f} ms late, "
                  f"{bench['reflected_to_direct_db']:.1f} dB",
                  f"  Comb notches       {', '.join(f'{notch:.0f}' for notch in bench['notches_hz'])} Hz"]
    for item in report['eq']['suggestions']:
        lines.append(f"  Possible cut       {item['type']} {item['freq_hz']:g} Hz, Q {item['q']:g}, "
                     f"{item['gain_db']:g} dB")
    lines.append(f"  Limiter            {report['eq']['limiter_dbfs']:g} dBFS")
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Not judged:', report['not_judged']), ('Recommendations:', report['recommendations']),
                         ('Equalizer:', report['eq']['warnings']), ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


_HELP = {
    'front_wall_m': 'acoustic center of the speaker to the wall behind it', 'side_wall_m': 'to the nearer side wall',
    'floor_m': 'to the floor', 'ceiling_m': 'to the ceiling',
    'temperature_c': f'air temperature (default {DEFAULT_TEMPERATURE_C:g})',
    'sub_crossover_hz': 'crossover to the subwoofer (default: no subwoofer)',
    'speaker_height_m': 'speaker above the bench', 'ear_height_m': 'ears above the bench',
    'horizontal_distance_m': 'speaker to ears along the bench',
    'path_diff_m': 'how much longer the reflected path is, instead of heights and distance',
    'direct_distance_m': 'speaker to ears, with --path-diff-m',
    'surface': f"{', '.join(SURFACES)} (default {DEFAULT_SURFACE})",
    'limiter_dbfs': f'limiter ceiling, -12.0 to -0.1 (default {DEFAULT_LIMITER_DBFS:g})'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.sbir_reflection_advisor', allow_abbrev=False,
        description='Judge wall, floor, ceiling and workbench reflections of a speaker position. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    for name, text in _HELP.items():
        number = name in LIMITS
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=float if number else str,
                            metavar='N' if number else 'NAME', help=f'{text}, in {LIMITS[name][2]}' if number else text)
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    return parser


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_presets')
    if listing:
        print(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        report = audit_reflections(**options).to_dict()
    except SbirReflectionAdvisorError as error:
        if as_json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
