"""Polarity, phase and delay between a subwoofer and its mains, solved over the crossover (stdlib only).

``evaluate_phase_alignment(...)`` takes the fields of ``AlignmentSetup`` and an optional ``preset``, and returns a
frozen ``PhaseAlignmentReport``; ``to_dict()`` is plain JSON. The parts are also there on their own:
``crossover_transfer``, ``propagation_response``, ``synthesize_crossover_responses``, ``measured_responses``,
``solve_alignment``, ``build_camilladsp_config``, ``render_camilladsp_yaml``, ``assert_cut_only`` and ``list_presets``.

A value that is no usable number raises ``PhaseAlignmentError``, a ``ValueError`` whose message starts with the name of
the parameter. Bools, NaN, infinities and texts are no numbers. A usable number that is unsafe, such as a delay of
25 ms, is not an exception but a finding with the severity FAIL, and then there is no configuration to load.

The two legs, either

* synthesized: a Butterworth (BW2, BW4) or Linkwitz-Riley filter (LR2 = BW1 * BW1, LR4 = BW2 * BW2) in the s-domain,
  high-pass for the mains and low-pass for the subwoofer, times exp(-j 2 pi f (distance / c + latency)), or
* measured: magnitude and phase of both at the same frequencies, with one time reference and the crossover filters in
  place, but without the delay, polarity, trims and PEQ given here. The points have to cover the band without gaps above
  a third of an octave. Magnitude is interpolated over log f and phase over f.

What is judged, at 97 logarithmic points from half to twice the crossover frequency, which is one of them:

* The reference is the ideal in-phase sum |H_main| + |H_sub|. For matched LR2 or LR4 that is exactly the flat sum of
  0 dB; for all other legs it is the most that alignment can reach, so a hole in the magnitudes is not mistaken for a
  phase error. dip_db = 20 log10((|H_main| + |H_sub|) / |H_main + H_sub|), never negative. 3 dB are equal levels
  90 degrees apart, 6 dB are 120 degrees. The dip below the incoherent sum sqrt(|H_main|^2 + |H_sub|^2) and that below a
  flat 0 dB are reported next to it.
* The solver minimizes the deepest dip plus the RMS of dip_db over the band. It delays only the leg that arrives first,
  or tries both if the arrivals are equal or not known. Steps of 0.25 ms from 0 to 20 ms are followed by golden sections
  around the best ones. Among solutions within 0.05 dB the smallest delay wins, so 0 ms if that is as good.
* ``requested_delay_ms`` pins the delay: the solver then only chooses the polarity, and ``free_solution`` says what it
  would have done.

``recommended_polarity`` is what the DSP has to add: -1 inverts the subwoofer on top of the ``sub_polarity`` it is wired
with. ``arrival_delta_ms`` is subwoofer minus mains, so it is positive when the subwoofer is late.

Read-only: nothing here opens a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
import cmath
import copy
import dataclasses
import json
import math
import os
import re
import stat
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'phase_alignment'

FILTER_TYPES = ('LR2', 'LR4', 'BW2', 'BW4')
TOPOLOGIES = ('stereo_21', 'biamp_21')
TARGETS = ('mains', 'sub')
SEVERITIES = ('PASS', 'WARN', 'FAIL')

# Safety limits. Beyond them a value is a FAIL.
MAX_DELAY_MS = 20.0
LIMITER_DBFS = (-12.0, -0.1)
SWEEP_CEILING_DBFS, IDENTIFY_CEILING_DBFS = -12.0, -20.0
TWEETER_FLOOR_HZ = 800.0
PLAY_CAP_MIN = 240.0

# The smallest and the largest value of each number, both allowed, and the unit. Beyond them a value is refused. The
# wide ones have a safety limit as well.
WIDE = 1e6
LIMITS = {
    'crossover_hz': (20.0, 500.0, 'Hz'), 'main_distance_m': (0.0, 100.0, 'm'), 'sub_distance_m': (0.0, 100.0, 'm'),
    'main_dsp_latency_ms': (0.0, 1000.0, 'ms'), 'sub_dsp_latency_ms': (0.0, 1000.0, 'ms'),
    'speed_of_sound_mps': (300.0, 360.0, 'm/s'), 'main_trim_db': (-60.0, WIDE, 'dB'),
    'sub_trim_db': (-60.0, WIDE, 'dB'), 'headroom_db': (-60.0, WIDE, 'dB'), 'tweeter_hpf_hz': (-WIDE, 20000.0, 'Hz'),
    'limiter_dbfs': (-WIDE, WIDE, 'dBFS'), 'sweep_dbfs': (-WIDE, WIDE, 'dBFS'), 'identify_dbfs': (-WIDE, WIDE, 'dBFS'),
    'play_cap_minutes': (0.0, WIDE, 'min')}
OPTIONAL_LIMITS = {'requested_delay_ms': (-WIDE, WIDE, 'ms')}
PEQ_LIMITS = {'freq_hz': (10.0, 20000.0, 'Hz'), 'gain_db': (-60.0, WIDE, 'dB'), 'q': (0.1, 30.0, '')}
POINT_LIMITS = {
    'freqs_hz': (0.1, 100000.0, 'Hz'), 'main_mag_db': (-200.0, 200.0, 'dB'), 'main_phase_deg': (-WIDE, WIDE, 'deg'),
    'sub_mag_db': (-200.0, 200.0, 'dB'), 'sub_phase_deg': (-WIDE, WIDE, 'deg')}
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
MAX_PEQ, MAX_POINTS = 16, 8192
MAX_POINT_RATIO = 1.3                       # a third of an octave with nominal frequencies
MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 1024 * 1024, 16

# The band and the solver.
BAND_POINTS = 97
COARSE_STEP_MS, FINE_STEP_MS = 0.25, 1e-5
DELAY_DIGITS = 3                            # of a solved delay in ms, for the report and the configuration alike
REFINED = 6                                 # coarse minima that are looked at closely, for each target and polarity
EQUIVALENT_DB = 0.05
MAX_DIP_DB = 120.0                          # for a complete cancellation
RESIDUAL_WARN_DB = 3.0
AMBIGUOUS_STEP_DEG = 90.0

PRESETS = {
    'standard-21-corner-sub': {
        'description': 'corner subwoofer 1.4 m behind the mains, LR4 at 80 Hz',
        'main_distance_m': 2.6, 'sub_distance_m': 4.0},
    'plate-amp-dsp-latency-sub': {
        'description': 'subwoofer next to the mains with 6.5 ms of DSP latency in its plate amplifier',
        'main_distance_m': 3.0, 'sub_distance_m': 3.0, 'sub_dsp_latency_ms': 6.5},
    'inverted-sub-polarity-fix': {
        'description': 'LR2 at 80 Hz without the polarity flip it needs, subwoofer 0.35 m behind the mains',
        'main_filter_type': 'LR2', 'sub_filter_type': 'LR2', 'main_distance_m': 3.0, 'sub_distance_m': 3.35},
    'far-rear-sub-over-20ms': {
        'description': 'subwoofer 8 m behind the mains, more than the 20 ms of delay that can be stored',
        'main_distance_m': 2.0, 'sub_distance_m': 10.0},
    'mismatched-slopes-residual-dip': {
        'description': 'BW2 mains with an LR4 subwoofer, and a delay from the tape measure alone (3.2 m = 9.33 ms)',
        'main_filter_type': 'BW2', 'sub_filter_type': 'LR4', 'main_distance_m': 2.4, 'sub_distance_m': 5.6,
        'requested_delay_ms': 9.33},
    'negative-delay-refused': {
        'description': 'a request for -2.5 ms, which would need the future',
        'main_distance_m': 3.0, 'sub_distance_m': 3.5, 'requested_delay_ms': -2.5},
    'delay-over-20ms-refused': {
        'description': 'a request to store 25 ms',
        'main_distance_m': 2.0, 'sub_distance_m': 5.0, 'requested_delay_ms': 25.0},
    'unsafe-limiter-and-playcap': {
        'description': 'limiter at 0 dBFS and a play cap of 300 min',
        'main_distance_m': 2.6, 'sub_distance_m': 4.0, 'limiter_dbfs': 0.0, 'play_cap_minutes': 300.0},
}

ASSUMPTIONS = (
    'Synthesized legs are ideal: the roll-off and phase of the real drivers, boxes and room are not in them. Measure '
    'at the seat to confirm.',
    'One seat is judged. At another seat the distances and so the best delay differ.',
    'A ported subwoofer needs a subsonic high-pass as well. It is not in this configuration.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Check the channel order and start with the '
               'amplifiers turned down before you use a configuration.')


class PhaseAlignmentError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PhaseAlignmentError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, label, limits):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = limits
    if not _is_finite(value) or not low <= value <= high:
        raise PhaseAlignmentError(
            f'{label}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise PhaseAlignmentError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _polarity(value, name):
    if type(value) not in (int, float) or value not in (1, -1):
        raise PhaseAlignmentError(f'{name}: must be 1 or -1')
    return int(value)


def _peq(values, name):
    if type(values) not in (list, tuple) or len(values) > MAX_PEQ:
        raise PhaseAlignmentError(f'{name}: must be a list of at most {MAX_PEQ} filters')
    found = []
    for index, item in enumerate(values):
        label = f'{name}[{index}]'
        if type(item) is not dict or set(item) != set(PEQ_LIMITS):
            raise PhaseAlignmentError(f"{label}: must be an object with exactly {', '.join(PEQ_LIMITS)}")
        found.append({key: _number(item[key], f'{label}.{key}', limits) for key, limits in PEQ_LIMITS.items()})
    return tuple(found)


def _points(values, name):
    if type(values) not in (list, tuple) or not 2 <= len(values) <= MAX_POINTS:
        raise PhaseAlignmentError(f'{name}: must be a list of 2 to {MAX_POINTS} numbers')
    return tuple(_number(value, f'{name}[{index}]', POINT_LIMITS[name]) for index, value in enumerate(values))


def _measurement(freqs_hz, main_mag_db, main_phase_deg, sub_mag_db, sub_phase_deg):
    """The five checked lists by name."""
    lists = dict(zip(POINT_LIMITS, (freqs_hz, main_mag_db, main_phase_deg, sub_mag_db, sub_phase_deg)))
    for name, values in lists.items():
        if values is None:
            raise PhaseAlignmentError(f"{name}: is missing; a measurement needs {', '.join(POINT_LIMITS)}",
                                      'missing_field')
        lists[name] = _points(values, name)
        if len(lists[name]) != len(lists['freqs_hz']):
            raise PhaseAlignmentError(f"{name}: has {len(lists[name])} values for {len(lists['freqs_hz'])} frequencies")
    freqs = lists['freqs_hz']
    if any(low >= high for low, high in zip(freqs, freqs[1:])):
        raise PhaseAlignmentError('freqs_hz: must rise from each value to the next')
    return lists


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


def _db(value):
    return 20 * math.log10(max(value, 1e-300))


def _factor(level_db):
    return 10 ** (level_db / 20)


def wrap_deg(angle_deg):
    """The same angle from -180 up to 180 degrees."""
    return (angle_deg + 180) % 360 - 180


# ---- transfer functions --------------------------------------------------------------------------
def _butterworth_denominator(order, s):
    if order == 1:
        return s + 1
    if order == 2:
        return s * s + math.sqrt(2) * s + 1
    return (s * s + 2 * math.sin(math.pi / 8) * s + 1) * (s * s + 2 * math.cos(math.pi / 8) * s + 1)


def crossover_transfer(kind, filter_type, freq_hz, crossover_hz):
    """The complex response of an analog ``highpass`` or ``lowpass`` at one frequency.

    At the corner BW is 3.01 dB down and LR 6.02 dB. The low-pass is then 90 (order 2) or 180 degrees (order 4) late
    and the high-pass as much early, so that second-order legs are opposed and fourth-order legs in phase, at every
    frequency.
    """
    _choice(kind, 'kind', ('highpass', 'lowpass'))
    order = int(_choice(filter_type, 'filter_type', FILTER_TYPES)[2])
    s = 1j * _number(freq_hz, 'freq_hz', POINT_LIMITS['freqs_hz']) / _number(crossover_hz, 'crossover_hz',
                                                                             (1.0, 24000.0, 'Hz'))
    numerator = s ** order if kind == 'highpass' else 1.0
    if filter_type.startswith('LR'):        # a Butterworth filter of half the order, twice
        return numerator / _butterworth_denominator(order // 2, s) ** 2
    return numerator / _butterworth_denominator(order, s)


def arrival_ms(distance_m, dsp_latency_ms=0.0, speed_of_sound_mps=343.0):
    """distance / c plus the latency of the electronics, in ms."""
    return (_number(distance_m, 'distance_m', LIMITS['main_distance_m'])
            / _number(speed_of_sound_mps, 'speed_of_sound_mps', LIMITS['speed_of_sound_mps']) * 1000
            + _number(dsp_latency_ms, 'dsp_latency_ms', LIMITS['main_dsp_latency_ms']))


def _arrival_delta(main_ms, sub_ms):
    """Subwoofer minus mains, without the last digits, in which 20 ms would be above 20 ms."""
    return _tidy(sub_ms - main_ms, 9)


def propagation_response(freq_hz, distance_m, dsp_latency_ms=0.0, speed_of_sound_mps=343.0):
    """exp(-j 2 pi f (distance / c + latency)): the pure delay of the way to the seat."""
    return cmath.exp(-2j * math.pi * _number(freq_hz, 'freq_hz', POINT_LIMITS['freqs_hz'])
                     * arrival_ms(distance_m, dsp_latency_ms, speed_of_sound_mps) / 1000)


def _peaking(item, freq):
    """The analog prototype of a peaking filter; a boost counts as 0 dB, because it is never emitted."""
    size, s = 10 ** (min(item['gain_db'], 0.0) / 40), 1j * freq / item['freq_hz']
    return (s * s + s * size / item['q'] + 1) / (s * s + s / (size * item['q']) + 1)


def band_frequencies(crossover_hz, points=BAND_POINTS):
    """The logarithmic grid from half to twice the crossover frequency, which is exactly in its middle."""
    centre = _number(crossover_hz, 'crossover_hz', LIMITS['crossover_hz'])
    if type(points) is not int or not 3 <= points <= 1001 or points % 2 == 0:
        raise PhaseAlignmentError('points: must be an odd whole number from 3 to 1001')
    half = points // 2
    return tuple(centre * 2 ** (index / half) for index in range(-half, half + 1))


@dataclasses.dataclass(frozen=True)
class CrossoverResponses:
    """The complex responses of both legs at the same frequencies."""

    freqs_hz: tuple
    main: tuple
    sub: tuple

    def to_dict(self):
        """Magnitude and phase as plain JSON, not rounded, under the names that a measurement has."""
        return {'freqs_hz': list(self.freqs_hz),
                'main_mag_db': [_db(abs(value)) for value in self.main],
                'main_phase_deg': [math.degrees(cmath.phase(value)) for value in self.main],
                'sub_mag_db': [_db(abs(value)) for value in self.sub],
                'sub_phase_deg': [math.degrees(cmath.phase(value)) for value in self.sub]}


def _filter_type(filter_type, slope_order):
    """'LR4' from 'LR4', or from 'LR' and 4; without anything LR4."""
    if slope_order is not None and (type(slope_order) is not int or slope_order not in (2, 4)):
        raise PhaseAlignmentError('slope_order: must be 2 or 4')
    if filter_type is None:
        filter_type = 'LR'
    if filter_type in ('LR', 'BW'):
        return f'{filter_type}{slope_order or 4}'
    _choice(filter_type, 'filter_type', FILTER_TYPES)
    if slope_order not in (None, int(filter_type[2])):
        raise PhaseAlignmentError(f'slope_order: does not fit {filter_type}')
    return filter_type


def synthesize_crossover_responses(crossover_hz=80.0, filter_type=None, slope_order=None, *, main_filter_type=None,
                                   sub_filter_type=None, main_distance_m=0.0, sub_distance_m=0.0,
                                   main_dsp_latency_ms=0.0, sub_dsp_latency_ms=0.0, sub_polarity=1,
                                   speed_of_sound_mps=343.0, main_lowpass_hz=None, freqs_hz=None):
    """The CrossoverResponses of ideal drivers behind a crossover, each at its distance.

    ``filter_type`` is LR2, LR4 (the default), BW2 or BW4, or LR or BW with a ``slope_order`` of 2 or 4.
    ``main_filter_type`` and ``sub_filter_type`` replace it for one leg. ``main_lowpass_hz`` adds the LR4 low-pass that
    a woofer has towards its tweeter: its phase reaches down into the bass. Without ``freqs_hz`` the band of
    ``band_frequencies`` is used.
    """
    corner = _number(crossover_hz, 'crossover_hz', LIMITS['crossover_hz'])
    both = _filter_type(filter_type, slope_order)
    main_type = both if main_filter_type is None else _choice(main_filter_type, 'main_filter_type', FILTER_TYPES)
    sub_type = both if sub_filter_type is None else _choice(sub_filter_type, 'sub_filter_type', FILTER_TYPES)
    sign = _polarity(sub_polarity, 'sub_polarity')
    freqs = band_frequencies(corner) if freqs_hz is None else _points(freqs_hz, 'freqs_hz')
    main, sub = [], []
    for freq in freqs:
        value = crossover_transfer('highpass', main_type, freq, corner) * propagation_response(
            freq, main_distance_m, main_dsp_latency_ms, speed_of_sound_mps)
        if main_lowpass_hz is not None:
            value *= crossover_transfer('lowpass', 'LR4', freq, main_lowpass_hz)
        main.append(value)
        sub.append(sign * crossover_transfer('lowpass', sub_type, freq, corner) * propagation_response(
            freq, sub_distance_m, sub_dsp_latency_ms, speed_of_sound_mps))
    return CrossoverResponses(freqs, tuple(main), tuple(sub))


def _between(xs, ys, x, index):
    """Linear between the points ``index`` and ``index + 1``."""
    share = (x - xs[index]) / (xs[index + 1] - xs[index])
    return ys[index] + min(max(share, 0.0), 1.0) * (ys[index + 1] - ys[index])


def _unwrapped(angles):
    found = [angles[0]]
    for angle in angles[1:]:
        found.append(found[-1] + wrap_deg(angle - found[-1]))
    return found


def _interpolated(crossover_hz, lists):
    """(CrossoverResponses on the band, largest step of the phase between the legs from one point to the next)."""
    freqs, band = lists['freqs_hz'], band_frequencies(crossover_hz)
    if freqs[0] > band[0] * (1 + 1e-9) or freqs[-1] < band[-1] * (1 - 1e-9):
        raise PhaseAlignmentError(f'freqs_hz: must cover the band from {band[0]:g} to {band[-1]:g} Hz')
    first = max(index for index, freq in enumerate(freqs) if index == 0 or freq <= band[0])
    last = min(index for index, freq in enumerate(freqs) if index == len(freqs) - 1 or freq >= band[-1])
    if any(freqs[index + 1] > freqs[index] * MAX_POINT_RATIO for index in range(first, last)):
        raise PhaseAlignmentError(f'freqs_hz: needs points at least every third of an octave from {band[0]:g} to '
                                  f'{band[-1]:g} Hz')
    logs = [math.log(freq) for freq in freqs]
    # Only the phase between the legs matters. It turns more slowly than each of them, so it is unwrapped on its own.
    main_phase = _unwrapped(lists['main_phase_deg'])
    apart = _unwrapped([sub - main for main, sub in zip(lists['main_phase_deg'], lists['sub_phase_deg'])])
    main, sub, index = [], [], first
    for freq in band:
        while index < last - 1 and freqs[index + 1] < freq:
            index += 1
        angle, more = _between(freqs, main_phase, freq, index), _between(freqs, apart, freq, index)
        for leg, name, phase in ((main, 'main_mag_db', angle), (sub, 'sub_mag_db', angle + more)):
            level = _between(logs, lists[name], math.log(freq), index)
            leg.append(cmath.rect(_factor(level), math.radians(phase)))
    step = max(abs(apart[index + 1] - apart[index]) for index in range(first, last))
    return CrossoverResponses(band, tuple(main), tuple(sub)), step


def measured_responses(crossover_hz, freqs_hz, main_mag_db, main_phase_deg, sub_mag_db, sub_phase_deg):
    """The CrossoverResponses on the band of ``band_frequencies`` from measured points."""
    return _interpolated(crossover_hz, _measurement(freqs_hz, main_mag_db, main_phase_deg, sub_mag_db,
                                                    sub_phase_deg))[0]


# ---- solver --------------------------------------------------------------------------------------
class _Band:
    """Both legs, prepared for many evaluations. ``shift_ms`` is a delay of the mains if positive, else of the sub."""

    def __init__(self, responses):
        self.freqs = responses.freqs_hz
        self.main, self.sub = ([abs(value) for value in leg] for leg in (responses.main, responses.sub))
        if not all(a + b > 0 for a, b in zip(self.main, self.sub)):
            raise PhaseAlignmentError('responses: both legs are silent at some frequency')
        self.angles = [cmath.phase(b) - cmath.phase(a) for a, b in zip(responses.main, responses.sub)]
        self.turns = [2 * math.pi * freq / 1000 for freq in self.freqs]
        # |a + b|^2 / (|a| + |b|)^2 = 1 - 4 |a| |b| / (|a| + |b|)^2 * sin^2(angle / 2), exact also near 0 dB
        self.depths = [4 * (a / (a + b)) * (b / (a + b)) for a, b in zip(self.main, self.sub)]

    def dips(self, shift_ms, polarity):
        """The dip below the in-phase sum at every frequency, in dB."""
        wave = math.sin if polarity > 0 else math.cos
        floor = 10 ** (-MAX_DIP_DB / 10)
        return [-10 * math.log10(max(1 - depth * wave((angle + turn * shift_ms) / 2) ** 2, floor)) + 0.0
                for depth, angle, turn in zip(self.depths, self.angles, self.turns)]

    def cost(self, shift_ms, polarity):
        """The deepest dip plus the RMS dip."""
        dips = self.dips(shift_ms, polarity)
        return max(dips) + math.sqrt(math.fsum(dip * dip for dip in dips) / len(dips))

    def metrics(self, target, delay_ms, polarity):
        """The BandMetrics with a delay and a polarity."""
        shift = -delay_ms if target == 'sub' else delay_ms
        dips = self.dips(shift, polarity)
        ideal = [_db(a + b) for a, b in zip(self.main, self.sub)]
        sums = [level - dip for level, dip in zip(ideal, dips)]
        power = [_db(math.hypot(a, b)) for a, b in zip(self.main, self.sub)]
        deepest, middle = max(range(len(dips)), key=dips.__getitem__), len(dips) // 2
        angle = math.degrees(self.angles[middle] + self.turns[middle] * shift) + (180 if polarity < 0 else 0)
        return BandMetrics(
            dips[deepest], self.freqs[deepest], math.sqrt(math.fsum(dip * dip for dip in dips) / len(dips)),
            max(0.0, *(level - total for level, total in zip(power, sums))), max(0.0, -min(sums)),
            wrap_deg(angle), sums[middle], power[middle], ideal[middle], tuple(sums))


@dataclasses.dataclass(frozen=True)
class BandMetrics:
    """The sum over the band. ``max_dip_db`` is below the in-phase sum; the phase error is subwoofer minus mains."""

    max_dip_db: float
    max_dip_freq_hz: float
    rms_deviation_db: float
    max_dip_below_incoherent_db: float
    max_dip_below_flat_db: float
    phase_error_at_xo_deg: float
    sum_at_xo_db: float
    incoherent_at_xo_db: float
    in_phase_at_xo_db: float
    sum_db: tuple

    def to_dict(self):
        """The metrics as plain JSON, without the curve."""
        return _plain({key: value for key, value in dataclasses.asdict(self).items() if key != 'sum_db'})


@dataclasses.dataclass(frozen=True)
class AlignmentSolution:
    """A delay from 0 to 20 ms for one leg, and the polarity that the DSP adds to the subwoofer."""

    delay_target: str
    delay_ms: float
    polarity: int
    metrics: BandMetrics

    def to_dict(self):
        """The solution as plain JSON."""
        return {'delay_target': self.delay_target, 'delay_ms': _tidy(self.delay_ms), 'polarity': self.polarity,
                'metrics': self.metrics.to_dict()}


def _golden(function, low, high):
    """The place of the minimum between two points."""
    ratio = (math.sqrt(5) - 1) / 2
    left, right = high - ratio * (high - low), low + ratio * (high - low)
    at_left, at_right = function(left), function(right)
    while high - low > FINE_STEP_MS:
        if at_left <= at_right:
            high, right, at_right = right, left, at_left
            left = high - ratio * (high - low)
            at_left = function(left)
        else:
            low, left, at_left = left, right, at_right
            right = low + ratio * (high - low)
            at_right = function(right)
    return (low + high) / 2


def _candidates(cost):
    """The delays from 0 to 20 ms at the best local minima, with 0 and 20 themselves."""
    count = round(MAX_DELAY_MS / COARSE_STEP_MS)
    costs = [cost(index * COARSE_STEP_MS) for index in range(count + 1)]
    minima = [index for index, value in enumerate(costs)
              if value <= min(costs[max(index - 1, 0)], costs[min(index + 1, count)])]
    found = {0.0, MAX_DELAY_MS}
    for index in sorted(minima, key=costs.__getitem__)[:REFINED]:
        low, high = max(index - 1, 0) * COARSE_STEP_MS, min(index + 1, count) * COARSE_STEP_MS
        found.add(min(max(round(_golden(cost, low, high), DELAY_DIGITS), 0.0), MAX_DELAY_MS))
    return found


def solve_alignment(responses, delay_targets=TARGETS, fixed_delay_ms=None):
    """The best AlignmentSolution for a CrossoverResponses on the band of ``band_frequencies``.

    ``delay_targets`` names the legs that can be delayed. ``fixed_delay_ms``, from 0 to 20, leaves only the choice
    between them and the polarity.
    """
    if not isinstance(responses, CrossoverResponses):
        raise PhaseAlignmentError('responses: must be a CrossoverResponses')
    if type(delay_targets) not in (list, tuple) or not delay_targets:
        raise PhaseAlignmentError('delay_targets: must be a list with mains, sub or both')
    for target in delay_targets:
        _choice(target, 'delay_targets', TARGETS)
    if fixed_delay_ms is not None:
        fixed_delay_ms = _number(fixed_delay_ms, 'fixed_delay_ms', (0.0, MAX_DELAY_MS, 'ms'))
    band, found = _Band(responses), []
    for target in delay_targets:
        side = -1 if target == 'sub' else 1
        for polarity in (1, -1):
            def cost(delay, side=side, polarity=polarity):
                return band.cost(side * delay, polarity)
            delays = _candidates(cost) if fixed_delay_ms is None else (fixed_delay_ms,)
            found += [(cost(delay), delay, polarity, target) for delay in delays]
    limit = min(item[0] for item in found) + EQUIVALENT_DB
    # The smallest delay, then no inversion, then the better one.
    _, delay, polarity, target = min((item for item in found if item[0] <= limit),
                                     key=lambda item: (item[1], -item[2], item[0]))
    if delay == 0:
        target = 'none'
    return AlignmentSolution(target, delay, polarity, band.metrics(target, delay, polarity))


# ---- CamillaDSP ----------------------------------------------------------------------------------
_COMBOS = {'LR': 'LinkwitzRiley', 'BW': 'Butterworth'}
_COMBO_TYPES = tuple(family + kind for family in _COMBOS.values() for kind in ('Highpass', 'Lowpass'))
_EMITTED_TYPES = ('Gain', 'Delay', 'Limiter', 'BiquadCombo', 'Biquad')


def _checked_gain(value, label):
    if not _is_finite(value):
        raise PhaseAlignmentError(f'{label}: must be a finite number')
    if value > 0:
        raise PhaseAlignmentError(f'{label}: {value:+g} dB is a boost; only 0 dB or less is allowed',
                                  'POSITIVE_BOOST_FORBIDDEN')


def _checked_delay(parameters, label):
    delay = parameters['delay']
    if not _is_finite(delay) or parameters['unit'] != 'ms':
        raise PhaseAlignmentError(f'{label}: the delay must be a finite number of ms')
    if not 0 <= delay <= MAX_DELAY_MS:
        raise PhaseAlignmentError(f'{label}: the delay must be from 0 to {MAX_DELAY_MS:g} ms',
                                  'NEGATIVE_DELAY_FORBIDDEN' if delay < 0 else 'DELAY_CAP_EXCEEDED')


def _checked_scale(parameters, label):
    if parameters.get('scale', 'dB') != 'dB':
        raise PhaseAlignmentError(f'{label}: the scale must be dB', 'POSITIVE_BOOST_FORBIDDEN')


def _assert_config(config):
    filters, limiters = config['filters'], set()
    for name, item in filters.items():
        label, kind, parameters = f'filter {name}', item['type'], item['parameters']
        _choice(kind, f'{label}: type', _EMITTED_TYPES)
        _checked_scale(parameters, label)
        if kind == 'BiquadCombo':
            _choice(parameters['type'], f'{label}: type', _COMBO_TYPES)
        elif kind == 'Biquad':
            _choice(parameters['type'], f'{label}: type', ('Peaking',))
        if kind == 'Gain' or kind == 'Biquad' or 'gain' in parameters:
            _checked_gain(parameters['gain'], label)
        if kind == 'Delay':
            _checked_delay(parameters, label)
        if kind == 'Limiter':
            limiters.add(name)
            ceiling = parameters['clip_limit']
            if not _is_finite(ceiling) or not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
                raise PhaseAlignmentError(f'{label}: the ceiling must be from -12.0 to -0.1 dBFS',
                                          'UNSAFE_LIMITER_CEILING')
    for name, mixer in config.get('mixers', {}).items():
        for row in mixer['mapping']:
            total = 0.0
            for source in row['sources']:
                _checked_scale(source, f'mixer {name}')
                _checked_gain(source.get('gain', 0.0), f'mixer {name}')
                total += _factor(source.get('gain', 0.0))
            if total > 1 + 1e-9:
                raise PhaseAlignmentError(f"mixer {name}: the inputs of output {row['dest']} add up to a boost",
                                          'POSITIVE_BOOST_FORBIDDEN')
    for step in config['pipeline']:
        _choice(step['type'], 'pipeline: type', ('Filter', 'Mixer'))
    steps = [step['names'] for step in config['pipeline'] if step['type'] == 'Filter']
    if not steps or any(not names or names[-1] not in limiters for names in steps):
        raise PhaseAlignmentError('pipeline: every filter step must end with a limiter', 'UNSAFE_LIMITER_CEILING')


def assert_cut_only(gains_db=(), config=None):
    """True if no gain is above 0 dB; raises PhaseAlignmentError with the code POSITIVE_BOOST_FORBIDDEN otherwise.

    ``gains_db`` is one gain or a list of them. ``config`` is a dict as ``build_camilladsp_config`` makes it, whose
    gains, mixers, limiters and delays are checked as well. This is a strict check of that shape and refuses everything
    else.
    """
    for value in gains_db if type(gains_db) in (list, tuple) else (gains_db,):
        _checked_gain(value, 'gains_db')
    if config is not None:
        try:
            _assert_config(config)
        except (KeyError, TypeError, AttributeError, IndexError) as error:
            raise PhaseAlignmentError(f'config: does not have the expected shape ({type(error).__name__})') from None
    return True


def _pass_filter(filter_type, kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {
        'type': _COMBOS[filter_type[:2]] + kind, 'freq': _tidy(freq), 'order': int(filter_type[2])}}


def _gain_filter(gain_db, inverted=False):
    return {'type': 'Gain', 'parameters': {'gain': _tidy(gain_db), 'inverted': inverted, 'scale': 'dB'}}


def _mixer(count):
    """Left and right to every pair of mains, and half of each to the subwoofer, which is the last output."""
    labels = ['main L', 'main R'] if count == 3 else ['woofer L', 'woofer R', 'tweeter L', 'tweeter R']
    rows = [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0, 'inverted': False}]}
            for dest in range(count - 1)]
    rows.append({'dest': count - 1,
                 'sources': [{'channel': channel, 'gain': -6.0206, 'inverted': False} for channel in (0, 1)]})
    return {'channels': {'in': 2, 'out': count}, 'labels': [*labels, 'sub'], 'mapping': rows}


def build_camilladsp_config(setup, delay_target='none', delay_ms=0.0, polarity=1):
    """The CamillaDSP configuration of a safe AlignmentSetup as a dict; raises PhaseAlignmentError for an unsafe one.

    The outputs are main L, main R and the subwoofer, or woofer L and R, tweeter L and R and the subwoofer.
    """
    if not isinstance(setup, AlignmentSetup):
        raise PhaseAlignmentError('setup: must be an AlignmentSetup')
    unsafe = _safety_findings(setup)
    if unsafe:
        raise PhaseAlignmentError(f'setup: {unsafe[0].message}', unsafe[0].code)
    _choice(delay_target, 'delay_target', (*TARGETS, 'none'))
    delay = _tidy(_number(delay_ms, 'delay_ms', (0.0, MAX_DELAY_MS, 'ms')))
    if (delay_target == 'none') != (delay == 0):
        raise PhaseAlignmentError('delay_target: must be none exactly for a delay of 0 ms')
    biamp = setup.topology == 'biamp_21'
    filters = {'headroom': _gain_filter(setup.headroom_db),
               'main_highpass': _pass_filter(setup.main_filter_type, 'Highpass', setup.crossover_hz),
               'sub_lowpass': _pass_filter(setup.sub_filter_type, 'Lowpass', setup.crossover_hz)}
    chains = {'main': ['headroom', 'main_highpass'], 'sub': ['headroom', 'sub_lowpass']}

    def add(leg, name, item):
        filters[name] = item
        chains[leg].append(name)

    for leg, peq, trim in (('main', setup.main_peq, setup.main_trim_db), ('sub', setup.sub_peq, setup.sub_trim_db)):
        for index, item in enumerate(peq, 1):
            add(leg, f'{leg}_peq_{index}', {'type': 'Biquad', 'parameters': {
                'type': 'Peaking', 'freq': _tidy(item['freq_hz']), 'gain': _tidy(item['gain_db']),
                'q': _tidy(item['q'])}})
        add(leg, f'{leg}_trim', _gain_filter(trim))
    if delay_target != 'none':
        leg = 'main' if delay_target == 'mains' else 'sub'
        add(leg, f'{leg}_delay', {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': True}})
    if _polarity(polarity, 'polarity') < 0:
        add('sub', 'sub_polarity_invert', _gain_filter(0.0, True))
    if biamp:
        filters['woofer_lowpass'] = _pass_filter('LR4', 'Lowpass', setup.tweeter_hpf_hz)
        filters['tweeter_highpass'] = _pass_filter('LR4', 'Highpass', setup.tweeter_hpf_hz)
        steps = [([0, 1], [*chains['main'], 'woofer_lowpass']), ([2, 3], [*chains['main'], 'tweeter_highpass']),
                 ([4], chains['sub'])]
    else:
        steps = [([0, 1], chains['main']), ([2], chains['sub'])]
    filters['final_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _tidy(setup.limiter_dbfs), 'soft_clip': False}}
    count = 5 if biamp else 3
    config = {
        'devices': {
            'samplerate': setup.sample_rate_hz, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'mixers': {'route': _mixer(count)}, 'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'route'},
                     *({'type': 'Filter', 'channels': channels, 'names': [*names, 'final_limiter']}
                       for channels, names in steps)]}
    assert_cut_only(config=config)
    return config


def lint_config(setup, config):
    """The report of ``dsp_linter.lint_dsp_config`` for a configuration of this setup."""
    biamp = setup.topology == 'biamp_21'
    return lint_dsp_config(config, sample_rate_hz=setup.sample_rate_hz, speaker_mode='biamp' if biamp else '2.1',
                           tweeter_channels=[2, 3] if biamp else None)


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # without an exponent, which not every YAML reader takes for a number
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is int:
        return str(value)
    return value if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', value) else json.dumps(value)


def _yaml(value, indent):
    space = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{space}{key}:'
            yield from _yaml(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{space}{key}:'
            for entry in item:
                first, *rest = _yaml(entry, indent + 4)
                yield f'{space}  - {first.lstrip()}'
                yield from rest
        elif isinstance(item, list):
            yield f"{space}{key}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{space}{key}: {_scalar(item)}'


def render_camilladsp_yaml(config, comments=()):
    """The configuration as YAML text, after a check that it only cuts. ``comments`` come first, one on each line."""
    assert_cut_only(config=config)
    return '\n'.join([*(f"# {' '.join(text.split())}" for text in comments), *_yaml(config, 0)]) + '\n'


# ---- data ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class AlignmentSetup:
    """The checked inputs: either both distances, or the five lists of a measurement, or both.

    ``sweep_dbfs`` and ``identify_dbfs`` are the levels planned for the measurement that confirms the result.
    ``tweeter_hpf_hz`` is only used with ``biamp_21``. ``main_peq`` and ``sub_peq`` are lists of
    {freq_hz, gain_db, q}.
    """

    main_distance_m: Optional[float] = None
    sub_distance_m: Optional[float] = None
    crossover_hz: float = 80.0
    main_filter_type: str = 'LR4'
    sub_filter_type: str = 'LR4'
    topology: str = 'stereo_21'
    main_dsp_latency_ms: float = 0.0
    sub_dsp_latency_ms: float = 0.0
    sub_polarity: int = 1
    speed_of_sound_mps: float = 343.0
    requested_delay_ms: Optional[float] = None
    main_trim_db: float = 0.0
    sub_trim_db: float = 0.0
    headroom_db: float = -3.0
    main_peq: tuple = ()
    sub_peq: tuple = ()
    tweeter_hpf_hz: float = 2000.0
    limiter_dbfs: float = -1.0
    sweep_dbfs: float = -20.0
    identify_dbfs: float = -30.0
    play_cap_minutes: float = PLAY_CAP_MIN
    sample_rate_hz: int = 48000
    freqs_hz: Optional[tuple] = None
    main_mag_db: Optional[tuple] = None
    main_phase_deg: Optional[tuple] = None
    sub_mag_db: Optional[tuple] = None
    sub_phase_deg: Optional[tuple] = None

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)

        lists = [getattr(self, name) for name in POINT_LIMITS]
        if any(values is not None for values in lists):
            for name, values in _measurement(*lists).items():
                put(name, values)
        distances = [name for name in ('main_distance_m', 'sub_distance_m') if getattr(self, name) is None]
        if distances and not (self.measured and len(distances) == 2):
            raise PhaseAlignmentError(f'{distances[0]}: is required'
                                      + (' together with the other one' if self.measured else ' without a measurement'),
                                      'missing_field')
        for name, limits in {**LIMITS, **OPTIONAL_LIMITS}.items():
            if getattr(self, name) is not None or name not in (*OPTIONAL_LIMITS, *distances):
                put(name, _number(getattr(self, name), name, limits))
        if self.play_cap_minutes == 0:
            raise PhaseAlignmentError('play_cap_minutes: must be above 0 min')
        for name in ('main_filter_type', 'sub_filter_type'):
            _choice(getattr(self, name), name, FILTER_TYPES)
        _choice(self.topology, 'topology', TOPOLOGIES)
        put('sub_polarity', _polarity(self.sub_polarity, 'sub_polarity'))
        if self.measured and self.sub_polarity < 0:
            raise PhaseAlignmentError('sub_polarity: is already in the measured phase, leave it out')
        for name in ('main_peq', 'sub_peq'):
            put(name, _peq(getattr(self, name), name))
        if type(self.sample_rate_hz) is not int or self.sample_rate_hz not in SAMPLE_RATES_HZ:
            raise PhaseAlignmentError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")

    @property
    def measured(self):
        """Whether the legs come from a measurement."""
        return self.freqs_hz is not None

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return json.loads(json.dumps(dataclasses.asdict(self), allow_nan=False))


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    severity: str
    message: str
    recommendations: tuple = ()

    def to_dict(self):
        """The finding as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class PhaseAlignmentReport:
    """The judged alignment. ``config``, ``camilladsp_yaml`` and ``lint`` are None if something failed."""

    preset: Optional[str]
    setup: AlignmentSetup
    main_arrival_ms: Optional[float]
    sub_arrival_ms: Optional[float]
    responses: CrossoverResponses
    baseline: BandMetrics
    solution: AlignmentSolution
    free_solution: Optional[AlignmentSolution]
    findings: tuple
    config: Optional[dict]
    camilladsp_yaml: Optional[str]
    lint: Optional[dict]

    @property
    def status(self):
        """The worst severity of all findings."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    @property
    def exit_code(self):
        """0 for PASS and WARN, 1 for FAIL."""
        return 0 if self.ok else 1

    @property
    def codes(self):
        """The codes of all findings that did not pass."""
        return tuple(item.code for item in self.findings if item.severity != 'PASS')

    @property
    def arrival_delta_ms(self):
        """Subwoofer minus mains, or None if the distances are not known."""
        return None if self.main_arrival_ms is None else _arrival_delta(self.main_arrival_ms, self.sub_arrival_ms)

    @property
    def dip_improvement_db(self):
        """How much shallower the deepest dip gets."""
        return self.baseline.max_dip_db - self.solution.metrics.max_dip_db

    def recommendations(self):
        """What to do about everything that did not pass, the failures first and nothing twice."""
        return tuple(dict.fromkeys(text for level in ('FAIL', 'WARN') for item in self.findings
                                   if item.severity == level for text in item.recommendations))

    def _curve(self):
        for index, freq in enumerate(self.responses.freqs_hz):
            main, sub = abs(self.responses.main[index]), abs(self.responses.sub[index])
            yield {'freq_hz': freq, 'main_db': _db(main), 'sub_db': _db(sub), 'in_phase_db': _db(main + sub),
                   'incoherent_db': _db(math.hypot(main, sub)), 'baseline_db': self.baseline.sum_db[index],
                   'aligned_db': self.solution.metrics.sum_db[index]}

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        lint = None if self.lint is None else {key: copy.deepcopy(self.lint[key])
                                               for key in ('verdict', 'safe', 'checks', 'violations', 'warnings')}
        solution = self.solution
        return {
            'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
            'ok': self.ok, 'status': self.status, 'exit_code': self.exit_code, 'preset': self.preset,
            'inputs': self.setup.to_dict(), 'source': 'measured' if self.setup.measured else 'synthesized',
            **_plain({
                'main_arrival_ms': self.main_arrival_ms, 'sub_arrival_ms': self.sub_arrival_ms,
                'arrival_delta_ms': self.arrival_delta_ms,
                'baseline_max_dip_db': self.baseline.max_dip_db,
                'phase_error_at_xo_deg': self.baseline.phase_error_at_xo_deg,
                'recommended_delay_target': solution.delay_target, 'recommended_delay_ms': solution.delay_ms,
                'recommended_polarity': solution.polarity, 'aligned_max_dip_db': solution.metrics.max_dip_db,
                'dip_improvement_db': self.dip_improvement_db,
                'aligned_phase_error_at_xo_deg': solution.metrics.phase_error_at_xo_deg}),
            'baseline': self.baseline.to_dict(), 'aligned': solution.metrics.to_dict(),
            'free_solution': None if self.free_solution is None else self.free_solution.to_dict(),
            'curve': _plain(list(self._curve())), 'findings': [item.to_dict() for item in self.findings],
            'recommendations': list(self.recommendations()), 'warnings': texts['WARN'], 'violations': texts['FAIL'],
            'camilladsp_config': copy.deepcopy(self.config), 'camilladsp_yaml': self.camilladsp_yaml, 'lint': lint,
            'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def _worst(levels):
    return max(levels, key=SEVERITIES.index)


# ---- judgement -----------------------------------------------------------------------------------
def _safety_findings(setup):
    """A FAIL for every value beyond a safety limit."""
    found = []

    def fail(code, message, advice):
        found.append(Finding(code, 'FAIL', message, (advice,)))

    delay = setup.requested_delay_ms
    if delay is not None and delay < 0:
        fail('NEGATIVE_DELAY_FORBIDDEN', f'The requested delay of {delay:g} ms is negative.',
             'Delay the other leg instead: a delay cannot be negative.')
    elif delay is not None and delay > MAX_DELAY_MS:
        fail('DELAY_CAP_EXCEEDED', f'The requested delay of {delay:g} ms is above the cap of {MAX_DELAY_MS:g} ms.',
             'Move the subwoofer closer to the distance of the mains instead of storing a longer delay.')
    low, high = LIMITER_DBFS
    if not low <= setup.limiter_dbfs <= high:
        fail('UNSAFE_LIMITER_CEILING', f'The limiter ceiling of {setup.limiter_dbfs:g} dBFS is not from {low:.1f} to '
             f'{high:.1f} dBFS.', 'Set the limiter ceiling to -1.0 dBFS.')
    gains = {name: getattr(setup, name) for name in ('main_trim_db', 'sub_trim_db', 'headroom_db')}
    gains.update((f'{name}[{index}]', item['gain_db']) for name in ('main_peq', 'sub_peq')
                 for index, item in enumerate(getattr(setup, name)))
    boosts = [f'{name} {gain:+g} dB' for name, gain in gains.items() if gain > 0]
    if boosts:
        fail('POSITIVE_BOOST_FORBIDDEN', f"Boosts are not allowed: {', '.join(boosts)}.",
             'Cut the louder leg instead. A cancellation cannot be filled by a boost.')
    levels = [f'{what} at {value:g} dBFS, at most {limit:g}' for what, value, limit in (
        ('sweep', setup.sweep_dbfs, SWEEP_CEILING_DBFS), ('identify', setup.identify_dbfs, IDENTIFY_CEILING_DBFS))
        if value > limit]
    if levels:
        fail('UNSAFE_MEASUREMENT_LEVEL', f"The measurement is too loud: {'; '.join(levels)}.",
             'Measure at a lower level, and turn the amplifier up slowly if the noise is too high.')
    if setup.topology == 'biamp_21' and setup.tweeter_hpf_hz < TWEETER_FLOOR_HZ:
        fail('UNPROTECTED_TWEETER_HPF', f'The tweeter high-pass at {setup.tweeter_hpf_hz:g} Hz is below '
             f'{TWEETER_FLOOR_HZ:g} Hz.', 'Use the crossover frequency of the tweeter data sheet, at least 800 Hz.')
    if setup.play_cap_minutes > PLAY_CAP_MIN:
        fail('PLAY_CAP_EXCEEDED', f'The play cap of {setup.play_cap_minutes:g} min is above {PLAY_CAP_MIN:g} min.',
             'Set the play cap to 240 min or less.')
    return found


def _setup_responses(setup):
    """(CrossoverResponses with trims and PEQ, largest step of a measured phase or None)."""
    step = None
    if setup.measured:
        legs, step = _interpolated(setup.crossover_hz, {name: getattr(setup, name) for name in POINT_LIMITS})
    else:
        legs = synthesize_crossover_responses(
            setup.crossover_hz, main_filter_type=setup.main_filter_type, sub_filter_type=setup.sub_filter_type,
            main_distance_m=setup.main_distance_m, sub_distance_m=setup.sub_distance_m,
            main_dsp_latency_ms=setup.main_dsp_latency_ms, sub_dsp_latency_ms=setup.sub_dsp_latency_ms,
            sub_polarity=setup.sub_polarity, speed_of_sound_mps=setup.speed_of_sound_mps,
            main_lowpass_hz=max(setup.tweeter_hpf_hz, TWEETER_FLOOR_HZ) if setup.topology == 'biamp_21' else None)

    def shaped(leg, trim, peq):
        factor = _factor(min(trim, 0.0))
        return tuple(value * factor * math.prod(_peaking(item, freq) for item in peq)
                     for value, freq in zip(leg, legs.freqs_hz))

    return CrossoverResponses(legs.freqs_hz, shaped(legs.main, setup.main_trim_db, setup.main_peq),
                              shaped(legs.sub, setup.sub_trim_db, setup.sub_peq)), step


def _words(solution):
    delay = ('no delay' if solution.delay_target == 'none'
             else f'{solution.delay_ms:.3f} ms on the {solution.delay_target}')
    return delay + (' and an inverted subwoofer' if solution.polarity < 0 else '')


def _alignment_findings(delta, baseline, solution, free, step):
    dip, found = solution.metrics.max_dip_db, []
    if dip >= RESIDUAL_WARN_DB:
        advice = ['Use the same slope on both legs, such as LR4 on both, and measure at the seat.']
        if free is not None and free.metrics.max_dip_db < dip:
            advice.insert(0, f'Without the requested delay the solver would choose {_words(free)}, for a dip of '
                          f'{free.metrics.max_dip_db:.2f} dB.')
        found.append(Finding('PHASE_CANCELLATION_WARN', 'WARN', f'With {_words(solution)} a dip of {dip:.2f} dB is '
                             f'left at {solution.metrics.max_dip_freq_hz:.4g} Hz.', tuple(advice)))
    else:
        found.append(Finding('ALIGNMENT_OK', 'PASS', f'With {_words(solution)} the deepest dip goes from '
                             f'{baseline.max_dip_db:.2f} to {dip:.2f} dB.'))
    if delta is not None and abs(delta) > MAX_DELAY_MS:
        late, early = ('subwoofer', 'mains') if delta > 0 else ('mains', 'subwoofer')
        found.append(Finding('PHYSICAL_DELAY_EXCEEDS_20MS_WARN', 'WARN', f'The {late} arrives {abs(delta):.2f} ms '
                             f'after the {early}, more than the {MAX_DELAY_MS:g} ms that can be stored. The delay '
                             'stays within the cap, so transients are not aligned.',
                             (f'Move the {late} closer or the {early} further away, or remove latency from the '
                              f'{late}.',)))
    if step is not None and step > AMBIGUOUS_STEP_DEG:
        found.append(Finding('PHASE_RESOLUTION_WARN', 'WARN', 'The measured phase between the legs turns by '
                             f'{step:.0f} degrees from one point to the next, so whole turns could be missed.',
                             ('Measure with more points, and with one time reference for both legs.',)))
    return found


def evaluate_phase_alignment(preset=None, *, filter_type=None, slope_order=None, **values):
    """Solve and judge one alignment and return a PhaseAlignmentReport.

    The arguments are the fields of ``AlignmentSetup``; they replace those of the ``preset``. None stands for a value
    that is not given. ``filter_type`` and ``slope_order`` set both legs at once. The status is the worst severity
    of all findings. Raises PhaseAlignmentError for values that are not usable at all.
    """
    fields = {field.name for field in dataclasses.fields(AlignmentSetup)}
    for name in values:
        if name not in fields:
            raise PhaseAlignmentError(f'{ascii(name)[1:-1][:64]}: is not a known argument', 'unknown_field')
    base = {}
    if preset is not None:
        base = copy.deepcopy(PRESETS[_choice(preset, 'preset', PRESETS)])
        del base['description']
    if filter_type is not None or slope_order is not None:
        both = _filter_type(filter_type, slope_order)
        base.update(main_filter_type=both, sub_filter_type=both)
    setup = AlignmentSetup(**{**base, **{name: value for name, value in values.items() if value is not None}})

    arrivals, delta = (None, None), None
    if setup.main_distance_m is not None:
        arrivals = tuple(arrival_ms(getattr(setup, f'{leg}_distance_m'), getattr(setup, f'{leg}_dsp_latency_ms'),
                                    setup.speed_of_sound_mps) for leg in ('main', 'sub'))
        delta = _arrival_delta(*arrivals)
    targets = TARGETS if not delta else ('mains',) if delta > 0 else ('sub',)
    responses, step = _setup_responses(setup)
    unsafe = _safety_findings(setup)
    solution, free = solve_alignment(responses, targets), None
    requested = setup.requested_delay_ms
    if requested is not None and 0 <= requested <= MAX_DELAY_MS:
        solution, free = solve_alignment(responses, targets, _tidy(requested)), solution
    baseline = _Band(responses).metrics('none', 0.0, 1)
    findings = [*unsafe, *_alignment_findings(delta, baseline, solution, free, step)]

    config = lint = text = None
    if not unsafe:
        findings.append(Finding('SAFETY_LIMITS_OK', 'PASS', 'Delay, limiter, gains, measurement levels and play cap '
                                'are within the safe bounds.'))
        config = build_camilladsp_config(setup, solution.delay_target, solution.delay_ms, solution.polarity)
        lint = lint_config(setup, config)
        level = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}[lint['verdict']]
        findings.append(Finding(
            {'PASS': 'DSP_LINT_OK', 'WARN': 'DSP_LINT_WARN', 'FAIL': 'DSP_LINT_FAILED'}[level], level,
            ' '.join(lint['violations'] + lint['warnings']) or 'The DSP linter found nothing in the configuration.',
            () if level == 'PASS' else tuple(lint['recommendations'])))
        if level == 'FAIL':
            config = None
        else:
            text = render_camilladsp_yaml(config, (
                f"Subwoofer alignment{f' ({preset})' if preset else ''}: {_worst(item.severity for item in findings)}, "
                f'{_words(solution)}', 'Replace the device placeholders. ' + SAFETY_NOTE))
    return PhaseAlignmentReport(preset, setup, *arrivals, responses, baseline, solution, free, tuple(findings), config,
                                text, lint)


def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: copy.deepcopy(values) for name, values in PRESETS.items()}


# ---- input ---------------------------------------------------------------------------------------
def _constant(text):
    raise PhaseAlignmentError(f'--input: {text} is not a finite number', 'invalid_input')


def _pairs(pairs):
    if len({key for key, _ in pairs}) != len(pairs):
        raise PhaseAlignmentError('--input: a name is there twice in one object', 'invalid_input')
    return dict(pairs)


def _depth(text):
    """How deep lists and objects are nested, without a recursion."""
    depth = deepest = 0
    for bracket in re.findall(r'[\[\]{}]', re.sub(r'"(?:[^"\\]|\\.)*"', '', text)):
        depth += 1 if bracket in '[{' else -1
        deepest = max(deepest, depth)
    return deepest


def parse_input(data):
    """The arguments of ``evaluate_phase_alignment`` from the bytes of a JSON object."""
    if len(data) > MAX_INPUT_BYTES:
        raise PhaseAlignmentError(f'--input: larger than {MAX_INPUT_BYTES} bytes', 'input_too_large')
    try:
        text = data.decode('utf-8-sig')
        if _depth(text) > MAX_INPUT_DEPTH:
            raise PhaseAlignmentError(f'--input: nested deeper than {MAX_INPUT_DEPTH} levels', 'input_too_deep')
        values = json.loads(text, parse_constant=_constant, object_pairs_hook=_pairs)
    except PhaseAlignmentError:
        raise
    except (ValueError, RecursionError):
        raise PhaseAlignmentError('--input: not valid JSON', 'invalid_input') from None
    if type(values) is not dict:
        raise PhaseAlignmentError('--input: must be a JSON object', 'invalid_input')
    return values


def _read_input(path):
    try:
        if path == '-':
            return parse_input(sys.stdin.buffer.read(MAX_INPUT_BYTES + 1))
        # Not blocking, so that a named pipe without a writer is refused and not waited for.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise PhaseAlignmentError('--input: not a regular file', 'file_unreadable')
            return parse_input(stream.read(MAX_INPUT_BYTES + 1))
    except OSError as error:
        raise PhaseAlignmentError(f'--input: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    except PhaseAlignmentError:
        raise
    except (ValueError, AttributeError):    # a null byte in the path, or no standard input
        raise PhaseAlignmentError('--input: not a usable path', 'file_unreadable') from None


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<32} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    setup, delta, solution = report.setup, report.arrival_delta_ms, report.solution
    lines = [f'Phase alignment: {report.status}' + (f' ({report.preset})' if report.preset else ''),
             f'  Crossover          {setup.crossover_hz:g} Hz, mains {setup.main_filter_type}, subwoofer '
             f"{setup.sub_filter_type}, {setup.topology}, {'measured' if setup.measured else 'synthesized'}",
             '  Arrival            ' + (
                 'not known' if delta is None else f'mains {report.main_arrival_ms:.2f} ms, subwoofer '
                 f'{report.sub_arrival_ms:.2f} ms, difference {_tidy(delta, 2):+.2f} ms'),
             f'  Before             dip {report.baseline.max_dip_db:.2f} dB at '
             f'{report.baseline.max_dip_freq_hz:.4g} Hz, phase '
             f'{_tidy(report.baseline.phase_error_at_xo_deg, 1):+.1f} degrees at the crossover',
             f"  {'Recommended' if report.free_solution is None else 'As requested':<18} {_words(solution)}",
             f'  After              dip {solution.metrics.max_dip_db:.2f} dB, phase '
             f'{_tidy(solution.metrics.phase_error_at_xo_deg, 1):+.1f} degrees, '
             f'{_tidy(report.dip_improvement_db, 2):+.2f} dB better',
             f"  DSP linter         {report.lint['verdict'] if report.lint else 'not run, nothing to load'}", 'Checks:',
             *(f'  [{item.severity}] {item.code}: {item.message}' for item in report.findings)]
    for title, texts in (('Recommendations:', report.recommendations()), ('Assumptions:', ASSUMPTIONS)):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    return '\n'.join([*lines, SAFETY_NOTE])


def _yaml_text(report):
    """The configuration, or for a failure only a comment, so that there is nothing to load."""
    if report.camilladsp_yaml is not None:
        return report.camilladsp_yaml.rstrip('\n')
    return f"# Refused{f' ({report.preset})' if report.preset else ''}: {', '.join(report.codes)}"


def _emit(text, error=False):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:                              # closed before the start
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", error=True)
        self.exit(2)

    def print_help(self, file=None):
        """The help, also if its reader leaves early."""
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.phase_alignment_engine', allow_abbrev=False,
        description='Find the delay and polarity that align a subwoofer with its mains. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='evaluate every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--input', metavar='FILE', help='JSON object with the fields of AlignmentSetup, and optionally '
                       'a preset that they change; - for the standard input')
    how = parser.add_mutually_exclusive_group()
    how.add_argument('--json', action='store_true', help='print JSON')
    how.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    return parser


def _all_text(reports, status, options):
    if options.json:
        return _dump({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                      'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status,
                      'reports': [report.to_dict() for report in reports]})
    if options.emit_yaml:
        return '\n---\n'.join(map(_yaml_text, reports))
    summary = [f'  {report.status}  {report.preset:<32} {report.solution.delay_ms:>7.3f} ms  '
               f'{report.baseline.max_dip_db:>6.2f} -> {report.solution.metrics.max_dip_db:.2f} dB'
               for report in reports]
    return '\n\n'.join([*map(_report_text, reports), '\n'.join(['Summary:', *summary])])


def main(argv=None):
    """Evaluate what was asked for and print it. 0 is pass or warn, 1 fail, 2 invalid values.

    The status stays the same if the reader of the output leaves early.
    """
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.emit_yaml:
            parser.error('--emit-yaml: not allowed with --list-presets')
        _emit(_dump(list_presets()) if options.json else _presets_text())
        return 0
    try:
        if options.all:
            reports = [evaluate_phase_alignment(name) for name in PRESETS]
            status = _worst(report.status for report in reports)
            _emit(_all_text(reports, status, options))
            return 1 if status == 'FAIL' else 0
        values = {'preset': options.preset} if options.input is None else _read_input(options.input)
        report = evaluate_phase_alignment(**values)
    except PhaseAlignmentError as error:
        if options.json:
            _emit(_dump(error_payload(error)))
        _emit(f'error: {error.message}', error=True)
        return 2
    _emit(_dump(report.to_dict()) if options.json else _yaml_text(report) if options.emit_yaml
          else _report_text(report))
    return report.exit_code


if __name__ == '__main__':
    sys.exit(main())
