"""Amplifier headroom, clipping risk, and a safe limiter and trim for one speaker per amplifier channel (stdlib only).

``analyze_headroom(system)`` tells whether an amplifier, its external power supply and a speaker reach a level with the
peaks of the music, ``size_limiter(system)`` gives the cut-only trim and the limiter ceiling that keep the amplifier
from clipping and the speaker from overheating, and ``emit_camilladsp_yaml(system)`` writes both as a CamillaDSP
configuration. ``load_system`` makes a ``System`` from plain JSON data and ``preset_system`` from a preset.

Watts and volts:

* Powers are those of data sheets: V_rms^2 / Z of a sine. The power of a music peak is the average power times
  10^(crest / 10) and is compared directly with these ratings, as in ``amp_matching``. That is up to 3 dB on the safe
  side. ``peak_watts_*`` of an amplifier is its short-term sine (burst) power, not the instantaneous one, which is twice
  as high: give half of a figure that a data sheet calls instantaneous.
* Speaker power and SPL are referred to the nominal impedance, like the ratings of speakers. What the amplifier can
  deliver is calculated at the minimum impedance, where it needs the most current.

Amplifier, for one channel into the impedance Z: V(Z) = min(V_rail, I_max * Z, V_bus, sqrt(P_psu * Z)).

* V_rail = ``v_rms_max``, or sqrt(8 * P_8ohm), with the peak rating for peaks. I_max = sqrt(P_4ohm / 4). Without a 4 ohm
  rating no more current is credited than at 8 ohm.
* External DC supply: P_psu = V_dc * I_dc * efficiency / channels_driven. The mean power of a sine is what the supply
  has to deliver, and nothing is credited for energy that is stored in capacitors. I_rms_max = sqrt(P_psu / Z_min).
* V_bus = 0.90 * V_dc / sqrt(2) for a bridge-tied load (``btl``), whose peak across the speaker is nearly the whole bus,
  and half of that for a ``half_bridge``, which swings only V_dc / 2 to each side. The 0.90 is for the losses in the
  transistors and the filter and for the limit of the modulation.
* A ``bridged`` amplifier takes its bridged ratings and its bridged minimum load.

Level at the listener: S_1W + 10 log10(P) + summation + boundary - 20 log10(distance in m).

* S_1W = S_2.83V + 10 log10(Z_nom / 8), because 2.83 V are 2 W into 4 ohm.
* N equal speakers, each with its own channel, add 10 log10(N) ``incoherent`` (different signals, or most of the
  range in a room) or 20 log10(N) ``coherent`` (the same bass, in phase).
* Boundaries confine the radiated power: ``free_space`` 0 dB, ``half_space_wall`` +3 dB, ``quarter_space_corner``
  (two surfaces) +6 dB. A mirror source in phase would give twice that at low frequencies only; it is not credited.
  A sensitivity that was measured in half space already contains the first 3 dB: use ``free_space`` with it.
* The distance is counted as free field. The reverberation of a room makes it louder than that, never quieter.

Limiter: 0 dBFS is a sine that the DAC gives out with ``dac_v_rms``, so the amplifier would have to deliver
V_fs = dac_v_rms * gain.

* amp_clip_ceiling = 20 log10(V_amp / V_fs) and speaker_ceiling = 20 log10(sqrt(P_speaker * Z_nom) / V_fs), where
  P_speaker is the lower of the continuous and the peak rating. So even a test tone at the ceiling is within the
  continuous rating. The lower of the two is the system ceiling.
* The trim lowers full scale to the system ceiling, and the limiter is set there too, always from -12.0 to -0.1 dBFS.
  Below -12 dBFS only the trim holds the level, which works because nothing in the chain boosts. Below -24 dB, the
  largest trim, the system cannot be made safe. Both are rounded down to 0.1 dB.

Severity: FAIL is an exit status of 1, WARN and PASS are 0. Values that are no finite numbers or outside of what is
plausible raise ``AmpHeadroomError`` (exit status 2). A boost, a limiter above -0.1 dBFS, a delay outside of 0 to 20 ms
and more than 240 minutes are understood but refused: they are a FAIL, and no configuration is written.

Nothing here opens a device or a network connection, plays sound or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import stat
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'amp_headroom'

# Hard limits, the same as at runtime: audio_config.ALIGNMENT_LIMITS and the limiter of the audio worker.
MAX_GAIN_DB, MIN_TRIM_DB = 0.0, -24.0
MIN_LIMITER_DBFS, MAX_LIMITER_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
MAX_DELAY_MS, PLAY_CAP_MIN = 20.0, 240.0
MAX_INPUT_BYTES, MAX_JSON_DEPTH = 256 * 1024, 32
MAX_EQ_GAINS, MAX_NAME = 64, 80

GENRE_CREST_DB = {'electronic_bass_8db': 8.0, 'rock_pop_10db': 10.0, 'podcast_speech_12db': 12.0,
                  'jazz_acoustic_14db': 14.0, 'classical_movie_18db': 18.0}
BOUNDARY_GAIN_DB = {'free_space': 0.0, 'half_space_wall': 3.0, 'quarter_space_corner': 6.0}
SUMMATION_FACTOR = {'incoherent': 10.0, 'coherent': 20.0}
OUTPUT_STAGE_SWING = {'btl': 1.0, 'half_bridge': 0.5}
BUS_UTILISATION = 0.90
TOPOLOGIES = ('class_d', 'class_ab', 'bridged')
CROSSOVER_TYPES = ('passive', 'active', 'subwoofer')
SENSITIVITY_REFS = ('1w_1m', '2.83v_1m')

ASSUMED_GAIN_DB = 32.0                      # a high one: it gives the lower, safer ceiling
MIN_IMPEDANCE_RATIO = 0.8                   # the lowest dip that IEC 60268-5 allows
PEAK_POWER_RATIO = 2.0                      # peak over continuous rating of a speaker
SEVERE_CLIPPING_DB = 3.0                    # from here on, clipping endangers a tweeter behind a passive crossover
STARVED_RATIO = 0.99                        # less than 1 % below the rating is rounding of data sheets
SAMPLE_RATE_HZ, CHUNK_SIZE, CHANNELS = 48000, 1024, 2
TOLERANCE = 1e-9

SEVERITIES = ('PASS', 'WARN', 'FAIL')
DIAGNOSTIC_CODES = ('AMP_CLIPPING_RISK', 'PSU_CURRENT_STARVED', 'IMPEDANCE_TOO_LOW', 'SPEAKER_OVERPOWER_RISK',
                    'TWEETER_CLIPPING_HAZARD')
SAFETY_NOTE = ('Read-only: nothing was played or applied. This is a calculation from stated values and not a '
               'measurement. Start with the volume down, and switch the amplifier off before you change any wiring.')


class AmpHeadroomError(ValueError):
    """An unusable input, with a stable ``code``. The message starts with the name of the field."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeConfigError(AmpHeadroomError):
    """No configuration is written, because the system is not safe or not fit for its target."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_config')


def error_payload(error):
    """{'code', 'message'} of an AmpHeadroomError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, label, low=-math.inf, high=math.inf, unit=''):
    if not _is_finite(value) or not low <= value <= high:
        words = '' if low == -math.inf else f' from {low:g} to {high:g} {unit}'.rstrip()
        raise AmpHeadroomError(f'{label}: must be a finite number{words}')
    return float(value) + 0.0               # no -0.0


