"""Spatial bass optimizer for 2 to 4 subwoofers in a rectangular room, with its CamillaDSP configuration (stdlib only).

``optimize_multisub_array`` searches the delay, polarity and trim of every sub so that the bass from 20 to 120 Hz is
alike at 1 to 16 seats, ``evaluate_multisub_array`` judges the settings that a setup already has, and
``compare_multisub_array`` puts the unaligned array, the stated settings and the optimized ones next to each other.
``build_camilladsp_config`` and ``emit_camilladsp_yaml`` turn safe settings into a CamillaDSP 4.1 configuration.

The model. The pressure at a seat is the sum over the subs

    P(r, f) = sum_i A_i G(r, r_i, f) exp(-j 2 pi f tau_i) pol_i

with the Green's function of a box with rigid walls, as a sum over its modes n = (nx, ny, nz):

    G(r, r_i, f) = c^2 / (pi V) * sum_n e_n psi_n(r) psi_n(r_i) / (f_n^2 - f^2 + j 2 zeta_n f_n f)

* psi_n = cos(nx pi x / Lx) cos(ny pi y / Ly) cos(nz pi z / Lz), f_n = c/2 sqrt((nx/Lx)^2 + (ny/Ly)^2 + (nz/Lz)^2), and
  e_n is 2 for every index that is not 0. The factor makes 0 dB the free-field level at 1 m.
* The sum already holds the direct sound and its travel time, so neither is added again. It ends at
  ``MODE_CEILING_HZ``, which blurs the direct sound within about half a meter of a sub.
* A reverberation time gives every mode the same decay, so 2 zeta_n f_n = ln(1000) / (pi RT60). With an explicit
  ``zeta``, all modes have that one.
* A_i is the trim with the subsonic high-pass and the EQ of the sub. All drivers count as equal and flat.

The safety rules, which no option relaxes: trims and EQ only cut, delays are 0 to 20 ms, a ported sub has a subsonic
high-pass at or above max(18 Hz, 0.7 times its port tuning), the limiter is at -12 to -0.1 dBFS, and a session has at
most 240 minutes. A setup that breaks one is a result with the verdict FAIL and gets no configuration. A value that is
no finite number, or an unusable setup, raises ``MultisubEngineError`` instead.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import cmath
import dataclasses
import functools
import itertools
import json
import math
import operator
import os
import re
import stat
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config
from .room_acoustics import DEFAULT_RT60_S, RT60_S, SPEED_OF_SOUND_MPS

SCHEMA_VERSION = 1

# ---- hard safety limits; both ends are allowed
DELAY_MS = (0.0, 20.0)                      # audio_config.ALIGNMENT_LIMITS['delay_ms']
TRIM_DB = (-12.0, 0.0)
MAX_EQ_GAIN_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
MAX_PLAY_MIN = 240.0
SUBSONIC_MIN_HZ, SUBSONIC_FACTOR, SUBSONIC_MIN_ORDER = 18.0, 0.7, 2
TOLERANCE = 1e-9

# ---- limits of a setup
SUB_COUNT, SEAT_COUNT, BAND_HZ = (2, 4), (1, 16), (20.0, 120.0)
ROOM_M = ((1.5, 20.0), (1.5, 20.0), (1.5, 8.0))
ZETA, FREQ_STEP_HZ = (0.001, 0.5), (0.5, 5.0)
PORT_TUNING_HZ, SUBSONIC_HZ, CROSSOVER_HZ = (10.0, 80.0), (0.0, 200.0), (40.0, 200.0)
PEQ_FREQ_HZ, PEQ_Q, MAX_PEQ = (10.0, 500.0), (0.1, 20.0), 8
ENCLOSURES, POLARITIES = ('sealed', 'ported'), {'normal': 1, 'inverted': -1}
MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 256 * 1024, 16
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.()-]{0,63}')     # needs no escape in YAML or a terminal

DEFAULT_LIMITER_DBFS, DEFAULT_PLAY_MIN, DEFAULT_FREQ_STEP_HZ = -1.0, 240.0, 2.0
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
MODE_CEILING_HZ = 300.0
# -20 log10(2), rounded down: the same bass in left and right adds up to just below 0 dB.
MONO_LEG_DB = -6.0206

# The Q of the sections of every high-pass; None is a first-order one.
HIGHPASS_Q = {
    ('ButterworthHighpass', 1): (None,),
    ('ButterworthHighpass', 2): (math.sqrt(0.5),),
    ('ButterworthHighpass', 3): (None, 1.0),
    ('ButterworthHighpass', 4): (1 / (2 * math.cos(math.pi / 8)), 1 / (2 * math.sin(math.pi / 8))),
    ('LinkwitzRileyHighpass', 2): (0.5,),
    ('LinkwitzRileyHighpass', 4): (math.sqrt(0.5), math.sqrt(0.5))}
DEFAULT_HIGHPASS = ('ButterworthHighpass', 4)

# ---- score and search
SILENCE = 1e-12                             # -240 dB, for a perfect cancellation
# metric: (share of the score, dB at which that share has fallen to 1/e)
SCORE = {'spatial_std_db': (0.5, 6.0), 'mean_peak_to_peak_db': (0.25, 24.0), 'worst_seat_null_db': (0.25, 24.0)}
# Whole steps, so that no rounding is needed afterwards.
DELAY_STEP_MS, TRIM_STEP_DB = 0.05, 0.25
DELAY_STEPS, TRIM_STEPS = 400, 48           # 20 ms and 12 dB
COARSE_DELAYS, COARSE_TRIMS = range(0, DELAY_STEPS + 1, 20), (0, 8, 16, 24, 36, 48)
FINE_DELAYS, FINE_TRIMS = (10, 4, 2, 1), (8, 4, 2, 1)
COARSE_ROUNDS, FINE_ROUNDS, KEPT_STARTS, SEARCH_POINTS = 3, 4, 3, 51
# In points of the score. Without them, the search would buy evenness by letting the subs cancel each other.
LEVEL_LOSS_COST, LARGE_LOSS_DB, LARGE_LOSS_COST, WORSE_STD_COST, DELAY_COST = 0.2, 9.0, 2.0, 20.0, 0.002
TRIM_COST = 0.25                            # for each dB of each sub: a sub that is turned down lends no headroom

# Named seats as shares of (length, width, height), for a setup that has none.
DEFAULT_SEATS = {
    'workbench': (0.80, 0.25, 0.60), 'lift_bay': (0.50, 0.50, 0.60), 'tool_chest': (0.62, 0.80, 0.55),
    'seating_left': (0.68, 0.38, 0.42), 'seating_right': (0.68, 0.62, 0.42), 'parts_shelf': (0.36, 0.28, 0.55)}

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.'
ASSUMPTIONS = (
    'An empty rectangular room with rigid walls and one damping: garage doors, cars and openings change the modes.',
    'All subs are equal and flat but for the filters stated here; ported and sealed subs differ in phase near and '
    'below the tuning.',
    'Measure at the seats before and after, and correct the settings with that.')


class MultisubEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeSetupError(MultisubEngineError):
    """A configuration was asked for settings that break a safety rule."""

    def __init__(self, violations):
        super().__init__('unsafe setup: ' + ' '.join(violations), 'unsafe_setup')
        self.violations = tuple(violations)


def error_payload(error):
    """{'code', 'message'} of a MultisubEngineError."""
    return {'code': error.code, 'message': error.message}


# ---- setup ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Room:
    dimensions_m: tuple
    rt60_s: Optional[float] = DEFAULT_RT60_S
    zeta: Optional[float] = None            # instead of rt60_s


@dataclasses.dataclass(frozen=True)
class Highpass:
    freq_hz: float
    type: str = DEFAULT_HIGHPASS[0]
    order: int = DEFAULT_HIGHPASS[1]
    enabled: bool = True


@dataclasses.dataclass(frozen=True)
class Settings:
    """What the optimizer sets for one sub."""
    delay_ms: float = 0.0
    polarity: int = 1
    gain_db: float = 0.0


@dataclasses.dataclass(frozen=True)
class Sub:
    name: str
    position_m: tuple
    settings: Settings = Settings()
    enclosure: str = 'sealed'
    port_tuning_hz: Optional[float] = None
    subsonic_hpf: Optional[Highpass] = None


@dataclasses.dataclass(frozen=True)
class Seat:
    name: str
    position_m: tuple


@dataclasses.dataclass(frozen=True)
class Notch:
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class Setup:
    """A checked setup. Its numbers are finite, but they can still break a safety rule: see ``check_safety``."""
    name: str
    room: Room
    subs: tuple
    seats: tuple
    peq: tuple = ()                         # the same for all subs
    crossover_hz: Optional[float] = None    # a low-pass, only for the configuration
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    play_minutes: float = DEFAULT_PLAY_MIN
    freq_step_hz: float = DEFAULT_FREQ_STEP_HZ


def _finite(value, field):
    """A finite float. A bool, a text, NaN, an infinity and an integer beyond the range of a float are refused."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:
        pass
    raise MultisubEngineError(f'{field}: must be a finite number')


