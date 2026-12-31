"""Group delay and phase alignment of two ways at a crossover: mains with a subwoofer, or woofer with tweeter (stdlib only).

``analyze`` finds the delay and polarity that make both ways add up, ``curve`` tabulates level, phase and group delay from
20 Hz to 20 kHz, and ``dsp_config`` builds the CamillaDSP configuration that does what was reported. Each takes the fields
in FIELDS as keyword arguments and an optional ``preset``, and returns plain JSON types. Everything is calculated from
stated values: this is a synthetic model and no measurement.

Model, with the ``low`` way (subwoofer or woofer) and the ``high`` way (mains or tweeter):

* Each way is the product of its digital filters, evaluated exactly from their biquad coefficients on the unit circle, of
  an ideal box (sealed: second order, ported: fourth order) and of the travel time distance / 343 m/s.
* Group delay is tau(f) = -dphi/domega in ms, from the exact derivative of each filter. Only that of the sum of both ways
  is a central difference of its phase, over 0.02 % of the frequency.
* Both ways are taken as equally loud in their pass-band.

Alignment:

* Delays are whole samples. Every one from 0 to 20 ms on either way is tried with both polarities. The score is
  sum(|L| |H| cos(phase difference)) / sum(|L| |H|) from half to twice the crossover: 1 is in phase, -1 is opposite.
* A delay is never negative. If the low way is late, the high way is delayed instead.
* Normal polarity and then the shortest delay win over a score that is at most 0.02 better.
* If more than 20 ms are needed, the delay stays within one period of 20 ms on that way, as the nearest there is, and FAILs.
  No all-pass is searched then, because it must not hide this.
* An all-pass is only added on request, and only if it takes at least 5 degrees off the worst phase error, does not raise
  the group delay mismatch relative to its threshold, and does not bring the whole system above the audibility threshold
  or further above it.

Judged where the two ways are within 10 dB of each other (outside, a cancellation costs 3.3 dB at most):

* Worst phase error: above 60 degrees WARN, above 120 FAIL. Deepest dip under the sum in phase: above 1.5 dB WARN, above
  6 dB FAIL. Ripple of the sum: above 3 dB WARN, above 9 dB FAIL.
* Difference of the group delays over the audibility threshold: above 1 WARN, above 2 FAIL.
* An alignment that needs more than 20 ms: FAIL.

The audibility threshold is a rule of thumb in the tradition of Blauert and Laws, who tested from 500 Hz up; below that it
is extrapolated, see AUDIBILITY_MS. The excess group delay of the whole
system is reported against it too, but not judged: an ordinary fourth-order crossover in the bass is already near or above
it, and no delay or all-pass can take that away.

A low way without a stated port is accepted, but ``notes`` says that no subsonic high-pass protects it, or that the stated
one was not checked against a port.

Refused with exit status 2 and without any configuration: a delay outside 0 to 20 ms, an EQ or shelf gain above 0 dB, a
shelf Q above 0.7071, a limiter outside -12.0 to -0.1 dBFS, a ported box without a subsonic high-pass at or above
max(18 Hz, 0.7 * port tuning), a tweeter high-pass below 800 Hz, everything else outside NUMBERS, and NaN, infinity, a
bool or a text for a number.

Nothing here opens an audio device or a network connection, plays or applies a setting. Only ``--output`` writes a file that
stays, and never over an existing one. ``dsp-config`` runs ``camilladsp --check`` if that program is installed, on a temporary
file that is deleted afterwards. Exit status: 0 pass or warn, 1 fail, 2 refused.
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

from . import group_delay_advisor as gd
from .dsp_linter import SPEED_OF_SOUND_MPS, analyze_chain_response, lint_dsp_config
from .dynamic_range_compressor_engine import _yaml_lines, parse_yaml

SCHEMA_VERSION = 1
KIND = 'group_delay_phase_alignment'

MAX_DELAY_MS = 20.0
MAX_SHELF_Q = 0.7071
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.7
TWEETER_FLOOR_HZ = 800.0
SUBSONIC_GAP = 1.5                              # the subsonic high-pass stays this factor below the crossover

# Hz and ms, linear between them on logarithmic scales. Held below 50 Hz and above 2 kHz.
AUDIBILITY_MS = ((50.0, 8.0), (100.0, 3.2), (500.0, 2.0), (1000.0, 1.5), (2000.0, 1.0))
SYSTEM_LOW_HZ = 50.0                            # there is no threshold for the whole system below

OVERLAP_DB = 10.0
WARN_PHASE_DEG, FAIL_PHASE_DEG = 60.0, 120.0
WARN_DIP_DB, FAIL_DIP_DB = 1.5, 6.0
WARN_RIPPLE_DB, FAIL_RIPPLE_DB = 3.0, 9.0
WARN_MISMATCH, FAIL_MISMATCH = 1.0, 2.0
NULL_DB, SILENCE_DB = 12.0, -120.0
SCORE_TIE = 0.02
ALLPASS_GAIN_DEG = 5.0
ALLPASS_QS = (0.5, 0.7071, 1.0)
ALLPASS_TRIED = 24

BAND_STEPS = 48                                 # on each side of the crossover, over one octave
CURVE_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0, 630.0,
            800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0, 10000.0, 12500.0,
            16000.0, 20000.0)
SLOPE_STEP = 1e-4
TOLERANCE = 1e-9

# The smallest and the largest value of each number, both allowed, and the unit.
NUMBERS = {
    'crossover_hz': (40.0, 8000.0, 'Hz'), 'low_distance_m': (0.3, 15.0, 'm'), 'high_distance_m': (0.3, 15.0, 'm'),
    'port_tuning_hz': (15.0, 80.0, 'Hz'), 'low_box_hz': (10.0, 150.0, 'Hz'), 'high_box_hz': (20.0, 250.0, 'Hz'),
    'low_box_q': (0.3, 2.0, ''), 'high_box_q': (0.3, 2.0, ''), 'subsonic_hz': (5.0, 120.0, 'Hz'),
    'low_delay_ms': (0.0, MAX_DELAY_MS, 'ms'), 'high_delay_ms': (0.0, MAX_DELAY_MS, 'ms'),
    'eq_freq_hz': (20.0, 20000.0, 'Hz'), 'eq_gain_db': (-24.0, 0.0, 'dB'), 'eq_q': (0.3, 10.0, ''),
    'shelf_freq_hz': (20.0, 500.0, 'Hz'), 'shelf_gain_db': (-24.0, 0.0, 'dB'), 'shelf_q': (0.1, MAX_SHELF_Q, ''),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS')}
CROSSOVER_HZ = {'2.1': (40.0, 200.0), 'biamp': (TWEETER_FLOOR_HZ, 8000.0)}
CHOICES = {'system': tuple(CROSSOVER_HZ), 'crossover_topology': ('LR2', 'LR4', 'LR8', 'BW2', 'BW4'),
           'subsonic_topology': ('BW2', 'BW4'), 'polarity': ('auto', 'normal', 'inverted'),
           'allpass': ('off', 'first', 'second', 'auto'), 'sample_format': ('S16_LE', 'S24_3_LE', 'S32_LE')}
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
FIELDS = (*CHOICES, *NUMBERS, 'sample_rate_hz')
DEFAULTS = {
    'system': '2.1', 'crossover_topology': 'LR4', 'subsonic_topology': 'BW2', 'polarity': 'auto', 'allpass': 'off',
    'sample_format': 'S32_LE', 'low_distance_m': 2.5, 'high_distance_m': 2.5, 'low_box_q': 0.707, 'high_box_q': 0.707,
    'eq_freq_hz': 50.0, 'eq_gain_db': 0.0, 'eq_q': 1.0, 'shelf_freq_hz': 60.0, 'shelf_gain_db': 0.0,
    'shelf_q': MAX_SHELF_Q, 'limiter_dbfs': -1.0, 'sample_rate_hz': 48000}
DEFAULT_CROSSOVER_HZ = {'2.1': 80.0, 'biamp': 2200.0}
WAYS = {'2.1': {'low': 'sub', 'high': 'mains'}, 'biamp': {'low': 'woofer', 'high': 'tweeter'}}
OUTPUTS = {'2.1': {'low': (2,), 'high': (0, 1)}, 'biamp': {'low': (0, 1), 'high': (2, 3)}}
COMBOS = {'LR2': ('LinkwitzRiley', 2), 'LR4': ('LinkwitzRiley', 4), 'LR8': ('LinkwitzRiley', 8),
          'BW2': ('Butterworth', 2), 'BW4': ('Butterworth', 4)}

PRESETS = {
    'sealed-mains-ported-sub': ('2.1: sealed mains and a ported sub at the same distance.', {
        'system': '2.1', 'crossover_hz': 80.0, 'port_tuning_hz': 30.0, 'subsonic_hz': 22.0, 'high_box_hz': 55.0}),
    'sealed-mains-ported-sub-allpass': ('The same, with an all-pass if one helps and is safe.', {
        'system': '2.1', 'crossover_hz': 80.0, 'port_tuning_hz': 30.0, 'subsonic_hz': 22.0, 'high_box_hz': 55.0,
        'allpass': 'auto'}),
    'corner-sub-misaligned': ('2.1: ported sub in the far corner, 2.2 m further away than the mains.', {
        'system': '2.1', 'crossover_hz': 80.0, 'low_distance_m': 4.6, 'high_distance_m': 2.4, 'port_tuning_hz': 28.0,
        'subsonic_hz': 20.0, 'high_box_hz': 60.0, 'eq_freq_hz': 42.0, 'eq_gain_db': -5.0, 'eq_q': 3.0,
        'limiter_dbfs': -3.0}),
    'biamp-2way-crossover-check': ('Active two-way, LR4 at 2200 Hz, woofer 30 mm behind the tweeter.', {
        'system': 'biamp', 'crossover_hz': 2200.0, 'low_distance_m': 2.53, 'high_distance_m': 2.5}),
    'biamp-lr2-polarity': ('Active two-way with LR2, which cancels at the crossover without an inversion.', {
        'system': 'biamp', 'crossover_hz': 2500.0, 'crossover_topology': 'LR2'}),
    'unsafe-delay-refused': ('Sub delay of 25 ms, above 20 ms.', {
        'system': '2.1', 'crossover_hz': 80.0, 'low_delay_ms': 25.0}),
    'unsafe-limiter-refused': ('Limiter at 0 dBFS, above -0.1 dBFS.', {
        'system': '2.1', 'crossover_hz': 80.0, 'limiter_dbfs': 0.0}),
    'unsafe-subsonic-refused': ('Port at 35 Hz with a 20 Hz high-pass, below 24.5 Hz.', {
        'system': '2.1', 'crossover_hz': 80.0, 'port_tuning_hz': 35.0, 'subsonic_hz': 20.0})}

SAFETY_NOTE = 'Synthetic model, not a measurement. No sound was played and no setting was applied.'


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
    except OverflowError:                       # an int that is too large for a float
        return False


def _within(value, name):
    low, high, _ = NUMBERS[name]
    return _is_finite(value) and low <= value <= high


def _number(value, name):
    if not _within(value, name):
        low, high, unit = NUMBERS[name]
        raise PhaseAlignmentError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0                   # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise PhaseAlignmentError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def subsonic_floor_hz(port_tuning_hz):
    """The lowest subsonic high-pass that is accepted for a port: max(18 Hz, 0.7 * tuning)."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * _number(port_tuning_hz, 'port_tuning_hz'))


