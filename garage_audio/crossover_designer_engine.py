"""Active multi-way crossover design, verification and CamillaDSP YAML (standard library only).

``design_crossover`` takes a spec (a dict, see SPEC_KEYS and BAND_KEYS), calculates every filter, pad and delay, sums
the bands of one stereo side as complex numbers, checks the fixed safety limits and has ``dsp_linter`` read the
finished CamillaDSP configuration. ``to_camilladsp_config`` and ``to_yaml`` give that configuration, but only of a
design without a violation.

The coefficients are those of CamillaDSP 4.1: the RBJ cookbook, second-order sections, a0 = 1.

What the sum means: drivers that are flat, on axis, with the sensitivity and the acoustic centre that the spec gives.
0 dB is the level of the least sensitive driver. The same signal is assumed on left and right, which matters for the
mono subwoofer of a 2.1 system. Equalizer cuts are left out of the sum, because they answer to a driver that is not
modelled. It is a starting point for a measurement, never a replacement for one.

Read-only: nothing here plays sound, talks to a device or a network, or applies a setting.
"""
import argparse
import cmath
import copy
from dataclasses import dataclass, field, replace
import itertools
import json
import math
import os
import re
import stat
import sys
from typing import NamedTuple, Optional

from garage_audio.dsp_linter import DspLinterError, lint_dsp_config
from garage_audio.target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
SAMPLE_RATES_HZ = (44100, 48000, 96000)
DEFAULT_SAMPLE_RATE_HZ = 48000
SPEED_OF_SOUND_MPS = 343.0                  # the one CamillaDSP and dsp_linter use

# ---- fixed safety limits: no option changes them
TWEETER_HPF_FLOOR_HZ = 800.0
TWEETER_MIN_ORDER = 2
TWEETER_STEEP_BELOW_HZ, TWEETER_STEEP_ORDER = 2000.0, 4
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE, SUBSONIC_MIN_ORDER = 18.0, 0.7, 2
MAX_GAIN_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)
MAX_PLAY_MINUTES = 240.0

DEFAULT_LIMITER_DBFS = -1.0
DEFAULT_FLATNESS_TOLERANCE_DB = 3.5         # Butterworth bands sum to +3.01 dB at the crossover by design
RIPPLE_NOTE_DB = 1.0
NULL_RATIO = 0.5                            # of the sum in phase: bands more than 120 degrees apart
NULL_FLOOR = 1e-3                           # -60 dB: there the phase means nothing
STOPBAND_TOLERANCE_DB = 0.05
SLOPE_TOLERANCE_DB = 0.5
ROUNDING_HZ = 1e-9                          # 0.7 x the port tuning is not exact in binary

GRID_LOW_HZ, GRID_HIGH_HZ = 20.0, 20000.0
POINTS_PER_OCTAVE = 48
THIRD_OCTAVES_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0,
                    630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0,
                    10000.0, 12500.0, 16000.0, 20000.0)
FLOOR_DB = -300.0                           # for a level of zero, because JSON has no infinity
NULL_TEXT_DB = -100.0

# What can be typed at all. Values inside these but outside the safety limits are violations, not input errors.
CROSSOVER_HZ, SUBSONIC_HZ, PORT_TUNING_HZ = (20.0, 10000.0), (1.0, 500.0), (5.0, 200.0)
SENSITIVITY_DB, OFFSET_MS = (40.0, 140.0), (-1000.0, 1000.0)
OFFSET_MM = tuple(limit * SPEED_OF_SOUND_MPS for limit in OFFSET_MS)
GAIN_INPUT_DB, DELAY_INPUT_MS, LIMITER_INPUT_DBFS = (-150.0, 150.0), (-1000.0, 1000.0), (-150.0, 150.0)
PLAY_INPUT_MINUTES, FLATNESS_INPUT_DB = (-1e6, 1e6), (0.1, 12.0)
EQ_HZ, EQ_Q, MAX_EQ = (10.0, 20000.0), (0.1, 20.0), 16
MAX_NAME, MAX_SPEC_BYTES = 80, 256 * 1024

SAFETY_NOTE = 'Read-only: nothing was applied and no sound was played.'


class CrossoverDesignError(ValueError):
    """The input cannot be used at all (exit status 2)."""

    def __init__(self, message, code='invalid_spec'):
        super().__init__(message)
        self.message, self.code = message, code


class CrossoverSafetyError(ValueError):
    """The design has violations, so no configuration is given (exit status 1)."""

    def __init__(self, violations):
        super().__init__('The design is not safe to emit: ' + ' '.join(violations))
        self.violations = list(violations)


# ---- filters -------------------------------------------------------------------------------------
class Biquad(NamedTuple):
    """The coefficients of one second-order section, normalized to a0 = 1."""
    b0: float
    b1: float
    b2: float
    a0: float
    a1: float
    a2: float


class Section(NamedTuple):
    """One Biquad filter as CamillaDSP takes it."""
    kind: str
    freq_hz: float
    q: float
    gain_db: float = 0.0


class Alignment(NamedTuple):
    family: str
    order: int
    sections: tuple                         # (Q, natural frequency relative to the crossover) of a low-pass


BUTTERWORTH_Q = math.sqrt(0.5)
_Q_LOW, _Q_HIGH = 1 / (2 * math.cos(math.pi / 8)), 1 / (2 * math.cos(3 * math.pi / 8))
# Reverse Bessel polynomials, lowest power first.
BESSEL_POLYNOMIALS = {2: (3.0, 3.0, 1.0), 4: (105.0, 105.0, 45.0, 10.0, 1.0)}


def _polynomial(values, s):
    result = 0.0
    for value in reversed(values):
        result = result * s + value
    return result


def _bessel_corner(order):
    """The angular frequency at which the Bessel low-pass with unit delay is 3.01 dB down."""
    values, low, high = BESSEL_POLYNOMIALS[order], 0.1, 10.0
    for _ in range(100):
        middle = (low + high) / 2
        if abs(_polynomial(values, 1j * middle)) < math.sqrt(2) * values[0]:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _bessel_sections(order):
    values, corner, sections = BESSEL_POLYNOMIALS[order], _bessel_corner(order), []
    slope = [power * value for power, value in enumerate(values)][1:]
    for pole in {2: (-1.5 + 0.87j,), 4: (-2.9 + 0.87j, -2.1 + 2.66j)}[order]:
        for _ in range(50):                 # Newton, from three correct digits
            pole -= _polynomial(values, pole) / _polynomial(slope, pole)
        sections.append((abs(pole) / (-2 * pole.real), abs(pole) / corner))
    return tuple(sections)


ALIGNMENTS = {
    'LR2': Alignment('LinkwitzRiley', 2, ((0.5, 1.0),)),
    'LR4': Alignment('LinkwitzRiley', 4, ((BUTTERWORTH_Q, 1.0),) * 2),
    'LR8': Alignment('LinkwitzRiley', 8, ((_Q_HIGH, 1.0), (_Q_LOW, 1.0)) * 2),
    'BW2': Alignment('Butterworth', 2, ((BUTTERWORTH_Q, 1.0),)),
    'BW4': Alignment('Butterworth', 4, ((_Q_LOW, 1.0), (_Q_HIGH, 1.0))),
    'BS2': Alignment('Bessel', 2, _bessel_sections(2)),
    'BS4': Alignment('Bessel', 4, _bessel_sections(4)),
}


def biquad_coefficients(kind, freq_hz, q, sample_rate_hz, gain_db=0.0):
    """The Biquad of CamillaDSP for Highpass, Lowpass, Peaking, Lowshelf or Highshelf."""
    if not 0 < freq_hz < sample_rate_hz / 2 or not q > 0:
        raise CrossoverDesignError('A filter needs a frequency below half the sample rate and a Q above 0')
    omega = 2 * math.pi * freq_hz / sample_rate_hz
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain_db / 40)
    if kind in ('Highpass', 'Lowpass'):
        sign = 1 if kind == 'Highpass' else -1
        half = (1 + sign * cosine) / 2
        values = half, -2 * sign * half, half, 1 + alpha, -2 * cosine, 1 - alpha
    elif kind == 'Peaking':
        values = (1 + alpha * size, -2 * cosine, 1 - alpha * size, 1 + alpha / size, -2 * cosine, 1 - alpha / size)
    elif kind in ('Lowshelf', 'Highshelf'):
        side = 1 if kind == 'Highshelf' else -1
        up, down, root = size + 1, side * (size - 1), 2 * math.sqrt(size) * alpha
        values = (size * (up + down * cosine + root), -2 * side * size * (size - 1 + side * up * cosine),
                  size * (up + down * cosine - root),
                  up - down * cosine + root, 2 * side * (size - 1 - side * up * cosine), up - down * cosine - root)
    else:
        raise CrossoverDesignError(f'Filter kind {kind!r} is not known')
    b0, b1, b2, a0, a1, a2 = values
    return Biquad(b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0)


