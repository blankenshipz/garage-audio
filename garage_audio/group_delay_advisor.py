"""Group delay of a subwoofer branch, its audibility, and its arrival against the main speakers (stdlib only).

``audit_group_delay(...)`` judges one subwoofer and main crossover. It takes the fields of ``GroupDelaySetup`` and an
optional ``preset``, and returns a frozen ``GroupDelayReport``; ``to_dict()`` is plain JSON. The parts are also there
on their own: ``lowpass_biquad``, ``highpass_biquad``, ``peaking_biquad``, ``crossover_biquads``, ``biquad_h``,
``biquad_response``, ``cascade_response``, ``sealed_response``, ``ported_response``, ``audibility_threshold_ms``,
``assert_cut_only``, ``alignment_delays_ms``, ``recommended_subsonic_hz`` and ``list_presets``.

Every invalid value raises ``GroupDelayAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers. ``enclosure_type`` and ``enclosure_hz`` are required.

Electronic filters:

* They are the digital biquads (b0, b1, b2, a0, a1, a2) of the Audio EQ Cookbook, bilinear and with a0 = 1, as
  CamillaDSP runs them. Linkwitz-Riley is a Butterworth of half the order, twice. The sections of a Bessel are
  shifted so that the whole filter is at -3 dB exactly at the corner; Linkwitz-Riley is at -6 dB there.
* With w = exp(-j * 2 pi f / fs) and H = N(w) / D(w), the group delay in samples is Re(w N'/N) - Re(w D'/D). This is
  -d(phase)/d(omega) itself and no difference of phases, so nothing is unwrapped and the delays of a cascade add up.

Enclosures, as analog high-passes because the box is no digital filter:

* Sealed: s^2 / (s^2 + s/Qtc + 1) with s = j f / fc.
* Ported, after Small: s^4 / (s^4 + a1 s^3 + a2 s^2 + a3 s + 1) with s = j f / sqrt(fs fb), h = fb / fs,
  a1 = sqrt(h) / QL + 1 / (sqrt(h) Qts), a3 = 1 / (sqrt(h) QL) + sqrt(h) / Qts and
  a2 = h + (1 + alpha) / h + 1 / (QL Qts). The compliance ratio alpha is taken as sqrt(2), that of the lossless B4
  alignment (h = 1, Qts = 0.383), as in phase_advisor.

Judgements, all limits inclusive on the better side:

* Audibility: the largest ratio of group delay to threshold from 20 to 250 Hz. Above 1 warns, above 1.5 fails. The
  delay is that of crossover low-pass, subsonic high-pass, notches and box, without the alignment delay, which moves
  everything alike and rings nowhere.
* The threshold is a rule-of-thumb curve in the tradition of Blauert and Laws (1978), Flanagan and Neumann. Those tests
  were done mostly above 500 Hz; the values for the bass are extrapolated, about 1 cycle of the tone.
* Crossover: arrival of the subwoofer minus that of the mains at the crossover frequency, with the alignment delays.
  More than 1/4 period warns and more than 1/2 period fails. These limits are a convention of this advisor.
* Notches: Q of 8 and above warns. A cut never adds delay at its centre, where its group delay is negative, but beside
  it. If it matches a room mode, it takes away the ringing of that mode; if it misses, only its own ringing is left.
* Ported boxes need a subsonic high-pass: none, or one below 0.55 * fb, fails. Above 0.95 * fb warns, as its delay is
  stacked onto that of the port. 0.75 * fb is recommended.
* Notches may only cut, the limiter is from -12.0 to -0.1 dBFS, the play cap is at most 240 min and delays are never
  negative. Everything else is refused.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are
taken as stated.
"""
from __future__ import annotations

import argparse
import cmath
import copy
import dataclasses
import json
import math
import os
import sys
from typing import Optional

SCHEMA_VERSION = 1

GRID_HZ = (20.0, 250.0)
GRID_STEPS_PER_OCTAVE = 6
SCAN_STEPS_PER_OCTAVE = 96                  # only to find the peaks that lie between the points of the grid
REFERENCE_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0)
# Threshold in ms at the reference frequencies.
THRESHOLD_MS = (50.0, 45.0, 32.0, 25.0, 20.0, 16.0, 12.0, 10.0, 8.0, 6.0, 4.0, 4.0)

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'sample_rate_hz': (8000.0, 384000.0, 'Hz'), 'crossover_hz': (30.0, 250.0, 'Hz'),
    'subsonic_hz': (5.0, 120.0, 'Hz'), 'enclosure_hz': (10.0, 150.0, 'Hz'), 'qtc': (0.3, 2.0, ''),
    'ql': (1.0, 100.0, ''), 'fs_hz': (10.0, 150.0, 'Hz'), 'qts': (0.1, 1.5, ''),
    # The delays that the runtime takes, audio_config.ALIGNMENT_LIMITS['delay_ms'].
    'sub_delay_ms': (0.0, 20.0, 'ms'), 'main_delay_ms': (0.0, 20.0, 'ms'),
    'main_fc_hz': (20.0, 250.0, 'Hz'), 'main_qtc': (0.3, 2.0, ''), 'limiter_dbfs': (-12.0, -0.1, 'dBFS')}
PEQ_LIMITS = {'freq_hz': (20.0, 250.0, 'Hz'), 'q': (0.3, 20.0, ''), 'gain_db': (-24.0, 0.0, 'dB')}
# For the calculations on their own, which are not bound to the subwoofer range.
MATH_LIMITS = {'freq_hz': (0.1, 192000.0, 'Hz'), 'q': (0.1, 100.0, ''), 'gain_db': (-60.0, 0.0, 'dB')}
PLAY_CAP_MIN = 240.0
MAX_PEQ_NOTCHES = 16

# (scale, Q) of the sections of each filter. A low-pass section is at scale * corner, a high-pass one at corner / scale.
_BW2 = ((1.0, math.sqrt(0.5)),)
_BW4 = ((1.0, 0.5 / math.cos(math.pi / 8)), (1.0, 0.5 / math.sin(math.pi / 8)))
SECTIONS = {
    'LR2': ((1.0, 0.5),), 'LR4': _BW2 * 2, 'LR8': _BW4 * 2, 'BW2': _BW2, 'BW4': _BW4,
    'BS2': ((1.2720196495140688, 0.5773502691896258),),
    'BS4': ((1.430171559993991, 0.5219345816689802), (1.603357516216973, 0.8055382818416658)), 'none': ()}