def _setup(preset, values):
    """The checked fields with the defaults. None counts as not stated."""
    for name in values:
        if name not in FIELDS:
            raise PhaseAlignmentError(f'{ascii(name)[:60]}: is not a known field')
    base = {} if preset is None else PRESETS[_choice(preset, 'preset', PRESETS)][1]
    stated = {**DEFAULTS, **base, **{name: value for name, value in values.items() if value is not None}}
    setup = {name: _choice(stated[name], name, allowed) for name, allowed in CHOICES.items()}
    system = setup['system']
    stated.setdefault('crossover_hz', DEFAULT_CROSSOVER_HZ[system])
    setup.update({name: _number(stated[name], name) for name in NUMBERS if name in stated})
    rate = setup['sample_rate_hz'] = stated['sample_rate_hz']
    if type(rate) is not int or rate not in SAMPLE_RATES:
        raise PhaseAlignmentError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    corner, (low, high) = setup['crossover_hz'], CROSSOVER_HZ[system]
    if not low <= corner <= high:
        raise PhaseAlignmentError(f'crossover_hz: must be from {low:g} to {high:g} Hz with system {system}')
    if 'port_tuning_hz' in setup:
        if 'low_box_hz' in setup:
            raise PhaseAlignmentError('low_box_hz: is for a sealed box, and port_tuning_hz for a ported one; state one')
        floor = subsonic_floor_hz(setup['port_tuning_hz'])
        if setup.get('subsonic_hz', 0.0) < floor - TOLERANCE:
            raise PhaseAlignmentError(f"subsonic_hz: must be stated and at least {floor:g} Hz for a port at "
                                      f"{setup['port_tuning_hz']:g} Hz")
    if setup.get('subsonic_hz', 0.0) * SUBSONIC_GAP > corner:
        raise PhaseAlignmentError(f'subsonic_hz: must be at most {corner / SUBSONIC_GAP:.4g} Hz with this crossover')
    if setup['allpass'] != 'off' and ('low_delay_ms' in setup or 'high_delay_ms' in setup):
        raise PhaseAlignmentError('allpass: cannot be searched with a stated delay')
    return setup


# ---- filters -------------------------------------------------------------------------------------
def allpass_biquad(order, freq_hz, q=MAX_SHELF_Q, sample_rate_hz=48000):
    """(b0, b1, b2, a0, a1, a2) of an all-pass of the first or second order. Its gain is 1 everywhere."""
    if type(order) is not int or order not in (1, 2):
        raise PhaseAlignmentError('order: must be 1 or 2')
    if not all(map(_is_finite, (freq_hz, q, sample_rate_hz))) or not 0 < freq_hz < sample_rate_hz / 2 or q <= 0:
        raise PhaseAlignmentError('freq_hz: must be above 0 and below half the sample rate, with q above 0')
    if order == 1:
        tangent = math.tan(math.pi * freq_hz / sample_rate_hz)
        return tangent - 1, tangent + 1, 0.0, tangent + 1, tangent - 1, 0.0
    angle = 2 * math.pi * freq_hz / sample_rate_hz
    alpha, middle = math.sin(angle) / (2 * q), -2 * math.cos(angle)
    return 1 - alpha, middle, 1 + alpha, 1 + alpha, middle, 1 - alpha


def lowshelf_biquad(freq_hz, q, gain_db, sample_rate_hz=48000):
    """(b0, b1, b2, a0, a1, a2) of a low shelf that only cuts."""
    freq, width = _number(freq_hz, 'shelf_freq_hz'), _number(q, 'shelf_q')
    size, angle = 10 ** (_number(gain_db, 'shelf_gain_db') / 40), 2 * math.pi * freq / sample_rate_hz
    cosine, root = math.cos(angle), math.sqrt(size) * math.sin(angle) / width
    up, down = size + 1, size - 1
    return (size * (up - down * cosine + root), 2 * size * (down - up * cosine), size * (up - down * cosine - root),
            up + down * cosine + root, -2 * (down + up * cosine), up + down * cosine - root)