def _positive(value, label):
    if not _is_finite(value) or value <= 0:
        raise AmpHeadroomError(f'{label}: must be a finite number above 0')
    return float(value)


def _whole(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise AmpHeadroomError(f'{label}: must be a whole number from {low} to {high}')
    return value


def _choice(value, label, allowed):
    if type(value) is not str or value not in allowed:
        raise AmpHeadroomError(f"{label}: must be one of {', '.join(allowed)}")
    return value


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _exact(value):
    """A wanted value as it is: with fewer digits, 20.0000001 would be refused as "20"."""
    return repr(value).removesuffix('.0')


def _floor(value):
    """Down to 0.1 dB: a rounded level is never louder than the exact one."""
    return math.floor(_tidy(max(value, -1000.0) * 10)) / 10 + 0.0       # bounded, as -inf has no floor


def _db(ratio):
    return 10 * math.log10(ratio)


def _volt_db(ratio):
    return 20 * math.log10(ratio)


# ---- inputs --------------------------------------------------------------------------------------
_POWER, _OHM = (0.1, 20000.0, 'W'), (1.0, 64.0, 'ohm')


class _Section:
    """Checks every field of a frozen dataclass with the tables of its class. None is only valid as a default."""

    SECTION, LIMITS, WHOLE, CHOICES = '', {}, {}, {}

    def __post_init__(self):
        for field in dataclasses.fields(self):
            name, value, label = field.name, getattr(self, field.name), f'{self.SECTION}.{field.name}'
            if value is None and field.default is None:
                continue
            if name in self.CHOICES:
                value = _choice(value, label, tuple(self.CHOICES[name]))
            elif name in self.WHOLE:
                value = _whole(value, label, *self.WHOLE[name])
            elif name in self.LIMITS:
                value = _number(value, label, *self.LIMITS[name])
            object.__setattr__(self, name, value)
        self._check()

    def _set(self, name, value):
        object.__setattr__(self, name, value)

    def _check(self):
        """What concerns more than one field."""

    def to_dict(self):
        """The checked values as plain JSON, not rounded."""
        return {key: list(value) if isinstance(value, tuple) else value
                for key, value in dataclasses.asdict(self).items()}


@dataclasses.dataclass(frozen=True)
class Amplifier(_Section):
    """One amplifier channel. The input sensitivity is for the continuous rating at 8 ohm."""

    rated_watts_8ohm: float
    rated_watts_4ohm: Optional[float] = None
    peak_watts_8ohm: Optional[float] = None
    peak_watts_4ohm: Optional[float] = None
    v_rms_max: Optional[float] = None
    z_amp_min_ohm: float = 4.0
    v_rms_sens: Optional[float] = None
    voltage_gain_db: Optional[float] = None
    topology: Optional[str] = None

    SECTION = 'amplifier'
    LIMITS = {'rated_watts_8ohm': _POWER, 'rated_watts_4ohm': _POWER, 'peak_watts_8ohm': _POWER,
              'peak_watts_4ohm': _POWER, 'v_rms_max': (0.5, 500.0, 'V'), 'z_amp_min_ohm': (1.0, 16.0, 'ohm'),
              'v_rms_sens': (0.01, 50.0, 'V'), 'voltage_gain_db': (0.0, 60.0, 'dB')}
    CHOICES = {'topology': TOPOLOGIES}

    def _check(self):
        for load in ('8ohm', '4ohm'):
            rated, peak = getattr(self, f'rated_watts_{load}'), getattr(self, f'peak_watts_{load}')
            if peak is not None and (rated is None or peak < rated):
                raise AmpHeadroomError(f'amplifier.peak_watts_{load}: needs a rated_watts_{load} that is not higher')
        if self.v_rms_sens is not None and self.voltage_gain_db is not None:
            raise AmpHeadroomError('amplifier.v_rms_sens: state either this or voltage_gain_db, not both')

    @property
    def gain_db(self):
        """The voltage gain: as stated, from the sensitivity, or the assumed one."""
        if self.voltage_gain_db is not None:
            return self.voltage_gain_db
        if self.v_rms_sens is not None:
            return _volt_db(math.sqrt(8 * self.rated_watts_8ohm) / self.v_rms_sens)
        return ASSUMED_GAIN_DB


@dataclasses.dataclass(frozen=True)
class Psu(_Section):
    """An external DC supply that feeds ``channels_driven`` amplifier channels."""

    psu_volts: float
    psu_amps: float
    psu_efficiency: float = 0.88
    channels_driven: int = 2
    output_stage: str = 'btl'

    SECTION = 'psu'
    LIMITS = {'psu_volts': (5.0, 200.0, 'V'), 'psu_amps': (0.1, 200.0, 'A'), 'psu_efficiency': (0.3, 1.0, '')}
    WHOLE = {'channels_driven': (1, 16)}
    CHOICES = {'output_stage': OUTPUT_STAGE_SWING}

    @property
    def watts_per_channel(self):
        """V * I * efficiency / channels."""
        return self.psu_volts * self.psu_amps * self.psu_efficiency / self.channels_driven

    @property
    def bus_v_rms(self):
        """The largest sine from this bus, in V RMS."""
        return BUS_UTILISATION * self.psu_volts * OUTPUT_STAGE_SWING[self.output_stage] / math.sqrt(2)


@dataclasses.dataclass(frozen=True)
class Speaker(_Section):
    """One speaker, and how many of them play."""

    sensitivity_db: float
    z_nom_ohm: float
    rms_watts: float
    z_min_ohm: Optional[float] = None
    peak_watts: Optional[float] = None
    sensitivity_ref: str = '1w_1m'
    crossover_type: str = 'passive'
    speaker_count: int = 2
    summation: str = 'incoherent'
    boundary_gain: str = 'free_space'

    SECTION = 'speaker'
    LIMITS = {'sensitivity_db': (60.0, 120.0, 'dB'), 'z_nom_ohm': _OHM, 'z_min_ohm': _OHM, 'rms_watts': _POWER,
              'peak_watts': _POWER}
    WHOLE = {'speaker_count': (1, 32)}
    CHOICES = {'sensitivity_ref': SENSITIVITY_REFS, 'crossover_type': CROSSOVER_TYPES, 'summation': SUMMATION_FACTOR,
               'boundary_gain': BOUNDARY_GAIN_DB}

    def _check(self):
        if self.z_min_ohm is None:
            self._set('z_min_ohm', MIN_IMPEDANCE_RATIO * self.z_nom_ohm)
        if self.peak_watts is None:
            self._set('peak_watts', PEAK_POWER_RATIO * self.rms_watts)
        if self.z_min_ohm > self.z_nom_ohm:
            raise AmpHeadroomError('speaker.z_min_ohm: must not be above z_nom_ohm')
        if self.peak_watts < self.rms_watts:
            raise AmpHeadroomError('speaker.peak_watts: must not be below rms_watts')


@dataclasses.dataclass(frozen=True)
class Listening(_Section):
    """The average level that is wanted at the listener, and the music."""

    target_spl_db: float
    listening_distance_m: float = 1.0
    genre: str = 'rock_pop_10db'

    SECTION = 'listening'
    LIMITS = {'target_spl_db': (40.0, 140.0, 'dB'), 'listening_distance_m': (0.1, 100.0, 'm')}
    CHOICES = {'genre': GENRE_CREST_DB}


@dataclasses.dataclass(frozen=True)
class Dsp(_Section):
    """The DAC and the wanted settings. Unsafe settings are accepted here and refused by ``check_hard_bounds``."""

    dac_v_rms: float = 2.0
    preamp_trim_db: float = 0.0
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    eq_gains_db: tuple = ()
    delay_ms: float = 0.0
    play_minutes: float = PLAY_CAP_MIN

    SECTION = 'dsp'
    LIMITS = {'dac_v_rms': (0.05, 30.0, 'V'), 'preamp_trim_db': (), 'limiter_dbfs': (), 'delay_ms': ()}

    def _check(self):
        if self.preamp_trim_db < MIN_TRIM_DB:
            raise AmpHeadroomError(f'dsp.preamp_trim_db: must not be below {MIN_TRIM_DB:g} dB')
        self._set('play_minutes', _positive(self.play_minutes, 'dsp.play_minutes'))
        gains = self.eq_gains_db
        if type(gains) not in (list, tuple) or len(gains) > MAX_EQ_GAINS:
            raise AmpHeadroomError(f'dsp.eq_gains_db: must be a list of at most {MAX_EQ_GAINS} gains in dB')
        self._set('eq_gains_db', tuple(_number(value, f'dsp.eq_gains_db[{index}]')
                                       for index, value in enumerate(gains)))


@dataclasses.dataclass(frozen=True)
class System:
    """Everything that is known about one setup."""

    amplifier: Amplifier
    speaker: Speaker
    listening: Listening
    psu: Optional[Psu] = None
    dsp: Dsp = Dsp()
    name: Optional[str] = None

    def __post_init__(self):
        for key, kind in _SECTIONS.items():
            value = getattr(self, key)
            if not isinstance(value, kind) and not (key == 'psu' and value is None):
                raise AmpHeadroomError(f'{key}: must be of the type {kind.__name__}')
        name = self.name
        if name is not None and (type(name) is not str or not 0 < len(name) <= MAX_NAME or not name.isprintable()):
            raise AmpHeadroomError(f'name: must be printable text of 1 to {MAX_NAME} characters')

    def to_dict(self):
        """The checked inputs as plain JSON; ``load_system`` takes them again."""
        found = {'name': self.name} if self.name is not None else {}
        for key in _SECTIONS:
            value = getattr(self, key)
            if value is not None:
                found[key] = {name: item for name, item in value.to_dict().items() if item is not None}
        return found


_SECTIONS = {'amplifier': Amplifier, 'psu': Psu, 'speaker': Speaker, 'listening': Listening, 'dsp': Dsp}


def load_system(data):
    """A System from a dict with ``amplifier``, ``speaker``, ``listening`` and optionally ``psu``, ``dsp``, ``name``."""
    if type(data) is not dict:
        raise AmpHeadroomError('input: must be a JSON object')
    parts = {}
    for key, value in data.items():
        if key == 'name':
            if value is None:
                raise AmpHeadroomError('name: must be text')
            parts[key] = value
            continue
        if key not in _SECTIONS:
            raise AmpHeadroomError(f"input: unknown section {ascii(key)[:60]}; known are name, {', '.join(_SECTIONS)}")
        if type(value) is not dict:
            raise AmpHeadroomError(f'{key}: must be a JSON object')
        fields = {field.name: field for field in dataclasses.fields(_SECTIONS[key])}
        for name, item in value.items():
            if name not in fields:
                raise AmpHeadroomError(f'{key}: unknown field {ascii(name)[:60]}')
            if item is None:
                raise AmpHeadroomError(f'{key}.{name}: must not be null; leave it out instead')
        for name, field in fields.items():
            if field.default is dataclasses.MISSING and name not in value:
                raise AmpHeadroomError(f'{key}.{name}: is required', 'missing_field')
        parts[key] = _SECTIONS[key](**value)
    for key in ('amplifier', 'speaker', 'listening'):
        if key not in parts:
            raise AmpHeadroomError(f'{key}: is required', 'missing_field')
    return System(**parts)


# ---- JSON ----------------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting without recursion. Brackets inside of strings do not count."""
    depth, inside, escaped = 0, False, False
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
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise AmpHeadroomError(f'input: nested deeper than {MAX_JSON_DEPTH} levels', 'invalid_json')
        elif char in ']}':
            depth -= 1


def _refuse_constant(name):
    raise AmpHeadroomError(f'input: {name} is not a finite number', 'invalid_json')


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise AmpHeadroomError('input: an object has the same key twice', 'invalid_json')
    return found


def parse_json(data):
    """The value of JSON given as bytes. Size and depth are checked before it is parsed."""
    if len(data) > MAX_INPUT_BYTES:
        raise AmpHeadroomError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_json')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise AmpHeadroomError('input: not UTF-8', 'invalid_json') from None
    _check_depth(text)
    try:
        return json.loads(text, parse_constant=_refuse_constant, object_pairs_hook=_unique)
    except AmpHeadroomError:
        raise
    except (ValueError, RecursionError):
        raise AmpHeadroomError('input: not valid JSON', 'invalid_json') from None


def read_system(path):
    """The System in a JSON file, or in the standard input for ``-``."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise AmpHeadroomError('input: the standard input is closed', 'file_unreadable')
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise AmpHeadroomError('input: not a regular file; use - for a pipe', 'file_unreadable')
                data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise AmpHeadroomError(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except AmpHeadroomError:
        raise
    except ValueError:                      # a null byte in the path
        raise AmpHeadroomError('input: not a usable path', 'file_unreadable') from None
    return load_system(parse_json(data))


# ---- acoustics -----------------------------------------------------------------------------------
def sensitivity_1w(sensitivity_db, z_nom_ohm, sensitivity_ref='1w_1m'):
    """The level of 1 W at 1 m; 2.83 V are 1 W only at 8 ohm."""
    level = _number(sensitivity_db, 'sensitivity_db', *Speaker.LIMITS['sensitivity_db'])
    ohm = _number(z_nom_ohm, 'z_nom_ohm', *_OHM)
    return level + (_db(ohm / 8) if _choice(sensitivity_ref, 'sensitivity_ref', SENSITIVITY_REFS) == '2.83v_1m' else 0)


def summation_gain_db(speaker_count, summation='incoherent'):
    """What several equal speakers add to one."""
    count = _whole(speaker_count, 'speaker_count', *Speaker.WHOLE['speaker_count'])
    return SUMMATION_FACTOR[_choice(summation, 'summation', tuple(SUMMATION_FACTOR))] * math.log10(count)


def distance_gain_db(distance_m):
    """-20 log10(distance), against 1 m in the free field."""
    limits = Listening.LIMITS['listening_distance_m']
    return -_volt_db(_number(distance_m, 'listening_distance_m', *limits)) + 0.0


def level_of_one_watt(system):
    """dB SPL at the listener when every speaker gets 1 W."""
    speaker = system.speaker
    return (sensitivity_1w(speaker.sensitivity_db, speaker.z_nom_ohm, speaker.sensitivity_ref)
            + summation_gain_db(speaker.speaker_count, speaker.summation) + BOUNDARY_GAIN_DB[speaker.boundary_gain]
            + distance_gain_db(system.listening.listening_distance_m))


# ---- electricity ---------------------------------------------------------------------------------
def output_volts(amplifier, ohm, psu=None, burst=False):
    """(V RMS, what limits it) of one channel into this impedance, continuously or for a peak."""
    ohm = _positive(ohm, 'ohm')
    at_8 = amplifier.rated_watts_8ohm
    at_4 = amplifier.rated_watts_4ohm
    current = max(math.sqrt(at_8 / 8), math.sqrt((at_4 or 0.0) / 4))
    volts = math.sqrt(at_8 * 8)
    if burst:
        volts = math.sqrt((amplifier.peak_watts_8ohm or at_8) * 8)
        current = max(current, math.sqrt((amplifier.peak_watts_8ohm or 0.0) / 8),
                      math.sqrt((amplifier.peak_watts_4ohm or 0.0) / 4))
    if amplifier.v_rms_max is not None:     # the rail, also where it is above the continuous rating
        volts = amplifier.v_rms_max if burst else min(volts, amplifier.v_rms_max)
    limits = [(volts, 'amp_rail'), (current * ohm, 'amp_current')]
    if psu is not None:
        limits += [(psu.bus_v_rms, 'psu_voltage'), (math.sqrt(psu.watts_per_channel * ohm), 'psu_power')]
    lowest = min(value for value, _ in limits)
    # The first one within the rounding of floats, so that equal limits always give the same name.
    return lowest, next(name for value, name in limits if value <= lowest * (1 + TOLERANCE))


@dataclasses.dataclass(frozen=True)
class Power:
    """What one channel delivers. Watts are at the nominal impedance, the volts at the minimum one."""

    v_rms_continuous: float
    v_rms_peak: float
    continuous_w: float
    peak_w: float
    continuous_limited_by: str
    peak_limited_by: str
    uncontrolled_w: float
    psu_w_per_channel: Optional[float]
    psu_bus_v_rms: Optional[float]
    psu_i_rms_max: Optional[float]

    def to_dict(self):
        """The powers as plain JSON."""
        return _plain(dataclasses.asdict(self))


def full_scale_volts(system):
    """V RMS that a sine at 0 dBFS asks of the amplifier, with a trim of 0 dB."""
    return system.dsp.dac_v_rms * 10 ** (system.amplifier.gain_db / 20)


def available_power(system):
    """The Power of a System. ``uncontrolled_w`` is what a speaker can get at full scale without trim and limiter."""
    amplifier, psu, speaker = system.amplifier, system.psu, system.speaker
    steady, steady_limit = output_volts(amplifier, speaker.z_min_ohm, psu)
    peak, peak_limit = output_volts(amplifier, speaker.z_min_ohm, psu, burst=True)
    # At the nominal impedance the voltage is highest, and the speaker has to survive that.
    loudest = min(output_volts(amplifier, speaker.z_nom_ohm, psu, burst=True)[0], full_scale_volts(system))
    ohm = speaker.z_nom_ohm
    return Power(steady, peak, steady ** 2 / ohm, peak ** 2 / ohm, steady_limit, peak_limit, loudest ** 2 / ohm,
                 psu and psu.watts_per_channel, psu and psu.bus_v_rms,
                 psu and math.sqrt(psu.watts_per_channel / speaker.z_min_ohm))


# ---- headroom ------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Headroom:
    """One kind of music at the target level. Powers are for one speaker, levels for all of them."""

    genre: str
    crest_factor_db: float
    required_continuous_w: float
    required_peak_w: float
    achievable_continuous_spl_db: float
    achievable_peak_spl_db: float
    headroom_db: float
    amp_margin_db: float
    speaker_margin_db: float
    limited_by: str

    def to_dict(self):
        """The headroom as plain JSON."""
        return _plain(dataclasses.asdict(self))


def genre_headroom(system, genre):
    """The Headroom of a System for one genre; negative when the target is out of reach."""
    crest = GENRE_CREST_DB[_choice(genre, 'genre', tuple(GENRE_CREST_DB))]
    power, speaker, one_watt = available_power(system), system.speaker, level_of_one_watt(system)
    average = 10 ** ((system.listening.target_spl_db - one_watt) / 10)
    # Everything that limits, as the highest average power it leaves.
    amp = [(power.peak_w / 10 ** (crest / 10), power.peak_limited_by), (power.continuous_w, 'amp_continuous')]
    box = [(speaker.rms_watts, 'speaker_thermal'), (speaker.peak_watts / 10 ** (crest / 10), 'speaker_peak')]
    most, name = min(amp + box, key=lambda item: item[0])
    return Headroom(genre, crest, average, average * 10 ** (crest / 10), one_watt + _db(most),
                    one_watt + _db(min(power.peak_w, speaker.peak_watts)), _db(most / average),
                    _db(min(amp)[0] / average), _db(min(box)[0] / average), name)


# ---- limiter -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class LimiterSizing:
    """The safe settings. A ceiling above 0 dBFS means that full scale does not get there at all."""

    dac_v_rms: float
    amp_gain_db: float
    amp_gain_assumed: bool
    full_scale_v_rms: float
    amp_clip_ceiling_dbfs: float
    speaker_ceiling_dbfs: float
    system_ceiling_dbfs: float
    stricter: str
    exact_trim_db: float
    preamp_trim_db: float
    limiter_dbfs: float
    effective_ceiling_dbfs: float
    achievable: bool
    max_speaker_w: float
    max_average_spl_db: float

    def to_dict(self):
        """The settings as plain JSON."""
        return _plain(dataclasses.asdict(self))


def limiter_settings(system_ceiling_dbfs, wanted_trim_db=0.0, wanted_limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """(trim in dB, limiter in dBFS, whether they hold the ceiling). Never louder than what is wanted.

    The trim is always from -24 to 0 dB and the limiter from -12.0 to -0.1 dBFS, whatever is given.
    """
    system = _number(system_ceiling_dbfs, 'system_ceiling_dbfs')
    trim, limiter = _number(wanted_trim_db, 'wanted_trim_db'), _number(wanted_limiter_dbfs, 'wanted_limiter_dbfs')
    ceiling = min(system, limiter)
    exact = min(0.0, trim, system)
    if ceiling < MIN_LIMITER_DBFS:          # out of reach of the limiter, so the trim has to do it
        exact = min(exact, ceiling)
    return (max(MIN_TRIM_DB, _floor(exact)), min(MAX_LIMITER_DBFS, max(MIN_LIMITER_DBFS, _floor(ceiling))),
            exact >= MIN_TRIM_DB - TOLERANCE)


def size_limiter(system):
    """The LimiterSizing of a System: neither clipping nor more than the continuous rating of the speaker."""
    power, speaker, dsp, amplifier = available_power(system), system.speaker, system.dsp, system.amplifier
    full = full_scale_volts(system)
    clip = _volt_db(power.v_rms_peak / full)
    safe = _volt_db(math.sqrt(min(speaker.rms_watts, speaker.peak_watts) * speaker.z_nom_ohm) / full)
    ceiling = min(clip, safe)
    trim, limiter, holds = limiter_settings(ceiling, dsp.preamp_trim_db, dsp.limiter_dbfs)
    effective = min(trim, limiter)
    watts = (full * 10 ** (effective / 20)) ** 2 / speaker.z_nom_ohm
    crest = GENRE_CREST_DB[system.listening.genre]
    return LimiterSizing(
        dsp.dac_v_rms, amplifier.gain_db, amplifier.v_rms_sens is None and amplifier.voltage_gain_db is None, full,
        clip, safe, ceiling, 'amplifier' if clip <= safe else 'speaker', min(0.0, ceiling), trim, limiter, effective,
        holds, watts, level_of_one_watt(system) + _db(min(watts / 10 ** (crest / 10), power.continuous_w)))


# ---- judgement -----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One check with its severity and what to do about it."""

    code: str
    severity: str
    message: str
    remediation: str = ''

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


def check_hard_bounds(dsp):
    """Findings for wanted settings that are refused, or that had to be changed; empty when all are fine."""
    found = []

    def add(code, severity, message, remediation):
        found.append(Finding(code, severity, message, remediation))

    gains = [('dsp.preamp_trim_db', dsp.preamp_trim_db),
             *((f'dsp.eq_gains_db[{index}]', value) for index, value in enumerate(dsp.eq_gains_db))]
    for label, value in gains:
        if value > MAX_GAIN_DB:
            add('POSITIVE_GAIN', 'FAIL', f'{label} is {value:+g} dB. Only cuts are allowed.', 'Use 0 dB or less.')
    if dsp.limiter_dbfs > MAX_LIMITER_DBFS:
        add('LIMITER_TOO_HIGH', 'FAIL', f'dsp.limiter_dbfs is {_exact(dsp.limiter_dbfs)} dBFS, above {MAX_LIMITER_DBFS:g}.',
            f'Use a ceiling from {MIN_LIMITER_DBFS:g} to {MAX_LIMITER_DBFS:g} dBFS.')
    elif dsp.limiter_dbfs < MIN_LIMITER_DBFS:
        add('LIMITER_TOO_LOW', 'WARN', f'dsp.limiter_dbfs is {_exact(dsp.limiter_dbfs)} dBFS, below {MIN_LIMITER_DBFS:g}. '
            f'The limiter is set to {MIN_LIMITER_DBFS:g} dBFS and the trim does the rest.',
            'Lower the level with the trim and not with the limiter.')
    if not 0 <= dsp.delay_ms <= MAX_DELAY_MS:
        add('DELAY_OUT_OF_RANGE', 'FAIL', f'dsp.delay_ms is {_exact(dsp.delay_ms)} ms.',
            f'Use a delay from 0 to {MAX_DELAY_MS:g} ms.')
    if dsp.play_minutes > PLAY_CAP_MIN:
        add('PLAY_CAP_EXCEEDED', 'FAIL', f'dsp.play_minutes is {_exact(dsp.play_minutes)}, above the cap of '
            f'{PLAY_CAP_MIN:g} minutes.', f'Play at most {PLAY_CAP_MIN:g} minutes at a time.')
    return tuple(found)


def _judge_clipping(system, power, wanted):
    text = (f'Peaks need {wanted.required_peak_w:.1f} W and the average {wanted.required_continuous_w:.1f} W; the '
            f'amplifier delivers {power.peak_w:.1f} W peak and {power.continuous_w:.1f} W continuous (limit: '
            f'{power.peak_limited_by}).')
    if wanted.amp_margin_db < -TOLERANCE:
        advice = (f'Lower the target by {-wanted.amp_margin_db:.1f} dB, sit closer, or use more sensitive speakers or '
                  'a stronger amplifier')
        if system.psu is not None:
            advice += ' and power supply'
        return Finding('AMP_CLIPPING_RISK', 'FAIL', text, advice + '.')
    return Finding('AMP_CLIPPING_RISK', 'PASS', text)


def _judge_psu(system, wanted):
    psu, amplifier, speaker = system.psu, system.amplifier, system.speaker
    if psu is None:
        return Finding('PSU_CURRENT_STARVED', 'PASS', 'There is no external DC supply to check.')
    starved = []
    for ohm in dict.fromkeys((speaker.z_min_ohm, speaker.z_nom_ohm)):
        rated = output_volts(amplifier, ohm)[0] ** 2 / ohm
        volts, limit = output_volts(amplifier, ohm, psu)
        if volts ** 2 / ohm < rated * STARVED_RATIO:
            starved.append(f'{volts ** 2 / ohm:.1f} of {rated:.1f} W into {ohm:g} ohm ({limit})')
    label = f'The supply of {psu.psu_volts:g} V and {psu.psu_amps:g} A'
    if not starved:
        return Finding('PSU_CURRENT_STARVED', 'PASS', f'{label} covers the rating of the amplifier.')
    missed = wanted.amp_margin_db < -TOLERANCE
    return Finding('PSU_CURRENT_STARVED', 'FAIL' if missed else 'WARN',
                   f"{label} leaves {' and '.join(starved)}" + (', too little for the target.' if missed else '.'),
                   'Use a supply with more current, or with more voltage where psu_voltage is the limit, but never '
                   'above the maximum supply voltage of the amplifier board.')


def _judge_impedance(system):
    lowest, limit = system.speaker.z_min_ohm, system.amplifier.z_amp_min_ohm
    if lowest < limit * (1 - TOLERANCE):
        return Finding('IMPEDANCE_TOO_LOW', 'FAIL', f'The speaker falls to {lowest:g} ohm and the amplifier is rated '
                       f'for no less than {limit:g} ohm.', 'Use an amplifier that is rated for this load, a speaker '
                       'with a higher minimum impedance, or wire speakers in series. No DSP setting can correct this.')
    return Finding('IMPEDANCE_TOO_LOW', 'PASS',
                   f'The minimum of {lowest:g} ohm is within the {limit:g} ohm rating of the amplifier.')


def _judge_overpower(system, power, sizing):
    speaker, watts = system.speaker, power.uncontrolled_w
    text = (f'Without trim and limiter a speaker can get {watts:.1f} W; it is rated for {speaker.rms_watts:g} W '
            f'continuous and {speaker.peak_watts:g} W peak.')
    if watts <= speaker.rms_watts * (1 + TOLERANCE):
        return Finding('SPEAKER_OVERPOWER_RISK', 'PASS', text)
    return Finding('SPEAKER_OVERPOWER_RISK', 'WARN' if sizing.achievable else 'FAIL', text,
                   f'Use a trim of {sizing.preamp_trim_db:.1f} dB and a limiter at {sizing.limiter_dbfs:.1f} dBFS.'
                   if sizing.achievable else 'Lower the gain of the amplifier or use a smaller one.')


def _judge_tweeter(system, wanted):
    if system.speaker.crossover_type != 'passive':
        return Finding('TWEETER_CLIPPING_HAZARD', 'PASS', 'There is no passive crossover that would lead the harmonics '
                       'of a clipping amplifier to a tweeter.')
    if wanted.amp_margin_db <= -SEVERE_CLIPPING_DB + TOLERANCE:
        return Finding('TWEETER_CLIPPING_HAZARD', 'FAIL', f'The amplifier is {-wanted.amp_margin_db:.1f} dB too weak '
                       'for the target. It would clip hard, and the passive crossover leads the harmonics to the '
                       'tweeter, which can burn.', 'Lower the target, or use a stronger amplifier with a limiter below '
                       'its clipping point.')
    return Finding('TWEETER_CLIPPING_HAZARD', 'PASS', 'The amplifier does not clip hard at the target.')


def _judge_sizing(system, sizing):
    if not sizing.achievable:
        return [Finding('LIMITER_CANNOT_PROTECT', 'FAIL', 'Not even a trim of '
                        f'{MIN_TRIM_DB:g} dB and a limiter at {MIN_LIMITER_DBFS:g} dBFS keep the level down to the '
                        f'needed {min(sizing.system_ceiling_dbfs, system.dsp.limiter_dbfs):.4g} dBFS.',
                        'Turn down the gain of the amplifier, or put an attenuator before it.')]
    return []


def _judge_target(system, wanted, sizing):
    found, target = [], system.listening.target_spl_db
    if wanted.speaker_margin_db < -TOLERANCE:
        found.append(Finding('TARGET_EXCEEDS_SPEAKER', 'FAIL', f'The target needs {wanted.required_continuous_w:.1f} W '
                             f'average and {wanted.required_peak_w:.1f} W peak, more than the speaker is rated for.',
                             f'Lower the target by {-wanted.speaker_margin_db:.1f} dB, or use more or stronger '
                             'speakers.'))
    elif wanted.amp_margin_db >= -TOLERANCE and sizing.max_average_spl_db < target - 1e-6:
        found.append(Finding('TARGET_LIMITED_BY_SETTINGS', 'WARN', f'With the safe settings, clean peaks end at an '
                             f'average of {sizing.max_average_spl_db:.1f} dB SPL, below the target of {target:g}.',
                             'Accept the lower level, or use speakers with a higher rating or sensitivity. If the DAC '
                             'is what limits, use one with a higher output. Do not raise the limiter.'))
    return found


@dataclasses.dataclass(frozen=True)
class HeadroomReport:
    """The answer of ``analyze_headroom``."""

    system: System
    one_watt_spl_db: float
    power: Power
    selected: Headroom
    genres: tuple
    limiter: LimiterSizing
    findings: tuple

    @property
    def status(self):
        """The worst severity: PASS, WARN or FAIL."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def to_dict(self):
        """The report as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_analysis', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status, 'name': self.system.name,
                'inputs': self.system.to_dict(), 'one_watt_spl_db': _tidy(self.one_watt_spl_db),
                'power': self.power.to_dict(), 'selected': self.selected.to_dict(),
                'genres': [item.to_dict() for item in self.genres], 'limiter': self.limiter.to_dict(),
                'findings': [item.to_dict() for item in self.findings], 'safety_note': SAFETY_NOTE}