def alignment_sections(alignment, kind, freq_hz, sample_rate_hz):
    """The Sections of a Highpass or Lowpass.

    ``freq_hz`` is the point at -3.01 dB (Butterworth, Bessel) or -6.02 dB (Linkwitz-Riley). The natural frequencies of
    Bessel sections are scaled after the prewarping of the bilinear transform, so that this is exact at any rate.
    """
    if kind not in ('Highpass', 'Lowpass'):
        raise CrossoverDesignError('A crossover filter is a Highpass or a Lowpass')
    corner, sections = math.pi * freq_hz / sample_rate_hz, []
    for q, scale in ALIGNMENTS[_alignment(alignment, 'alignment')].sections:
        if scale == 1.0:
            sections.append(Section(kind, freq_hz, q))
        else:
            warped = math.tan(corner) * (scale if kind == 'Lowpass' else 1 / scale)
            sections.append(Section(kind, sample_rate_hz / math.pi * math.atan(warped), q))
    return sections


def cascade(sections, sample_rate_hz):
    """The Biquads of some Sections."""
    return [biquad_coefficients(item.kind, item.freq_hz, item.q, sample_rate_hz, item.gain_db) for item in sections]


def pole_radius(biquad):
    """The larger distance of its two poles from the centre; below 1 is stable."""
    root = cmath.sqrt(biquad.a1 ** 2 - 4 * biquad.a2)
    return max(abs(-biquad.a1 + root), abs(-biquad.a1 - root)) / 2


def cascade_response(biquads, freq_hz, sample_rate_hz):
    """The complex response H(e^jw) of biquads in series."""
    z, result = cmath.exp(-2j * math.pi * freq_hz / sample_rate_hz), 1.0 + 0j
    for b0, b1, b2, a0, a1, a2 in biquads:
        result *= (b0 + z * (b1 + z * b2)) / (a0 + z * (a1 + z * a2))
    return result


def cascade_group_delay_ms(biquads, freq_hz, sample_rate_hz):
    """-d(phase)/d(omega) of biquads in series, from the derivative of each polynomial and not from differences."""
    z, samples = cmath.exp(-2j * math.pi * freq_hz / sample_rate_hz), 0.0
    for b0, b1, b2, a0, a1, a2 in biquads:
        samples += (z * (b1 + 2 * z * b2) / (b0 + z * (b1 + z * b2))).real
        samples -= (z * (a1 + 2 * z * a2) / (a0 + z * (a1 + z * a2))).real
    return samples / sample_rate_hz * 1000


def prototype_attenuation_db(alignment, ratio):
    """The attenuation of the analog filter, in closed form; ``ratio`` is above 1 in the stopband."""
    family, order, _ = ALIGNMENTS[_alignment(alignment, 'alignment')]
    if family == 'Bessel':
        values = BESSEL_POLYNOMIALS[order]
        return _db(abs(_polynomial(values, 1j * ratio * _bessel_corner(order))) / values[0])
    if family == 'LinkwitzRiley':
        return 20 * math.log10(1 + ratio ** order)
    return 10 * math.log10(1 + ratio ** (2 * order))


def stopband(alignment, kind, freq_hz, sample_rate_hz):
    """The attenuation one octave beyond the corner and the slope far from it, against the analog filter.

    The bilinear transform squeezes the frequency axis, so the analog filter is read at the ratio of the tangents: a
    filter near half the sample rate is steeper than on paper, and that is counted.
    """
    biquads = cascade(alignment_sections(alignment, kind, freq_hz, sample_rate_hz), sample_rate_hz)
    corner = math.tan(math.pi * freq_hz / sample_rate_hz)
    octave = freq_hz * 2 if kind == 'Lowpass' else freq_hz / 2
    attenuation = expected = None
    if octave < sample_rate_hz / 2:
        attenuation = -_db(abs(cascade_response(biquads, octave, sample_rate_hz)))
        ratio = math.tan(math.pi * octave / sample_rate_hz) / corner
        expected = prototype_attenuation_db(alignment, ratio if kind == 'Lowpass' else 1 / ratio)

    def level(ratio):                       # at an analog ratio, so the slope is not bent near half the sample rate
        point = math.atan(corner * (ratio if kind == 'Lowpass' else 1 / ratio)) * sample_rate_hz / math.pi
        return _db(abs(cascade_response(biquads, point, sample_rate_hz)))

    slope, nominal = level(32.0) - level(64.0), 6 * ALIGNMENTS[alignment].order
    exact = 20 * math.log10(2) * ALIGNMENTS[alignment].order
    return {'alignment': alignment, 'kind': kind.lower(), 'corner_hz': freq_hz, 'octave_hz': octave,
            'attenuation_db': _tidy(attenuation), 'expected_db': _tidy(expected),
            'slope_db_per_octave': _tidy(slope), 'nominal_db_per_octave': nominal,
            'slope_ok': abs(slope - exact) <= SLOPE_TOLERANCE_DB
            and (attenuation is None or abs(attenuation - expected) <= STOPBAND_TOLERANCE_DB)}


def _db(magnitude):
    return FLOOR_DB if magnitude <= 1e-15 else 20 * math.log10(magnitude)


def _tidy(value, digits=4):
    return None if value is None else round(value, digits) + 0.0  # no -0.0


# ---- topologies ----------------------------------------------------------------------------------
class _Way(NamedTuple):
    """One band of a topology; ``highpass`` and ``lowpass`` are indexes of its crossovers."""
    role: str
    highpass: Optional[int]
    lowpass: Optional[int]
    channels: tuple
    labels: tuple
    sources: tuple                          # the capture channels of each output


class _Topology(NamedTuple):
    ways: tuple                             # from low to high
    reference: str                          # the band whose polarity stays
    speaker_mode: str                       # for dsp_linter
    title: str


_SIDES = ((0,), (1,))
TOPOLOGIES = {
    '2.1': _Topology((_Way('sub', None, 0, (2,), ('Sub',), ((0, 1),)),
                      _Way('mains', 0, None, (0, 1), ('L', 'R'), _SIDES)),
                     'mains', '2.1', 'mains and one mono subwoofer'),
    '2.2': _Topology((_Way('sub', None, 0, (2, 3), ('Sub_L', 'Sub_R'), _SIDES),
                      _Way('mains', 0, None, (0, 1), ('L', 'R'), _SIDES)),
                     'mains', '2.2', 'mains and two subwoofers'),
    '2-way-active': _Topology((_Way('woofer', None, 0, (0, 1), ('Woofer_L', 'Woofer_R'), _SIDES),
                               _Way('tweeter', 0, None, (2, 3), ('Tweeter_L', 'Tweeter_R'), _SIDES)),
                              'woofer', 'biamp', 'bi-amplified woofer and tweeter'),
    '3-way-active': _Topology((_Way('woofer', None, 0, (0, 1), ('Woofer_L', 'Woofer_R'), _SIDES),
                               _Way('mid', 0, 1, (2, 3), ('Mid_L', 'Mid_R'), _SIDES),
                               _Way('tweeter', 1, None, (4, 5), ('Tweeter_L', 'Tweeter_R'), _SIDES)),
                              'woofer', 'biamp', 'tri-amplified woofer, midrange and tweeter'),
}
ENCLOSURES, POLARITIES = ('sealed', 'ported'), ('auto', 'normal', 'inverted')
EQ_KINDS = ('Peaking', 'Lowshelf', 'Highshelf')
SPEC_KEYS = ('name', 'topology', 'sample_rate_hz', 'crossovers_hz', 'alignment', 'bands', 'enclosure', 'port_tuning_hz',
             'subsonic_hpf_hz', 'subsonic_alignment', 'limiter_dbfs', 'play_minutes', 'flatness_tolerance_db', 'strict')
BAND_KEYS = ('sensitivity_db', 'offset_mm', 'offset_ms', 'pad_db', 'delay_ms', 'polarity', 'eq', 'highpass', 'lowpass')


@dataclass(frozen=True)
class Edge:
    """One high-pass or low-pass."""
    freq_hz: float
    alignment: str

    @property
    def order(self):
        return ALIGNMENTS[self.alignment].order


@dataclass(frozen=True)
class Band:
    role: str
    channels: tuple
    labels: tuple
    sources: tuple
    highpass: Optional[Edge]
    lowpass: Optional[Edge]
    subsonic: Optional[Edge]
    sensitivity_db: Optional[float]
    offset_ms: float
    pad_db: float
    delay_ms: float
    polarity: str
    eq: tuple
    inverted: bool = False
    acoustic_gain_db: float = 0.0           # the pad and the sensitivity, relative to the least sensitive driver

    def filters(self, sample_rate_hz):
        """[(name, Edge, kind, Sections)] of the subsonic and crossover filters."""
        return [(f'{self.role}_{name}', edge, kind, alignment_sections(edge.alignment, kind, edge.freq_hz,
                                                                       sample_rate_hz))
                for name, edge, kind in (('subsonic', self.subsonic, 'Highpass'),
                                         ('highpass', self.highpass, 'Highpass'),
                                         ('lowpass', self.lowpass, 'Lowpass')) if edge]

    def biquads(self, sample_rate_hz, eq=True):
        sections = [section for *_, group in self.filters(sample_rate_hz) for section in group]
        return cascade([*(self.eq if eq else ()), *sections], sample_rate_hz)