CROSSOVER_TOPOLOGIES = tuple(SECTIONS)
SUBSONIC_TOPOLOGIES = ('none', 'BW2', 'BW4', 'LR4')
ENCLOSURES = ('sealed', 'ported')
KINDS = ('lowpass', 'highpass')
BUTTERWORTH_Q = 0.707
PORTED_COMPLIANCE_RATIO = math.sqrt(2)

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
WARN_RATIO, FAIL_RATIO = 1.0, 1.5
WARN_MISMATCH_CYCLES, FAIL_MISMATCH_CYCLES = 0.25, 0.5
NARROW_Q, WIDER_Q = 8.0, 6.0
MIN_SUBSONIC_RATIO, SAFE_SUBSONIC_RATIO, MAX_SUBSONIC_RATIO = 0.55, 0.75, 0.95
MIN_IMPROVEMENT = 0.01                      # of the ratio, for a change to be worth recommending

STAGES = ('crossover_lpf', 'subsonic_hpf', 'peq_notches', 'acoustic_enclosure')

PRESETS = {
    'sealed-tight-lr4-pass': {
        'description': 'sealed 12 inch subwoofer with an LR4 crossover at 80 Hz and sealed mains',
        'crossover_topology': 'LR4', 'crossover_hz': 80.0, 'enclosure_type': 'sealed', 'enclosure_hz': 42.0,
        'qtc': 0.707, 'main_fc_hz': 55.0, 'main_qtc': 0.707},
    'sealed-bessel-reference-pass': {
        'description': 'sealed low-Q subwoofer with a Bessel crossover, the shortest delay here',
        'crossover_topology': 'BS4', 'crossover_hz': 90.0, 'enclosure_type': 'sealed', 'enclosure_hz': 38.0,
        'qtc': 0.577, 'main_fc_hz': 50.0, 'main_qtc': 0.6},
    'ported-balanced-lr4-pass': {
        'description': 'ported subwoofer tuned to 32 Hz with a safe subsonic high-pass and delayed mains',
        'crossover_topology': 'LR4', 'crossover_hz': 90.0, 'subsonic_topology': 'BW2', 'subsonic_hz': 22.0,
        'enclosure_type': 'ported', 'enclosure_hz': 32.0, 'main_fc_hz': 55.0, 'main_qtc': 0.707,
        'main_delay_ms': 2.0},
    'ported-narrow-notch-warn': {
        'description': 'ported subwoofer with a very narrow cut on a 45 Hz room mode',
        'crossover_topology': 'LR4', 'crossover_hz': 90.0, 'subsonic_topology': 'BW2', 'subsonic_hz': 22.0,
        'enclosure_type': 'ported', 'enclosure_hz': 32.0, 'main_fc_hz': 55.0, 'main_qtc': 0.707,
        'main_delay_ms': 2.0, 'peq_notches': ({'freq_hz': 45.0, 'q': 10.0, 'gain_db': -6.0},)},
    'ported-stacked-subsonic-warn': {
        'description': 'ported subwoofer with the subsonic high-pass right on the port tuning',
        'crossover_topology': 'LR4', 'crossover_hz': 90.0, 'subsonic_topology': 'BW4', 'subsonic_hz': 31.0,
        'enclosure_type': 'ported', 'enclosure_hz': 32.0, 'main_fc_hz': 55.0, 'main_qtc': 0.707,
        'main_delay_ms': 2.0},
    'garage-pa-crossover-mismatch-warn': {
        'description': 'garage PA with the subwoofer delayed although it is late already',
        'crossover_topology': 'LR4', 'crossover_hz': 100.0, 'enclosure_type': 'sealed', 'enclosure_hz': 45.0,
        'qtc': 0.707, 'sub_delay_ms': 2.5},
    'ported-lr8-ringing-fail': {
        'description': 'ported subwoofer with an LR8 crossover at 65 Hz and a steep subsonic high-pass',
        'crossover_topology': 'LR8', 'crossover_hz': 65.0, 'subsonic_topology': 'BW4', 'subsonic_hz': 25.0,
        'enclosure_type': 'ported', 'enclosure_hz': 32.0, 'main_fc_hz': 50.0, 'main_qtc': 0.707,
        'main_delay_ms': 4.0},
    'ported-missing-subsonic-fail': {
        'description': 'ported subwoofer without any subsonic high-pass',
        'crossover_topology': 'LR4', 'crossover_hz': 90.0, 'enclosure_type': 'ported', 'enclosure_hz': 32.0,
        'main_fc_hz': 55.0, 'main_qtc': 0.707},
    'one-note-bass-fail': {
        'description': 'LR8, a subsonic high-pass on the tuning and narrow cuts, all stacked on an underdamped port',
        'crossover_topology': 'LR8', 'crossover_hz': 70.0, 'subsonic_topology': 'LR4', 'subsonic_hz': 38.0,
        'enclosure_type': 'ported', 'enclosure_hz': 38.0, 'ql': 15.0, 'qts': 0.6,
        'peq_notches': ({'freq_hz': 34.0, 'q': 12.0, 'gain_db': -9.0},
                        {'freq_hz': 52.0, 'q': 10.0, 'gain_db': -8.0})},
}

ASSUMPTIONS = (
    'The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies, and '
    'music in a room hides more than single clicks do.',
    'The box is an ideal high-pass. The room, the port at high level and the inductance of the driver are left out.',
    'The ported box has a compliance ratio of 1.414.',
    'The delay of a room mode is not included. A cut that matches a mode takes that ringing away.',
    'Latency that is the same for all channels is left out.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn '
               'the volume down before you change a filter or a delay, and measure the sum at the crossover '
               'afterwards.')


class GroupDelayAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a GroupDelayAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, limits=LIMITS):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = limits[name]
    if not _is_finite(value) or not low <= value <= high:
        raise GroupDelayAdvisorError(
            f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _play_cap(value):
    if not _is_finite(value) or not 0 < value <= PLAY_CAP_MIN:
        raise GroupDelayAdvisorError(f'play_cap_min: must be a finite number above 0 and up to {PLAY_CAP_MIN:g} min')
    return float(value)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise GroupDelayAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _frequency(freq_hz, sample_rate_hz):
    """Both as checked floats, the frequency below half the sample rate."""
    freq, rate = _number(freq_hz, 'freq_hz', MATH_LIMITS), _number(sample_rate_hz, 'sample_rate_hz')
    if freq >= rate / 2:
        raise GroupDelayAdvisorError(f'freq_hz: must be below half the sample rate, {rate / 2:g} Hz')
    return freq, rate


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


def _one(value):
    """A text with one decimal, never -0.0."""
    return f'{_tidy(value, 1):.1f}'


def _up(value):
    """Two decimals, rounded up: a ratio of 1.004 must not be printed as the 1.00 that it exceeds."""
    return f'{math.ceil(_tidy(value * 100, 4)) / 100 + 0.0:.2f}'


# ---- biquads -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Response:
    """Magnitude, continuous phase and group delay at one frequency. Responses in a row are added."""

    freq_hz: float
    magnitude_db: float
    phase_rad: float
    group_delay_ms: float

    def __add__(self, other):
        if not isinstance(other, Response) or other.freq_hz != self.freq_hz:
            return NotImplemented
        return Response(self.freq_hz, self.magnitude_db + other.magnitude_db, self.phase_rad + other.phase_rad,
                        self.group_delay_ms + other.group_delay_ms)

    @property
    def phase_deg(self):
        """The continuous phase in degrees."""
        return math.degrees(self.phase_rad)

    @property
    def wrapped_phase_deg(self):
        """The phase from -180 to 180 degrees."""
        return math.remainder(self.phase_deg, 360.0)

    @property
    def group_delay_cycles(self):
        """The group delay in periods of this frequency."""
        return self.group_delay_ms * self.freq_hz / 1000

    def to_dict(self):
        """The response as plain JSON."""
        return _plain({**dataclasses.asdict(self), 'phase_deg': self.phase_deg,
                       'wrapped_phase_deg': self.wrapped_phase_deg, 'group_delay_cycles': self.group_delay_cycles})


def _designed(numerator, denominator):
    scale = denominator[0]
    return tuple(value / scale for value in (*numerator, *denominator))


def _design_values(freq_hz, q, sample_rate_hz):
    freq, rate = _frequency(freq_hz, sample_rate_hz)
    angle = 2 * math.pi * freq / rate
    return angle, math.sin(angle) / (2 * _number(q, 'q', MATH_LIMITS))


def lowpass_biquad(freq_hz, q, sample_rate_hz=48000.0):
    """(b0, b1, b2, a0, a1, a2) of a second-order low-pass, with a0 = 1."""
    angle, alpha = _design_values(freq_hz, q, sample_rate_hz)
    gain = math.sin(angle / 2) ** 2         # (1 - cos) / 2 without its rounding error
    return _designed((gain, 2 * gain, gain), (1 + alpha, -2 * math.cos(angle), 1 - alpha))


def highpass_biquad(freq_hz, q, sample_rate_hz=48000.0):
    """(b0, b1, b2, a0, a1, a2) of a second-order high-pass, with a0 = 1."""
    angle, alpha = _design_values(freq_hz, q, sample_rate_hz)
    gain = math.cos(angle / 2) ** 2
    return _designed((gain, -2 * gain, gain), (1 + alpha, -2 * math.cos(angle), 1 - alpha))


def peaking_biquad(freq_hz, q, gain_db, sample_rate_hz=48000.0):
    """(b0, b1, b2, a0, a1, a2) of a peaking cut, with a0 = 1. A gain above 0 dB is refused."""
    angle, alpha = _design_values(freq_hz, q, sample_rate_hz)
    size, middle = 10 ** (_number(gain_db, 'gain_db', MATH_LIMITS) / 40), -2 * math.cos(angle)
    return _designed((1 + alpha * size, middle, 1 - alpha * size), (1 + alpha / size, middle, 1 - alpha / size))


def crossover_biquads(topology, kind, freq_hz, sample_rate_hz=48000.0):
    """The biquads of a ``lowpass`` or ``highpass`` of the given topology; none for ``none``."""
    sections = SECTIONS[_choice(topology, 'topology', CROSSOVER_TOPOLOGIES)]
    low = _choice(kind, 'kind', KINDS) == 'lowpass'
    freq, rate = _frequency(freq_hz, sample_rate_hz)
    build, warped = lowpass_biquad if low else highpass_biquad, math.tan(math.pi * freq / rate)
    # The sections are shifted before the bilinear transform, so that the corner of the whole filter stays exact.
    return tuple(build(rate / math.pi * math.atan(warped * scale if low else warped / scale), q, rate)
                 for scale, q in sections)


def _coefficients(values):
    if (type(values) not in (list, tuple) or len(values) != 6 or not all(map(_is_finite, values))
            or values[3] == 0):
        raise GroupDelayAdvisorError('coefficients: must be 6 finite numbers b0, b1, b2, a0, a1, a2 with a0 not 0')
    return [value / values[3] for value in values]


def _polynomial(coefficients, x):
    """The polynomial, lowest power first, and its derivative at ``x``."""
    value = slope = 0j
    for coefficient in reversed(coefficients):
        slope = slope * x + value
        value = value * x + coefficient
    return value, slope


def biquad_h(coefficients, freq_hz, sample_rate_hz=48000.0):
    """The complex response H of one biquad."""
    values = _coefficients(coefficients)
    freq, rate = _frequency(freq_hz, sample_rate_hz)
    delay = cmath.exp(-2j * math.pi * freq / rate)
    below = _polynomial(values[3:], delay)[0]
    if below == 0:
        raise GroupDelayAdvisorError('freq_hz: is on a pole of this biquad')
    return _polynomial(values[:3], delay)[0] / below


def biquad_response(coefficients, freq_hz, sample_rate_hz=48000.0):
    """The Response of one biquad with its exact group delay.

    The phase is continuous for all filters that are designed here: their poles and zeros are on or inside the unit
    circle, so that neither the numerator nor the denominator ever passes 180 degrees.
    """
    values = _coefficients(coefficients)
    freq, rate = _frequency(freq_hz, sample_rate_hz)
    delay = cmath.exp(-2j * math.pi * freq / rate)
    (above, above_slope), (below, below_slope) = (_polynomial(part, delay) for part in (values[:3], values[3:]))
    if above == 0 or below == 0:
        raise GroupDelayAdvisorError('freq_hz: is on a zero or a pole of this biquad')
    samples = (delay * above_slope / above).real - (delay * below_slope / below).real
    return Response(freq, 20 * math.log10(abs(above) / abs(below)), cmath.phase(above) - cmath.phase(below),
                    1000 * samples / rate)


def cascade_response(biquads, freq_hz, sample_rate_hz=48000.0):
    """The Response of biquads in a row. Without any it is 0 dB, 0 degrees and 0 ms."""
    if type(biquads) not in (list, tuple):
        raise GroupDelayAdvisorError('biquads: must be a list')
    return sum((biquad_response(item, freq_hz, sample_rate_hz) for item in biquads),
               Response(_frequency(freq_hz, sample_rate_hz)[0], 0.0, 0.0, 0.0))


# ---- enclosures ----------------------------------------------------------------------------------
def _acoustic_highpass(denominator, corner, freq):
    """The Response of s^n over a polynomial of degree n (2 or 4), lowest power first, at s = j freq / corner."""
    order, s = len(denominator) - 1, 1j * freq / corner
    value, slope = _polynomial(denominator, s)
    phase = cmath.phase(value) % (2 * math.pi)      # of the denominator: from 0 up to 180 or 360 degrees
    return Response(freq, 20 * math.log10(abs(s) ** order / abs(value)), order * math.pi / 2 - phase,
                    1000 * (slope / value).real / (2 * math.pi * corner))


def sealed_response(freq_hz, fc_hz, qtc=BUTTERWORTH_Q):
    """The Response of a sealed box with the resonance ``fc_hz`` and the total Q ``qtc``."""
    freq = _number(freq_hz, 'freq_hz', MATH_LIMITS)
    corner = _number(fc_hz, 'fc_hz', {'fc_hz': LIMITS['enclosure_hz'][:1] + LIMITS['main_fc_hz'][1:]})
    return _acoustic_highpass((1.0, 1 / _number(qtc, 'qtc'), 1.0), corner, freq)


def ported_response(freq_hz, fb_hz, fs_hz=None, ql=7.0, qts=0.38):
    """The Response of a vented box tuned to ``fb_hz``, for a driver with ``fs_hz`` (default ``fb_hz``) and ``qts``."""
    freq = _number(freq_hz, 'freq_hz', MATH_LIMITS)
    tuning = _number(fb_hz, 'fb_hz', {'fb_hz': LIMITS['enclosure_hz']})
    resonance = tuning if fs_hz is None else _number(fs_hz, 'fs_hz')
    leakage, total, h = _number(ql, 'ql'), _number(qts, 'qts'), tuning / resonance
    root = math.sqrt(h)
    return _acoustic_highpass((1.0, 1 / (root * leakage) + root / total,
                               h + (1 + PORTED_COMPLIANCE_RATIO) / h + 1 / (leakage * total),
                               root / leakage + 1 / (root * total), 1.0), math.sqrt(tuning * resonance), freq)


# ---- audibility ----------------------------------------------------------------------------------
def audibility_threshold_ms(freq_hz):
    """The group delay in ms that is taken as just audible, linear over the logarithm of the frequency."""
    freq = _number(freq_hz, 'freq_hz', {'freq_hz': (*GRID_HZ, 'Hz')})
    rows = tuple(zip(REFERENCE_HZ, THRESHOLD_MS))
    for low, high in zip(rows, rows[1:]):
        if freq <= high[0]:
            break
    part = math.log(freq / low[0]) / math.log(high[0] / low[0])
    return low[1] + part * (high[1] - low[1])


def _severity(value, warn, fail):
    """Rounded, so that a value on the limit is not beyond it by a rounding error."""
    value = _tidy(value)
    return 'FAIL' if value > fail else 'WARN' if value > warn else 'PASS'


# ---- notches -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class PeqNotch:
    """One peaking cut of the subwoofer branch. A gain above 0 dB is refused."""

    freq_hz: float
    q: float
    gain_db: float

    def __post_init__(self):
        if _is_finite(self.gain_db) and self.gain_db > 0:
            raise GroupDelayAdvisorError('gain_db: must not be above 0 dB, notches may only cut', 'unsafe_filter')
        for name in PEQ_LIMITS:
            object.__setattr__(self, name, _number(getattr(self, name), name, PEQ_LIMITS))

    def to_dict(self):
        """The notch as plain JSON, not rounded."""
        return dataclasses.asdict(self)


def assert_cut_only(peq_notches):
    """The notches, each a PeqNotch or a dict of its fields, as a tuple of PeqNotch; raise if one could boost."""
    if type(peq_notches) not in (list, tuple) or len(peq_notches) > MAX_PEQ_NOTCHES:
        raise GroupDelayAdvisorError(f'peq_notches: must be a list of at most {MAX_PEQ_NOTCHES} notches')
    checked = []
    for index, item in enumerate(peq_notches):
        name = f'peq_notches[{index}]'
        if type(item) is PeqNotch:
            item = item.to_dict()           # checked once more, whatever was done to it
        if type(item) is not dict or set(item) != set(PEQ_LIMITS):
            raise GroupDelayAdvisorError(f"{name}: must have exactly the fields {', '.join(PEQ_LIMITS)}")
        try:
            checked.append(PeqNotch(**item))
        except GroupDelayAdvisorError as error:
            raise GroupDelayAdvisorError(f'{name}.{error.message}', error.code) from None
    return tuple(checked)


def _skirts_hz(notch):
    """The two frequencies beside a narrow cut where its group delay is largest.

    With r = 10^(-gain / 40) they are at x = (f / f0 - f0 / f) / 2 = +-sqrt((r^2 + r + 1) / r) / (2 Q). This is exact
    in the limit of a high Q. A wide cut lags little and over a wide range, which the rest of the grid covers.
    """
    ratio = 10 ** (-notch.gain_db / 40)
    x = math.sqrt((ratio * ratio + ratio + 1) / ratio) / (2 * notch.q)
    return notch.freq_hz * (math.hypot(1, x) - x), notch.freq_hz * (math.hypot(1, x) + x)


# ---- inputs and results --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class GroupDelaySetup:
    """The stated values, validated. None stands for a value that is not given."""

    enclosure_type: Optional[str] = None
    enclosure_hz: Optional[float] = None
    qtc: float = BUTTERWORTH_Q
    ql: float = 7.0
    fs_hz: Optional[float] = None
    qts: float = 0.38
    crossover_topology: str = 'LR4'
    crossover_hz: float = 80.0
    subsonic_topology: str = 'none'
    subsonic_hz: Optional[float] = None
    peq_notches: tuple = ()
    sub_delay_ms: float = 0.0
    main_delay_ms: float = 0.0
    main_fc_hz: Optional[float] = None
    main_qtc: Optional[float] = None
    limiter_dbfs: float = -1.0
    play_cap_min: float = PLAY_CAP_MIN
    sample_rate_hz: float = 48000.0

    def __post_init__(self):
        for name in ('enclosure_type', 'enclosure_hz'):
            if getattr(self, name) is None:
                raise GroupDelayAdvisorError(f'{name}: is required', 'missing_field')
        _choice(self.enclosure_type, 'enclosure_type', ENCLOSURES)
        _choice(self.crossover_topology, 'crossover_topology', CROSSOVER_TOPOLOGIES)
        _choice(self.subsonic_topology, 'subsonic_topology', SUBSONIC_TOPOLOGIES)
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and not (value is None and field.default is None):
                object.__setattr__(self, field.name, _number(value, field.name))
        object.__setattr__(self, 'play_cap_min', _play_cap(self.play_cap_min))
        object.__setattr__(self, 'peq_notches', assert_cut_only(self.peq_notches))
        if self.subsonic_topology != 'none':
            if self.subsonic_hz is None:
                raise GroupDelayAdvisorError('subsonic_hz: is required with a subsonic high-pass', 'missing_field')
            if self.crossover_topology != 'none' and self.subsonic_hz >= self.crossover_hz:
                raise GroupDelayAdvisorError('subsonic_hz: must be below crossover_hz, or nothing is left to play')

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return {**dataclasses.asdict(self), 'peq_notches': [item.to_dict() for item in self.peq_notches]}


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    category: str
    severity: str
    message: str
    recommendations: tuple = ()

    def to_dict(self):
        """The finding as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class CurvePoint:
    """The subwoofer branch at one frequency, without alignment delay, and the group delay of the main branch."""

    freq_hz: float
    magnitude_db: float
    phase_deg: float
    wrapped_phase_deg: float
    group_delay_ms: float
    group_delay_cycles: float
    threshold_ms: float
    ratio_to_threshold: float
    crossover_lpf_ms: float
    subsonic_hpf_ms: float
    peq_notches_ms: float
    acoustic_enclosure_ms: float
    main_group_delay_ms: float

    def to_dict(self):
        """The point as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class StageShare:
    """One stage at the worst frequency.

    ``share_percent`` is the part of the summed sizes of all stages. It is negative for a stage that takes delay away.
    """

    stage: str
    group_delay_ms: float
    share_percent: float
    peak_ms: float
    peak_freq_hz: float

    def to_dict(self):
        """The stage as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Audibility:
    """The group delay of the subwoofer branch against the threshold.

    ``peak_*`` is the largest delay in ms, ``worst_*`` the largest in relation to the threshold and ``lowest_*`` the
    smallest, which is negative inside a cut.
    """

    status: str
    peak_freq_hz: float
    peak_gd_ms: float
    peak_gd_cycles: float
    worst_freq_hz: float
    gd_ms_at_worst: float
    gd_cycles_at_worst: float
    threshold_ms_at_worst: float
    worst_ratio_to_threshold: float
    lowest_freq_hz: float
    lowest_gd_ms: float
    dominant_stage: str
    stages: tuple

    def to_dict(self):
        """The audibility as plain JSON."""
        return _plain({**dataclasses.asdict(self), 'stages': [item.to_dict() for item in self.stages]})


@dataclasses.dataclass(frozen=True)
class CrossoverAlignment:
    """Subwoofer minus mains at ``crossover_hz``; positive if the subwoofer is late.

    ``minimum_phase_delta_ms`` is that of filters and boxes alone, ``delta_tau_g_ms`` includes the alignment delays.
    ``status`` is None without a crossover. The recommended delays bring ``delta_tau_g_ms`` to 0 within their limits.
    """

    status: Optional[str]
    crossover_hz: float
    sub_minimum_phase_ms: float
    main_minimum_phase_ms: float
    minimum_phase_delta_ms: float
    sub_delay_ms: float
    main_delay_ms: float
    sub_arrival_ms: float
    main_arrival_ms: float
    delta_tau_g_ms: float
    delta_cycles: float
    recommended_sub_delay_ms: float
    recommended_main_delay_ms: float

    def to_dict(self):
        """The alignment as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class GroupDelayReport:
    """The judged subwoofer and main crossover."""

    preset: Optional[str]
    setup: GroupDelaySetup
    audibility: Audibility
    crossover: CrossoverAlignment
    recommended_subsonic_hz: Optional[float]
    curve: tuple
    findings: tuple
    not_judged: tuple

    @property
    def status(self):
        """The worst severity of all findings."""
        return max((item.severity for item in self.findings), key=SEVERITIES.index)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def recommendations(self):
        """What to do about everything that did not pass, the failures first and nothing twice."""
        texts = dict.fromkeys(text for level in ('FAIL', 'WARN') for item in self.findings
                              if item.severity == level for text in item.recommendations)
        return tuple(text for text in texts if not any(other != text and other.startswith(text) for other in texts))

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        return {'schema_version': SCHEMA_VERSION, 'kind': 'group_delay', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status, 'preset': self.preset,
                'inputs': self.setup.to_dict(), 'audibility': self.audibility.to_dict(),
                'crossover': self.crossover.to_dict(),
                'recommended_subsonic_hz': _plain(self.recommended_subsonic_hz),
                'curve': [item.to_dict() for item in self.curve],
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- calculation ---------------------------------------------------------------------------------
def _branches(setup):
    """Two functions of frequency: the Response of each subwoofer stage by name, and that of the main branch."""
    rate, topology = setup.sample_rate_hz, setup.crossover_topology
    lowpass, highpass = (crossover_biquads(topology, kind, setup.crossover_hz, rate) for kind in KINDS)
    subsonic = () if setup.subsonic_topology == 'none' else crossover_biquads(
        setup.subsonic_topology, 'highpass', setup.subsonic_hz, rate)
    notches = tuple(peaking_biquad(item.freq_hz, item.q, item.gain_db, rate) for item in setup.peq_notches)

    def sub(freq):
        box = (sealed_response(freq, setup.enclosure_hz, setup.qtc) if setup.enclosure_type == 'sealed' else
               ported_response(freq, setup.enclosure_hz, setup.fs_hz, setup.ql, setup.qts))
        return dict(zip(STAGES, (*(cascade_response(item, freq, rate) for item in (lowpass, subsonic, notches)), box)))

    def main(freq):
        found = cascade_response(highpass, freq, rate)
        if setup.main_fc_hz is None:
            return found
        qtc = BUTTERWORTH_Q if setup.main_qtc is None else setup.main_qtc
        return found + sealed_response(freq, setup.main_fc_hz, qtc)
    return sub, main


def _octave_steps(per_octave):
    low, high = GRID_HZ
    steps = math.floor(per_octave * math.log2(high / low))
    return [low * 2 ** (index / per_octave) for index in range(steps + 1)]


def _grid(setup):
    """1/6 octaves, the reference frequencies and the critical ones, including those beside each cut."""
    low, high = GRID_HZ
    wanted = [setup.crossover_hz, setup.enclosure_hz, *(item.freq_hz for item in setup.peq_notches), *REFERENCE_HZ]
    if setup.subsonic_topology != 'none':
        wanted.append(setup.subsonic_hz)
    for item in setup.peq_notches:
        if item.gain_db < 0:
            wanted.extend(_skirts_hz(item))
    wanted += _octave_steps(GRID_STEPS_PER_OCTAVE)
    return tuple(sorted({freq for freq in wanted if low <= freq <= high}))


def _peaks_hz(sub):
    """Where a fine scan finds the largest delay and the largest ratio to the threshold.

    An underdamped box resonates away from its tuning, and cuts next to each other add up between their skirts.
    """
    found = [(math.fsum(item.group_delay_ms for item in sub(freq).values()), freq)
             for freq in _octave_steps(SCAN_STEPS_PER_OCTAVE)]
    return {max(found)[1], max(found, key=lambda item: item[0] / audibility_threshold_ms(item[1]))[1]}


def _curve(setup):
    sub, main = _branches(setup)
    points = []
    for freq in sorted({*_grid(setup), *_peaks_hz(sub)}):
        stages, threshold = sub(freq), audibility_threshold_ms(freq)
        total = sum(stages.values(), Response(freq, 0.0, 0.0, 0.0))
        points.append(CurvePoint(freq, total.magnitude_db, total.phase_deg, total.wrapped_phase_deg,
                                 total.group_delay_ms, total.group_delay_cycles, threshold,
                                 total.group_delay_ms / threshold,
                                 *(stages[name].group_delay_ms for name in STAGES), main(freq).group_delay_ms))
    return tuple(points)


def _audibility(curve):
    worst = max(curve, key=lambda item: item.ratio_to_threshold)
    peak = max(curve, key=lambda item: item.group_delay_ms)
    lowest = min(curve, key=lambda item: item.group_delay_ms)
    delays = {name: getattr(worst, name + '_ms') for name in STAGES}
    size = math.fsum(map(abs, delays.values()))
    stages = []
    for name, delay in delays.items():
        top = max(curve, key=lambda item: getattr(item, name + '_ms'))
        stages.append(StageShare(name, delay, 100 * delay / size, getattr(top, name + '_ms'), top.freq_hz))
    return Audibility(_severity(worst.ratio_to_threshold, WARN_RATIO, FAIL_RATIO), peak.freq_hz, peak.group_delay_ms,
                      peak.group_delay_cycles, worst.freq_hz, worst.group_delay_ms, worst.group_delay_cycles,
                      worst.threshold_ms, worst.ratio_to_threshold, lowest.freq_hz, lowest.group_delay_ms,
                      max(delays, key=delays.get), tuple(stages))


def alignment_delays_ms(minimum_phase_delta_ms, sub_delay_ms=0.0, main_delay_ms=0.0):
    """(sub, main) alignment delays that let both arrive together, given how late the subwoofer is without them.

    A delay that is there is shortened first, then the other branch is delayed. Both stay within their limits.
    """
    if not _is_finite(minimum_phase_delta_ms):
        raise GroupDelayAdvisorError('minimum_phase_delta_ms: must be a finite number')
    sub, main = _number(sub_delay_ms, 'sub_delay_ms'), _number(main_delay_ms, 'main_delay_ms')
    late = minimum_phase_delta_ms + sub - main
    if late > 0:
        less = min(sub, late)
        sub, main = sub - less, main + late - less
    else:
        less = min(main, -late)
        sub, main = sub - late - less, main - less
    return min(sub, LIMITS['sub_delay_ms'][1]) + 0.0, min(main, LIMITS['main_delay_ms'][1]) + 0.0


def _alignment(setup, curve):
    point = next(item for item in curve if item.freq_hz == setup.crossover_hz)
    sub, main = point.group_delay_ms, point.main_group_delay_ms
    arrivals = sub + setup.sub_delay_ms, main + setup.main_delay_ms
    delta = arrivals[0] - arrivals[1]
    cycles = delta * setup.crossover_hz / 1000
    status = None if setup.crossover_topology == 'none' else _severity(
        abs(cycles), WARN_MISMATCH_CYCLES, FAIL_MISMATCH_CYCLES)
    return CrossoverAlignment(status, setup.crossover_hz, sub, main, sub - main, setup.sub_delay_ms,
                              setup.main_delay_ms, *arrivals, delta, cycles,
                              *alignment_delays_ms(sub - main, setup.sub_delay_ms, setup.main_delay_ms))


def recommended_subsonic_hz(fb_hz):
    """0.75 * fb, the corner of the subsonic high-pass for a ported box."""
    return _tidy(SAFE_SUBSONIC_RATIO * _number(fb_hz, 'fb_hz', {'fb_hz': LIMITS['enclosure_hz']}), 1)


# ---- judgement -----------------------------------------------------------------------------------
_STAGE_TEXT = {'crossover_lpf': 'the crossover low-pass', 'subsonic_hpf': 'the subsonic high-pass',
               'peq_notches': 'the notches', 'acoustic_enclosure': 'the box itself'}
_STAGE_ADVICE = {
    'crossover_lpf': 'Use a crossover of a lower order, or a higher crossover_hz.',
    'subsonic_hpf': 'Use a subsonic high-pass of a lower order or a lower subsonic_hz, as far as it still protects the '
                    'driver.',
    'peq_notches': 'Use fewer, wider or shallower notches.',
    'acoustic_enclosure': 'The filters cannot take this delay away. It takes a box with a lower corner or more '
                          'damping.'}


def _changes(setup):
    """Changes that could shorten the delay: (text, changed setup)."""
    if setup.crossover_topology == 'LR8':
        yield 'Use LR4 instead of LR8 for the crossover', dataclasses.replace(setup, crossover_topology='LR4')
    if any(item.q >= NARROW_Q and item.gain_db < 0 for item in setup.peq_notches):
        yield (f'Widen the notches of Q {NARROW_Q:g} and above to Q {WIDER_Q:g} or less, if the measured mode allows '
               'it',
               dataclasses.replace(setup, peq_notches=tuple(
                   dataclasses.replace(item, q=WIDER_Q) if item.q >= NARROW_Q else item
                   for item in setup.peq_notches)))
    if setup.enclosure_type == 'ported':
        corner = recommended_subsonic_hz(setup.enclosure_hz)
        if setup.subsonic_topology != 'none' and setup.subsonic_hz > corner:
            yield (f'Move the subsonic high-pass down to {corner:g} Hz, {SAFE_SUBSONIC_RATIO:g} of the port tuning',
                   dataclasses.replace(setup, subsonic_hz=corner))
        yield (f'Consider a sealed alignment, here with fc {setup.enclosure_hz:g} Hz and Qtc {BUTTERWORTH_Q:g}',
               dataclasses.replace(setup, enclosure_type='sealed', qtc=BUTTERWORTH_Q))
    elif setup.qtc > BUTTERWORTH_Q:
        yield (f'Use a larger or better damped box, here with Qtc {BUTTERWORTH_Q:g} at the same fc',
               dataclasses.replace(setup, qtc=BUTTERWORTH_Q))


def _delay_advice(setup, audibility):
    """Every change that helps, calculated again with it, or else a word on the largest stage."""
    before, found = audibility.worst_ratio_to_threshold, []
    for text, changed in _changes(setup):
        after = _audibility(_curve(changed)).worst_ratio_to_threshold
        if after <= before - MIN_IMPROVEMENT:
            found.append(f'{text}. That alone brings the worst ratio from {_up(before)} to {_up(after)}.')
    return tuple(found) or (_STAGE_ADVICE[audibility.dominant_stage],)


def _judge_audibility(setup, audibility):
    status = audibility.status
    share = next(item for item in audibility.stages if item.stage == audibility.dominant_stage)
    text = (f'At {audibility.worst_freq_hz:.4g} Hz the subwoofer branch lags by {_one(audibility.gd_ms_at_worst)} ms '
            f'or {audibility.gd_cycles_at_worst:.2f} cycles, {_up(audibility.worst_ratio_to_threshold)} of the '
            f'threshold of {_one(audibility.threshold_ms_at_worst)} ms')
    if status == 'PASS':
        return Finding('GROUP_DELAY_OK', 'audibility', status, f'{text}.')
    text += f'. The largest part is {_STAGE_TEXT[share.stage]} with {_one(share.group_delay_ms)} ms.'
    if status == 'FAIL':
        return Finding('GROUP_DELAY_EXCESSIVE', 'audibility', status, f'{text} The bass rings and trails behind.',
                       _delay_advice(setup, audibility))
    return Finding('GROUP_DELAY_AUDIBLE', 'audibility', status, f'{text} It can be heard on dry, short bass notes.',
                   _delay_advice(setup, audibility))


def _judge_crossover(crossover):
    late = crossover.delta_tau_g_ms
    text = (f"At {crossover.crossover_hz:g} Hz the subwoofer arrives {_one(abs(late))} ms or "
            f"{_up(abs(crossover.delta_cycles))} periods {'after' if late >= 0 else 'before'} the mains")
    if crossover.status == 'PASS':
        return Finding('CROSSOVER_ALIGNED', 'crossover', 'PASS', f'{text}.')
    advice = (f'Set sub_delay_ms to {_one(crossover.recommended_sub_delay_ms)} and main_delay_ms to '
              f'{_one(crossover.recommended_main_delay_ms)}. Then check level and polarity at the crossover with a '
              'measurement, as equal group delay does not make the phases equal.')
    needed, limit = abs(crossover.minimum_phase_delta_ms), LIMITS['main_delay_ms'][1]
    if needed > limit:
        advice += (f" Full alignment takes {_up(needed)} ms and exceeds the {limit:g} ms runtime delay limit "
                   f"(ALIGNMENT_LIMITS['delay_ms']), so the recommendation is capped at {limit:g} ms.")
    if crossover.status == 'FAIL':
        return Finding('CROSSOVER_SPLIT', 'crossover', 'FAIL', f'{text}. Kick drums lose their attack.',
                       (advice,))
    return Finding('CROSSOVER_MISMATCH', 'crossover', 'WARN', f'{text}. Transients lose their edge.', (advice,))


def _judge_notches(setup):
    narrow = [item for item in setup.peq_notches if item.q >= NARROW_Q and item.gain_db < 0]
    if not narrow:
        return Finding('PEQ_OK', 'peq', 'PASS', f'All notches only cut and have a Q below {NARROW_Q:g}.')
    names = ', '.join(f'{item.freq_hz:g} Hz (Q {item.q:g})' for item in narrow)
    return Finding('PEQ_NARROW', 'peq', 'WARN', f'Very narrow notches at {names}. If one misses its room mode, which '
                   'moves with the temperature, only its own ringing beside the cut is left.',
                   (f'Widen them to Q {WIDER_Q:g} or less, unless a decay measurement shows that a mode is this '
                    'narrow.',))


def _judge_subsonic(setup, corner):
    """The Finding for the high-pass of a ported box."""
    above_crossover = setup.crossover_topology != 'none' and corner >= setup.crossover_hz
    conflict = ' That is not below the crossover: raise crossover_hz too, or tune the box lower.'
    if setup.subsonic_topology == 'none':
        advice = f'Add a BW4 subsonic high-pass at {corner:g} Hz, {SAFE_SUBSONIC_RATIO:g} of the port tuning.'
        if above_crossover:
            advice += conflict
        else:
            after = _audibility(_curve(dataclasses.replace(setup, subsonic_topology='BW4', subsonic_hz=corner)))
            advice += (' It adds delay, but it is not optional: the worst ratio is '
                       f'{_up(after.worst_ratio_to_threshold)} with it.')
        return Finding('SUBSONIC_MISSING', 'subsonic', 'FAIL', 'The ported box has no subsonic high-pass. Below its '
                       'tuning the port unloads the cone, and nothing holds it.', (advice,))
    ratio = _tidy(setup.subsonic_hz / setup.enclosure_hz)
    text = f'The subsonic high-pass at {setup.subsonic_hz:g} Hz is at {ratio:.3f} of the port tuning'
    if ratio < MIN_SUBSONIC_RATIO:
        return Finding('SUBSONIC_TOO_LOW', 'subsonic', 'FAIL', f'{text}, below {MIN_SUBSONIC_RATIO:g}. It does not '
                       'hold the cone where the port unloads it.',
                       (f'Move the subsonic high-pass up to {corner:g} Hz, {SAFE_SUBSONIC_RATIO:g} of the port '
                        'tuning.' + (conflict if above_crossover else ''),))
    if ratio > MAX_SUBSONIC_RATIO:
        return Finding('SUBSONIC_STACKED', 'subsonic', 'WARN', f'{text}, above {MAX_SUBSONIC_RATIO:g}. Its delay is '
                       'stacked onto that of the port, and it takes away the bass that the port is there for.',
                       (f'Move the subsonic high-pass down to {corner:g} Hz, {SAFE_SUBSONIC_RATIO:g} of the port '
                        'tuning.',))
    return Finding('SUBSONIC_OK', 'subsonic', 'PASS', f'{text}.')


def _not_judged(setup, audibility):
    found, ported = [], setup.enclosure_type == 'ported'
    for name, value in (('subsonic_hz', setup.subsonic_hz if setup.subsonic_topology != 'none' else None),
                        ('enclosure_hz', setup.enclosure_hz)):
        if value is not None and value < GRID_HZ[0]:
            found.append(f'{name}: {value:g} Hz is below {GRID_HZ[0]:g} Hz, where no threshold is known. Its delay is '
                         'judged only from there up.')
    if audibility.lowest_gd_ms < 0:
        found.append(f'negative group delay: {_one(audibility.lowest_gd_ms)} ms at {audibility.lowest_freq_hz:.4g} Hz, '
                     'inside a cut. It makes up for the ringing of a room mode there, which is not known here.')
    if setup.crossover_topology == 'none':
        found.append('crossover: there is none, so the arrival at crossover_hz is reported but not judged.')
    if setup.main_fc_hz is None:
        found.append('main_fc_hz: not given, so the mains are taken as flat down to the lowest bass.')
    if setup.subsonic_topology == 'none' and setup.subsonic_hz is not None:
        found.append('subsonic_hz: has no effect without a subsonic_topology.')
    if setup.main_fc_hz is None and setup.main_qtc is not None:
        found.append('main_qtc: has no effect without main_fc_hz.')
    if not ported and setup.fs_hz is not None:
        found.append('fs_hz: has no effect for a sealed box.')
    return tuple(found)


def _merge_preset(preset, stated):
    """The stated values over those of the preset."""
    if preset is None:
        return stated
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    return {**base, **stated}


def audit_group_delay(preset=None, **values):
    """Judge one subwoofer and main crossover and return a GroupDelayReport.

    The arguments are the fields of ``GroupDelaySetup``; they replace those of the ``preset``. None stands for a value
    that is not given. The status is the worst severity of all findings. Raises ValueError for invalid values.
    """
    fields = {field.name for field in dataclasses.fields(GroupDelaySetup)}
    for name in values:
        if name not in fields:
            raise GroupDelayAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    stated = {name: value for name, value in values.items() if value is not None}
    setup = GroupDelaySetup(**_merge_preset(preset, stated))

    curve = _curve(setup)
    audibility, crossover = _audibility(curve), _alignment(setup, curve)
    corner = recommended_subsonic_hz(setup.enclosure_hz) if setup.enclosure_type == 'ported' else None
    findings = [_judge_audibility(setup, audibility)]
    if crossover.status is not None:
        findings.append(_judge_crossover(crossover))
    if setup.peq_notches:
        findings.append(_judge_notches(setup))
    if corner is not None:
        findings.append(_judge_subsonic(setup, corner))
    findings.append(Finding('LIMITS_OK', 'limits', 'PASS', f'The limiter at {setup.limiter_dbfs:g} dBFS and the play '
                            f'cap of {setup.play_cap_min:g} min are within the safe bounds.'))
    return GroupDelayReport(preset, setup, audibility, crossover, corner, curve, tuple(findings),
                            _not_judged(setup, audibility))


def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: copy.deepcopy(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<34} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    inputs, heard, meeting = report['inputs'], report['audibility'], report['crossover']
    subsonic = inputs['subsonic_topology']
    lines = [f"Group delay: {report['status']}",
             f"  Box                {inputs['enclosure_type']}, {inputs['enclosure_hz']:g} Hz",
             f"  Crossover          {inputs['crossover_topology']}, {inputs['crossover_hz']:g} Hz",
             '  Subsonic           ' + ('none' if subsonic == 'none' else f"{subsonic}, {inputs['subsonic_hz']:g} Hz"),
             f"  Notches            {len(inputs['peq_notches'])}",
             f"  Largest delay      {_one(heard['peak_gd_ms'])} ms or {heard['peak_gd_cycles']:.2f} cycles at "
             f"{heard['peak_freq_hz']:.4g} Hz",
             f"  Worst for the ear  {_one(heard['gd_ms_at_worst'])} ms at {heard['worst_freq_hz']:.4g} Hz, "
             f"{_up(heard['worst_ratio_to_threshold'])} of the threshold",
             f"  Arrival            subwoofer {_one(meeting['sub_arrival_ms'])} ms, mains "
             f"{_one(meeting['main_arrival_ms'])} ms, difference {_one(meeting['delta_tau_g_ms'])} ms",
             f"  Limits             limiter {inputs['limiter_dbfs']:g} dBFS, play cap {inputs['play_cap_min']:g} min",
             f"Stages at {heard['worst_freq_hz']:.4g} Hz:"]
    lines += [f"  {item['stage']:<18} {_one(item['group_delay_ms']):>7} ms {_one(item['share_percent']):>7} %   peak "
              f"{_one(item['peak_ms'])} ms" + (' (dominant)' if item['stage'] == heard['dominant_stage'] else '')
              for item in heard['stages']]
    lines.append('  Hz         level dB  delay ms    cycles  threshold ms')
    lines += [f"  {item['freq_hz']:<9g} {_one(item['magnitude_db']):>9} {_one(item['group_delay_ms']):>9} "
              f"{item['group_delay_cycles']:>9.2f} {_one(item['threshold_ms']):>13}"
              for item in report['curve'] if item['freq_hz'] in REFERENCE_HZ]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Not judged:', report['not_judged']), ('Recommendations:', report['recommendations']),
                         ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, report['safety_note']])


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