def _sections(setup, way, allpass=None):
    """The biquads of all digital filters of one way."""
    rate = setup['sample_rate_hz']
    found = list(gd.crossover_biquads(setup['crossover_topology'], 'lowpass' if way == 'low' else 'highpass',
                                      setup['crossover_hz'], rate))
    if way == 'low':
        if 'subsonic_hz' in setup:
            found += gd.crossover_biquads(setup['subsonic_topology'], 'highpass', setup['subsonic_hz'], rate)
        if setup['eq_gain_db'] < 0:
            found.append(gd.peaking_biquad(setup['eq_freq_hz'], setup['eq_q'], setup['eq_gain_db'], rate))
        if setup['shelf_gain_db'] < 0:
            found.append(lowshelf_biquad(setup['shelf_freq_hz'], setup['shelf_q'], setup['shelf_gain_db'], rate))
    if allpass and allpass['way'] == way:
        found.append(allpass_biquad(allpass['order'], allpass['freq_hz'], allpass['q'], rate))
    return found


def _way_response(setup, way, freq):
    """The Response of the filters and the box of one way, without all-pass, delay and distance."""
    whole = gd.cascade_response(_sections(setup, way), freq, setup['sample_rate_hz'])
    if way == 'low' and 'port_tuning_hz' in setup:
        whole += gd.ported_response(freq, setup['port_tuning_hz'])
    elif way + '_box_hz' in setup:
        whole += gd.sealed_response(freq, setup[way + '_box_hz'], setup[way + '_box_q'])
    return whole


def _complex(response):
    return cmath.rect(10 ** (response.magnitude_db / 20), response.phase_rad)


def _late_ms(setup):
    """How much later the sound of the low way arrives than that of the high way, only from the distances."""
    return (setup['low_distance_m'] - setup['high_distance_m']) / SPEED_OF_SOUND_MPS * 1000


class _Model:
    """Both ways at the frequencies that are needed, calculated once. ``late`` is the extra travel time of a way."""

    def __init__(self, setup):
        self.setup, self.rate = setup, setup['sample_rate_hz']
        late = _late_ms(setup)
        self.late = {'low': max(late, 0.0), 'high': max(-late, 0.0)}
        corner = setup['crossover_hz']
        self.band = [corner * 2 ** (step / BAND_STEPS) for step in range(-BAND_STEPS, BAND_STEPS + 1)]
        self.wide = [point for point in CURVE_HZ if point >= SYSTEM_LOW_HZ]
        self.wide = sorted({*self.wide, *(point for point in self.band if SYSTEM_LOW_HZ <= point <= CURVE_HZ[-1])})
        self.fixed = {}

    def fixed_response(self, way, freq):
        key = way, freq
        if key not in self.fixed:
            whole = _way_response(self.setup, way, freq)
            self.fixed[key] = _complex(whole), whole.group_delay_ms
        return self.fixed[key]

    def way(self, plan, way, freq):
        """(complex response, group delay in ms) of one way with everything that the plan adds, and its distance."""
        value, delay = self.fixed_response(way, freq)
        allpass = plan['allpass']
        if allpass and allpass['way'] == way:
            extra = gd.biquad_response(allpass_biquad(allpass['order'], allpass['freq_hz'], allpass['q'], self.rate),
                                       freq, self.rate)
            value, delay = value * _complex(extra), delay + extra.group_delay_ms
        wait = self.late[way] + 1000 * plan[way + '_samples'] / self.rate
        sign = -1 if way == 'low' and plan['low_inverted'] else 1
        return sign * value * cmath.exp(-2j * math.pi * freq * wait / 1000), delay + wait

    def total(self, plan, freq):
        return self.way(plan, 'low', freq)[0] + self.way(plan, 'high', freq)[0]

    def total_delay_ms(self, plan, freq):
        """The group delay of the sum of both ways."""
        above, below = (self.total(plan, freq * (1 + side * SLOPE_STEP)) for side in (1, -1))
        return -1000 * cmath.phase(above / below) / (4 * math.pi * freq * SLOPE_STEP) if below else math.inf


def _plan(low_samples=0, high_samples=0, low_inverted=False, allpass=None):
    return {'low_samples': low_samples, 'high_samples': high_samples, 'low_inverted': low_inverted, 'allpass': allpass}


# ---- audibility and sums -------------------------------------------------------------------------
def audibility_threshold_ms(freq_hz):
    """The group delay in ms that is taken as just audible, for 20 Hz to 20 kHz."""
    if not _is_finite(freq_hz) or not 20 <= freq_hz <= 20000:
        raise PhaseAlignmentError('freq_hz: must be a finite number from 20 to 20000 Hz')
    freq = min(max(freq_hz, AUDIBILITY_MS[0][0]), AUDIBILITY_MS[-1][0])
    for (low, first), (high, second) in zip(AUDIBILITY_MS, AUDIBILITY_MS[1:]):
        if freq <= high:
            break
    return first * (second / first) ** (math.log(freq / low) / math.log(high / low))


def _db(size):
    return max(20 * math.log10(size), SILENCE_DB) if size > 0 else SILENCE_DB


def sum_level_db(phase_difference_deg, level_difference_db=0.0):
    """The level of two tones together, relative to the louder one: +6.02 dB for equal ones in phase."""
    if not _is_finite(phase_difference_deg) or not _is_finite(level_difference_db):
        raise PhaseAlignmentError('phase_difference_deg and level_difference_db: must be finite numbers')
    size = abs(1 + cmath.rect(10 ** (-abs(level_difference_db) / 20), math.radians(phase_difference_deg)))
    return _db(size if size > 1e-12 else 0.0)


def _phase_deg(value):
    """From above -180 to 180 degrees, so that float noise does not decide the sign of an opposite phase."""
    degrees = math.degrees(cmath.phase(value))
    return 180.0 if degrees < -180 + 1e-6 else degrees


def _state(loss):
    return 'null' if loss >= NULL_DB else 'dip' if loss > WARN_DIP_DB else 'in_phase'