def analyze_headroom(system):
    """The HeadroomReport of a System. The five diagnostic codes are always there, as PASS when they are clear."""
    power, sizing = available_power(system), size_limiter(system)
    genres = tuple(genre_headroom(system, genre) for genre in GENRE_CREST_DB)
    wanted = next(item for item in genres if item.genre == system.listening.genre)
    findings = (_judge_clipping(system, power, wanted), _judge_psu(system, wanted), _judge_impedance(system),
                _judge_overpower(system, power, sizing), _judge_tweeter(system, wanted), *_judge_sizing(system, sizing),
                *_judge_target(system, wanted, sizing), *check_hard_bounds(system.dsp))
    return HeadroomReport(system, level_of_one_watt(system), power, wanted, genres, sizing, findings)


def limiter_report(system):
    """The settings alone as plain JSON. It fails when no setting is safe, not when only the target is out of reach."""
    sizing = size_limiter(system)
    findings = (_judge_impedance(system), _judge_overpower(system, available_power(system), sizing),
                *_judge_sizing(system, sizing), *check_hard_bounds(system.dsp))
    status = _worst(item.severity for item in findings)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_limiter', 'applied': False, 'live_sound_changed': False,
            'ok': status != 'FAIL', 'status': status, 'name': system.name, 'limiter': sizing.to_dict(),
            'findings': [item.to_dict() for item in findings], 'safety_note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(trim_db, limiter_dbfs, delay_ms=0.0):
    """A stereo configuration as a dict, from the standard input to the standard output, limiter last.

    Every value outside of the hard limits is refused, so nothing else can get into a configuration.
    """
    trim = _number(trim_db, 'trim_db', MIN_TRIM_DB, MAX_GAIN_DB, 'dB')
    ceiling = _number(limiter_dbfs, 'limiter_dbfs', MIN_LIMITER_DBFS, MAX_LIMITER_DBFS, 'dBFS')
    delay = _number(delay_ms, 'delay_ms', 0.0, MAX_DELAY_MS, 'ms')
    filters = {'headroom_trim': {'type': 'Gain', 'parameters': {
        'gain': _floor(trim), 'scale': 'dB', 'inverted': False, 'mute': False}}}
    if delay:
        filters['alignment_delay'] = {'type': 'Delay', 'parameters': {
            'delay': _tidy(delay), 'unit': 'ms', 'subsample': False}}
    filters['headroom_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': _floor(ceiling),
                                                                     'soft_clip': False}}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE,
                    'capture': {'type': 'Stdin', 'channels': CHANNELS, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': CHANNELS, 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(CHANNELS)), 'names': list(filters)}]}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):            # never as 1e-05, which YAML 1.1 reads as text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, list):
        return f"[{', '.join(map(_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_scalar(item)}'


_YAML_HEAD = ('# Amplifier headroom: cut-only trim and limiter. Calculated, not measured, and not applied.',
              '# The devices are neutral pipes: put your own capture and playback devices in their place.',
              '# Keep the limiter as the last filter, and start with the volume down.')


def render_yaml(config):
    """The text of a configuration as ``camilladsp_config`` makes it."""
    return '\n'.join([*_YAML_HEAD, *_yaml_lines(config)]) + '\n'


def emit_camilladsp_yaml(system):
    """The checked CamillaDSP configuration of a System, or UnsafeConfigError if its analysis fails."""
    report = analyze_headroom(system)
    if not report.ok:
        codes = ', '.join(dict.fromkeys(item.code for item in report.findings if item.severity == 'FAIL'))
        raise UnsafeConfigError(f'no configuration is written, because the analysis fails: {codes}')
    config = camilladsp_config(report.limiter.preamp_trim_db, report.limiter.limiter_dbfs, system.dsp.delay_ms)
    if lint_dsp_config(config)['verdict'] != 'pass':
        raise UnsafeConfigError('no configuration is written, because it did not pass the DSP linter')
    return render_yaml(config)


# ---- presets -------------------------------------------------------------------------------------
PRESETS = {
    'crown_xls1502_garage_mains': {
        'description': 'Crown XLS 1502 on a pair of passive 12 inch PA mains, rock at 4 m',
        'amplifier': {'rated_watts_8ohm': 300.0, 'rated_watts_4ohm': 525.0, 'z_amp_min_ohm': 2.0, 'v_rms_sens': 1.4,
                      'topology': 'class_d'},
        'speaker': {'sensitivity_db': 97.0, 'z_nom_ohm': 8.0, 'z_min_ohm': 6.2, 'rms_watts': 350.0,
                    'peak_watts': 1400.0, 'crossover_type': 'passive', 'speaker_count': 2},
        'listening': {'target_spl_db': 98.0, 'listening_distance_m': 4.0, 'genre': 'rock_pop_10db'}},
    'tpa3255_48v_workshop_bookshelf': {
        'description': 'TPA3255 board on a 48 V 10 A brick with 8 ohm bookshelf speakers in a workshop',
        'amplifier': {'rated_watts_8ohm': 110.0, 'rated_watts_4ohm': 205.0, 'z_amp_min_ohm': 3.0,
                      'voltage_gain_db': 21.5, 'topology': 'class_d'},
        'psu': {'psu_volts': 48.0, 'psu_amps': 10.0},
        'speaker': {'sensitivity_db': 87.0, 'sensitivity_ref': '2.83v_1m', 'z_nom_ohm': 8.0, 'z_min_ohm': 6.0,
                    'rms_watts': 120.0, 'peak_watts': 300.0, 'speaker_count': 2},
        'listening': {'target_spl_db': 86.0, 'listening_distance_m': 2.5, 'genre': 'rock_pop_10db'}},
    'tpa3255_24v_starved_4ohm_fail': {
        'description': 'the same board on a 24 V 5 A brick, too weak for 4 ohm speakers and loud electronic music',
        'amplifier': {'rated_watts_8ohm': 110.0, 'rated_watts_4ohm': 205.0, 'z_amp_min_ohm': 3.0,
                      'voltage_gain_db': 21.5, 'topology': 'class_d'},
        'psu': {'psu_volts': 24.0, 'psu_amps': 5.0},
        'speaker': {'sensitivity_db': 86.0, 'sensitivity_ref': '2.83v_1m', 'z_nom_ohm': 4.0, 'z_min_ohm': 3.2,
                    'rms_watts': 150.0, 'peak_watts': 600.0, 'speaker_count': 2},
        'listening': {'target_spl_db': 92.0, 'listening_distance_m': 3.0, 'genre': 'electronic_bass_8db'}},
    'overpowered_amp_small_monitor_limiter': {
        'description': '500 W amplifier on small 80 W monitors, which only trim and limiter keep alive',
        'amplifier': {'rated_watts_8ohm': 500.0, 'rated_watts_4ohm': 800.0, 'z_amp_min_ohm': 2.0, 'v_rms_sens': 1.4,
                      'topology': 'class_d'},
        'speaker': {'sensitivity_db': 88.0, 'z_nom_ohm': 8.0, 'z_min_ohm': 6.0, 'rms_watts': 80.0,
                    'peak_watts': 200.0, 'speaker_count': 2},
        'listening': {'target_spl_db': 85.0, 'listening_distance_m': 1.5, 'genre': 'rock_pop_10db'}},
    'ported_15in_sub_bridged_amp': {
        'description': 'ported 15 inch subwoofer in a corner on a bridged amplifier, bass at 4 m',
        'amplifier': {'rated_watts_8ohm': 1050.0, 'rated_watts_4ohm': 1550.0, 'z_amp_min_ohm': 4.0,
                      'v_rms_sens': 1.4, 'topology': 'bridged'},
        'speaker': {'sensitivity_db': 96.0, 'z_nom_ohm': 8.0, 'z_min_ohm': 5.6, 'rms_watts': 800.0,
                    'peak_watts': 3200.0, 'crossover_type': 'subwoofer', 'speaker_count': 1,
                    'boundary_gain': 'quarter_space_corner'},
        'listening': {'target_spl_db': 108.0, 'listening_distance_m': 4.0, 'genre': 'electronic_bass_8db'}},
    'low_impedance_dip_fail': {
        'description': 'nominal 4 ohm tower that falls to 2.1 ohm, on an amplifier for 4 ohm and more',
        'amplifier': {'rated_watts_8ohm': 100.0, 'rated_watts_4ohm': 180.0, 'z_amp_min_ohm': 4.0,
                      'voltage_gain_db': 29.0, 'topology': 'class_ab'},
        'speaker': {'sensitivity_db': 90.0, 'sensitivity_ref': '2.83v_1m', 'z_nom_ohm': 4.0, 'z_min_ohm': 2.1,
                    'rms_watts': 200.0, 'peak_watts': 500.0, 'speaker_count': 2},
        'listening': {'target_spl_db': 82.0, 'listening_distance_m': 3.0, 'genre': 'jazz_acoustic_14db'}},
    'underpowered_clipping_tweeter_fail': {
        'description': '15 W amplifier driven into clipping on passive speakers at party level',
        'amplifier': {'rated_watts_8ohm': 15.0, 'rated_watts_4ohm': 20.0, 'z_amp_min_ohm': 4.0,
                      'voltage_gain_db': 26.0, 'topology': 'class_ab'},
        'speaker': {'sensitivity_db': 87.0, 'z_nom_ohm': 8.0, 'z_min_ohm': 6.0, 'rms_watts': 100.0,
                    'peak_watts': 400.0, 'speaker_count': 2},
        'listening': {'target_spl_db': 96.0, 'listening_distance_m': 3.0, 'genre': 'rock_pop_10db'}},
    'nearfield_studio_safe': {
        'description': 'active nearfield monitors at 1 m with speech, and plenty of headroom',
        'amplifier': {'rated_watts_8ohm': 70.0, 'rated_watts_4ohm': 120.0, 'z_amp_min_ohm': 4.0,
                      'voltage_gain_db': 26.0, 'topology': 'class_ab'},
        'speaker': {'sensitivity_db': 88.0, 'z_nom_ohm': 8.0, 'z_min_ohm': 6.4, 'rms_watts': 100.0,
                    'peak_watts': 200.0, 'crossover_type': 'active', 'speaker_count': 2},
        'listening': {'target_spl_db': 80.0, 'listening_distance_m': 1.0, 'genre': 'podcast_speech_12db'}},
}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_system(name):
    """The System of a preset."""
    values = copy.deepcopy(PRESETS[_choice(name, 'preset', tuple(PRESETS))])
    del values['description']
    return load_system({'name': name, **values})


# ---- command line --------------------------------------------------------------------------------
def _findings_text(findings):
    lines = ['Checks:']
    for item in findings:
        lines.append(f"  [{item['severity']}] {item['code']}: {item['message']}")
        if item['remediation']:
            lines.append(f"         -> {item['remediation']}")
    return lines


def _settings_text(sizing):
    gain = f"{sizing['amp_gain_db']:.1f} dB gain" + (' (assumed)' if sizing['amp_gain_assumed'] else '')
    return [f"  Full scale         {sizing['dac_v_rms']:g} V DAC, {gain}, asks for {sizing['full_scale_v_rms']:.1f} V "
            'RMS',
            f"  Amplifier clips    {sizing['amp_clip_ceiling_dbfs']:+.2f} dBFS",
            f"  Speaker is safe    {sizing['speaker_ceiling_dbfs']:+.2f} dBFS",
            f"  Preamp trim        {sizing['preamp_trim_db']:.1f} dB (exact {sizing['exact_trim_db']:.2f} dB, limited "
            f"by the {sizing['stricter']})",
            f"  Limiter ceiling    {sizing['limiter_dbfs']:.1f} dBFS",
            f"  With both          at most {sizing['max_speaker_w']:.1f} W per speaker, "
            f"{sizing['max_average_spl_db']:.1f} dB SPL average" + ('' if sizing['achievable'] else '; NOT SAFE')]


def _title(text, report):
    return f"{text}: {report['status']}" + (f" ({report['name']})" if report['name'] else '')


def _analysis_text(report):
    inputs, power, wanted = report['inputs'], report['power'], report['selected']
    speaker, listening = inputs['speaker'], inputs['listening']
    lines = [_title('Amplifier headroom', report),
             f"  Speaker            {speaker['speaker_count']} x {speaker['z_nom_ohm']:g} ohm (minimum "
             f"{speaker['z_min_ohm']:g}), {speaker['rms_watts']:g} W continuous, {speaker['peak_watts']:g} W peak",
             f"  Target             {listening['target_spl_db']:g} dB SPL at {listening['listening_distance_m']:g} m, "
             f"{wanted['genre']}",
             f"  Level of 1 W       {report['one_watt_spl_db']:.1f} dB SPL",
             f"  Amplifier          {power['continuous_w']:.1f} W continuous, {power['peak_w']:.1f} W peak, limited by "
             f"{power['peak_limited_by']}"]
    if power['psu_w_per_channel'] is not None:
        lines.append(f"  Power supply       {power['psu_w_per_channel']:.1f} W per channel, "
                     f"{power['psu_bus_v_rms']:.1f} V RMS, {power['psu_i_rms_max']:.1f} A RMS")
    lines += [f"  Headroom           {wanted['headroom_db']:+.1f} dB, limited by {wanted['limited_by']}",
              '  Genre                   avg W    peak W   max avg  max peak  headroom']
    lines += [f"  {item['genre']:<20} {item['required_continuous_w']:>8.2f} {item['required_peak_w']:>9.1f} "
              f"{item['achievable_continuous_spl_db']:>9.1f} {item['achievable_peak_spl_db']:>9.1f} "
              f"{item['headroom_db']:>+9.1f}" for item in report['genres']]
    return '\n'.join([*lines, 'Safe settings (cut-only, not applied):', *_settings_text(report['limiter']),
                      *_findings_text(report['findings']), report['safety_note']])


def _limiter_text(report):
    return '\n'.join([_title('Safe limiter', report), *_settings_text(report['limiter']),
                      *_findings_text(report['findings']), report['safety_note']])


def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<38} {values['description']}" for name, values in PRESETS.items())])