def _number(value, field, limits, unit=''):
    number = _finite(value, field)
    if not limits[0] <= number <= limits[1]:
        raise MultisubEngineError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}{unit}')
    return number


def _object(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise MultisubEngineError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            raise MultisubEngineError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    for key in required:
        if key not in value:
            raise MultisubEngineError(f'{field}.{key}: is missing', 'missing_field')
    return value


def _list(value, field, limits):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        size = f'{limits[0]}' if limits[0] == limits[1] else f'{limits[0]} to {limits[1]}'
        raise MultisubEngineError(f'{field}: must be a list of {size} items')
    return value


def _name(value, field):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise MultisubEngineError(f'{field}: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter '
                                  'or digit')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise MultisubEngineError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _position(value, field, dimensions):
    return tuple(_number(item, f'{field}[{axis}]', (0.0, size), ' m, inside the room')
                 for axis, item, size in zip('xyz', _list(value, field, (3, 3)), dimensions))


def _parse_room(value):
    _object(value, 'room', ('dimensions_m', 'rt60_s', 'zeta'), ('dimensions_m',))
    dimensions = tuple(_number(item, f'room.dimensions_m[{axis}]', limits, ' m') for axis, item, limits in
                       zip('xyz', _list(value['dimensions_m'], 'room.dimensions_m', (3, 3)), ROOM_M))
    if 'zeta' in value:
        if 'rt60_s' in value:
            raise MultisubEngineError('room: give either rt60_s or zeta, not both')
        return Room(dimensions, None, _number(value['zeta'], 'room.zeta', ZETA))
    return Room(dimensions, _number(value.get('rt60_s', DEFAULT_RT60_S), 'room.rt60_s', RT60_S, ' s'))


def _polarity(value, field):
    if isinstance(value, str) and value in POLARITIES:
        return POLARITIES[value]
    if type(value) in (int, float) and value in (1, -1):
        return int(value)
    raise MultisubEngineError(f'{field}: must be 1, -1, normal or inverted')


def _parse_highpass(value, field):
    if value is None:
        return None
    _object(value, field, ('freq_hz', 'type', 'order', 'enabled'), ('freq_hz',))
    kind, order = value.get('type', DEFAULT_HIGHPASS[0]), value.get('order', DEFAULT_HIGHPASS[1])
    _choice(kind, f'{field}.type', tuple(dict.fromkeys(name for name, _ in HIGHPASS_Q)))
    if type(order) is not int or (kind, order) not in HIGHPASS_Q:
        orders = ', '.join(str(known) for name, known in HIGHPASS_Q if name == kind)
        raise MultisubEngineError(f'{field}.order: must be one of {orders} for {kind}')
    enabled = value.get('enabled', True)
    if type(enabled) is not bool:
        raise MultisubEngineError(f'{field}.enabled: must be true or false')
    return Highpass(_number(value['freq_hz'], f'{field}.freq_hz', SUBSONIC_HZ, ' Hz'), kind, order, enabled)


def _parse_sub(value, index, dimensions):
    field = f'subs[{index}]'
    _object(value, field, ('name', 'position_m', 'delay_ms', 'polarity', 'gain_db', 'enclosure', 'port_tuning_hz',
                           'subsonic_hpf'), ('position_m',))
    tuning = value.get('port_tuning_hz')
    enclosure = _choice(value.get('enclosure', 'sealed'), f'{field}.enclosure', ENCLOSURES)
    if tuning is not None:
        tuning = _number(tuning, f'{field}.port_tuning_hz', PORT_TUNING_HZ, ' Hz')
        if enclosure == 'sealed':           # one of the two is wrong, and a guess could leave out the protection
            raise MultisubEngineError(f'{field}.port_tuning_hz: a sealed sub has none; set enclosure to ported')
    settings = Settings(_finite(value.get('delay_ms', 0.0), f'{field}.delay_ms'),
                        _polarity(value.get('polarity', 1), f'{field}.polarity'),
                        _finite(value.get('gain_db', 0.0), f'{field}.gain_db'))
    return Sub(_name(value.get('name', f'sub_{index + 1}'), f'{field}.name'),
               _position(value['position_m'], f'{field}.position_m', dimensions), settings, enclosure, tuning,
               _parse_highpass(value.get('subsonic_hpf'), f'{field}.subsonic_hpf'))


def _parse_seat(value, index, dimensions):
    field = f'seats[{index}]'
    _object(value, field, ('name', 'position_m'), ('position_m',))
    return Seat(_name(value.get('name', f'seat_{index + 1}'), f'{field}.name'),
                _position(value['position_m'], f'{field}.position_m', dimensions))


def _parse_notch(value, index):
    field = f'peq[{index}]'
    _object(value, field, ('freq_hz', 'q', 'gain_db'), ('freq_hz', 'q', 'gain_db'))
    return Notch(_number(value['freq_hz'], f'{field}.freq_hz', PEQ_FREQ_HZ, ' Hz'),
                 _number(value['q'], f'{field}.q', PEQ_Q), _finite(value['gain_db'], f'{field}.gain_db'))


def default_seats(dimensions_m):
    """The usual places of a garage in a room of this size."""
    return [{'name': name, 'position_m': [round(share * size, 3) for share, size in zip(shares, dimensions_m)]}
            for name, shares in DEFAULT_SEATS.items()]


def _setup_values(setup):
    """The dict from which ``parse_setup`` makes this Setup."""
    values = dataclasses.asdict(setup)
    room = values['room']
    del room['rt60_s' if room['zeta'] is not None else 'zeta']
    for sub in values['subs']:
        sub.update(sub.pop('settings'))
    return values


def parse_setup(value):
    """The checked ``Setup`` of a dict, of a preset by its name, or of a Setup.

    A Setup is checked too, as it can be built by hand or with ``dataclasses.replace``. A good one is returned as it is.
    """
    if isinstance(value, Setup):
        try:
            values = _setup_values(value)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise MultisubEngineError('setup: is not built from the classes of this module') from None
        checked = parse_setup(values)
        return value if checked == value else checked
    if isinstance(value, str):
        value = preset_setup(value)
    _object(value, 'setup', ('name', 'room', 'subs', 'seats', 'peq', 'crossover_hz', 'limiter_dbfs', 'play_minutes',
                             'freq_step_hz'), ('room', 'subs'))
    room = _parse_room(value['room'])
    subs = tuple(_parse_sub(item, index, room.dimensions_m)
                 for index, item in enumerate(_list(value['subs'], 'subs', SUB_COUNT)))
    seats = tuple(_parse_seat(item, index, room.dimensions_m) for index, item in
                  enumerate(_list(value.get('seats', default_seats(room.dimensions_m)), 'seats', SEAT_COUNT)))
    for field, items in (('subs', subs), ('seats', seats)):
        if len({item.name for item in items}) != len(items):
            raise MultisubEngineError(f'{field}: the names must be different')
    crossover = value.get('crossover_hz')
    return Setup(
        _name(value.get('name', 'custom'), 'name'), room, subs, seats,
        tuple(_parse_notch(item, index) for index, item in enumerate(_list(value.get('peq', ()), 'peq', (0, MAX_PEQ)))),
        None if crossover is None else _number(crossover, 'crossover_hz', CROSSOVER_HZ, ' Hz'),
        _finite(value.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs'),
        _finite(value.get('play_minutes', DEFAULT_PLAY_MIN), 'play_minutes'),
        _number(value.get('freq_step_hz', DEFAULT_FREQ_STEP_HZ), 'freq_step_hz', FREQ_STEP_HZ, ' Hz'))


def _check_settings(settings, setup):
    """The given settings, one for each sub, or those stated in the setup."""
    if settings is None:
        return tuple(sub.settings for sub in setup.subs)
    count = len(setup.subs)
    if not isinstance(settings, (list, tuple)) or len(settings) != count \
            or not all(isinstance(item, Settings) for item in settings):
        raise MultisubEngineError(f'settings: must be a list of {count} Settings')
    return tuple(Settings(_finite(item.delay_ms, f'settings[{index}].delay_ms'),
                          _polarity(item.polarity, f'settings[{index}].polarity'),
                          _finite(item.gain_db, f'settings[{index}].gain_db')) for index, item in enumerate(settings))


# ---- JSON files ----------------------------------------------------------------------------------
def _depth(text):
    """The deepest nesting of a JSON text. Counted before it is parsed, as the parser itself recurses."""
    deepest = level = 0
    inside = escaped = False
    for char in text:
        if inside:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                inside = False
        elif char == '"':
            inside = True
        elif char in '[{':
            level += 1
            deepest = max(deepest, level)
        elif char in ']}':
            level -= 1
    return deepest


def _no_constant(name):
    raise MultisubEngineError(f'input: {name} is not a finite number', 'invalid_input')


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):           # which of the two was meant is not known
        raise MultisubEngineError('input: a field is given twice in one object', 'invalid_input')
    return result


def parse_json_input(data):
    """The value of JSON bytes or text within the limits of size and depth."""
    raw = data.encode('utf-8', 'surrogatepass') if isinstance(data, str) else data
    if len(raw) > MAX_INPUT_BYTES:
        raise MultisubEngineError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_input')
    try:
        text = raw.decode('utf-8')
        if _depth(text) > MAX_INPUT_DEPTH:
            raise MultisubEngineError(f'input: nested deeper than {MAX_INPUT_DEPTH} levels', 'invalid_input')
        return json.loads(text, parse_constant=_no_constant, object_pairs_hook=_unique)
    except MultisubEngineError:
        raise
    except (ValueError, RecursionError):
        raise MultisubEngineError('input: not valid JSON', 'invalid_input') from None


def load_setup_file(path):
    """The checked setup in a regular JSON file."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise MultisubEngineError('input: not a regular file', 'file_unreadable')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise MultisubEngineError(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except MultisubEngineError:
        raise
    except ValueError:                      # a null byte in the path
        raise MultisubEngineError('input: not a usable path', 'file_unreadable') from None
    value = parse_json_input(data)
    if not isinstance(value, dict):         # a text would be taken for the name of a preset
        raise MultisubEngineError('input: must be a JSON object', 'invalid_input')
    return parse_setup(value)


# ---- safety --------------------------------------------------------------------------------------
def required_subsonic_hz(port_tuning_hz):
    """The lowest corner of the subsonic high-pass that a sub with this port tuning may have."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_FACTOR * _number(port_tuning_hz, 'port_tuning_hz', PORT_TUNING_HZ, ' Hz'))


def _subsonic_violation(sub):
    if sub.enclosure != 'ported':
        return None
    if sub.port_tuning_hz is None:
        return f'{sub.name}: is ported without port_tuning_hz, so its subsonic high-pass cannot be verified.'
    needed, highpass = required_subsonic_hz(sub.port_tuning_hz), sub.subsonic_hpf
    if highpass is None or not highpass.enabled:
        state = 'has no subsonic high-pass' if highpass is None else 'has its subsonic high-pass switched off'
    elif highpass.freq_hz < needed - TOLERANCE:
        state = f'has its subsonic high-pass at only {highpass.freq_hz:g} Hz'
    elif highpass.order < SUBSONIC_MIN_ORDER:
        state = f'has a subsonic high-pass of order {highpass.order} only, and {SUBSONIC_MIN_ORDER} is the least'
    else:
        return None
    return f'{sub.name}: is ported and {state}; at least {needed:.4g} Hz is needed.'


def check_safety(setup, settings=None):
    """The safety checks of a setup, with its own settings or with the given ones. Nothing here is a warning only."""
    setup = parse_setup(setup)
    settings = _check_settings(settings, setup)
    pairs = tuple(zip(setup.subs, settings))
    # The limits are exact; only the calculated corner of the high-pass has a tolerance for its rounding.
    found = {
        'delay': [f'{sub.name}: the delay of {item.delay_ms:g} ms is outside 0 to 20 ms.' for sub, item in pairs
                  if not DELAY_MS[0] <= item.delay_ms <= DELAY_MS[1]],
        'cut_only': [f'{sub.name}: the gain of {item.gain_db:+g} dB is outside -12 to 0 dB.' for sub, item in pairs
                     if not TRIM_DB[0] <= item.gain_db <= TRIM_DB[1]]
        + [f'peq[{index}]: the gain of {item.gain_db:+g} dB is a boost.' for index, item in enumerate(setup.peq)
           if item.gain_db > MAX_EQ_GAIN_DB],
        'subsonic_highpass': [text for sub in setup.subs if (text := _subsonic_violation(sub))],
        'limiter': [] if LIMITER_DBFS[0] <= setup.limiter_dbfs <= LIMITER_DBFS[1] else
        [f'The limiter ceiling of {setup.limiter_dbfs:g} dBFS is outside -12 to -0.1 dBFS.'],
        'play_cap': [] if 0 < setup.play_minutes <= MAX_PLAY_MIN else
        [f'The play time of {setup.play_minutes:g} min is not above 0 and at most {MAX_PLAY_MIN:g} min.']}
    passed = {'delay': 'Every delay is from 0 to 20 ms.', 'cut_only': 'Every trim and EQ gain is a cut or 0 dB.',
              'subsonic_highpass': 'Every ported sub has its subsonic high-pass.'
              if any(sub.enclosure == 'ported' for sub in setup.subs) else 'No sub is ported.',
              'limiter': 'The limiter ceiling is from -12 to -0.1 dBFS.',
              'play_cap': f'The play time is at most {MAX_PLAY_MIN:g} min.'}
    violations = [text for texts in found.values() for text in texts]
    return {'verdict': 'FAIL' if violations else 'PASS', 'ok': not violations,
            'checks': [{'name': name, 'status': 'FAIL' if texts else 'PASS',
                        'message': ' '.join(texts) or passed[name]} for name, texts in found.items()],
            'violations': violations}


# ---- room ----------------------------------------------------------------------------------------
def mode_frequency(indices, dimensions_m):
    """The frequency in Hz of the mode (nx, ny, nz) between rigid walls."""
    return SPEED_OF_SOUND_MPS / 2 * math.sqrt(sum((index / size) ** 2 for index, size in zip(indices, dimensions_m)))


@functools.lru_cache(maxsize=32)
def room_modes(dimensions_m, ceiling_hz=MODE_CEILING_HZ):
    """((frequency, (nx, ny, nz)), ...) up to the ceiling, in the order of the frequency.

    (0, 0, 0) is the even pressure of the closed room, which is what is left below the first mode.
    """
    counts = [int(2 * ceiling_hz * size / SPEED_OF_SOUND_MPS) + 1 for size in dimensions_m]
    found = ((mode_frequency(indices, dimensions_m), indices) for indices in itertools.product(*map(range, counts)))
    return tuple(sorted(item for item in found if item[0] <= ceiling_hz))


def mode_shape(indices, dimensions_m, point):
    """The eigenfunction psi_n at a point, from -1 to 1."""
    return math.prod(math.cos(index * math.pi * at / size) for index, at, size in zip(indices, point, dimensions_m))


def zeta_from_rt60(rt60_s, freq_hz):
    """The damping ratio of a mode at this frequency that decays by 60 dB in ``rt60_s``."""
    return math.log(1000) / (2 * math.pi * freq_hz * rt60_s)


def _bandwidth(room, mode_hz):
    """2 zeta_n f_n, the half-power width of the mode in Hz."""
    return 2 * room.zeta * mode_hz if room.zeta is not None else math.log(1000) / (math.pi * room.rt60_s)


def _resonances(room, freqs):
    """For every frequency, the factor of every mode without its two shapes."""
    modes = room_modes(room.dimensions_m)
    scale = SPEED_OF_SOUND_MPS ** 2 / (math.pi * math.prod(room.dimensions_m))
    parts = [(scale * 2 ** sum(1 for index in indices if index), mode ** 2, _bandwidth(room, mode))
             for mode, indices in modes]
    return [[size / complex(square - freq ** 2, width * freq) for size, square, width in parts] for freq in freqs]


def _shapes(room, point):
    """``mode_shape`` of every mode at one point, with each cosine calculated once."""
    modes = room_modes(room.dimensions_m)
    top = [max(indices[axis] for _, indices in modes) for axis in range(3)]
    xs, ys, zs = ([math.cos(index * math.pi * at / size) for index in range(last + 1)]
                  for at, size, last in zip(point, room.dimensions_m, top))
    return [xs[x] * ys[y] * zs[z] for _, (x, y, z) in modes]


def greens_function(room, listener, source, freq_hz):
    """The complex pressure at ``listener`` of a sub at ``source``; 0 dB is the free-field level at 1 m."""
    coupling = map(operator.mul, _shapes(room, listener), _shapes(room, source))
    return sum(map(operator.mul, coupling, _resonances(room, (freq_hz,))[0]))


@functools.lru_cache(maxsize=64)
def _transfer(room, subs, seats, freqs):
    """Green's functions as [sub][seat][frequency], from tuples of positions."""
    rows = _resonances(room, freqs)
    seat_shapes = [_shapes(room, seat) for seat in seats]
    result = []
    for sub in subs:
        shape = _shapes(room, sub)
        couplings = [list(map(operator.mul, shape, other)) for other in seat_shapes]
        result.append([[sum(map(operator.mul, coupling, row)) for row in rows] for coupling in couplings])
    return result


# ---- array ---------------------------------------------------------------------------------------
def frequency_grid(step_hz=DEFAULT_FREQ_STEP_HZ):
    """Frequencies from 20 to 120 Hz, both included, with about this step."""
    low, high = BAND_HZ
    count = math.ceil((high - low) / _number(step_hz, 'freq_step_hz', FREQ_STEP_HZ, ' Hz') - TOLERANCE)
    return tuple(round(low + (high - low) * index / count, 6) for index in range(count + 1))


def _active(highpass):
    """Below 1 Hz a high-pass protects nothing, and is left out like one that is switched off."""
    return highpass is not None and highpass.enabled and highpass.freq_hz >= 1


def highpass_response(highpass, freq_hz):
    """The complex response of a subsonic high-pass; 1 if there is none or it does nothing."""
    if not _active(highpass):
        return 1.0 + 0.0j
    s, result = 1j * freq_hz / highpass.freq_hz, 1.0 + 0.0j
    for q in HIGHPASS_Q[highpass.type, highpass.order]:
        result *= s / (s + 1) if q is None else s * s / (s * s + s / q + 1)
    return result


def _clamped(value, limit):
    """Only for the model: a setting this far out already failed the safety check, and must not overflow."""
    return max(-limit, min(value, limit))


def peaking_response(notch, freq_hz):
    """The complex response of one peaking filter."""
    size, s = 10 ** (_clamped(notch.gain_db, 100) / 40), 1j * freq_hz / notch.freq_hz
    return (s * s + s * size / notch.q + 1) / (s * s + s / (size * notch.q) + 1)


def drive(settings, freq_hz):
    """What trim, polarity and delay do to one sub: 10^(gain/20) pol exp(-j 2 pi f tau)."""
    return (10 ** (_clamped(settings.gain_db, 100) / 20) * settings.polarity
            * cmath.exp(-2j * math.pi * freq_hz * _clamped(settings.delay_ms, 10_000) / 1000))


def _sources(setup, freqs):
    """[sub][seat][frequency] with the filters of every sub and without its settings."""
    transfer = _transfer(setup.room, tuple(sub.position_m for sub in setup.subs),
                         tuple(seat.position_m for seat in setup.seats), freqs)
    shared = [math.prod((peaking_response(notch, freq) for notch in setup.peq), start=1.0 + 0.0j) for freq in freqs]
    result = []
    for sub, rows in zip(setup.subs, transfer):
        chain = [value * highpass_response(sub.subsonic_hpf, freq) for value, freq in zip(shared, freqs)]
        result.append([list(map(operator.mul, row, chain)) for row in rows])
    return result


def seat_pressures(setup, settings=None, freqs=None):
    """The complex pressure of the whole array as [seat][frequency]."""
    setup = parse_setup(setup)
    settings = _check_settings(settings, setup)
    freqs = frequency_grid(setup.freq_step_hz) if freqs is None else tuple(_finite(freq, 'freqs') for freq in freqs)
    if min(freqs, default=0) <= 0:
        raise MultisubEngineError('freqs: must be one or more frequencies above 0 Hz')
    result = [[0j] * len(freqs) for _ in setup.seats]
    for rows, item in zip(_sources(setup, freqs), settings):
        factors = [drive(item, freq) for freq in freqs]
        result = [[total + value * factor for total, value, factor in zip(old, row, factors)]
                  for old, row in zip(result, rows)]
    return result


def _level(value):
    return 20 * math.log10(max(abs(value), SILENCE))


def uniformity_score(spatial_std_db, mean_peak_to_peak_db, worst_seat_null_db):
    """0 to 100, 100 for the same level everywhere. It falls with each of the three, and never stops falling."""
    values = {'spatial_std_db': spatial_std_db, 'mean_peak_to_peak_db': mean_peak_to_peak_db,
              'worst_seat_null_db': worst_seat_null_db}
    return 100 * sum(share * math.exp(-values[name] / scale) for name, (share, scale) in SCORE.items())


def _measure(levels):
    """(std, peak to peak, null, mean level) of levels in dB as [seat][frequency]."""
    seats, columns = len(levels), list(zip(*levels))
    means = [sum(column) / seats for column in columns]
    deviation = sum(math.sqrt(sum((value - mean) ** 2 for value in column) / seats)
                    for column, mean in zip(columns, means)) / len(columns)
    mean = sum(means) / len(means)
    return deviation, max(means) - min(means), mean - min(map(min, levels)), mean


def compute_metrics(levels_db):
    """The metrics of levels in dB, given as one list per seat with a level for each frequency.

    ``spatial_std_db``         standard deviation between the seats, averaged over the frequencies
    ``mean_peak_to_peak_db``   highest minus lowest point of the average response of all seats
    ``worst_seat_null_db``     how far the deepest point of any seat is below the average level, 0 or more
    ``bass_uniformity_score``  0 to 100, see ``uniformity_score``
    ``mean_level_db``          the average level
    """
    if not levels_db or not levels_db[0] or len({len(row) for row in levels_db}) != 1:
        raise MultisubEngineError('levels_db: must have one level for every seat and frequency')
    deviation, spread, null, mean = _measure([[_finite(value, 'levels_db') for value in row] for row in levels_db])
    return {'spatial_std_db': _tidy(deviation), 'mean_peak_to_peak_db': _tidy(spread),
            'worst_seat_null_db': _tidy(null),
            'bass_uniformity_score': _tidy(uniformity_score(deviation, spread, null)), 'mean_level_db': _tidy(mean)}


def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


def _evaluation(setup, settings):
    """The metrics, seats and frequencies of an array with these settings."""
    freqs = frequency_grid(setup.freq_step_hz)
    levels = [[_level(value) for value in row] for row in seat_pressures(setup, settings, freqs)]
    metrics, columns = compute_metrics(levels), list(zip(*levels))
    means, mean = [sum(column) / len(column) for column in columns], metrics['mean_level_db']
    seats = []
    for seat, row in zip(setup.seats, levels):
        peak, null = max(row), min(row)
        seats.append({
            'name': seat.name, 'position_m': list(seat.position_m), 'mean_level_db': _tidy(sum(row) / len(row)),
            'peak_level_db': _tidy(peak), 'peak_freq_hz': freqs[row.index(peak)],
            'null_depth_db': _tidy(mean - null), 'null_freq_hz': freqs[row.index(null)],
            'rms_deviation_db': _tidy(math.sqrt(sum((a - b) ** 2 for a, b in zip(row, means)) / len(row))),
            'levels_db': [_tidy(value, 2) for value in row]})
    deviations = [math.sqrt(sum((value - middle) ** 2 for value in column) / len(column))
                  for column, middle in zip(columns, means)]
    return {'settings': [{'name': sub.name, 'delay_ms': item.delay_ms, 'polarity': item.polarity,
                          'gain_db': item.gain_db} for sub, item in zip(setup.subs, settings)],
            'metrics': metrics, 'seats': seats,
            'frequencies': {'freqs_hz': list(freqs), 'spatial_mean_db': [_tidy(value, 2) for value in means],
                            'spatial_std_db': [_tidy(value, 2) for value in deviations]}}


# ---- optimizer -----------------------------------------------------------------------------------
class _Search:
    """Coordinate search in whole steps. A state is a tuple of (delay steps, polarity, trim steps) per sub."""

    def __init__(self, setup, freqs):
        self.seats, self.freqs = len(setup.seats), freqs
        # One flat list per sub, seat after seat.
        self.sources = [[value for row in rows for value in row] for rows in _sources(setup, freqs)]
        self.turns = {}
        self.base_std, *_, self.base_level = self.measure(self.total(((0, 1, 0),) * len(setup.subs)))

    def contribution(self, sub, part):
        delay, polarity, trim = part
        if delay not in self.turns:
            turn = -2j * math.pi * delay * DELAY_STEP_MS / 1000
            self.turns[delay] = [cmath.exp(turn * freq) for freq in self.freqs] * self.seats
        factor = polarity * 10 ** (-trim * TRIM_STEP_DB / 20)
        return [value * turn * factor for value, turn in zip(self.sources[sub], self.turns[delay])]

    def total(self, state, leave=None):
        parts = [self.contribution(sub, part) for sub, part in enumerate(state) if sub != leave]
        return [sum(values) for values in zip(*parts)]

    def measure(self, total):
        levels, count = [_level(value) for value in total], len(self.freqs)
        return _measure([levels[start:start + count] for start in range(0, len(levels), count)])

    def cost(self, total, state):
        deviation, spread, null, level = self.measure(total)
        loss = max(self.base_level - level, 0.0)
        return (-uniformity_score(deviation, spread, null) + LEVEL_LOSS_COST * loss
                + LARGE_LOSS_COST * max(loss - LARGE_LOSS_DB, 0.0)
                + WORSE_STD_COST * max(deviation - self.base_std, 0.0)
                + TRIM_COST * sum(trim for _, _, trim in state) * TRIM_STEP_DB
                + DELAY_COST * max(delay for delay, _, _ in state) * DELAY_STEP_MS)

    def improve(self, sub, state, best, parts):
        """The best state when only ``sub`` changes, to one of ``parts``. The first one wins a tie."""
        rest = self.total(state, sub)
        for part in parts:
            if part == state[sub]:
                continue
            trial = (*state[:sub], part, *state[sub + 1:])
            cost = self.cost(list(map(operator.add, rest, self.contribution(sub, part))), trial)
            if cost < best - 1e-9:
                best, state = cost, trial
        return state, best

    def descend(self, state, rounds, moves):
        best = self.cost(self.total(state), state)
        for _ in range(rounds):
            before = best
            for sub in range(len(state)):
                for move in moves:
                    state, best = self.improve(sub, state, best, move(*state[sub]))
            state = _normal(state)          # changes no metric and gives the delays room again
            if best > before - 1e-6:
                break
        return best, state


def _normal(state):
    """The same array with the earliest sub at 0 ms, the loudest at 0 dB and the first with normal polarity."""
    first, loudest = min(part[0] for part in state), min(part[2] for part in state)
    return tuple((delay - first, polarity * state[0][1], trim - loudest) for delay, polarity, trim in state)


def _coarse_place(_, __, trim):
    return [(delay, polarity, trim) for polarity in (1, -1) for delay in COARSE_DELAYS]


def _coarse_trim(delay, polarity, _):
    return [(delay, polarity, trim) for trim in COARSE_TRIMS]


def _fine_delay(delay, polarity, trim):
    return [(moved, polarity, trim) for step in FINE_DELAYS for moved in (delay - step, delay + step)
            if 0 <= moved <= DELAY_STEPS]


def _fine_trim(delay, polarity, trim):
    return [(delay, polarity, moved) for step in FINE_TRIMS for moved in (trim - step, trim + step)
            if 0 <= moved <= TRIM_STEPS] + [(delay, -polarity, trim)]


def _starts(setup):
    """Where the search begins: unaligned, all polarities, the same arrival at the seats, and a wave along each axis.

    The last is the double bass array: the subs at the far wall are inverted and delayed by the travel time, so that
    they take up what the near ones sent. One sub at a time, the search would not find it.
    """
    def steps(distance):
        return max(0, min(round(distance / SPEED_OF_SOUND_MPS * 1000 / DELAY_STEP_MS), DELAY_STEPS))

    count = len(setup.subs)
    signs = [(1, *rest) for rest in itertools.product((1, -1), repeat=count - 1)]
    centre = [sum(seat.position_m[axis] for seat in setup.seats) / len(setup.seats) for axis in range(3)]
    reach = [math.dist(sub.position_m, centre) for sub in setup.subs]
    arrival = [steps(max(reach) - distance) for distance in reach]
    starts = [tuple((delay, sign, 0) for delay, sign in zip(delays, row))
              for delays in ([0] * count, arrival) for row in signs]
    for axis, size in enumerate(setup.room.dimensions_m):
        places = [sub.position_m[axis] for sub in setup.subs]
        if max(places) - min(places) < size / 2:
            continue
        middle = (max(places) + min(places)) / 2
        for near, side in ((min(places), 1), (max(places), -1)):
            starts.append(_normal(tuple((steps(abs(place - near)), -1 if (place - middle) * side > 0 else 1, 0)
                                        for place in places)))
    return list(dict.fromkeys(starts))


def _to_settings(state):
    return tuple(Settings(_tidy(delay * DELAY_STEP_MS), polarity, _tidy(-trim * TRIM_STEP_DB))
                 for delay, polarity, trim in state)


@functools.lru_cache(maxsize=64)
def _optimize(setup):
    """The best settings; the unaligned ones if nothing is better on the full grid."""
    grid = frequency_grid(setup.freq_step_hz)
    stride = max(1, math.ceil((len(grid) - 1) / (SEARCH_POINTS - 1)))
    search = _Search(setup, grid[::stride])
    # Only the starts are compared at first: most of them lead to the same places.
    ranked = sorted((search.cost(search.total(state), state), index, state)
                    for index, state in enumerate(_starts(setup)))
    found = [search.descend(state, COARSE_ROUNDS, (_coarse_place, _coarse_trim))
             for _, _, state in ranked[:2 * KEPT_STARTS]]
    found = sorted(dict.fromkeys(found))[:KEPT_STARTS]
    found = sorted(search.descend(state, FINE_ROUNDS, (_fine_delay, _fine_trim)) for _, state in found)

    unaligned = (Settings(),) * len(setup.subs)
    before = _evaluation(setup, unaligned)['metrics']
    for _, state in found:
        settings = _to_settings(state)
        after = _evaluation(setup, settings)['metrics']
        if after['bass_uniformity_score'] > before['bass_uniformity_score'] \
                and after['spatial_std_db'] <= before['spatial_std_db']:
            return settings
    return unaligned


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(setup, settings=None):
    """A CamillaDSP 4.1 configuration as a dict, with one output per sub. Unsafe settings raise UnsafeSetupError.

    Without ``settings``, those stated in the setup count. The two device names are placeholders.
    """
    setup = parse_setup(setup)
    settings = _check_settings(settings, setup)
    safety = check_safety(setup, settings)
    if not safety['ok']:
        raise UnsafeSetupError(safety['violations'])
    count, filters, steps = len(setup.subs), {}, []
    shared = []
    for index, notch in enumerate(setup.peq):
        shared.append(f'sub_peq_{index + 1}')
        filters[shared[-1]] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': _tidy(notch.freq_hz, 6), 'q': _tidy(notch.q, 6),
            'gain': _tidy(notch.gain_db, 6)}}
    if setup.crossover_hz is not None:
        shared.append('sub_lowpass')
        filters['sub_lowpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyLowpass', 'freq': _tidy(setup.crossover_hz, 6), 'order': 4}}
    for index, (sub, item) in enumerate(zip(setup.subs, settings)):
        prefix, names = f'sub_{index + 1}', []
        highpass = sub.subsonic_hpf
        if _active(highpass):
            names.append(f'{prefix}_subsonic')
            filters[names[-1]] = {'type': 'BiquadCombo', 'parameters': {
                'type': highpass.type, 'freq': _tidy(highpass.freq_hz, 6), 'order': highpass.order}}
        names += [*shared, f'{prefix}_gain', f'{prefix}_delay', 'sub_limiter']
        filters[f'{prefix}_gain'] = {'type': 'Gain', 'parameters': {
            'gain': _tidy(item.gain_db, 6), 'inverted': item.polarity < 0, 'mute': False}}
        filters[f'{prefix}_delay'] = {'type': 'Delay', 'parameters': {
            'delay': _tidy(item.delay_ms, 6), 'unit': 'ms', 'subsample': True}}
        steps.append({'type': 'Filter', 'channels': [index], 'names': names})
    filters['sub_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _tidy(setup.limiter_dbfs, 6), 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'stereo_to_subs': {
            'channels': {'in': 2, 'out': count}, 'labels': [sub.name for sub in setup.subs],
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': MONO_LEG_DB, 'inverted': False}
                                                    for channel in (0, 1)]} for index in range(count)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_subs'}, *steps]}