def _metrics(model, plan):
    """Everything that is judged, for one plan and not rounded."""
    corner, rows = model.setup['crossover_hz'], []
    for freq in model.band:
        (low, low_ms), (high, high_ms) = (model.way(plan, way, freq) for way in ('low', 'high'))
        together = abs(low) + abs(high)
        rows.append({'freq': freq, 'apart_db': abs(_db(abs(low)) - _db(abs(high))), 'sum_db': _db(abs(low + high)),
                     'loss': min(_db(together) - _db(abs(low + high)), -SILENCE_DB),
                     'phase': _phase_deg(low * high.conjugate()), 'low_ms': low_ms, 'high_ms': high_ms})
    center = rows[BAND_STEPS]
    overlap = [row for row in rows if row['apart_db'] <= OVERLAP_DB] or [center]
    threshold = {row['freq']: audibility_threshold_ms(row['freq']) for row in overlap}

    def worst_of(size):
        """The row with the largest value. Of equal ones, but for float noise, it is the one next to the crossover."""
        return max(overlap, key=lambda row: (round(size(row), 6), -abs(round(math.log2(row['freq'] / corner), 6))))

    phase = worst_of(lambda row: abs(row['phase']))
    dip = worst_of(lambda row: row['loss'])
    gap = worst_of(lambda row: abs(row['low_ms'] - row['high_ms']) / threshold[row['freq']])
    mismatch = abs(gap['low_ms'] - gap['high_ms'])
    result = {
        'state_at_crossover': _state(center['loss']), 'sum_at_crossover_db': center['sum_db'],
        'loss_at_crossover_db': center['loss'], 'phase_error_at_crossover_deg': center['phase'],
        'low_group_delay_ms': center['low_ms'], 'high_group_delay_ms': center['high_ms'],
        'overlap_hz': [overlap[0]['freq'], overlap[-1]['freq']],
        'worst_phase_error_deg': abs(phase['phase']), 'worst_phase_error_hz': phase['freq'],
        'deepest_dip_db': dip['loss'], 'deepest_dip_hz': dip['freq'],
        'ripple_db': max(row['sum_db'] for row in overlap) - min(row['sum_db'] for row in overlap),
        'group_delay_mismatch_ms': mismatch, 'group_delay_mismatch_hz': gap['freq'],
        'group_delay_threshold_ms': threshold[gap['freq']],
        'group_delay_margin_ms': threshold[gap['freq']] - mismatch}
    reference = model.total_delay_ms(plan, model.wide[-1])
    worst = None
    for freq in model.wide:
        low, high = (model.way(plan, way, freq)[0] for way in ('low', 'high'))
        if abs(low + high) >= 0.1 * (abs(low) + abs(high)):         # in a null the group delay has no meaning
            excess, limit = abs(model.total_delay_ms(plan, freq) - reference), audibility_threshold_ms(freq)
            if worst is None or excess / limit > worst[0] / worst[1]:
                worst = excess, limit, freq
    result.update(system_excess_ms=worst[0], system_excess_hz=worst[2], system_threshold_ms=worst[1],
                  system_margin_ms=worst[1] - worst[0])
    return result


# ---- search --------------------------------------------------------------------------------------
def _pairs(model, allpass=None):
    """(angle per sample, L * conj(H)) over the band, and the sum of the sizes. A later low way turns L backwards."""
    plan = _plan(allpass=allpass)
    pairs = []
    for freq in model.band[::2]:
        product = model.way(plan, 'low', freq)[0] * model.way(plan, 'high', freq)[0].conjugate()
        pairs.append((2 * math.pi * freq / model.rate, product))
    return pairs, sum(abs(product) for _, product in pairs)


def _score(pairs, total, samples):
    """From -1 to 1 for normal polarity, with the low way delayed by ``samples``; negative ones delay the high way."""
    return sum((product * cmath.exp(-1j * angle * samples)).real for angle, product in pairs) / total


def _best(scores, polarity):
    """(samples, inverted, score) of the best peak: normal polarity, then the shortest delay, win a tie."""
    signs = {'auto': (1, -1), 'normal': (1,), 'inverted': (-1,)}[polarity]
    offsets, peaks = sorted(scores), []
    for sign in signs:
        for index, offset in enumerate(offsets):
            value = sign * scores[offset]
            near = [sign * scores[other] for other in offsets[max(index - 1, 0):index + 2]]
            if value >= max(near):
                peaks.append((offset, sign < 0, value))
    top = max(value for *_, value in peaks)
    return min((peak for peak in peaks if peak[2] >= top - SCORE_TIE),
               key=lambda peak: (peak[1], abs(peak[0]), -peak[2]))


def _max_samples(rate):
    return math.floor(MAX_DELAY_MS * rate / 1000 + TOLERANCE)


def _shifted(samples, inverted, allpass=None):
    return _plan(max(samples, 0), max(-samples, 0), inverted, allpass)


def _align(model):
    """(plan, delay in ms that would be needed without the limit; negative delays the high way)."""
    limit, polarity = _max_samples(model.rate), model.setup['polarity']
    pairs, total = _pairs(model)
    reach = limit + math.ceil(abs(_late_ms(model.setup)) * model.rate / 1000)
    scores = {samples: _score(pairs, total, samples) for samples in range(-reach, reach + 1)}
    needed = found = _best(scores, polarity)
    if abs(needed[0]) > limit:
        side, period = (1 if needed[0] > 0 else -1), model.rate / model.setup['crossover_hz']
        found = _best({n: score for n, score in scores.items() if limit - period <= n * side <= limit}, polarity)
    return _shifted(*found[:2]), 1000 * needed[0] / model.rate


def _stated_plan(model):
    """The plan with the delays that were stated, and with the better polarity if none was."""
    setup, limit = model.setup, _max_samples(model.rate)
    low, high = (min(round(setup.get(way + '_delay_ms', 0.0) * model.rate / 1000), limit) for way in ('low', 'high'))
    pairs, total = _pairs(model)
    inverted = setup['polarity'] == 'inverted' or (
        setup['polarity'] == 'auto' and _score(pairs, total, low - high) < -SCORE_TIE / 2)
    return _plan(low, high, inverted)


def _allpass_choices(model):
    corner, wanted = model.setup['crossover_hz'], model.setup['allpass']
    for step in range(-8, 9):
        freq = round(corner * 2 ** (step / 4), 2)
        if CURVE_HZ[0] <= freq <= model.rate / 4:
            for way in ('low', 'high'):
                if wanted in ('first', 'auto'):
                    yield {'way': way, 'order': 1, 'freq_hz': freq, 'q': 0.5}     # the q has no effect
                if wanted in ('second', 'auto'):
                    yield from ({'way': way, 'order': 2, 'freq_hz': freq, 'q': q} for q in ALLPASS_QS)


def _with_allpass(model, base, before):
    """(plan, why) with the best all-pass that keeps the rules, or the plan as it was."""
    limit, polarity = _max_samples(model.rate), 'inverted' if base['low_inverted'] else 'normal'
    middle, period = base['low_samples'] - base['high_samples'], model.rate / model.setup['crossover_hz']
    step, found = max(1, round(period / 24)), []
    for allpass in _allpass_choices(model):
        pairs, total = _pairs(model, allpass)
        rough = [n for n in range(middle - round(period), middle + round(period) + 1, step) if abs(n) <= limit]
        first = _best({n: _score(pairs, total, n) for n in rough}, polarity)[0]
        fine = [n for n in range(first - step, first + step + 1) if abs(n) <= limit]
        samples, inverted, score = _best({n: _score(pairs, total, n) for n in fine}, polarity)
        found.append((score, samples, inverted, allpass))
    found.sort(key=lambda item: -item[0])
    system = before['system_excess_ms'] / before['system_threshold_ms']
    mismatch = before['group_delay_mismatch_ms'] / before['group_delay_threshold_ms']
    for _, samples, inverted, allpass in found[:ALLPASS_TRIED]:
        plan = _shifted(samples, inverted, allpass)
        after = _metrics(model, plan)
        if (after['worst_phase_error_deg'] <= before['worst_phase_error_deg'] - ALLPASS_GAIN_DEG
                and after['group_delay_mismatch_ms'] / after['group_delay_threshold_ms'] <= mismatch + TOLERANCE
                and after['system_excess_ms'] / after['system_threshold_ms'] <= max(system, 1.0) + TOLERANCE):
            return plan, (f"Takes the worst phase error from {before['worst_phase_error_deg']:.1f} to "
                          f"{after['worst_phase_error_deg']:.1f} degrees.")
    return base, 'No all-pass lowers the phase error enough without more group delay, so none is used.'


# ---- judging -------------------------------------------------------------------------------------
def _worst(verdicts):
    return max(verdicts, key=('pass', 'warn', 'fail').index, default='pass')


def _above(value, warn, fail):
    return 'fail' if value > fail + TOLERANCE else 'warn' if value > warn + TOLERANCE else 'pass'