@dataclass(frozen=True)
class System:
    """A spec with every value checked for its type and worked out."""
    name: str
    topology: str
    sample_rate_hz: int
    crossovers: tuple                       # Edges
    bands: tuple                            # from low to high
    enclosure: Optional[str]
    port_tuning_hz: Optional[float]
    limiter_dbfs: float
    play_minutes: float
    flatness_tolerance_db: float
    strict: bool

    def band(self, role):
        return next((band for band in self.bands if band.role == role), None)

    @property
    def bass(self):
        return self.bands[0]


# ---- input ---------------------------------------------------------------------------------------
def _number(value, label, limits):
    """A finite float inside ``limits``; a bool, NaN, an infinity, a string or None is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise CrossoverDesignError(f'{label} must be a finite number from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0


def _choice(value, label, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise CrossoverDesignError(f"{label} must be one of: {', '.join(allowed)}")
    return value


def _alignment(value, label):
    return _choice(value, label, tuple(ALIGNMENTS))


def _object(value, label, allowed):
    if not isinstance(value, dict):
        raise CrossoverDesignError(f'{label} must be an object')
    unknown = [key for key in value if key not in allowed]
    if unknown:
        raise CrossoverDesignError(f'{label} has an unknown key {str(unknown[0])[:40]!r}; allowed: '
                                   + ', '.join(allowed))
    return value


def _sample_rate(value):
    if type(value) not in (int, float) or value not in SAMPLE_RATES_HZ:
        raise CrossoverDesignError(f"sample_rate_hz must be one of: {', '.join(map(str, SAMPLE_RATES_HZ))}")
    return int(value)


def _several(value, label, count):
    """A list with one value for every crossover; a single value counts for all of them."""
    values = list(value) if isinstance(value, (list, tuple)) else [value] * count
    if len(values) != count:
        raise CrossoverDesignError(f'{label} must have {count} value{"s" if count > 1 else ""} for this topology')
    return values


def _edge(values, key, label, default):
    """The filter of a band: that of the topology, another one, or None if the spec says null."""
    if key not in values:
        return default
    if values[key] is None:
        return None
    value = _object(values[key], label, ('freq_hz', 'alignment'))
    return Edge(_number(value.get('freq_hz'), f'{label}.freq_hz', CROSSOVER_HZ),
                _alignment(value.get('alignment', default.alignment if default else 'LR4'), f'{label}.alignment'))


def _equalizer(value, label):
    if not isinstance(value, (list, tuple)) or len(value) > MAX_EQ:
        raise CrossoverDesignError(f'{label} must be a list of at most {MAX_EQ} filters')
    result = []
    for index, item in enumerate(value):
        where = f'{label}[{index}]'
        _object(item, where, ('type', 'freq_hz', 'q', 'gain_db'))
        result.append(Section(_choice(item.get('type', 'Peaking'), f'{where}.type', EQ_KINDS),
                              _number(item.get('freq_hz'), f'{where}.freq_hz', EQ_HZ),
                              _number(item.get('q'), f'{where}.q', EQ_Q),
                              _number(item.get('gain_db'), f'{where}.gain_db', GAIN_INPUT_DB)))
    return tuple(result)


def match_sensitivities(sensitivities_db):
    """Cut-only pads: 0 dB for the least sensitive driver, and less than 0 for the others."""
    values = {key: _number(value, f'{key}: sensitivity_db', SENSITIVITY_DB) for key, value in sensitivities_db.items()}
    lowest = min(values.values(), default=0.0)
    return {key: round(lowest - value, 6) + 0.0 for key, value in values.items()}


def align_offsets(offsets_ms):
    """Delays of 0 or more in ms: 0 for the driver that is furthest behind. A larger offset is further behind.

    The result can be above the 20 ms that are allowed; ``design_crossover`` then reports a violation.
    """
    values = {key: _number(value, f'{key}: offset_ms', OFFSET_MS) for key, value in offsets_ms.items()}
    deepest = max(values.values(), default=0.0)
    return {key: round(deepest - value, 9) + 0.0 for key, value in values.items()}


def subsonic_floor_hz(port_tuning_hz):
    """The lowest subsonic high-pass that is accepted for a port."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * port_tuning_hz)