_PLAIN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_RESERVED = frozenset('true false yes no on off null none y n nan inf'.split())


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):            # never an exponent: YAML 1.1 takes 1e-05 for a text
        text = f'{value + 0.0:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    return value if _PLAIN.fullmatch(value) and value.lower() not in _RESERVED else json.dumps(value)


def to_yaml(value, indent=0):
    """YAML of nested dicts and lists with texts, numbers and bools. Lists of plain values are on one line."""
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) and item or isinstance(item, list) and any(
                    isinstance(entry, (dict, list)) for entry in item):
                lines += [f'{pad}{_scalar(key)}:', to_yaml(item, indent + 2)]
            else:
                lines.append(f'{pad}{_scalar(key)}: {_inline(item)}')
    else:
        for item in value:
            first, *rest = to_yaml(item, indent + 2).splitlines() if isinstance(item, dict) else [_inline(item)]
            lines += [f'{pad}- {first.lstrip()}', *rest]
    return '\n'.join(lines)


def _inline(value):
    if isinstance(value, dict):
        return '{}'
    if isinstance(value, list):
        return '[' + ', '.join(map(_inline, value)) + ']'
    return _scalar(value)


def emit_camilladsp_yaml(setup, settings=None):
    """The YAML text of ``build_camilladsp_config``, with notes for the reader."""
    setup = parse_setup(setup)
    config = build_camilladsp_config(setup, settings)
    notes = [f'Subwoofer array: {setup.name}',
             *(f'  Output {index}  {sub.name} ({sub.enclosure})' for index, sub in enumerate(setup.subs)),
             'Replace both device names, and set the format and channel counts of your interface.',
             'Only the subs are routed here: add the main speakers with their own crossover and limiter.',
             *([] if setup.crossover_hz is not None else
               ['The subs have no low-pass here: add the one of your crossover.']),
             f'Play cap: {setup.play_minutes:g} min. CamillaDSP does not enforce it.',
             'Never boost, and never remove the limiter or a subsonic high-pass.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def lint_config(setup, config):
    """What dsp_linter finds in a configuration of this setup: {'verdict', 'violations', 'warnings'}."""
    setup = parse_setup(setup)
    ported = [(index, sub.port_tuning_hz) for index, sub in enumerate(setup.subs) if sub.enclosure == 'ported']
    # The linter takes one tuning at a time. A sub without one fails there, as it does here.
    groups = {}
    for index, tuning in ported:
        groups.setdefault(tuning, []).append(index)
    reports = [lint_dsp_config(config, ported_sub_channels=indexes, port_tuning_hz=tuning)
               for tuning, indexes in groups.items()] or [lint_dsp_config(config)]
    violations, warnings = ([*dict.fromkeys(text for report in reports for text in report[key])]
                            for key in ('violations', 'warnings'))
    return {'verdict': 'FAIL' if violations else 'WARN' if warnings else 'PASS', 'violations': violations,
            'warnings': warnings}


# ---- reports -------------------------------------------------------------------------------------
def _setup_dict(setup):
    return json.loads(json.dumps(dataclasses.asdict(setup)))    # tuples become lists


def _report(kind, setup, safety, **parts):
    return {'schema_version': SCHEMA_VERSION, 'report': kind, 'applied': False, 'live_sound_changed': False,
            'name': setup.name, 'verdict': safety['verdict'], 'ok': safety['ok'], 'safety': safety, **parts,
            'setup': _setup_dict(setup), 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def _camilladsp(setup, settings):
    """The configuration part of a report. Settings that are not safe get none."""
    try:
        config = build_camilladsp_config(setup, settings)
    except UnsafeSetupError:
        return None
    lint = lint_config(setup, config)
    return {'config': config, 'yaml': emit_camilladsp_yaml(setup, settings), 'lint': lint}


def _with_lint(safety, camilladsp):
    """A configuration that the linter refuses is a FAIL too, whatever the reason."""
    if camilladsp is None:
        return safety
    lint = camilladsp['lint']
    check = {'name': 'dsp_linter', 'status': 'FAIL' if lint['violations'] else 'PASS',
             'message': ' '.join(lint['violations']) or 'The configuration has no violation in dsp_linter.'}
    violations = [*safety['violations'], *lint['violations']]
    return {'verdict': 'FAIL' if violations else 'PASS', 'ok': not violations,
            'checks': [*safety['checks'], check], 'violations': violations}


def _improvement(before, after):
    """Positive is better, but for the level, where negative is a loss."""
    change = {name: _tidy(before['metrics'][name] - after['metrics'][name]) for name in SCORE}
    for name in ('bass_uniformity_score', 'mean_level_db'):
        change[name] = _tidy(after['metrics'][name] - before['metrics'][name])
    return change


def evaluate_multisub_array(setup, settings=None):
    """Judge the settings stated in the setup, or the given ones, without a search."""
    setup = parse_setup(setup)
    settings = _check_settings(settings, setup)
    safety = _with_lint(check_safety(setup, settings), _camilladsp(setup, settings))
    return _report('evaluate', setup, safety, evaluation=_evaluation(setup, settings))


def optimize_multisub_array(setup):
    """Search the delays, polarities and trims with the most even bass. ``before`` is the array without any.

    The verdict judges the setup with the settings stated in it. If they are unsafe, the result is a FAIL: the optimized
    settings are still there, as they are always within the limits, but there is no configuration.
    ``improvement.mean_level_db`` says how much level the array lost for its evenness.
    """
    setup = parse_setup(setup)
    settings = _optimize(setup)
    before, after = _evaluation(setup, (Settings(),) * len(setup.subs)), _evaluation(setup, settings)
    safety = check_safety(setup)
    camilladsp = _camilladsp(setup, settings) if safety['ok'] else None
    safety = _with_lint(safety, camilladsp)
    if not safety['ok']:
        camilladsp = None
    return _report('optimize', setup, safety, improved=settings != (Settings(),) * len(setup.subs), before=before,
                   after=after, improvement=_improvement(before, after), camilladsp=camilladsp)


def compare_multisub_array(setup):
    """The unaligned array, the settings stated in the setup, and the optimized ones."""
    setup = parse_setup(setup)
    unaligned = _evaluation(setup, (Settings(),) * len(setup.subs))
    stated = _evaluation(setup, _check_settings(None, setup))
    optimized = _evaluation(setup, _optimize(setup))
    safety = _with_lint(check_safety(setup), _camilladsp(setup, _check_settings(None, setup)))
    return _report('compare', setup, safety, unaligned=unaligned, stated=stated, optimized=optimized,
                   improvement={'over_unaligned': _improvement(unaligned, optimized),
                                'over_stated': _improvement(stated, optimized)})


def emit_yaml_report(setup, as_stated=False):
    """The configuration with the optimized settings, or with those stated in the setup."""
    setup = parse_setup(setup)
    safety, camilladsp = check_safety(setup), None
    if safety['ok']:
        camilladsp = _camilladsp(setup, _check_settings(None, setup) if as_stated else _optimize(setup))
        safety = _with_lint(safety, camilladsp)
        if not safety['ok']:
            camilladsp = None
    return _report('emit-yaml', setup, safety, settings_source='stated' if as_stated else 'optimized',
                   camilladsp=camilladsp)


# ---- presets -------------------------------------------------------------------------------------
def _sub(x, y, z, **more):
    return {'position_m': [x, y, z], **more}


def _seats(**places):
    return [{'name': name, 'position_m': list(place)} for name, place in places.items()]


_PORTED = {'enclosure': 'ported', 'port_tuning_hz': 30.0,
           'subsonic_hpf': {'freq_hz': 21.0, 'type': 'ButterworthHighpass', 'order': 4}}

PRESETS = {
    'dual_front_corners': {
        'description': 'Two sealed subs in the front corners of a two-car garage',
        'room': {'dimensions_m': [6.0, 5.5, 2.6], 'rt60_s': 0.5},
        'subs': [_sub(0.3, 0.3, 0.3, name='front_left'), _sub(0.3, 5.2, 0.3, name='front_right')],
        'crossover_hz': 100.0},
    'dual_midwall_opposing': {
        'description': 'Two sealed subs halfway along the opposite side walls of a workshop',
        'room': {'dimensions_m': [6.4, 5.0, 2.7], 'rt60_s': 0.45},
        'subs': [_sub(3.2, 0.3, 0.3, name='left_wall'), _sub(3.2, 4.7, 0.3, name='right_wall')],
        'seats': _seats(workbench=(5.2, 1.2, 1.5), lift_bay=(3.4, 2.5, 1.5), tool_chest=(4.2, 4.2, 1.4),
                        seating_area=(1.6, 3.2, 1.1)),
        'crossover_hz': 100.0},
    'quad_corners_welti': {
        'description': 'Four sealed subs in all corners, after Welti',
        'room': {'dimensions_m': [7.0, 5.6, 2.7], 'rt60_s': 0.5},
        'subs': [_sub(0.3, 0.3, 0.3, name='front_left'), _sub(0.3, 5.3, 0.3, name='front_right'),
                 _sub(6.7, 0.3, 0.3, name='rear_left'), _sub(6.7, 5.3, 0.3, name='rear_right')],
        'crossover_hz': 100.0},
    'front_back_dba_cancel': {
        'description': 'Double bass array: two subs in front, two at the back wall that take up the wave',
        'room': {'dimensions_m': [6.0, 5.0, 2.6], 'rt60_s': 0.6},
        'subs': [_sub(0.2, 1.25, 0.3, name='front_left'), _sub(0.2, 3.75, 0.3, name='front_right'),
                 _sub(5.8, 1.25, 0.3, name='rear_left'), _sub(5.8, 3.75, 0.3, name='rear_right')],
        'seats': _seats(lift_bay=(2.0, 2.5, 1.4), workbench=(3.0, 1.4, 1.4), tool_chest=(3.0, 3.6, 1.4),
                        seating_left=(4.2, 2.0, 1.1), seating_right=(4.2, 3.0, 1.1)),
        'crossover_hz': 100.0},
    'asymmetric_garage_two_sub': {
        'description': 'Two unlike places in a long garage: a front corner and beside the back door',
        'room': {'dimensions_m': [7.6, 4.2, 2.8], 'rt60_s': 0.7},
        'subs': [_sub(0.3, 0.4, 0.3, name='front_corner'), _sub(6.1, 3.8, 0.5, name='back_door')],
        'seats': _seats(workbench=(6.6, 1.0, 1.5), lift_bay=(3.8, 2.1, 1.5), tool_chest=(4.9, 3.6, 1.4),
                        seating_area=(2.4, 2.8, 1.1), doorway=(1.5, 1.2, 1.6)),
        'crossover_hz': 90.0},
    'ported_sub_safety_check': {
        'description': 'Two ported subs tuned to 30 Hz with the subsonic high-pass they need, at 21 Hz',
        'room': {'dimensions_m': [6.0, 5.5, 2.6], 'rt60_s': 0.5},
        'subs': [_sub(0.4, 1.2, 0.4, name='front_ported', **_PORTED),
                 _sub(5.5, 4.4, 0.4, name='rear_ported', **_PORTED)],
        'crossover_hz': 80.0, 'limiter_dbfs': -3.0, 'play_minutes': 180.0},
    'unsafe_delay_fail': {
        'description': 'FAIL: one delay above 20 ms',
        'room': {'dimensions_m': [6.0, 5.5, 2.6], 'rt60_s': 0.5},
        'subs': [_sub(0.3, 0.3, 0.3, name='front_left'), _sub(5.7, 5.2, 0.3, name='rear_right', delay_ms=25.0)]},
    'positive_gain_fail': {
        'description': 'FAIL: one sub is boosted by 3 dB',
        'room': {'dimensions_m': [6.0, 5.5, 2.6], 'rt60_s': 0.5},
        'subs': [_sub(0.3, 0.3, 0.3, name='front_left', gain_db=3.0), _sub(0.3, 5.2, 0.3, name='front_right')]},
}


def preset_setup(name):
    """A preset as a dict for ``parse_setup``; a copy that can be changed."""
    if not isinstance(name, str) or name not in PRESETS:
        raise MultisubEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    values = json.loads(json.dumps(PRESETS[name]))
    del values['description']
    return {'name': name, **values}


def list_presets():
    """What every preset is, and the verdict that it is made for."""
    result = []
    for name, values in PRESETS.items():
        setup = parse_setup(name)
        result.append({'name': name, 'description': values['description'], 'subs': len(setup.subs),
                       'seats': len(setup.seats), 'verdict': check_safety(setup)['verdict']})
    return result


# ---- command line --------------------------------------------------------------------------------
def _settings_text(evaluation):
    return [f"    {item['name']:<20} {item['delay_ms']:>7.2f} ms  "
            f"{'inverted' if item['polarity'] < 0 else 'normal':<8}  {item['gain_db']:>+7.2f} dB"
            for item in evaluation['settings']]


_ROWS = {'spatial_std_db': 'Between seats, std dB', 'mean_peak_to_peak_db': 'Mean, peak to peak dB',
         'worst_seat_null_db': 'Worst null, dB below', 'bass_uniformity_score': 'Uniformity, 0 to 100',
         'mean_level_db': 'Mean level, dB'}


def _metrics_text(**columns):
    lines = [f"  {'':<24}" + ''.join(f'{title:>11}' for title in columns)]
    return lines + [f'  {title:<24}' + ''.join(f"{part['metrics'][name]:>11.2f}" for part in columns.values())
                    for name, title in _ROWS.items()]


def _seats_text(evaluation):
    return ['  Seats:                   mean dB   peak at Hz   null dB below   at Hz',
            *(f"    {item['name']:<20} {item['mean_level_db']:>8.1f} {item['peak_freq_hz']:>12.1f} "
              f"{item['null_depth_db']:>15.1f} {item['null_freq_hz']:>7.1f}" for item in evaluation['seats'])]


def format_report(report):
    """A report for people."""
    kind = report['report']
    if kind == 'emit-yaml':
        if report['camilladsp'] is not None:
            return report['camilladsp']['yaml'].rstrip('\n')
        # Comments only, so that a redirected FAIL is no configuration.
        return '\n'.join([f"# {report['name']}: FAIL, no configuration",
                          *(f'#   {text}' for text in report['safety']['violations'])])
    lines = [f"{report['name']}: {report['verdict']}"]
    if kind == 'evaluate':
        lines += [*_metrics_text(stated=report['evaluation']), '  Settings:', *_settings_text(report['evaluation']),
                  *_seats_text(report['evaluation'])]
    elif kind == 'optimize':
        lines += [*_metrics_text(before=report['before'], after=report['after']), '  Optimized settings:',
                  *_settings_text(report['after']), *_seats_text(report['after'])]
        if not report['improved']:
            lines.append('  Nothing better than the unaligned array was found: move a sub instead.')
        if report['camilladsp'] is None:
            lines.append('  No configuration: correct what the failed checks say first.')
    else:
        names = ('unaligned', 'stated', 'optimized')
        lines += _metrics_text(**{name: report[name] for name in names})
        for name in names[1:]:
            lines += [f'  {name.capitalize()} settings:', *_settings_text(report[name])]
    lines += ['  Checks:', *(f"    [{item['status']}] {item['name']}: {item['message']}"
                             for item in report['safety']['checks'])]
    return '\n'.join([*lines, report['safety_note']])


def _emit(text, error=False):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts.

    False says that the reader is gone. Any other failure to write, like a full disk, is a MultisubEngineError.
    """
    stream = sys.stderr if error else sys.stdout
    if stream is None:                              # closed before the start
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as failure:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not error and not isinstance(failure, BrokenPipeError):
            raise MultisubEngineError(f"output: {failure.strerror or 'cannot be written'}", 'output_failed') from None
        return False
    return True


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", error=True)
        sys.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_COMMANDS = {
    'optimize': (optimize_multisub_array, 'search the best delays, polarities and trims'),
    'evaluate': (evaluate_multisub_array, 'judge the settings stated in the setup'),
    'compare': (compare_multisub_array, 'compare unaligned, stated and optimized settings'),
    'emit-yaml': (emit_yaml_report, 'print the CamillaDSP configuration'),
}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.multisub_optimizer_engine', allow_abbrev=False,
        description='Make the bass of 2 to 4 subwoofers alike at every seat, from 20 to 120 Hz. Read-only.',
        epilog='Exit status: 0 pass, 1 a safety check failed, 2 invalid values, wrong arguments or '
               'an output that cannot be written.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, (_, text) in _COMMANDS.items():
        command = commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + '. Read-only.',
                                      allow_abbrev=False)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--input', metavar='PATH', help='JSON file with a setup, at most '
                            f'{MAX_INPUT_BYTES // 1024} KB')
        source.add_argument('--all', action='store_true', help='every preset; two of them are made to fail')
        if name == 'emit-yaml':
            command.add_argument('--as-stated', action='store_true',
                                 help='use the settings of the setup instead of optimized ones')
        command.add_argument('--json', action='store_true', help='print JSON')
    listing = commands.add_parser('presets', help='list the presets', allow_abbrev=False)
    listing.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def main(argv=None):
    """Run one command. 0 is pass, 1 a failed safety check, 2 invalid values or an output that cannot be written."""
    try:
        return _run(argv)
    except MultisubEngineError as error:            # only from the output: _run reports the others itself
        _emit(f'error: {error.message}', error=True)
        return 2


def _run(argv):
    options = _parser().parse_args(argv)
    if options.command == 'presets':
        presets = list_presets()
        _emit(_json({'schema_version': SCHEMA_VERSION, 'presets': presets}) if options.json else '\n'.join(
            f"{item['name']:<28} {item['verdict']}  {item['subs']} subs, {item['seats']} seats. {item['description']}"
            for item in presets))
        return 0
    run = _COMMANDS[options.command][0]
    if options.command == 'emit-yaml':
        run = functools.partial(run, as_stated=options.as_stated)
    try:
        if options.all:
            reports = [run(name) for name in PRESETS]
        else:
            reports = [run(preset_setup(options.preset) if options.preset is not None
                           else load_setup_file(options.input))]
    except MultisubEngineError as error:
        # As JSON on stdout too. A reader that is gone wants no message either.
        if not options.json or _emit(_json({'ok': False, 'error': error_payload(error)})):
            _emit(f'error: {error.message}', error=True)
        return 2
    ok = all(report['ok'] for report in reports)
    if not options.json:
        _emit('\n\n'.join(map(format_report, reports)))
    elif options.all:
        _emit(_json({'schema_version': SCHEMA_VERSION, 'verdict': 'PASS' if ok else 'FAIL', 'ok': ok,
                     'reports': reports}))
    else:
        _emit(_json(reports[0]))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