def _findings(setup, result, needed):
    names = WAYS[setup['system']]
    change = ('Leave the delays and the polarity out, so that the best ones are found.' if needed is None else
              'Try another crossover frequency or topology, or other positions.')
    found = [
        ('phase', _above(result['worst_phase_error_deg'], WARN_PHASE_DEG, FAIL_PHASE_DEG),
         f"The worst phase error is {result['worst_phase_error_deg']:.1f} degrees at "
         f"{result['worst_phase_error_hz']:.0f} Hz (at most {WARN_PHASE_DEG:g}).",
         change),
        ('dip', _above(result['deepest_dip_db'], WARN_DIP_DB, FAIL_DIP_DB),
         f"The deepest dip is {result['deepest_dip_db']:.1f} dB at {result['deepest_dip_hz']:.0f} Hz (at most "
         f'{WARN_DIP_DB:g} dB).', 'Do not fill a cancellation with EQ; correct the delay or the polarity.'),
        ('ripple', _above(result['ripple_db'], WARN_RIPPLE_DB, FAIL_RIPPLE_DB),
         f"The sum varies by {result['ripple_db']:.1f} dB from {result['overlap_hz'][0]:.0f} to "
         f"{result['overlap_hz'][1]:.0f} Hz (at most {WARN_RIPPLE_DB:g} dB).", change),
        ('group_delay', _above(result['group_delay_mismatch_ms'] / result['group_delay_threshold_ms'], WARN_MISMATCH,
                               FAIL_MISMATCH),
         f"The ways differ by {result['group_delay_mismatch_ms']:.2f} ms at {result['group_delay_mismatch_hz']:.0f} Hz "
         f"(threshold {result['group_delay_threshold_ms']:.2f} ms).",
         change)]
    if needed is not None:
        late = names['high'] if needed < 0 else names['low']
        found.append(('delay_range', 'fail' if abs(needed) > MAX_DELAY_MS + TOLERANCE else 'pass',
                      f'The alignment needs {abs(needed):.3f} ms on the {late} (at most {MAX_DELAY_MS:g} ms).',
                      'Move the speakers to similar distances.'))
    return [{'check': check, 'verdict': verdict, 'message': message, 'advice': advice if verdict != 'pass' else None}
            for check, verdict, message, advice in found]


def _notes(setup, result):
    """What is not judged but must be known: a low way that may be a port without protection, and the whole system."""
    notes, name = [], WAYS[setup['system']]['low']
    if 'port_tuning_hz' not in setup:
        where = f"{name} (output {' and '.join(map(str, OUTPUTS[setup['system']]['low']))})"
        notes.append((
            f"The subsonic high-pass at {setup['subsonic_hz']:g} Hz on the {where} was not checked against a port, because no "
            'port tuning was stated. ' if 'subsonic_hz' in setup else
            f'No subsonic high-pass is applied to the {where}, because no port tuning was stated. ')
            + f'If the {name} is ported, state --port-tuning-hz and --subsonic-hz, or it can be damaged below its tuning.')
    if result['system_margin_ms'] < 0:
        notes.append(
            f"The whole system is {-result['system_margin_ms']:.2f} ms above the audibility threshold at "
            f"{result['system_excess_hz']:.0f} Hz. This is not judged: it comes mostly from the crossover, the subsonic "
            'filter and the boxes, which no alignment takes away.')
    return notes


def _tidy(value):
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_tidy(item) for item in value]
    return round(value, 6) + 0.0 if type(value) is float else value


def _judge(preset, values):
    """(setup, model, plan, report)."""
    setup = _setup(preset, values)
    model, needed, reason = _Model(setup), None, 'Not requested.'
    if 'low_delay_ms' in setup or 'high_delay_ms' in setup:
        plan = _stated_plan(model)
    else:
        plan, needed = _align(model)
        if setup['allpass'] != 'off' and abs(needed) > MAX_DELAY_MS + TOLERANCE:
            reason = f'Not searched, because the alignment needs more than {MAX_DELAY_MS:g} ms without one.'
        elif setup['allpass'] != 'off':
            plan, reason = _with_allpass(model, plan, _metrics(model, plan))
            if plan['allpass']:
                needed = 1000 * (plan['low_samples'] - plan['high_samples']) / model.rate
    before, after = _metrics(model, _plan()), _metrics(model, plan)
    findings = _findings(setup, after, needed)
    verdict = _worst([item['verdict'] for item in findings])
    names = WAYS[setup['system']]
    source = 'stated' if needed is None else 'optimal' if abs(needed) <= MAX_DELAY_MS + TOLERANCE else 'limited'
    ms = {way: 1000 * plan[way + '_samples'] / model.rate for way in names}
    report = {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'verdict': verdict, 'ok': verdict != 'fail',
        'refused': False, 'synthetic': True, 'inputs': dict(setup), 'ways': dict(names),
        'alignment': {
            'source': source, 'low_delay_ms': ms['low'], 'high_delay_ms': ms['high'],
            'low_delay_samples': plan['low_samples'], 'high_delay_samples': plan['high_samples'],
            'delayed_way': ' and '.join(names[way] for way in names if plan[way + '_samples']) or None,
            'low_polarity': 'inverted' if plan['low_inverted'] else 'normal', 'high_polarity': 'normal'},
        'allpass': {'used': plan['allpass'] is not None, 'filter': plan['allpass'], 'reason': reason},
        'before': before, 'after': after, 'findings': findings,
        'recommendations': list(dict.fromkeys(item['advice'] for item in findings if item['advice'])),
        'notes': _notes(setup, after),
        'safety_note': SAFETY_NOTE}
    return setup, model, plan, _tidy(report)


def analyze(preset=None, **values):
    """The alignment of the two ways, before and after, with its verdict."""
    return _judge(preset, values)[3]


def curve(preset=None, **values):
    """The report of ``analyze`` with level, phase and group delay of each way as ``points``."""
    setup, model, plan, report = _judge(preset, values)
    points = []
    for freq in sorted({*CURVE_HZ, setup['crossover_hz']}):
        point = {'freq_hz': freq}
        for way in ('low', 'high'):
            value, delay = model.way(plan, way, freq)
            point.update({way + '_db': _db(abs(value)), way + '_phase_deg': math.degrees(cmath.phase(value)),
                          way + '_group_delay_ms': delay})
        points.append({**point, 'sum_db': _db(abs(model.total(plan, freq))),
                       'threshold_ms': audibility_threshold_ms(freq)})
    return {**report, 'points': _tidy(points)}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _filter(kind, **parameters):
    return {'type': kind, 'parameters': _tidy(parameters)}


def _combo(topology, side, freq):
    family, order = COMBOS[topology]
    return _filter('BiquadCombo', type=family + side, freq=freq, order=order)