def resolve_spec(spec):
    """The System of a spec, without polarity, or CrossoverDesignError. Safety limits are not checked here."""
    _object(spec, 'The spec', SPEC_KEYS)
    topology = _choice(spec.get('topology'), 'topology', tuple(TOPOLOGIES))
    name = spec.get('name', f'{topology} crossover')
    if not isinstance(name, str) or not 0 < len(name) <= MAX_NAME or not name.isprintable():
        raise CrossoverDesignError(f'name must be 1 to {MAX_NAME} printable characters')
    ways, rate = TOPOLOGIES[topology].ways, _sample_rate(spec.get('sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ))
    count = len(ways) - 1
    if 'crossovers_hz' not in spec:
        raise CrossoverDesignError(f'crossovers_hz is missing: {topology} needs {count}')
    corners = [_number(value, 'crossovers_hz', CROSSOVER_HZ)
               for value in _several(spec['crossovers_hz'], 'crossovers_hz', count)]
    if any(low >= high for low, high in itertools.pairwise(corners)):
        raise CrossoverDesignError('crossovers_hz must rise from low to high')
    crossovers = tuple(Edge(corner, _alignment(value, 'alignment')) for corner, value in zip(
        corners, _several(spec.get('alignment', 'LR4'), 'alignment', count)))

    enclosure = None if spec.get('enclosure') is None else _choice(spec['enclosure'], 'enclosure', ENCLOSURES)
    tuning = None if spec.get('port_tuning_hz') is None else _number(spec['port_tuning_hz'], 'port_tuning_hz',
                                                                    PORT_TUNING_HZ)
    if tuning is not None and enclosure != 'ported':
        raise CrossoverDesignError('port_tuning_hz needs the enclosure ported')
    corner, kind = spec.get('subsonic_hpf_hz'), _alignment(spec.get('subsonic_alignment', 'LR4'), 'subsonic_alignment')
    if corner == 'auto':
        if tuning is None:
            raise CrossoverDesignError('subsonic_hpf_hz auto needs a ported enclosure and port_tuning_hz')
        corner = subsonic_floor_hz(tuning)
    subsonic = None if corner is None else Edge(_number(corner, 'subsonic_hpf_hz', SUBSONIC_HZ), kind)

    roles = tuple(way.role for way in ways)
    given = {role: _object(values, f'bands.{role}', BAND_KEYS)
             for role, values in _object(spec.get('bands', {}), 'bands', roles).items()}
    values = {role: given.get(role, {}) for role in roles}
    stated = [role for role in roles if 'sensitivity_db' in values[role]]
    if stated and len(stated) != len(roles):
        raise CrossoverDesignError('sensitivity_db must be given for every band or for none')
    pads = match_sensitivities({role: values[role]['sensitivity_db'] for role in stated})
    offsets = {}
    for role in roles:
        if 'offset_mm' in values[role] and 'offset_ms' in values[role]:
            raise CrossoverDesignError(f'bands.{role}: give offset_mm or offset_ms, not both')
        offsets[role] = (
            _number(values[role]['offset_mm'], f'bands.{role}.offset_mm', OFFSET_MM) / SPEED_OF_SOUND_MPS
            if 'offset_mm' in values[role] else _number(values[role].get('offset_ms', 0.0), f'bands.{role}.offset_ms',
                                                        OFFSET_MS))
    delays, bands = align_offsets(offsets), []
    for way in ways:
        value, label = values[way.role], f'bands.{way.role}'
        pad = _number(value.get('pad_db', pads.get(way.role, 0.0)), f'{label}.pad_db', GAIN_INPUT_DB)
        band = Band(
            role=way.role, channels=way.channels, labels=way.labels, sources=way.sources,
            highpass=_edge(value, 'highpass', f'{label}.highpass',
                           None if way.highpass is None else crossovers[way.highpass]),
            lowpass=_edge(value, 'lowpass', f'{label}.lowpass',
                          None if way.lowpass is None else crossovers[way.lowpass]),
            subsonic=subsonic if way is ways[0] else None,
            sensitivity_db=float(value['sensitivity_db']) if stated else None, offset_ms=offsets[way.role], pad_db=pad,
            delay_ms=_number(value.get('delay_ms', delays[way.role]), f'{label}.delay_ms', DELAY_INPUT_MS),
            polarity=_choice(value.get('polarity', 'auto'), f'{label}.polarity', POLARITIES),
            eq=_equalizer(value.get('eq', ()), f'{label}.eq'),
            acoustic_gain_db=pad - pads.get(way.role, 0.0))
        low = max((edge.freq_hz for edge in (band.highpass, band.subsonic) if edge), default=0.0)
        if band.lowpass and low >= band.lowpass.freq_hz:
            raise CrossoverDesignError(f'{label}: its high-pass must be below its low-pass')
        bands.append(band)
    strict = spec.get('strict', False)
    if type(strict) is not bool:
        raise CrossoverDesignError('strict must be true or false')
    return System(
        name=name, topology=topology, sample_rate_hz=rate, crossovers=crossovers, bands=tuple(bands),
        enclosure=enclosure, port_tuning_hz=tuning, strict=strict,
        limiter_dbfs=_number(spec.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs', LIMITER_INPUT_DBFS),
        play_minutes=_number(spec.get('play_minutes', MAX_PLAY_MINUTES), 'play_minutes', PLAY_INPUT_MINUTES),
        flatness_tolerance_db=_number(spec.get('flatness_tolerance_db', DEFAULT_FLATNESS_TOLERANCE_DB),
                                      'flatness_tolerance_db', FLATNESS_INPUT_DB))


# ---- transfer functions --------------------------------------------------------------------------
def frequency_grid(points_per_octave=POINTS_PER_OCTAVE, extra=()):
    """20 Hz to 20 kHz with equal steps of log frequency, and the frequencies of ``extra``."""
    count = math.ceil(math.log2(GRID_HIGH_HZ / GRID_LOW_HZ) * points_per_octave)
    points = {GRID_LOW_HZ * (GRID_HIGH_HZ / GRID_LOW_HZ) ** (index / count) for index in range(1, count)}
    return sorted(points | {GRID_LOW_HZ, GRID_HIGH_HZ, *extra})


def band_response(system, band, freqs_hz):
    """H_k(f): every filter of the band with its pad, delay and polarity, as the signal leaves the DSP."""
    biquads = band.biquads(system.sample_rate_hz)
    factor = 10 ** (band.pad_db / 20) * (-1 if band.inverted else 1)
    return [factor * cascade_response(biquads, freq, system.sample_rate_hz)
            * cmath.exp(-2j * math.pi * freq * band.delay_ms / 1000) for freq in freqs_hz]


def acoustic_response(system, band, freqs_hz):
    """The band at the listener: H_k without the equalizer, with the sensitivity and the depth of its driver."""
    biquads = band.biquads(system.sample_rate_hz, eq=False)
    factor = 10 ** (band.acoustic_gain_db / 20) * (-1 if band.inverted else 1)
    late = (band.delay_ms + band.offset_ms - min(item.offset_ms for item in system.bands)) / 1000
    return [factor * cascade_response(biquads, freq, system.sample_rate_hz) * cmath.exp(-2j * math.pi * freq * late)
            for freq in freqs_hz]


def summed_response(system, freqs_hz):
    """H_sum(f): the complex sum of the bands of one side at the listener."""
    return [sum(values) for values in zip(*(acoustic_response(system, band, freqs_hz) for band in system.bands))]


def summed_group_delay_ms(system, freq_hz):
    """The group delay of the sum: a central difference of its phase, which needs no unwrapping. None inside a null."""
    step = min(freq_hz * 1e-4, 0.02)        # so small that seconds of delay turn the phase by less than half a circle
    low, middle, high = summed_response(system, (freq_hz - step, freq_hz, freq_hz + step))
    return None if abs(middle) < NULL_FLOOR else -cmath.phase(high / low) / (4 * math.pi * step) * 1000


def passband_low_hz(system):
    """Where the flatness starts: an octave above a subsonic high-pass, which is not meant to be flat."""
    subsonic = system.bass.subsonic
    return max(GRID_LOW_HZ, 2 * subsonic.freq_hz) if subsonic else GRID_LOW_HZ


def flatness(system, points_per_octave=POINTS_PER_OCTAVE):
    """The deviation of the sum from 0 dB in the passband and at every crossover."""
    low = passband_low_hz(system)
    corners = [edge.freq_hz for edge in system.crossovers]
    freqs = [freq for freq in frequency_grid(points_per_octave, (low, *corners)) if freq >= low or freq in corners]
    levels = [_db(abs(value)) for value in summed_response(system, freqs)]
    worst = max(range(len(freqs)), key=lambda index: abs(levels[index]))
    return {'low_hz': _tidy(freqs[0]), 'high_hz': freqs[-1], 'max_db': _tidy(max(levels)), 'min_db': _tidy(min(levels)),
            'ripple_db': _tidy(max(levels) - min(levels)), 'max_deviation_db': _tidy(abs(levels[worst])),
            'worst_hz': _tidy(freqs[worst])}


def _with_polarity(system, inverted):
    return replace(system, bands=tuple(replace(band, inverted=band.role in inverted) for band in system.bands))


def recommend_polarity(system, keep_stated=False):
    """The bands to invert, so that the sum is as flat as it can be; as few as possible, never the reference band.

    With ``keep_stated`` the polarity of a band that the spec states is given, and only the others are chosen.
    """
    stated = {band.role: band.polarity == 'inverted' for band in system.bands
              if keep_stated and band.polarity != 'auto'}
    free = [band.role for band in system.bands
            if band.role not in stated and band.role != TOPOLOGIES[system.topology].reference]
    fixed = tuple(role for role, inverted in stated.items() if inverted)
    options = [fixed + roles for size in range(len(free) + 1) for roles in itertools.combinations(free, size)]
    # Of equal ones, min() takes the first, which has the fewest.
    return min(options, key=lambda roles: round(flatness(_with_polarity(system, roles), 24)['max_deviation_db'], 2))


def apply_polarity(system, recommended):
    """The recommended polarity, or the best one that goes with what the spec states."""
    if any(band.polarity != 'auto' for band in system.bands):
        recommended = recommend_polarity(system, keep_stated=True)
    return _with_polarity(system, recommended)


def analyze_crossover(system, index):
    """How the two bands at one crossover add up, with either polarity."""
    freq, lower, upper = system.crossovers[index].freq_hz, system.bands[index], system.bands[index + 1]
    low, high = (acoustic_response(system, replace(band, inverted=False), (freq,))[0] for band in (lower, upper))
    in_phase, normal, inverted = abs(low) + abs(high), abs(low + high), abs(low - high)
    applied = inverted if lower.inverted != upper.inverted else normal
    other = normal if applied is inverted else inverted
    return {
        'freq_hz': freq, 'alignment': system.crossovers[index].alignment, 'lower': lower.role, 'upper': upper.role,
        'phase_difference_deg': _tidy(math.degrees(cmath.phase(high / low)), 2),
        'normal_sum_db': _tidy(_db(normal)), 'inverted_sum_db': _tidy(_db(inverted)),
        'applied_sum_db': _tidy(_db(applied)), 'system_sum_db': _tidy(_db(abs(summed_response(system, (freq,))[0]))),
        'null_without_inversion': normal < NULL_RATIO * in_phase, 'inversion_applied': lower.inverted != upper.inverted,
        'null_as_applied': applied < NULL_RATIO * in_phase, 'better_with_other_polarity': other > applied * 1.01,
        'group_delay_ms': {band.role: _tidy(band.delay_ms + cascade_group_delay_ms(
            band.biquads(system.sample_rate_hz), freq, system.sample_rate_hz)) for band in (lower, upper)},
        'system_group_delay_ms': _tidy(summed_group_delay_ms(system, freq))}


# ---- safety --------------------------------------------------------------------------------------
class Finding(NamedTuple):
    check: str
    status: str                             # 'warn' or 'fail'
    code: str
    message: str
    advice: str = ''


def _exact(value):
    """A number with enough digits that one just outside a limit does not look like the limit."""
    return f'{value:.10g}'


def check_tweeter_highpass(freq_hz, order, strict=False):
    """The Findings for the high-pass of a tweeter; ``freq_hz`` None means that there is none."""
    advice = f'Give the tweeter an LR4 high-pass at {TWEETER_STEEP_BELOW_HZ:g} Hz or above, or where its maker allows.'
    if freq_hz is None:
        return [Finding('tweeter_highpass', 'fail', 'TWEETER_HPF_MISSING', 'The tweeter has no high-pass.', advice)]
    found = []
    if freq_hz < TWEETER_HPF_FLOOR_HZ:
        found.append(Finding('tweeter_highpass', 'fail', 'TWEETER_HPF_BELOW_FLOOR', f'The tweeter high-pass at '
                             f'{_exact(freq_hz)} Hz is below the floor of {TWEETER_HPF_FLOOR_HZ:g} Hz.', advice))
    if order < TWEETER_MIN_ORDER:
        found.append(Finding('tweeter_highpass', 'fail', 'TWEETER_HPF_ORDER', f'The tweeter high-pass has order '
                             f'{order}; at least {TWEETER_MIN_ORDER} (12 dB/octave) is needed.', advice))
    if freq_hz < TWEETER_STEEP_BELOW_HZ and order < TWEETER_STEEP_ORDER:
        found.append(Finding(
            'tweeter_highpass', 'fail' if strict else 'warn', 'TWEETER_HPF_SHALLOW',
            f'The tweeter high-pass at {_exact(freq_hz)} Hz has only {6 * order} dB/octave; below '
            f'{TWEETER_STEEP_BELOW_HZ:g} Hz, 24 dB/octave or more is recommended.',
            'Use LR4 (24 dB/octave) for a tweeter that is crossed over this low.'))
    return found


def check_subsonic(enclosure, port_tuning_hz, freq_hz, order):
    """The Findings for the subsonic high-pass of the lowest band; ``freq_hz`` None means that there is none."""
    if enclosure is None:
        return [Finding('subsonic_highpass', 'warn', 'ENCLOSURE_UNKNOWN', 'The enclosure of the lowest band is not '
                        'stated, so its subsonic protection was not checked.',
                        'State the enclosure: sealed or ported.')]
    if enclosure != 'ported':
        return []
    if port_tuning_hz is None:
        return [Finding('subsonic_highpass', 'fail', 'PORT_TUNING_UNKNOWN', 'The port tuning is not given, so the '
                        'subsonic high-pass cannot be checked.', 'Give port_tuning_hz.')]
    floor = subsonic_floor_hz(port_tuning_hz)
    # Rounded up, because the value that is advised has to be accepted.
    advice = f'Set subsonic_hpf_hz to {math.ceil(floor * 100 - 1e-6) / 100:g} Hz or above, with LR4 or BW4.'
    if freq_hz is None:
        return [Finding('subsonic_highpass', 'fail', 'SUBSONIC_HPF_MISSING', f'The ported enclosure tuned to '
                        f'{port_tuning_hz:g} Hz has no subsonic high-pass.', advice)]
    found = []
    if freq_hz < floor - ROUNDING_HZ:
        found.append(Finding('subsonic_highpass', 'fail', 'SUBSONIC_HPF_BELOW_FLOOR', f'The subsonic high-pass at '
                             f'{_exact(freq_hz)} Hz is below {_exact(floor)} Hz, the least for a port tuned '
                             f'to {_exact(port_tuning_hz)} Hz.', advice))
    if order < SUBSONIC_MIN_ORDER:
        found.append(Finding('subsonic_highpass', 'fail', 'SUBSONIC_HPF_ORDER', f'The subsonic high-pass has order '
                             f'{order}; at least {SUBSONIC_MIN_ORDER} is needed.', advice))
    return found


def _outside(value, limits):
    return not limits[0] <= value <= limits[1]


def check_safety(system):
    """The Findings for every fixed limit."""
    found = []
    for band in system.bands:
        gains = [('pad', band.pad_db),
                 *((f'{item.kind} filter at {item.freq_hz:g} Hz', item.gain_db) for item in band.eq)]
        found += [Finding('cut_only', 'fail', 'POSITIVE_GAIN', f'{band.role}: the {what} boosts by {_exact(gain)} dB; '
                          'only cuts are allowed.', 'Lower the other bands instead of raising one.')
                  for what, gain in gains if gain > MAX_GAIN_DB]
        if _outside(band.delay_ms, DELAY_MS):
            found.append(Finding('delays', 'fail', 'DELAY_RANGE', f'{band.role}: the delay of {_exact(band.delay_ms)} '
                                 f'ms is outside {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms.',
                                 'Move the drivers closer together, or correct their offsets.'))
    if (tweeter := system.band('tweeter')) is not None:
        edge = tweeter.highpass
        found += check_tweeter_highpass(edge and edge.freq_hz, edge.order if edge else 0, system.strict)
    edge = system.bass.subsonic
    found += check_subsonic(system.enclosure, system.port_tuning_hz, edge and edge.freq_hz, edge.order if edge else 0)
    if _outside(system.limiter_dbfs, LIMITER_DBFS):
        found.append(Finding('limiter', 'fail', 'LIMITER_RANGE', f'The limiter ceiling of '
                             f'{_exact(system.limiter_dbfs)} dBFS is outside {LIMITER_DBFS[0]:g} to '
                             f'{LIMITER_DBFS[1]:g} dBFS.',
                             'Set limiter_dbfs inside it.'))
    if not 0 < system.play_minutes <= MAX_PLAY_MINUTES:
        found.append(Finding('play_cap', 'fail', 'PLAY_CAP', f'The play cap of {_exact(system.play_minutes)} minutes '
                             f'must be above 0 and at most {MAX_PLAY_MINUTES:g}.',
                             f'Set play_minutes to {MAX_PLAY_MINUTES:g} or less.'))
    return found


def check_transfer(system, junctions, flat, edges):
    """The Findings for polarity, flatness and stopbands."""
    found = []
    for item in junctions:
        where = f"{item['lower']} and {item['upper']} at {item['freq_hz']:g} Hz"
        if item['null_as_applied']:
            advice = (f"Change the polarity of the {item['upper'] if item['upper'] != 'mains' else item['lower']}."
                      if item['better_with_other_polarity'] else 'Correct the offsets and delays of these bands.')
            found.append(Finding('polarity', 'fail', 'POLARITY_NULL', f"{where} cancel each other: their sum is "
                                 f"{item['applied_sum_db']:.1f} dB.", advice))
        elif item['better_with_other_polarity'] and any(system.band(item[side]).polarity != 'auto'
                                                        for side in ('lower', 'upper')):
            found.append(Finding('polarity', 'warn', 'POLARITY_OTHER_IS_BETTER', f'{where} add up to more with the '
                                 'other polarity.', 'Leave the polarity on auto.'))
    if flat['max_deviation_db'] > system.flatness_tolerance_db:
        found.append(Finding('flatness', 'fail', 'NOT_FLAT', f"The sum is {flat['max_deviation_db']:.2f} dB from flat "
                             f"at {flat['worst_hz']:.4g} Hz; {system.flatness_tolerance_db:g} dB is allowed.",
                             'Check the polarity, sensitivities and offsets, use LR4, or move the crossovers apart.'))
    elif flat['max_deviation_db'] > RIPPLE_NOTE_DB:
        found.append(Finding('flatness', 'warn', 'RIPPLE', f"The sum is {flat['max_deviation_db']:.2f} dB from flat at "
                             f"{flat['worst_hz']:.4g} Hz.",
                             'Linkwitz-Riley filters sum flat if the crossovers are far apart; Butterworth and Bessel '
                             'ones rise. A subsonic high-pass close by also bends the sum.'))
    found += [Finding('stopband', 'fail', 'SLOPE', f"{item['band']}: the {item['kind']} at {item['corner_hz']:g} Hz "
                      'does not fall as its order says.', 'Use a lower crossover or a higher sample rate.')
              for item in edges if not item['slope_ok']]
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _filter_entries(name, edge, kind, sections):
    """{name: filter}: a BiquadCombo where CamillaDSP has the alignment, and single biquads for Bessel."""
    family = ALIGNMENTS[edge.alignment].family
    if family != 'Bessel':
        return {name: {'type': 'BiquadCombo', 'parameters': {
            'type': family + kind, 'freq': edge.freq_hz, 'order': edge.order}}}
    return {f'{name}_{index}': {'type': 'Biquad', 'parameters': {
        'type': kind, 'freq': section.freq_hz, 'q': section.q}} for index, section in enumerate(sections, 1)}


def _build_config(system):
    """The configuration of any System, also of an unsafe one, which must not leave this module."""
    topology, rate = TOPOLOGIES[system.topology], system.sample_rate_hz
    outputs = sorted((channel, label, sources, band.inverted) for band in system.bands
                     for channel, label, sources in zip(band.channels, band.labels, band.sources))
    filters, stages = {}, ([], [], [])
    for band in sorted(system.bands, key=lambda item: item.channels):
        cuts = {f'{band.role}_pad': {'type': 'Gain', 'parameters': {
            'gain': band.pad_db, 'scale': 'dB', 'inverted': False, 'mute': False}}}
        cuts.update({f'{band.role}_eq_{index}': {'type': 'Biquad', 'parameters': {
            'type': item.kind, 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}
            for index, item in enumerate(band.eq, 1)})
        passes = {}
        for entry in band.filters(rate):
            passes.update(_filter_entries(*entry))
        delay = {f'{band.role}_delay': {'type': 'Delay', 'parameters': {
            'delay': band.delay_ms, 'unit': 'ms', 'subsample': True}}}
        for stage, group in zip(stages, (cuts, passes, delay)):
            filters.update(group)
            if group:
                stage.append({'type': 'Filter', 'channels': list(band.channels), 'names': list(group)})
    filters['safety_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': system.limiter_dbfs, 'soft_clip': False}}
    return {
        'title': system.name, 'description': f'{system.topology}: {topology.title}',
        'devices': {
            'samplerate': rate, 'chunksize': 2048 if rate > 48000 else 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'crossover_routing': {
            'channels': {'in': 2, 'out': len(outputs)}, 'labels': [label for _, label, _, _ in outputs],
            # Two inputs into one output are halved, so that the same signal on both stays at 0 dB.
            'mapping': [{'dest': channel, 'sources': [
                {'channel': source, 'gain': 20 * math.log10(1 / len(sources)) + 0.0, 'scale': 'dB',
                 'inverted': inverted} for source in sources]} for channel, _, sources, inverted in outputs]}},
        'pipeline': [{'type': 'Mixer', 'name': 'crossover_routing'}, *itertools.chain(*stages),
                     {'type': 'Filter', 'channels': [output[0] for output in outputs], 'names': ['safety_limiter']}]}


def lint_design_config(system, config):
    """The report of ``dsp_linter`` with what this design knows about its outputs."""
    tweeter = system.band('tweeter')
    options = {'speaker_mode': TOPOLOGIES[system.topology].speaker_mode, 'sample_rate_hz': system.sample_rate_hz,
               'tweeter_channels': list(tweeter.channels) if tweeter else None}
    if system.enclosure == 'ported':
        options.update(ported_sub_channels=list(system.bass.channels), port_tuning_hz=system.port_tuning_hz)
    return lint_dsp_config(config, **options)


_PLAIN = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')
_RESERVED = frozenset(('true', 'false', 'null', 'yes', 'no', 'on', 'off', 'y', 'n'))  # the last six are of YAML 1.1


def _yaml_scalar(value):
    if value is None or isinstance(value, bool):
        return {None: 'null', True: 'true', False: 'false'}[value]
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CrossoverDesignError('YAML: a number is not finite')
        text = repr(value)                  # YAML 1.1 needs a dot in 1.0e-05
        return text.replace('e', '.0e') if 'e' in text and '.' not in text else text
    if not isinstance(value, str):
        raise CrossoverDesignError(f'YAML: a {type(value).__name__} cannot be written')
    if _PLAIN.fullmatch(value) and value.lower() not in _RESERVED:
        return value
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return '"' + ''.join(char if char.isprintable() else f'\\U{ord(char):08X}' for char in escaped) + '"'


def _yaml_lines(value, indent):
    """The lines of a filled dict, or of a list that holds one."""
    pad = ' ' * indent
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CrossoverDesignError('YAML: a key must be a string')
            if _is_block(item):
                yield f'{pad}{_yaml_scalar(key)}:'
                yield from _yaml_lines(item, indent + 2)
            else:
                yield f'{pad}{_yaml_scalar(key)}: {_yaml_flow(item)}'
    else:
        for item in value:
            if _is_block(item):             # the first line of the item moves up behind the dash
                first, *rest = _yaml_lines(item, indent + 2)
                yield f'{pad}- {first[indent + 2:]}'
                yield from rest
            else:
                yield f'{pad}- {_yaml_flow(item)}'


def _is_block(value):
    return bool(value) and (isinstance(value, dict)
                            or isinstance(value, (list, tuple)) and any(isinstance(item, (dict, list, tuple))
                                                                        for item in value))


def _yaml_flow(value):
    if isinstance(value, dict):
        return '{}'
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(map(_yaml_scalar, value)) + ']'
    return _yaml_scalar(value)


def dump_yaml(value):
    """YAML 1.2 of plain dicts, lists and scalars; PyYAML is not needed."""
    return '\n'.join(_yaml_lines(value, 0) if _is_block(value) else [_yaml_flow(value)]) + '\n'


# ---- design --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Design:
    """A finished design. ``report`` is ready for JSON."""
    system: System
    report: dict
    _config: dict = field(repr=False)

    @property
    def ok(self):
        return self.report['ok']


_CHECKS = {
    'tweeter_highpass': 'Every tweeter has a high-pass at 800 Hz or above.',
    'subsonic_highpass': 'The lowest band needs no more subsonic protection than it has.',
    'cut_only': 'No pad or equalizer filter boosts.', 'delays': 'Every delay is from 0 to 20 ms.',
    'limiter': 'The limiter ceiling is from -12 to -0.1 dBFS.', 'play_cap': 'The play cap is at most 240 minutes.',
    'stability': 'Every pole is inside the unit circle.', 'polarity': 'No crossover cancels.',
    'flatness': 'The bands add up to a flat sum.', 'stopband': 'Every filter falls as steeply as its order says.',
    'dsp_linter': 'dsp_linter passes the CamillaDSP configuration.'}


def _band_report(system, band):
    edges = {name: edge and {'freq_hz': edge.freq_hz, 'alignment': edge.alignment,
                             'slope_db_per_octave': 6 * edge.order}
             for name, edge in (('subsonic', band.subsonic), ('highpass', band.highpass), ('lowpass', band.lowpass))}
    return {'role': band.role, 'channels': list(band.channels), 'labels': list(band.labels), **edges,
            'sensitivity_db': band.sensitivity_db, 'offset_ms': _tidy(band.offset_ms, 6), 'pad_db': band.pad_db,
            'delay_ms': band.delay_ms, 'inverted': band.inverted,
            'biquads': [{'filter': name, **cascade([section], system.sample_rate_hz)[0]._asdict()}
                        for name, sections in ([(f'{band.role}_eq', band.eq)] if band.eq else [])
                        + [(entry[0], entry[3]) for entry in band.filters(system.sample_rate_hz)]
                        for section in sections]}


def _response_table(system):
    freqs = sorted({*THIRD_OCTAVES_HZ, *(edge.freq_hz for edge in system.crossovers)})
    table = {'freq_hz': freqs, 'sum_db': [_tidy(_db(abs(value)), 3) for value in summed_response(system, freqs)],
             'bands': {}}
    for band in system.bands:
        values = band_response(system, band, freqs)
        table['bands'][band.role] = {'magnitude_db': [_tidy(_db(abs(value)), 3) for value in values],
                                     'phase_deg': [_tidy(math.degrees(cmath.phase(value)), 2) for value in values]}
    return table


def design_crossover(spec):
    """The Design of a spec. CrossoverDesignError means that the spec cannot be used; trouble with safety is in the
    report, whose ``verdict`` is then ``fail``."""
    system = resolve_spec(spec)
    recommended = recommend_polarity(system)
    system = apply_polarity(system, recommended)
    flat = flatness(system)
    junctions = [analyze_crossover(system, index) for index in range(len(system.crossovers))]
    edges = [{'band': band.role, **stopband(edge.alignment, kind, edge.freq_hz, system.sample_rate_hz)}
             for band in system.bands for _, edge, kind, _ in band.filters(system.sample_rate_hz)]
    found = check_safety(system)
    radius = max((pole_radius(item) for band in system.bands for item in band.biquads(system.sample_rate_hz)),
                 default=0.0)
    if radius >= 1:
        found.append(Finding('stability', 'fail', 'UNSTABLE', 'A filter has a pole outside the unit circle.',
                             'Use usual values for the filters.'))
    found += check_transfer(system, junctions, flat, edges)
    config = _build_config(system)
    try:
        linter = lint_design_config(system, config)
    except DspLinterError as error:         # fail closed
        linter = {'ok': False, 'verdict': 'fail', 'violations': [error.message], 'warnings': [], 'recommendations': []}
    advice = linter['recommendations'][0] if linter['recommendations'] else ''
    if any(edge and ALIGNMENTS[edge.alignment].family == 'Bessel' for band in system.bands
           for edge in ((band.highpass if band.role == 'tweeter' else None), band.subsonic)):
        advice += (' The sections of a Bessel high-pass lie below its -3 dB point, and the lowest accepted corner '
                   'counts for them: raise it or use LR4.')
    found += [Finding('dsp_linter', status, 'DSP_LINTER', text, advice.strip())
              for status, texts in (('fail', linter['violations']), ('warn', linter['warnings'])) for text in texts]
    checks = []
    for name, message in _CHECKS.items():
        mine = [item for item in found if item.check == name]
        status = 'fail' if any(item.status == 'fail' for item in mine) else 'warn' if mine else 'pass'
        checks.append({'name': name, 'status': status, 'message': ' '.join(item.message for item in mine) or message})
    violations = [item._asdict() for item in found if item.status == 'fail']
    warnings = [item._asdict() for item in found if item.status == 'warn']
    report = {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': not violations,
        'verdict': 'fail' if violations else 'warn' if warnings else 'pass', 'name': system.name,
        'topology': system.topology, 'sample_rate_hz': system.sample_rate_hz, 'strict': system.strict,
        'spec': copy.deepcopy(spec), 'enclosure': system.enclosure, 'port_tuning_hz': system.port_tuning_hz,
        'limiter_dbfs': system.limiter_dbfs, 'play_minutes': system.play_minutes,
        'bands': [_band_report(system, band) for band in system.bands],
        'polarity': {'recommended_inverted': list(recommended),
                     'applied_inverted': [band.role for band in system.bands if band.inverted]},
        'crossovers': junctions, 'flatness': flat, 'stopband': edges, 'max_pole_radius': _tidy(radius, 9),
        'response': _response_table(system), 'checks': checks, 'violations': violations, 'warnings': warnings,
        'recommendations': list(dict.fromkeys(item.advice for item in found if item.advice)), 'dsp_linter': linter,
        'safety_note': SAFETY_NOTE}
    return Design(system, report, config)


def _as_design(design):
    return design if isinstance(design, Design) else design_crossover(design)


def to_camilladsp_config(design):
    """The CamillaDSP 4.1 configuration of a Design or a spec as a dict; CrossoverSafetyError if it has violations."""
    design = _as_design(design)
    if not design.ok:
        raise CrossoverSafetyError([item['message'] for item in design.report['violations']])
    return copy.deepcopy(design._config)


def to_yaml(design):
    """The same as YAML, with what has to be known before it is used."""
    design = _as_design(design)
    config, system = to_camilladsp_config(design), design.system
    notes = [f'CamillaDSP 4.1 crossover, {system.topology}, {system.sample_rate_hz} Hz. Not applied, not measured.',
             'Replace both device placeholders, and check every output with the tweeters disconnected.',
             f'Play cap: {system.play_minutes:g} minutes. CamillaDSP does not enforce it; whatever plays must.',
             *(f"Warning: {item['message']}" for item in design.report['warnings'])]
    return ''.join(f'# {note}\n' for note in notes) + dump_yaml(config)


# ---- presets -------------------------------------------------------------------------------------
# Generic archetypes, not products. A data sheet and a measurement always win over them.
PRESETS = {
    '2.1-bookshelf-ported-sub': ('Bookshelf speakers on a bench and one ported 12-inch subwoofer', {
        'topology': '2.1', 'crossovers_hz': [80], 'alignment': 'LR4', 'enclosure': 'ported', 'port_tuning_hz': 28,
        'subsonic_hpf_hz': 20, 'subsonic_alignment': 'BW4', 'limiter_dbfs': -1.0,
        'bands': {'mains': {'sensitivity_db': 87, 'offset_mm': 0}, 'sub': {'sensitivity_db': 90, 'offset_mm': 350}}}),
    '2.2-studio-dual-sealed-subs': ('Studio mains and a sealed subwoofer on each side', {
        'topology': '2.2', 'crossovers_hz': [90], 'alignment': 'LR4', 'enclosure': 'sealed', 'limiter_dbfs': -1.0,
        'bands': {'mains': {'sensitivity_db': 89, 'offset_mm': 0}, 'sub': {'sensitivity_db': 86, 'offset_mm': 120}}}),
    '2-way-active-monitor': ('Bi-amplified monitor: ported 6.5-inch woofer and 1-inch dome', {
        'topology': '2-way-active', 'crossovers_hz': [2200], 'alignment': 'LR4', 'enclosure': 'ported',
        'port_tuning_hz': 45, 'subsonic_hpf_hz': 32, 'subsonic_alignment': 'BW4', 'limiter_dbfs': -1.0,
        'bands': {'woofer': {'sensitivity_db': 87, 'offset_mm': 28},
                  'tweeter': {'sensitivity_db': 91, 'offset_mm': 0}}}),
    '3-way-active-tower': ('Tri-amplified sealed tower: 10-inch woofer, 5-inch midrange, 1-inch dome', {
        'topology': '3-way-active', 'crossovers_hz': [350, 2800], 'alignment': 'LR4', 'enclosure': 'sealed',
        'limiter_dbfs': -1.0,
        'bands': {'woofer': {'sensitivity_db': 88, 'offset_mm': 45}, 'mid': {'sensitivity_db': 90, 'offset_mm': 22},
                  'tweeter': {'sensitivity_db': 92, 'offset_mm': 0}}}),
    # LR4 at both corners on purpose. An LR8 low-pass at 2000 Hz turns the phase of the midrange at 300 Hz, where the
    # woofer has nothing like it, and the sum then dips by 1.37 dB near 343 Hz with the best polarity.
    '3-way-active-pa': ('Workshop PA: ported 15-inch woofer, 8-inch midrange, compression driver on a horn', {
        'topology': '3-way-active', 'crossovers_hz': [300, 2000], 'alignment': 'LR4', 'enclosure': 'ported',
        'port_tuning_hz': 42, 'subsonic_hpf_hz': 32, 'subsonic_alignment': 'BW4', 'limiter_dbfs': -3.0,
        'bands': {'woofer': {'sensitivity_db': 97, 'offset_mm': 60}, 'mid': {'sensitivity_db': 99, 'offset_mm': 40},
                  'tweeter': {'sensitivity_db': 108, 'offset_mm': 180}}}),
}


def preset_spec(name):
    """A copy of the spec of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise CrossoverDesignError(f"preset must be one of: {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **copy.deepcopy(PRESETS[name][1])}


def list_presets():
    return [{'name': name, 'description': text, 'topology': spec['topology'], 'spec': preset_spec(name)}
            for name, (text, spec) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def _discard(stream):
    """Send what is left in a stream that cannot be written to nowhere, for the flush of the interpreter at its end."""
    try:
        sink = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(sink, stream.fileno())
        finally:
            os.close(sink)
    except (OSError, ValueError, AttributeError):  # a stream without a descriptor
        pass


def _emit(text):
    """Write to the standard output. False if its reader, like head, has stopped: the verdict still counts."""
    if sys.stdout is None:
        return True
    text = text if text.endswith('\n') else text + '\n'
    try:
        try:
            sys.stdout.write(text)
        except UnicodeEncodeError as error:  # a name in an ASCII locale; YAML reads the same escapes
            sys.stdout.write(text.encode(error.encoding, 'backslashreplace').decode(error.encoding))
        sys.stdout.flush()
        return True
    except OSError as error:
        _discard(sys.stdout)
        if not isinstance(error, BrokenPipeError):
            raise CrossoverDesignError('The output cannot be written', 'file_unwritable') from None
        return False


def _complain(text):
    if sys.stderr is None:                  # print() would then use the standard output
        return
    try:
        print(text, file=sys.stderr, flush=True)
    except OSError:
        _discard(sys.stderr)


def _write_file(path, text):
    """Replace a file as a whole: half a configuration could be one without its limiter."""
    path = os.path.realpath(path)
    mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else None
    if mode is not None and (not os.path.isfile(path) or not os.access(path, os.W_OK)):
        with open(path, 'w', encoding='utf-8') as stream:  # a device, or the error that belongs to it
            stream.write(text)
        return
    temporary = f'{path}.{os.getpid()}.tmp'
    with open(temporary, 'x', encoding='utf-8') as stream:
        try:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
            if mode is not None:
                os.chmod(temporary, mode)
            os.replace(temporary, path)
        except BaseException:
            os.unlink(temporary)
            raise


class _Parser(argparse.ArgumentParser):
    def __init__(self, **options):
        super().__init__(allow_abbrev=False, **options)

    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(f"error: {' '.join(message.split())}")
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help())
        else:
            super().print_help(file)


def _finite(text):
    """A finite float; nan, inf, True and digit separators are refused."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or '_' in text:
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text!r}')
    return value


def _subsonic(text):
    return text if text == 'auto' else _finite(text)


def _pair(convert):
    def parse(text):
        role, sign, value = text.partition('=')
        if not sign or not role:
            raise argparse.ArgumentTypeError(f'must be BAND=VALUE, not {text!r}')
        return role, convert(value)
    return parse


_BAND_OPTIONS = {
    'sensitivity': ('sensitivity_db', _finite, 'sensitivity of a driver in dB SPL; give all bands'),
    'offset-mm': ('offset_mm', _finite, 'how far an acoustic centre lies behind the others in mm'),
    'offset-ms': ('offset_ms', _finite, 'the same in ms'), 'pad': ('pad_db', _finite, 'gain of a band, 0 or less'),
    'delay': ('delay_ms', _finite, 'delay of a band, 0 to 20 ms'), 'polarity': ('polarity', str, ', '.join(POLARITIES))}


def _add_design_options(parser):
    base = parser.add_mutually_exclusive_group()
    base.add_argument('--spec', metavar='FILE', help='JSON file with a spec; other options replace its values')
    base.add_argument('--preset', metavar='NAME', help='a built-in spec; other options replace its values')
    add = parser.add_argument
    add('--name', help='title of the design')
    add('--topology', metavar='NAME', help=', '.join(TOPOLOGIES))
    add('--sample-rate', dest='sample_rate_hz', type=_finite, metavar='HZ', help=', '.join(map(str, SAMPLE_RATES_HZ)))
    add('--crossover', dest='crossovers_hz', type=_finite, nargs='+', metavar='HZ', help='one, or two for 3-way-active')
    add('--alignment', nargs='+', metavar='NAME',
        help=f"{', '.join(ALIGNMENTS)}; one for all crossovers or one for each")
    for option, (_, convert, text) in _BAND_OPTIONS.items():
        add('--' + option, action='append', type=_pair(convert), metavar='BAND=VALUE', help=text)
    add('--enclosure', metavar='NAME', help='enclosure of the lowest band: ' + ', '.join(ENCLOSURES))
    add('--port-tuning', dest='port_tuning_hz', type=_finite, metavar='HZ', help='tuning of its port')
    add('--subsonic-hpf', dest='subsonic_hpf_hz', type=_subsonic, metavar='HZ',
        help='its subsonic high-pass, or auto for the lowest that is accepted')
    add('--subsonic-alignment', metavar='NAME', help='default LR4')
    add('--limiter', dest='limiter_dbfs', type=_finite, metavar='DBFS', help='ceiling, -12 to -0.1 (default -1)')
    add('--play-minutes', type=_finite, metavar='N', help='play cap, at most 240 (default)')
    add('--flatness-tolerance', dest='flatness_tolerance_db', type=_finite, metavar='DB',
        help=f'largest deviation of the sum (default {DEFAULT_FLATNESS_TOLERANCE_DB:g})')
    add('--strict', action='store_true', default=None,
        help='a tweeter below 2000 Hz with less than 24 dB/octave fails')
    add('--json', action='store_true', help='print JSON')


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.crossover_designer_engine',
        description='Design and verify active crossovers and write them as CamillaDSP YAML. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 a violation, 2 wrong arguments or a spec that cannot be used.')
    actions = parser.add_subparsers(dest='action', required=True, metavar='COMMAND')
    for name, text in (('design', 'design a crossover and show every value'),
                       ('verify', 'check a crossover against every limit'),
                       ('emit-yaml', 'print the CamillaDSP configuration of a design without violations')):
        command = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.')
        _add_design_options(command)
        if name == 'emit-yaml':
            command.add_argument('--out', metavar='FILE', help='write the YAML to this file, replacing it')
    actions.add_parser('presets', help='list the built-in specs').add_argument('--json', action='store_true',
                                                                               help='print JSON')
    return parser


def _spec_from(options):
    """The spec that the options describe."""
    if options['spec'] is not None:
        try:
            spec = read_json_file(options['spec'], '--spec', MAX_SPEC_BYTES)
        except TargetCurveError as error:
            raise CrossoverDesignError(str(error), error.code) from None
        _object(spec, 'The spec', SPEC_KEYS)
    else:
        spec = {} if options['preset'] is None else preset_spec(options['preset'])
    spec.update({key: options[key] for key in SPEC_KEYS if options.get(key) is not None})
    if options['alignment'] is not None and len(options['alignment']) == 1:
        spec['alignment'] = options['alignment'][0]  # one for all crossovers
    for option, (key, *_) in _BAND_OPTIONS.items():
        for role, value in options[option.replace('-', '_')] or ():
            band = spec.setdefault('bands', {})
            band = band.setdefault(role, {}) if isinstance(band, dict) else None
            if not isinstance(band, dict):
                raise CrossoverDesignError('bands must be an object of objects')
            if key.startswith('offset'):    # one unit replaces the other
                band.pop('offset_mm', None), band.pop('offset_ms', None)
            band[key] = value
    return spec


def _decibels(value, sign=''):
    """Two decimals, and never -0.00. The exact depth of a perfect null is only rounding."""
    if value < NULL_TEXT_DB:
        return f'below {NULL_TEXT_DB:g} dB'
    return f'{round(value, 2) + 0.0:{sign}.2f} dB'


def _edge_text(edge):
    return f"{edge['alignment']} {edge['freq_hz']:g} Hz" if edge else '-'


def format_report(action, report):
    """The text of a report for ``design`` or ``verify``."""
    lines = [f"{report['name']}: {report['topology']} at {report['sample_rate_hz']} Hz"]
    if action == 'design':
        lines.append(f"{'Band':<8} {'Outputs':<8} {'Subsonic':<14} {'High-pass':<14} {'Low-pass':<14} {'Pad dB':>7} "
                     f"{'Delay ms':>9}  Polarity")
        lines += [f"{band['role']:<8} {','.join(map(str, band['channels'])):<8} {_edge_text(band['subsonic']):<14} "
                  f"{_edge_text(band['highpass']):<14} {_edge_text(band['lowpass']):<14} {band['pad_db']:>7.2f} "
                  f"{band['delay_ms']:>9.4f}  {'inverted' if band['inverted'] else 'normal'}"
                  for band in report['bands']]
        lines.append(f"Limiter {report['limiter_dbfs']:g} dBFS, play cap {report['play_minutes']:g} minutes")
    for item in report['crossovers']:
        delay = item['system_group_delay_ms']
        lines.append(f"Crossover {item['freq_hz']:g} Hz, {item['lower']} and {item['upper']}: "
                     f"{_decibels(item['normal_sum_db'])} normal, {_decibels(item['inverted_sum_db'])} inverted, "
                     f"{_decibels(item['applied_sum_db'])} as designed"
                     + ('' if delay is None else f'; group delay {delay:.3f} ms'))
    flat = report['flatness']
    lines.append(f"Sum from {flat['low_hz']:g} Hz to {flat['high_hz']:g} Hz: {_decibels(flat['min_db'], '+')} to "
                 f"{_decibels(flat['max_db'], '+')}, ripple {flat['ripple_db']:.2f} dB")
    lines += [f"Stopband {item['band']} {item['kind']}: {item['attenuation_db']:.1f} dB at {item['octave_hz']:g} Hz, "
              f"{item['nominal_db_per_octave']} dB/octave" for item in report['stopband']
              if item['attenuation_db'] is not None]
    lines.append(f"Verdict: {report['verdict'].upper()}")
    lines += [f"  {item['status']:<5} {item['name']}: {item['message']}" for item in report['checks']]
    lines.append(f"dsp_linter: {report['dsp_linter']['verdict'].upper()}")
    if report['recommendations']:
        lines += ['Recommended:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _run(options):
    """The exit status of one command."""
    action, as_json = options['action'], options['json']
    if action == 'presets':
        presets = list_presets()
        _emit(_json({'schema_version': SCHEMA_VERSION, 'presets': presets}) if as_json else '\n'.join(
            f"{item['name']:<28} {item['topology']:<13} {item['description']}" for item in presets))
        return 0
    design = design_crossover(_spec_from(options))
    if action != 'emit-yaml':
        _emit(_json(design.report) if as_json else format_report(action, design.report))
        return 0 if design.ok else 1
    text = to_yaml(design) if design.ok else None
    if text is not None and options['out'] is not None:
        try:
            _write_file(options['out'], text)
        except (OSError, ValueError) as error:
            raise CrossoverDesignError(f"--out: {getattr(error, 'strerror', None) or 'cannot be written'}",
                                       'file_unwritable') from None
    if as_json:
        summary = {key: value for key, value in design.report.items() if key not in ('dsp_linter', 'response')}
        _emit(_json({'schema_version': SCHEMA_VERSION, 'ok': design.ok, 'yaml': text,
                     'config': to_camilladsp_config(design) if design.ok else None,
                     'linter_report': design.report['dsp_linter'], 'design_summary': summary}))
    elif text is None:
        _complain('\n'.join(['refused: the design has violations, so no YAML was written',
                             *(f"  {item['code']}: {item['message']}" for item in design.report['violations'])]))
    elif options['out'] is None:
        _emit(text)
    return 0 if design.ok else 1


def main(argv=None):
    """Run one command: 0 is pass or warn, 1 a violation, 2 an input that cannot be used."""
    try:
        options = vars(_parser().parse_args(argv))
    except SystemExit as stop:              # argparse: 0 after --help, 2 after an error
        return stop.code or 0
    except CrossoverDesignError as error:   # --help on a full disk
        _complain(f'error: {error.message}')
        return 2
    try:
        return _run(options)
    except CrossoverDesignError as error:
        try:
            read = not options['json'] or _emit(_json({'schema_version': SCHEMA_VERSION, 'ok': False, 'error': {
                'code': error.code, 'message': error.message}}))
        except CrossoverDesignError:        # the output is what failed
            read = True
        if read:
            _complain(f'error: {error.message}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