def _emit(text, name='stdout'):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts.

    A report that is lost for another reason, like a full disk, is an AmpHeadroomError.
    """
    stream = getattr(sys, name)
    if stream is None:                              # as with a closed descriptor
        return
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    text = text.encode(encoding, 'backslashreplace').decode(encoding)       # a name that the terminal cannot show
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if name == 'stdout' and not isinstance(error, BrokenPipeError):
            raise AmpHeadroomError(f"output: {error.strerror or 'cannot be written'}", 'file_unwritable') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", 'stderr')
        raise SystemExit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.amp_headroom_engine', allow_abbrev=False,
        description='Check amplifier headroom and work out a safe limiter and trim. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid input or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, text in (('analyze', 'headroom, risks and safe settings'),
                       ('size-limiter', 'only the trim and the limiter ceiling'),
                       ('emit-yaml', 'the safe settings as a CamillaDSP configuration')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        which = command.add_mutually_exclusive_group(required=True)
        which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        which.add_argument('--input', metavar='FILE', help='JSON file, or - for the standard input')
        if name == 'emit-yaml':
            command.add_argument('--output', metavar='FILE', help='a new file; an existing one is never overwritten')
        else:
            which.add_argument('--all', action='store_true', help='every preset')
            command.add_argument('--json', action='store_true', help='print JSON')
    command = commands.add_parser('presets', help='list the presets', description='list the presets',
                                  allow_abbrev=False)
    command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _system(options):
    return read_system(options.input) if options.input is not None else preset_system(options.preset)


def _run_reports(options):
    analyze = options.command == 'analyze'

    def report_of(system):
        return analyze_headroom(system).to_dict() if analyze else limiter_report(system)

    text_of = _analysis_text if analyze else _limiter_text
    if not options.all:
        report = report_of(_system(options))
        _emit(json.dumps(report, indent=2, allow_nan=False) if options.json else text_of(report))
        return 0 if report['ok'] else 1
    reports = [report_of(preset_system(name)) for name in PRESETS]
    status = _worst(item['status'] for item in reports)
    if options.json:
        _emit(json.dumps({
            'schema_version': SCHEMA_VERSION, 'kind': reports[0]['kind'] + '_set', 'applied': False,
            'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports},
            indent=2, allow_nan=False))
    else:
        _emit('\n\n'.join([*map(text_of, reports), '\n'.join(
            ['Summary:', *(f"  {item['status']}  {item['name']}" for item in reports)])]))
    return 1 if status == 'FAIL' else 0


def _run_yaml(options):
    text = emit_camilladsp_yaml(_system(options))
    if options.output is None:
        _emit(text.rstrip('\n'))
        return 0
    try:
        with open(options.output, 'x', encoding='utf-8') as stream:
            try:
                stream.write(text)
                stream.flush()
            except OSError:                 # half a configuration could lack its limiter
                os.unlink(options.output)
                raise
    except OSError as error:
        raise AmpHeadroomError(f"output: {error.strerror or 'cannot be written'}", 'file_unwritable') from None
    except ValueError:                      # a null byte in the path
        raise AmpHeadroomError('output: not a usable path', 'file_unwritable') from None
    return 0


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail, 2 invalid input."""
    options = None
    try:
        options = _parser().parse_args(argv)
        if options.command == 'presets':
            _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if options.json else _presets_text())
            return 0
        return _run_yaml(options) if options.command == 'emit-yaml' else _run_reports(options)
    except AmpHeadroomError as error:
        if getattr(options, 'json', False):
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        _emit(f'error: {error.message}', 'stderr')
        return 1 if isinstance(error, UnsafeConfigError) else 2


if __name__ == '__main__':
    sys.exit(main())