def _build(setup, plan):
    """The configuration of a plan as a dict."""
    names, outputs, filters, chains = WAYS[setup['system']], OUTPUTS[setup['system']], {}, {}
    for way, name in names.items():
        own = {}
        if way == 'low':
            if 'subsonic_hz' in setup:
                own['subsonic_highpass'] = _combo(setup['subsonic_topology'], 'Highpass', setup['subsonic_hz'])
            own['lowpass'] = _combo(setup['crossover_topology'], 'Lowpass', setup['crossover_hz'])
            if setup['eq_gain_db'] < 0:
                own['eq_cut'] = _filter('Biquad', type='Peaking', freq=setup['eq_freq_hz'], gain=setup['eq_gain_db'],
                                        q=setup['eq_q'])
            if setup['shelf_gain_db'] < 0:
                own['shelf_cut'] = _filter('Biquad', type='Lowshelf', freq=setup['shelf_freq_hz'],
                                           gain=setup['shelf_gain_db'], q=setup['shelf_q'])
        else:
            own['highpass'] = _combo(setup['crossover_topology'], 'Highpass', setup['crossover_hz'])
        allpass = plan['allpass']
        if allpass and allpass['way'] == way:
            own['allpass'] = (_filter('Biquad', type='AllpassFO', freq=allpass['freq_hz']) if allpass['order'] == 1 else
                              _filter('Biquad', type='Allpass', freq=allpass['freq_hz'], q=allpass['q']))
        own['delay'] = _filter('Delay', delay=1000 * plan[way + '_samples'] / setup['sample_rate_hz'], unit='ms')
        filters.update({f'{name}_{key}': item for key, item in own.items()})
        chains.update(dict.fromkeys(outputs[way], [f'{name}_{key}' for key in own]))
    filters['output_limiter'] = _filter('Limiter', clip_limit=setup['limiter_dbfs'], soft_clip=False)
    mapping = []
    for channel in sorted(chains):
        low = channel in outputs['low']
        mono = setup['system'] == '2.1' and low
        sources = [{'channel': source, 'gain': -6.0206 if mono else 0.0, 'inverted': low and plan['low_inverted']}
                   for source in ((0, 1) if mono else (channel % 2,))]
        mapping.append({'dest': channel, 'sources': sources})
    devices = {'samplerate': setup['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0}
    for side, count, device in (('capture', 2, 'hw:Loopback,1'), ('playback', len(chains), 'hw:0')):
        devices[side] = {'type': 'Alsa', 'channels': count, 'device': device, 'format': setup['sample_format']}
    return {'devices': devices, 'filters': filters,
            'mixers': {'split': {'channels': {'in': 2, 'out': len(chains)}, 'mapping': mapping}},
            'pipeline': [{'type': 'Mixer', 'name': 'split'},
                         *({'type': 'Filter', 'channels': [channel], 'names': [*chains[channel], 'output_limiter']}
                           for channel in sorted(chains))]}


def _require(condition, message):
    if not condition:
        raise PhaseAlignmentError(f'camilladsp: {message}', 'unsafe_config')


def assert_safe_config(config, system='2.1', port_tuning_hz=None):
    """Check every safety rule on a finished configuration, whatever it was built from."""
    _choice(system, 'system', CHOICES['system'])
    floor = None if port_tuning_hz is None else subsonic_floor_hz(port_tuning_hz)
    try:
        _check_config(config, system, floor)
    except PhaseAlignmentError:
        raise
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):   # a part is missing or of another type
        _require(False, 'the configuration is not complete')


# The parameters of each filter that is allowed, and the range of each number.
_PASSES = {f'{family}{side}' for family in ('LinkwitzRiley', 'Butterworth') for side in ('Lowpass', 'Highpass')}
_BIQUADS = {'Peaking': {'freq', 'gain', 'q'}, 'Lowshelf': {'freq', 'gain', 'q'}, 'Allpass': {'freq', 'q'},
            'AllpassFO': {'freq'}}


def _check_filter(name, item, rate):
    kind, parameters = item['type'], item['parameters']
    subtype, keys = parameters.get('type'), set(parameters) - {'type'}
    _require(set(item) == {'type', 'parameters'}, f'{name}: has an unknown field')
    if 'freq' in parameters:
        _require(_is_finite(parameters['freq']) and 0 < parameters['freq'] < rate / 2, f'{name}: the frequency is wrong')
    if kind == 'Biquad':
        _require(subtype in _BIQUADS and keys == _BIQUADS[subtype], f'{name}: is not an allowed cut or all-pass')
        if 'gain' in keys:
            _require(_within(parameters['gain'], 'eq_gain_db'), f'{name}: the gain must be 0 dB or below')
        if 'q' in keys:
            _require(_within(parameters['q'], 'shelf_q' if subtype == 'Lowshelf' else 'eq_q'), f'{name}: the Q is wrong')
    elif kind == 'BiquadCombo':                 # others, like GraphicEqualizer, can boost
        _require(subtype in _PASSES and keys == {'freq', 'order'} and type(parameters['order']) is int
                 and parameters['order'] in (2, 4, 8), f'{name}: is not an allowed crossover')
    elif kind == 'Delay':
        _require(keys == {'delay', 'unit'} and parameters['unit'] == 'ms' and subtype is None
                 and _within(parameters['delay'], 'low_delay_ms'), f'{name}: the delay must be 0 to 20 ms')
    elif kind == 'Limiter':
        _require(keys == {'clip_limit', 'soft_clip'} and parameters['soft_clip'] is False
                 and _within(parameters['clip_limit'], 'limiter_dbfs'), f'{name}: must be from -12 to -0.1 dBFS')
    else:
        _require(False, f'{name}: {ascii(kind)[:40]} is not allowed')


def _check_config(config, system, floor):
    _require(set(config) == {'devices', 'filters', 'mixers', 'pipeline'}, 'has an unknown or missing part')
    devices, filters, outputs = config['devices'], config['filters'], OUTPUTS[system]
    count = sum(map(len, outputs.values()))
    _require(type(devices['samplerate']) is int and devices['samplerate'] in SAMPLE_RATES, 'the sample rate is wrong')
    _require(_is_finite(devices.get('volume_limit')) and devices['volume_limit'] <= 0, 'volume_limit must be 0 dB or below')
    _require((devices['capture']['channels'], devices['playback']['channels']) == (2, count), 'the channels are wrong')
    for name, item in filters.items():
        _check_filter(name, item, devices['samplerate'])
    split, = config['mixers'].values()
    _require([output['dest'] for output in split['mapping']] == list(range(count)), 'the mixer has other outputs')
    for output in split['mapping']:
        gains = [source['gain'] for source in output['sources']]
        _require(all(set(source) == {'channel', 'gain', 'inverted'} and type(source['inverted']) is bool
                     for source in output['sources']), 'a mixer source has an unknown field')
        _require(gains and all(_is_finite(gain) and -100 <= gain <= 0 for gain in gains)
                 and sum(10 ** (gain / 20) for gain in gains) <= 1 + 1e-6, 'the mixer can add gain')
    first, *rest = config['pipeline']
    _require(first == {'type': 'Mixer', 'name': next(iter(config['mixers']))}, 'the mixer must be the first step')
    _require([step.get('channels') for step in rest] == [[channel] for channel in range(count)]
             and all(set(step) == {'type', 'channels', 'names'} and step['type'] == 'Filter' for step in rest),
             'every output needs exactly one step with its filters')
    for channel, step in enumerate(rest):
        used = [filters[name] for name in step['names']]
        _require([item['type'] for item in used].count('Limiter') == 1 and used[-1]['type'] == 'Limiter',
                 f'output {channel}: one Limiter must be the last filter')
        _require(sum(item['parameters']['delay'] for item in used if item['type'] == 'Delay') <= MAX_DELAY_MS,
                 f'output {channel}: the delays are above 20 ms in all')
        corner = max((item['parameters']['freq'] for item in used
                      if str(item['parameters'].get('type')).endswith('Highpass')), default=0.0)
        if channel in outputs['low']:
            _require(floor is None or corner >= floor - 1e-6,
                     f'output {channel}: a ported box needs a high-pass of at least {floor or 0:g} Hz')
        elif system == 'biamp':
            _require(corner >= TWEETER_FLOOR_HZ, f'output {channel}: a tweeter needs a high-pass of at least 800 Hz')


def lint_config(config, system='2.1', port_tuning_hz=None):
    """The report of the DSP linter of this repository."""
    options = {'speaker_mode': system}
    if system == 'biamp':
        options['tweeter_channels'] = list(OUTPUTS[system]['high'])
    if port_tuning_hz is not None:
        options.update(ported_sub_channels=list(OUTPUTS[system]['low']), port_tuning_hz=port_tuning_hz)
    return lint_dsp_config(config, max_gain_db=0.0, **options)


def _assert_implements(config, setup, plan):
    """The response of the configuration, from the separate model of the DSP linter, must be the one that was reported."""
    rate, corner = setup['sample_rate_hz'], setup['crossover_hz']
    points = [corner * factor for factor in (0.5, 0.8, 1.0, 1.25, 2.0)]
    channels = {item['channel']: item for item in analyze_chain_response(config, frequencies_hz=points)['channels']}
    for way, outputs in OUTPUTS[setup['system']].items():
        sections = _sections(setup, way, plan['allpass'])
        for index, freq in enumerate(points):
            wanted = _complex(gd.cascade_response(sections, freq, rate)) * cmath.exp(
                -2j * math.pi * freq * plan[way + '_samples'] / rate)
            wanted *= -1 if way == 'low' and plan['low_inverted'] else 1
            for channel in outputs:
                level, phase = (channels[channel][key][index] for key in ('magnitude_db', 'phase_deg'))
                made = cmath.rect(10 ** (level / 20), math.radians(phase or 0.0))
                _require(abs(made - wanted) <= 1e-3 * abs(wanted) + 1e-9,
                         f'output {channel} does not do what was reported at {freq:g} Hz')


def render_yaml(config, system='2.1', port_tuning_hz=None):
    """The YAML of a configuration. It is read back and checked again, so that the text itself is what was verified."""
    text = '\n'.join(_yaml_lines(config)) + '\n'
    try:
        again = parse_yaml(text)
    except ValueError:
        again = None
    _require(again == config, 'the YAML does not say the same as the configuration')
    assert_safe_config(again, system, port_tuning_hz)
    return text


def camilladsp_check(text):
    """What ``camilladsp --check`` says to this YAML: ``passed``, ``failed``, or ``skipped`` if it is not installed."""
    program = shutil.which('camilladsp')
    if program is None:
        return {'status': 'skipped', 'detail': 'camilladsp is not installed'}
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'config.yml')
            with open(path, 'w', encoding='utf-8') as file:
                file.write(text)
            try:
                done = subprocess.run([program, '--check', path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, timeout=20)
            except (OSError, subprocess.TimeoutExpired) as error:
                return {'status': 'failed', 'detail': f'camilladsp could not be run ({type(error).__name__})'}
    except OSError as error:                    # no folder for temporary files, or a full disk
        return {'status': 'failed', 'detail': f'its temporary file cannot be used ({type(error).__name__})'}
    return {'status': 'failed' if done.returncode else 'passed', 'detail': f'exit status {done.returncode}'}


def dsp_config(preset=None, **values):
    """The report of ``analyze`` with ``camilladsp_yaml``, ``camilladsp_config`` and the checks of them.

    With the verdict ``fail`` there is no configuration.
    """
    setup, _, plan, report = _judge(preset, values)
    if not report['ok']:
        return {**report, 'camilladsp_yaml': None, 'camilladsp_config': None, 'linter': None, 'camilladsp_check': None}
    system, tuning = setup['system'], setup.get('port_tuning_hz')
    config = _build(setup, plan)
    text = render_yaml(config, system, tuning)
    linter = lint_config(config, system, tuning)
    _require(linter['verdict'] == 'pass' and not linter['violations'] and not linter['warnings'],
             'the DSP linter has findings')
    _assert_implements(config, setup, plan)
    check = camilladsp_check(text)
    _require(check['status'] != 'failed', f"camilladsp --check did not pass ({check['detail']})")
    return {**report, 'camilladsp_yaml': text, 'camilladsp_config': config, 'camilladsp_check': check, 'linter': {
        name: linter[name] for name in ('verdict', 'violations', 'warnings')}}


ACTIONS = {'analyze': analyze, 'curve': curve, 'dsp-config': dsp_config}


def _refusal(error, preset=None):
    preset = preset if type(preset) is str and preset in PRESETS else None
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'verdict': 'fail', 'ok': False,
            'refused': True, 'synthetic': True, 'error': error_payload(error), 'safety_note': SAFETY_NOTE}