def _peq(text):
    """freq:q:gain_db as a dict; its values are checked with the others."""
    parts = text.split(':')
    try:
        if len(parts) == len(PEQ_LIMITS):
            return dict(zip(PEQ_LIMITS, map(float, parts)))
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f'must be freq:q:gain_db, such as 45:4:-6, not {text!r}')


_HELP = {
    'sample_rate_hz': 'sample rate of the filters (default 48000)',
    'crossover_topology': f"{', '.join(CROSSOVER_TOPOLOGIES)} (default LR4)",
    'crossover_hz': 'crossover frequency (default 80)',
    'subsonic_topology': f"{', '.join(SUBSONIC_TOPOLOGIES)} (default none)",
    'subsonic_hz': 'corner of the subsonic high-pass', 'enclosure_type': ' or '.join(ENCLOSURES),
    'enclosure_hz': 'fc of a sealed or port tuning fb of a ported subwoofer',
    'qtc': f'total Q of a sealed subwoofer (default {BUTTERWORTH_Q:g})',
    'ql': 'leakage Q of a ported subwoofer (default 7)',
    'fs_hz': 'driver resonance in a ported subwoofer (default: the tuning)',
    'qts': 'driver Q in a ported subwoofer (default 0.38)', 'sub_delay_ms': 'alignment delay of the subwoofer',
    'main_delay_ms': 'alignment delay of the mains', 'main_fc_hz': 'fc of sealed mains (default: flat)',
    'main_qtc': f'total Q of sealed mains (default {BUTTERWORTH_Q:g})',
    'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1 (default -1)', 'play_cap_min': 'play cap, at most 240 (default)'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.group_delay_advisor', allow_abbrev=False,
        description='Calculate the group delay of a subwoofer and judge whether it is heard. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    for name, text in _HELP.items():
        number = name in LIMITS or name == 'play_cap_min'
        option = 'sample-rate' if name == 'sample_rate_hz' else name.replace('_', '-')
        parser.add_argument('--' + option, dest=name, type=float if number else str,
                            metavar='N' if number else 'NAME', help=text)
    parser.add_argument('--peq', dest='peq_notches', action='append', type=_peq, metavar='FREQ:Q:GAIN_DB',
                        help='a cut in the subwoofer branch; repeat it for more, they replace those of the preset')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    return parser


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_presets')
    if listing:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        report = audit_group_delay(**options).to_dict()
    except GroupDelayAdvisorError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