def list_presets():
    """Every preset with its description, verdict and values."""
    found = []
    for name, (description, values) in PRESETS.items():
        try:
            verdict = analyze(name)['verdict']
        except PhaseAlignmentError:
            verdict = 'refused'
        found.append({'name': name, 'description': description, 'verdict': verdict, 'values': dict(values)})
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': found}


def thresholds():
    """Every limit of the verdicts and of the accepted values."""
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND + '_thresholds',
        'audibility_ms': [{'freq_hz': freq, 'threshold_ms': value} for freq, value in AUDIBILITY_MS],
        'verdicts': {name: {'warn_above': warn, 'fail_above': fail} for name, warn, fail in (
            ('worst_phase_error_deg', WARN_PHASE_DEG, FAIL_PHASE_DEG), ('deepest_dip_db', WARN_DIP_DB, FAIL_DIP_DB),
            ('ripple_db', WARN_RIPPLE_DB, FAIL_RIPPLE_DB), ('group_delay_ratio', WARN_MISMATCH, FAIL_MISMATCH))},
        'subsonic_floor': {'min_hz': SUBSONIC_FLOOR_HZ, 'share_of_port_tuning': SUBSONIC_SHARE},
        'crossover_hz': {name: list(limits) for name, limits in CROSSOVER_HZ.items()},
        'limits': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in NUMBERS.items()},
        'choices': {**{name: list(allowed) for name, allowed in CHOICES.items()}, 'sample_rate_hz': list(SAMPLE_RATES)},
        'defaults': dict(DEFAULTS)}


# ---- command line --------------------------------------------------------------------------------
def _write(text, stream):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)  # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not isinstance(error, BrokenPipeError) and stream is not sys.stderr:     # such as a full disk
            _complain(f"output: cannot be written ({error.strerror or 'output error'})")
            sys.exit(2)


def _complain(message):
    text = ' '.join(message.split())            # an argument can have escape sequences for the terminal
    _write('error: ' + ''.join(char if char.isprintable() else '?' for char in text), sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(message)
        self.exit(2)


_HELP = {
    'low_distance_m': 'listener to sub or woofer', 'high_distance_m': 'listener to mains or tweeter',
    'port_tuning_hz': 'tuning of a ported sub or woofer, needs --subsonic-hz',
    'low_box_hz': 'resonance of a sealed sub or woofer', 'high_box_hz': 'resonance of sealed mains',
    'low_delay_ms': 'judge this delay instead of the best one', 'high_delay_ms': 'judge this delay instead of the best one',
    'eq_gain_db': 'peaking cut on the low way', 'shelf_gain_db': 'low shelf cut on the low way',
    'polarity': 'of the low way', 'allpass': 'search for an all-pass that helps'}


def _parser():
    epilog = 'Exit status: 0 pass or warn, 1 fail, 2 refused values or wrong arguments.'
    parser = _Parser(prog='python3 -m garage_audio.group_delay_phase_alignment_engine', allow_abbrev=False, epilog=epilog,
                     description='Aligns two ways at a crossover by delay and polarity. A model, not a measurement.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for command, text in (('analyze', 'find and judge the alignment'),
                          ('curve', 'print level, phase and group delay from 20 Hz to 20 kHz'),
                          ('dsp-config', 'print a CamillaDSP configuration')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False,
                                  epilog=epilog)
        sub.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        for name in FIELDS:
            if name in NUMBERS:
                kind, (low, high, unit) = float, NUMBERS[name]
                about = f'{low:g} to {high:g} {unit}'.rstrip()
            else:
                kind = int if name == 'sample_rate_hz' else str
                about = ', '.join(map(str, CHOICES.get(name, SAMPLE_RATES)))
            sub.add_argument('--' + name.replace('_', '-'), dest=name, type=kind, metavar='NAME' if kind is str else 'N',
                             help=f'{_HELP[name]}: {about}' if name in _HELP else about)
        sub.add_argument('--json', action='store_true', help='print JSON')
        if command == 'dsp-config':
            sub.add_argument('--output', metavar='FILE', help='write the YAML to this new file and print the report')
    for command, text in (('presets', 'list the presets and their verdicts'), ('thresholds', 'print all limits')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False)
        sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _alignment_text(report):
    ways, setup, align = report['ways'], report['inputs'], report['alignment']
    allpass = report['allpass']
    lines = [f"Alignment: {report['verdict'].upper()}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Crossover    {setup['crossover_topology']} at {setup['crossover_hz']:g} Hz, {ways['low']} with "
             f"{ways['high']}",
             f"  Delay        {ways['low']} {align['low_delay_ms']:.3f} ms, {ways['high']} {align['high_delay_ms']:.3f} ms "
             f"({align['source']})",
             f"  Polarity     {ways['low']} {align['low_polarity']}, {ways['high']} {align['high_polarity']}"]
    if allpass['used']:
        item = allpass['filter']
        lines.append(f"  All-pass     order {item['order']} at {item['freq_hz']:g} Hz"
                     + (f", Q {item['q']:g}" if item['order'] == 2 else '') + f" on the {ways[item['way']]}")
    elif setup['allpass'] != 'off':
        lines.append('  All-pass     none')
    return lines


def _analysis_text(report):
    before, after, lines = report['before'], report['after'], _alignment_text(report)
    lines.append('                             before     after')
    for label, key, digits, unit in (
            ('Sum at the crossover', 'sum_at_crossover_db', 1, 'dB'),
            ('Phase error there', 'phase_error_at_crossover_deg', 1, 'deg'),
            ('Worst phase error', 'worst_phase_error_deg', 1, 'deg'), ('Deepest dip', 'deepest_dip_db', 1, 'dB'),
            ('Ripple of the sum', 'ripple_db', 1, 'dB'), ('Group delay mismatch', 'group_delay_mismatch_ms', 2, 'ms'),
            ('Group delay margin', 'group_delay_margin_ms', 2, 'ms'),
            ('System margin (info)', 'system_margin_ms', 2, 'ms')):
        first, second = (round(item[key], digits) + 0.0 for item in (before, after))
        lines.append(f'  {label:<22} {first:>9.{digits}f} {second:>9.{digits}f} {unit}')
    lines += [f"  {'State there':<22} {before['state_at_crossover']:>9} {after['state_at_crossover']:>9}", 'Checks:',
              *(f"  [{item['verdict'].upper()}] {item['check']}: {item['message']}" for item in report['findings'])]
    if report['inputs']['allpass'] != 'off':
        lines.append(f"All-pass: {report['allpass']['reason']}")
    lines += [f'Note: {text}' for text in report['notes']]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _shown(level):
    """A level with one decimal, and never -0.0."""
    return f'{round(level, 1) + 0.0:>8.1f}'


def _curve_text(report):
    ways = report['ways']
    lines = [*_alignment_text(report), f"{'':>10}{ways['low']:>22}{'':>8}{ways['high']:>22}",
             '      Hz       dB    deg       ms       dB    deg       ms   sum dB  threshold ms']
    for point in report['points']:
        cells = [f'{point["freq_hz"]:>8g}']
        for way in ('low', 'high'):
            cells.append(f"{_shown(point[way + '_db'])} {point[way + '_phase_deg']:>6.0f} "
                         f"{point[way + '_group_delay_ms']:>8.2f}")
        lines.append(' '.join([*cells, f"{_shown(point['sum_db'])} {point['threshold_ms']:>13.2f}"]))
    return '\n'.join([*lines, report['safety_note']])


def _config_text(report):
    """YAML with everything else as comments, so that it can be written to a file as it is."""
    notes = _alignment_text(report)
    if report['camilladsp_yaml'] is None:
        notes.append('There is no configuration, because the verdict is fail:')
    else:
        linter, check = report['linter'], report['camilladsp_check']
        notes += [f"  DSP linter   {linter['verdict']}, {len(linter['violations'])} errors, "
                  f"{len(linter['warnings'])} warnings",
                  f"  camilladsp   --check {check['status']} ({check['detail']})"]
    notes += [f"  [{item['verdict'].upper()}] {item['check']}: {item['message']}" for item in report['findings']
              if item['verdict'] != 'pass']
    notes += [f'Note: {text}' for text in report['notes']]
    if report['camilladsp_yaml'] is not None:
        notes.append('Set the device names before use, and start at a low volume.')
    return '\n'.join([*(f'# {line}' for line in [*notes, report['safety_note']]),
                      *(report['camilladsp_yaml'] or '').splitlines()])


_TEXTS = {'analyze': _analysis_text, 'curve': _curve_text, 'dsp-config': _config_text}


def _thresholds_text(limits):
    lines = ['Audibility of group delay:',
             *(f"  {item['freq_hz']:>5g} Hz  {item['threshold_ms']:g} ms" for item in limits['audibility_ms']),
             'Verdicts:',
             *(f"  {name:<22} WARN above {item['warn_above']:g}, FAIL above {item['fail_above']:g}"
               for name, item in limits['verdicts'].items()),
             'Accepted values (outside is refused):',
             *(f"  {name:<18} {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
               for name, item in limits['limits'].items()),
             *(f"  {name:<18} {', '.join(map(str, allowed))}" for name, allowed in limits['choices'].items()),
             f'With a port, subsonic_hz is at least max({SUBSONIC_FLOOR_HZ:g} Hz, {SUBSONIC_SHARE:g} * port_tuning_hz).']
    return '\n'.join(lines)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _save(text, path):
    """Write a new file. An existing one is never replaced, and a part of one is not left behind."""
    try:
        with open(path, 'x', encoding='utf-8') as file:
            try:
                file.write(text)
                file.flush()
            except OSError:
                os.unlink(path)
                raise
    except (OSError, ValueError) as error:      # ValueError: a NUL in the path
        raise PhaseAlignmentError(f"output: cannot be written ({getattr(error, 'strerror', None) or 'bad name'})",
                                  'output_error') from None


def _execute(options):
    """The text to print and the exit status."""
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'thresholds':
        return _dump(thresholds()) if as_json else _thresholds_text(thresholds()), 0
    if command == 'presets':
        found = list_presets()
        return _dump(found) if as_json else '\n'.join(
            f"{item['verdict'].upper():<7}  {item['name']:<31}  {item['description']}" for item in found['presets']), 0
    preset, path = options.pop('preset'), options.pop('output', None)
    report = ACTIONS[command](preset, **options)
    if path is not None and report['ok']:
        _save(_config_text(report) + '\n', path)
        return _dump(report) if as_json else _analysis_text(report), 0
    return _dump(report) if as_json else _TEXTS[command](report), 0 if report['ok'] else 1


def main(argv=None):
    """Run a command and print its result. 0 is pass or warn, 1 fail, 2 refused.

    A refusal is one line on stderr, or with ``--json`` an object on stdout and nothing on stderr.
    """
    options = vars(_parser().parse_args(argv))
    as_json, preset = options['json'], options.get('preset')
    try:
        text, status = _execute(options)
    except PhaseAlignmentError as error:
        if as_json:
            _write(_dump(_refusal(error, preset)), sys.stdout)
        else:
            _complain(error.message)
        return 2
    _write(text, sys.stdout)
    return status


if __name__ == '__main__':
    sys.exit(main())
