"""Cut-only ISO 226 loudness-compensated volume, volume ladder, exposure guard and CamillaDSP YAML (stdlib only).

``contour_report``, ``ladder_report``, ``dose_report`` and ``emit_yaml_report`` take an ``EngineConfig`` from
``build_config(preset=None, **values)`` and return plain JSON. ``main`` is the command line:

    python3 -m garage_audio.loudness_contour_engine {contour,ladder,dose,emit-yaml,presets} ...

Compensation:

* Contours are those of ISO 226:2003, the default, or ISO 226:2023, linear over log frequency between the 29 bands.
* Delta(f) = (L(f, target) - L(f, reference)) - (target - reference), so it is 0 dB at 1000 Hz. It is multiplied by
  ``strength``.
* The curve is moved down by max(0, its peak), so that the filters only have to cut. That midrange loss is given back by
  a smaller volume cut and never by a boost: the master gain is target - reference minus the filters at 1000 Hz, and
  at most 0 dB.
* The reference level is the SPL at 1000 Hz with 0 dB in this chain. So a target above it cannot be reached by cuts:
  the master gain stays at 0 dB and it warns.
* ``fit`` compares filters and master gain, without the high-pass, with the moved curve from 20 Hz to 12.5 kHz.

Protection:

* A Butterworth high-pass of 24 dB/octave is always there: at 20 Hz or above for a sealed box, at 0.7 * Fb or above for
  a ported one (default 0.8 * Fb).
* No filter and no gain is above 0 dB. A shelf with a Q above 0.7071 is refused as well, as it rises above 0 dB. The
  whole chain is evaluated at 44100, 48000 and 96000 Hz and must stay at or below 0 dB within 1e-6 dB.
* The limiter ceiling is -12.0 to -0.1 dBFS, a delay 0 to 20 ms and a session at most 240 min.
* Quiet hours limit the level, by lowering it (``clamp``) or by failing (``flag``). The clock is not read: state ``at``.

Exposure, 100 % being the daily limit: NIOSH takes 85 dB for 8 h and halves the time every 3 dB, OSHA takes 90 dB and
5 dB. All levels count for both, without the lower thresholds of the regulations, so these never hide a dose.

Exit status, also if the reader of a pipe has left: 0 pass or warn, 1 a safety limit is violated, 2 unusable input. A
usable number beyond a safety limit (a positive gain, a limiter at 0 dBFS) is 1; NaN, a bool, a text or a number outside
the range of the model is 2, and so is an output that cannot be written, as on a full disk.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only a stated JSON
configuration is read.
"""
from __future__ import annotations

import argparse
import cmath
import dataclasses
import functools
import json
import math
import os
import re
import stat
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1

# f_hz, alpha_f, L_U, T_f. Table 1 of ISO 226:2003.
ISO226_2003 = (
    (20.0, 0.532, -31.6, 78.5), (25.0, 0.506, -27.2, 68.7), (31.5, 0.480, -23.0, 59.5), (40.0, 0.455, -19.1, 51.1),
    (50.0, 0.432, -15.9, 44.0), (63.0, 0.409, -13.0, 37.5), (80.0, 0.387, -10.3, 31.5), (100.0, 0.367, -8.1, 26.5),
    (125.0, 0.349, -6.2, 22.1), (160.0, 0.330, -4.5, 17.9), (200.0, 0.315, -3.1, 14.4), (250.0, 0.301, -2.0, 11.4),
    (315.0, 0.288, -1.1, 8.6), (400.0, 0.276, -0.4, 6.2), (500.0, 0.267, 0.0, 4.4), (630.0, 0.259, 0.3, 3.0),
    (800.0, 0.253, 0.5, 2.2), (1000.0, 0.250, 0.0, 2.4), (1250.0, 0.246, -2.7, 3.5), (1600.0, 0.244, -4.1, 1.7),
    (2000.0, 0.243, -1.0, -1.3), (2500.0, 0.243, 1.7, -4.2), (3150.0, 0.243, 2.5, -6.0), (4000.0, 0.242, 1.2, -5.4),
    (5000.0, 0.242, -2.1, -1.5), (6300.0, 0.245, -7.1, 6.0), (8000.0, 0.254, -11.2, 12.6),
    (10000.0, 0.271, -10.7, 13.9), (12500.0, 0.301, -3.1, 12.3))
# Table 1 of ISO 226:2023, from the public preview of its final proof (ISO/PRF 226).
ISO226_2023 = (
    (20.0, 0.635, -31.5, 78.1), (25.0, 0.602, -27.2, 68.7), (31.5, 0.569, -23.1, 59.5), (40.0, 0.537, -19.3, 51.1),
    (50.0, 0.509, -16.1, 44.0), (63.0, 0.482, -13.1, 37.5), (80.0, 0.456, -10.4, 31.5), (100.0, 0.433, -8.2, 26.5),
    (125.0, 0.412, -6.3, 22.1), (160.0, 0.391, -4.6, 17.9), (200.0, 0.373, -3.2, 14.4), (250.0, 0.357, -2.1, 11.4),
    (315.0, 0.343, -1.2, 8.6), (400.0, 0.330, -0.5, 6.2), (500.0, 0.320, 0.0, 4.4), (630.0, 0.311, 0.4, 3.0),
    (800.0, 0.303, 0.5, 2.2), (1000.0, 0.300, 0.0, 2.4), (1250.0, 0.295, -2.7, 3.5), (1600.0, 0.292, -4.2, 1.7),
    (2000.0, 0.290, -1.2, -1.3), (2500.0, 0.290, 1.4, -4.2), (3150.0, 0.289, 2.3, -6.0), (4000.0, 0.289, 1.0, -5.4),
    (5000.0, 0.289, -2.3, -1.5), (6300.0, 0.293, -7.2, 6.0), (8000.0, 0.303, -11.2, 12.6),
    (10000.0, 0.323, -10.9, 13.9), (12500.0, 0.354, -3.5, 12.3))
ISO226_TABLES = {'2003': ISO226_2003, '2023': ISO226_2023}
STANDARDS = tuple(ISO226_TABLES)
ANCHORS_HZ = tuple(row[0] for row in ISO226_2003)
FIT_HZ = tuple(sorted((*ANCHORS_HZ, *(math.sqrt(low * high) for low, high in zip(ANCHORS_HZ, ANCHORS_HZ[1:])))))
REFERENCE_HZ = 1000.0

# What the model takes, both ends allowed. Anything else is unusable input.
LIMITS = {
    'phon': (20.0, 100.0, 'phon'), 'freq_hz': (ANCHORS_HZ[0], ANCHORS_HZ[-1], 'Hz'),
    'target_spl_db': (45.0, 95.0, 'dB SPL'), 'reference_spl_db': (45.0, 95.0, 'dB SPL'),
    'steps_spl_db': (45.0, 95.0, 'dB SPL'), 'quiet_max_spl_db': (45.0, 95.0, 'dB SPL'),
    'strength': (0.0, 1.0, ''), 'port_tuning_hz': (15.0, 100.0, 'Hz'), 'subsonic_hpf_hz': (1.0, 200.0, 'Hz'),
    'source_peak_dbfs': (-60.0, 0.0, 'dBFS'), 'session_minutes': (0.1, 1440.0, 'min'),
    'level_db': (0.0, 140.0, 'dB SPL'), 'response_hz': (0.0, 48000.0, 'Hz')}
SAMPLE_RATES_HZ = (44100, 48000, 96000)
ENCLOSURES, QUIET_MODES = ('sealed', 'ported'), ('clamp', 'flag')
MAX_STEPS, MAX_EXTRA_BANDS, MAX_CHANNELS = 32, 16, 32
DEFAULT_STEPS = (55.0, 60.0, 65.0, 70.0, 75.0, 80.0, 85.0)

# Safety limits. A usable number beyond one of them is a violation.
CUT_TOLERANCE_DB = 1e-6
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)                      # as audio_config.ALIGNMENT_LIMITS['delay_ms']
PLAY_CAP_MIN = 240.0
SEALED_HPF_HZ, PORTED_HPF_RATIO, PORTED_HPF_DEFAULT_RATIO = 20.0, 0.7, 0.8
MAX_SHELF_Q = 0.7071068                     # a shelf of a higher Q rises above 0 dB
LOWEST_GAIN_DB = -60.0
HPF_ORDER = 4
HPF_QS = tuple(1 / (2 * math.sin(math.pi / HPF_ORDER * (index + 0.5))) for index in range(HPF_ORDER // 2))

NIOSH, OSHA = (85.0, 3.0), (90.0, 5.0)      # level for 8 hours, exchange rate
DOSE_WARN_PCT, DOSE_FAIL_PCT, SUSTAINED_WARN_DB = 50.0, 100.0, 80.0
QUIET_DEFAULTS = {'quiet_start': '22:00', 'quiet_end': '07:00', 'quiet_max_spl_db': 68.0, 'quiet_mode': 'clamp'}

MAX_JSON_BYTES, MAX_JSON_DEPTH = 1024 * 1024, 32

# The filters that the fit can use: name, type, freq, Q. The low shelves are for a target above the reference.
BAND_TYPES = ('Lowshelf', 'Highshelf', 'Peaking')
BANK = (('loudness_low_1', 'Lowshelf', 35.0, 0.6), ('loudness_low_2', 'Lowshelf', 110.0, 0.5),
        ('loudness_low_3', 'Lowshelf', 320.0, 0.5), ('loudness_slope_1', 'Highshelf', 60.0, 0.5),
        ('loudness_slope_2', 'Highshelf', 150.0, 0.5), ('loudness_mid', 'Peaking', 1300.0, 1.0),
        ('loudness_presence_1', 'Peaking', 3300.0, 1.0), ('loudness_presence_2', 'Peaking', 5000.0, 1.2),
        ('loudness_treble', 'Highshelf', 10000.0, 0.7071))
BAND_LIMITS = {'freq_hz': (10.0, 20000.0, 'Hz'), 'q': (0.1, 20.0, '')}
LOWEST_FIT_DB, MIN_CUT_DB = -30.0, 0.1      # a smaller cut is left out

PRESETS = {
    'morning-coffee': {
        'description': 'quiet music next to the first coffee, sealed speakers',
        'target_spl_db': 62.0, 'reference_spl_db': 80.0, 'session_minutes': 60.0,
        'steps_spl_db': [50.0, 55.0, 60.0, 65.0]},
    'workshop-daytime': {
        'description': 'background music for hand-tool work during the day',
        'target_spl_db': 72.0, 'reference_spl_db': 80.0, 'session_minutes': 180.0,
        'steps_spl_db': [60.0, 65.0, 70.0, 75.0]},
    'woodshop-high-noise': {
        'description': 'music over machine noise; the dose of the machines is not in it, so wear protection',
        'target_spl_db': 82.0, 'reference_spl_db': 88.0, 'strength': 0.5, 'subsonic_hpf_hz': 35.0,
        'limiter_dbfs': -3.0, 'session_minutes': 90.0, 'steps_spl_db': [70.0, 74.0, 78.0, 82.0]},
    'late-night-quiet': {
        'description': 'late at night with quiet hours of at most 60 dB SPL from 22:00 to 07:00',
        'target_spl_db': 58.0, 'reference_spl_db': 80.0, 'limiter_dbfs': -6.0, 'session_minutes': 90.0,
        'steps_spl_db': [45.0, 50.0, 55.0, 60.0, 65.0], 'quiet_start': '22:00', 'quiet_end': '07:00',
        'quiet_max_spl_db': 60.0, 'at': '23:00'},
    'garage-party-safe': {
        'description': 'a loud but time-limited party, below half of the daily NIOSH dose',
        'target_spl_db': 84.0, 'reference_spl_db': 88.0, 'strength': 0.5, 'subsonic_hpf_hz': 30.0,
        'limiter_dbfs': -2.0, 'session_minutes': 180.0, 'steps_spl_db': [70.0, 75.0, 80.0, 84.0]},
    'ported-sub-cinema': {
        'description': 'films with a ported subwoofer tuned to 28 Hz, protected below its tuning',
        'target_spl_db': 74.0, 'reference_spl_db': 85.0, 'enclosure': 'ported', 'port_tuning_hz': 28.0,
        'subsonic_hpf_hz': 23.0, 'session_minutes': 150.0, 'steps_spl_db': [60.0, 65.0, 70.0, 75.0, 80.0]},
    'nearfield-workbench': {
        'description': 'small sealed speakers close to the workbench, high-passed at 45 Hz',
        'target_spl_db': 66.0, 'reference_spl_db': 78.0, 'subsonic_hpf_hz': 45.0, 'session_minutes': 120.0,
        'steps_spl_db': [55.0, 60.0, 65.0, 70.0]},
}

SEVERITIES = ('PASS', 'WARN', 'FAIL')
NOTES = (
    'ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to 25 years. Take '
    'the curve as a starting point.',
    'ISO 226 gives its formula for 20 to 90 phon, and only to 80 phon above 4000 Hz. Beyond that the contours are '
    'extrapolated.',
    'The reference level must be measured at the listening position with 0 dB in this chain. All levels depend on it.',
    'The dose takes the stated level as a steady A-weighted one and counts nothing but this session.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is an estimate and not a measurement. '
               'Turn the amplifier down before you load a new configuration, and raise it slowly.')


class LoudnessEngineError(ValueError):
    """Unusable input, with a stable ``code``."""

    exit_status = 2

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class SafetyViolation(LoudnessEngineError):
    """Usable input that asks for something beyond a safety limit."""

    exit_status = 1

    def __init__(self, message, code='SAFETY_VIOLATION'):
        super().__init__(message, code)


def error_payload(error):
    """A LoudnessEngineError as plain JSON; the verdict is FAIL for a violation and ERROR for unusable input."""
    return {'ok': False, 'verdict': 'FAIL' if isinstance(error, SafetyViolation) else 'ERROR', 'code': error.code,
            'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    """A finite float; a bool, NaN, an infinity, a text or an integer too large for a float is refused."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:
        pass
    raise LoudnessEngineError(f'{name}: must be a finite number')


def _within(value, name, limits):
    low, high, unit = limits
    number = _finite(value, name)
    if not low <= number <= high:
        raise LoudnessEngineError(f'{name}: must be from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return number


def _number(value, name):
    return _within(value, name, LIMITS[name])


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise LoudnessEngineError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _whole(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise LoudnessEngineError(f'{name}: must be a whole number from {low} to {high}')
    return value


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES_HZ:
        raise LoudnessEngineError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    return value


def check_cut_db(value, name='gain_db'):
    """A gain that only cuts. One above 0 dB is a violation."""
    gain = _finite(value, name)
    if gain > 0:
        raise SafetyViolation(f'{name}: {gain:.10g} dB is a boost; only 0 dB or below is allowed', 'POSITIVE_GAIN')
    if gain < LOWEST_GAIN_DB:
        raise LoudnessEngineError(f'{name}: must be from {LOWEST_GAIN_DB:g} to 0 dB')
    return gain


def check_limiter_dbfs(value):
    """A limiter ceiling from -12.0 to -0.1 dBFS."""
    ceiling = _finite(value, 'limiter_dbfs')
    if not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
        raise SafetyViolation(f'limiter_dbfs: {ceiling:.10g} dBFS is outside {LIMITER_DBFS[0]:.1f} to '
                              f'{LIMITER_DBFS[1]:.1f} dBFS', 'LIMITER_OUT_OF_BOUNDS')
    return ceiling


def check_delay_ms(value):
    """A delay from 0 to 20 ms."""
    delay = _finite(value, 'delay_ms')
    if not DELAY_MS[0] <= delay <= DELAY_MS[1]:
        raise SafetyViolation(f'delay_ms: {delay:.10g} ms is outside {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms',
                              'DELAY_OUT_OF_BOUNDS')
    return delay


def check_band(band, name='band'):
    """A band {'type', 'freq_hz', 'q', 'gain_db'} (and optionally 'name') that only cuts, at every frequency."""
    if type(band) is not dict or set(band) - {'name'} != {'type', 'freq_hz', 'q', 'gain_db'}:
        raise LoudnessEngineError(f'{name}: must be an object with exactly type, freq_hz, q and gain_db')
    kind = _choice(band['type'], f'{name}.type', BAND_TYPES)
    freq, q = (_within(band[key], f'{name}.{key}', BAND_LIMITS[key]) for key in ('freq_hz', 'q'))
    gain = check_cut_db(band['gain_db'], f'{name}.gain_db')
    if kind != 'Peaking' and q > MAX_SHELF_Q:
        raise SafetyViolation(f'{name}.q: a shelf with a Q of {q:g} rises above 0 dB; at most 0.7071 is allowed',
                              'SHELF_RESONANCE')
    return {'type': kind, 'freq_hz': freq, 'q': q, 'gain_db': gain}


def subsonic_floor_hz(enclosure, port_tuning_hz=None):
    """The lowest corner that the subsonic high-pass may have."""
    if _choice(enclosure, 'enclosure', ENCLOSURES) == 'sealed':
        if port_tuning_hz is not None:
            raise LoudnessEngineError('port_tuning_hz: a sealed box has no port')
        return SEALED_HPF_HZ
    if port_tuning_hz is None:
        raise LoudnessEngineError('port_tuning_hz: is required for a ported box', 'missing_field')
    return PORTED_HPF_RATIO * _number(port_tuning_hz, 'port_tuning_hz')


def resolve_subsonic_hpf_hz(enclosure, port_tuning_hz=None, stated_hz=None):
    """The corner of the subsonic high-pass: the stated one if it is safe, or the default."""
    floor = subsonic_floor_hz(enclosure, port_tuning_hz)
    if stated_hz is None:
        return floor if enclosure == 'sealed' else math.ceil(PORTED_HPF_DEFAULT_RATIO * port_tuning_hz * 10 - 1e-6) / 10
    corner = _number(stated_hz, 'subsonic_hpf_hz')
    if corner < floor - 1e-9:
        reason = (f'the lowest for a port tuned to {port_tuning_hz:g} Hz' if enclosure == 'ported'
                  else 'the lowest for a sealed box')
        raise SafetyViolation(f'subsonic_hpf_hz: {corner:.10g} Hz is below {floor:.10g} Hz, {reason}',
                              'SUBSONIC_UNSAFE')
    return corner


def parse_clock(value, name='at'):
    """The minute of the day of a 24-hour 'HH:MM'."""
    if type(value) is not str or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise LoudnessEngineError(f'{name}: must be a time from 00:00 to 23:59')
    return int(value[:2]) * 60 + int(value[3:])


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """Rounded JSON types."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


# ---- contours ------------------------------------------------------------------------------------
def _anchor_spl_db(row, phon, standard):
    freq, alpha, transfer, threshold = row
    if freq == REFERENCE_HZ:                # the definition of the phon; the formula of 2003 is 0.02 dB off
        return phon
    if standard == '2003':
        loudness = (4.47e-3 * (10 ** (0.025 * phon) - 1.15)
                    + (0.4 * 10 ** ((threshold + transfer) / 10 - 9)) ** alpha)
        return 10 / alpha * math.log10(loudness) - transfer + 94
    loudness = (4e-10 ** (0.3 - alpha) * (10 ** (0.03 * phon) - 10 ** 0.072)
                + 10 ** (alpha * (threshold + transfer) / 10))
    return 10 / alpha * math.log10(loudness) - transfer


def _spl_db(freq, phon, standard):
    table = ISO226_TABLES[standard]
    for low, high in zip(table, table[1:]):
        if freq <= high[0]:
            break
    if freq in (low[0], high[0]):
        return _anchor_spl_db(low if freq == low[0] else high, phon, standard)
    part = math.log(freq / low[0]) / math.log(high[0] / low[0])
    return (1 - part) * _anchor_spl_db(low, phon, standard) + part * _anchor_spl_db(high, phon, standard)


def iso226_spl_db(freq_hz, phon, standard='2003'):
    """The level in dB SPL at which a tone of ``freq_hz`` is as loud as ``phon``."""
    return _spl_db(_number(freq_hz, 'freq_hz'), _number(phon, 'phon'), _choice(standard, 'standard', STANDARDS))


def _delta_db(freq, target, reference, standard):
    return (_spl_db(freq, target, standard) - _spl_db(freq, reference, standard)) - (target - reference) + 0.0


def contour_delta_db(freq_hz, target_spl_db, reference_spl_db=80.0, standard='2003'):
    """How much more level than 1000 Hz a frequency needs at the target, to sound as at the reference level."""
    return _delta_db(_number(freq_hz, 'freq_hz'), _number(target_spl_db, 'target_spl_db'),
                     _number(reference_spl_db, 'reference_spl_db'), _choice(standard, 'standard', STANDARDS))


def _curve(target, reference, strength, standard):
    """(peak, moved curve at FIT_HZ). The peak is at least 0, as the curve is 0 dB at 1000 Hz."""
    curve = [strength * _delta_db(freq, target, reference, standard) for freq in FIT_HZ]
    peak = max(0.0, *curve)
    return peak, tuple(value - peak + 0.0 for value in curve)


def shifted_target_db(freq_hz, target_spl_db, reference_spl_db=80.0, strength=0.75, standard='2003'):
    """The compensation, moved down so that its peak is 0 dB. Never above 0 dB."""
    share = _number(strength, 'strength')
    delta = share * contour_delta_db(freq_hz, target_spl_db, reference_spl_db, standard)
    return min(0.0, delta - _curve(float(target_spl_db), float(reference_spl_db), share, standard)[0]) + 0.0


# ---- filters -------------------------------------------------------------------------------------
def _coefficients(kind, freq, q, gain, rate):
    """(b0, b1, b2, a1, a2) of the Audio EQ Cookbook, normalized to a0 = 1."""
    omega = 2 * math.pi * freq / rate
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain / 40)
    if kind == 'Highpass':
        b, a = ((1 + cosine) / 2, -(1 + cosine), (1 + cosine) / 2), (1 + alpha, -2 * cosine, 1 - alpha)
    elif kind == 'Peaking':
        b = 1 + alpha * size, -2 * cosine, 1 - alpha * size
        a = 1 + alpha / size, -2 * cosine, 1 - alpha / size
    else:
        side, root = 1 if kind == 'Highshelf' else -1, 2 * math.sqrt(size) * alpha
        up, down = size + 1, (size - 1) * side
        b = (size * (up + down * cosine + root), -2 * size * (down + up * cosine), size * (up + down * cosine - root))
        a = up - down * cosine + root, 2 * (down - up * cosine), up - down * cosine - root
    return tuple(value / a[0] for value in (*b, a[1], a[2]))


def _section_db(section, freq, rate):
    b0, b1, b2, a1, a2 = section
    z = cmath.exp(-2j * math.pi * freq / rate)
    size = abs((b0 + z * (b1 + z * b2)) / (1 + z * (a1 + z * a2)))
    return 20 * math.log10(size) if size > 1e-15 else -300.0


def biquad_coefficients(band, sample_rate_hz=48000):
    """(b0, b1, b2, a1, a2) of a cut-only band, with a0 = 1."""
    found, rate = check_band(band), _sample_rate(sample_rate_hz)
    return _coefficients(found['type'], found['freq_hz'], found['q'], found['gain_db'], rate)


def _response_hz(value, rate):
    freq = _number(value, 'response_hz')
    if freq > rate / 2:
        raise LoudnessEngineError(f'response_hz: must be at most {rate / 2:g} Hz, half of the sample rate')
    return freq


def biquad_response_db(band, freq_hz, sample_rate_hz=48000):
    """The exact magnitude in dB of a cut-only band, from its digital transfer function."""
    section = biquad_coefficients(band, sample_rate_hz)
    return _section_db(section, _response_hz(freq_hz, sample_rate_hz), sample_rate_hz)


def _chain(bands, corner, rate):
    """The sections of the bands and of the high-pass, if there is one."""
    found = [_coefficients(band['type'], band['freq_hz'], band['q'], band['gain_db'], rate) for band in bands]
    if corner is not None:
        found += [_coefficients('Highpass', corner, q, 0.0, rate) for q in HPF_QS]
    return found


def _chain_db(sections, gain, freq, rate):
    return max(-300.0, gain + math.fsum(_section_db(section, freq, rate) for section in sections))


def chain_response_db(freq_hz, bands=(), master_gain_db=0.0, subsonic_hpf_hz=None, sample_rate_hz=48000):
    """The magnitude in dB of cut-only bands, a master gain and a 24 dB/octave Butterworth high-pass in series."""
    rate = _sample_rate(sample_rate_hz)
    checked = [check_band(band, f'bands[{index}]') for index, band in enumerate(bands)]
    corner = None if subsonic_hpf_hz is None else _number(subsonic_hpf_hz, 'subsonic_hpf_hz')
    return _chain_db(_chain(checked, corner, rate), check_cut_db(master_gain_db, 'master_gain_db'),
                     _response_hz(freq_hz, rate), rate) + 0.0


@functools.lru_cache(maxsize=8)
def _sweep_hz(rate):
    """0 Hz, 36 points per octave from 1 Hz up to half the sample rate, and the bands of the standard."""
    top = rate / 2
    count = math.ceil(math.log2(top) * 36)
    return tuple(sorted({0.0, *ANCHORS_HZ, *(top ** (index / count) for index in range(count)), top}))


def verify_cut_only(bands, master_gain_db, subsonic_hpf_hz):
    """{sample rate: {'peak_db', 'peak_freq_hz', 'cut_only'}} of the whole chain, from 0 Hz to half of each rate."""
    result = {}
    for rate in SAMPLE_RATES_HZ:
        sections = _chain(bands, subsonic_hpf_hz, rate)
        points = sorted({*_sweep_hz(rate), *(band['freq_hz'] for band in bands)})
        peak, freq = max((_chain_db(sections, master_gain_db, point, rate), point) for point in points)
        result[str(rate)] = {'peak_db': peak, 'peak_freq_hz': freq, 'cut_only': peak <= CUT_TOLERANCE_DB}
    return result


def _solve(bank, goal, rate):
    """The least-squares gains of the bank, none above 0 dB, by coordinate descent.

    The shape of a filter, its response over its gain, changes little with the gain. So it is taken as fixed for each
    round and calculated again for the next one.
    """
    gains = [-1.0] * len(bank)
    for _ in range(6):
        shapes = []
        for (_, kind, freq, q), gain in zip(bank, gains):
            trial = min(gain, -0.5)
            section = _coefficients(kind, freq, q, trial, rate)
            shapes.append([_section_db(section, point, rate) / trial for point in FIT_HZ])
        products = [[math.fsum(map(float.__mul__, one, two)) for two in shapes] for one in shapes]
        wanted = [math.fsum(map(float.__mul__, shape, goal)) for shape in shapes]
        for _ in range(300):
            moved = 0.0
            for index, row in enumerate(products):
                rest = wanted[index] - sum(map(float.__mul__, row, gains)) + row[index] * gains[index]
                gain = max(LOWEST_FIT_DB, min(0.0, rest / (row[index] + 1e-3)))
                moved, gains[index] = max(moved, abs(gain - gains[index])), gain
            if moved < 1e-4:
                break
    return gains


@functools.lru_cache(maxsize=1024)
def _fit(target, reference, strength, standard, rate):
    """((name, type, freq, q, gain), ...) that follow the moved curve."""
    peak, goal = _curve(target, reference, strength, standard)
    if min(goal) > -MIN_CUT_DB:
        return ()
    bank = [item for item, gain in zip(BANK, _solve(BANK, goal, rate)) if gain <= -MIN_CUT_DB]
    return tuple((*item, _tidy(gain, 2)) for item, gain in zip(bank, _solve(bank, goal, rate)) if gain <= -0.005)


def fit_bands(target_spl_db, reference_spl_db=80.0, strength=0.75, standard='2003', sample_rate_hz=48000):
    """The cut-only bands for one level, as a list of {'name', 'type', 'freq_hz', 'q', 'gain_db'}."""
    found = _fit(_number(target_spl_db, 'target_spl_db'), _number(reference_spl_db, 'reference_spl_db'),
                 _number(strength, 'strength'), _choice(standard, 'standard', STANDARDS), _sample_rate(sample_rate_hz))
    return [dict(zip(('name', 'type', 'freq_hz', 'q', 'gain_db'), item)) for item in found]


# ---- exposure ------------------------------------------------------------------------------------
def _dose_pct(level, minutes, criterion):
    return 100 * minutes / 480 * 2 ** ((level - criterion[0]) / criterion[1])


def niosh_dose_pct(level_db, minutes):
    """The share in % of the daily NIOSH limit: 85 dB for 8 hours, half the time for every 3 dB."""
    return _dose_pct(_number(level_db, 'level_db'), _number(minutes, 'session_minutes'), NIOSH)


def osha_dose_pct(level_db, minutes):
    """The share in % of the daily OSHA limit: 90 dB for 8 hours, half the time for every 5 dB."""
    return _dose_pct(_number(level_db, 'level_db'), _number(minutes, 'session_minutes'), OSHA)


def niosh_allowed_minutes(level_db):
    """The minutes to 100 % of the NIOSH dose, not limited to a day."""
    return 480 / 2 ** ((_number(level_db, 'level_db') - NIOSH[0]) / NIOSH[1])


def osha_allowed_minutes(level_db):
    """The minutes to 100 % of the OSHA dose, not limited to a day."""
    return 480 / 2 ** ((_number(level_db, 'level_db') - OSHA[0]) / OSHA[1])


def _finding(code, severity, message):
    return {'code': code, 'severity': severity, 'message': message}


def judge_dose(level_db, minutes):
    """({'niosh_dose_pct', ...}, findings) for a steady level."""
    niosh, osha = niosh_dose_pct(level_db, minutes), osha_dose_pct(level_db, minutes)
    level, minutes = float(level_db), float(minutes)
    dose = {'level_db': level, 'session_minutes': minutes, 'play_cap_minutes': PLAY_CAP_MIN,
            'within_play_cap': minutes <= PLAY_CAP_MIN, 'niosh_dose_pct': niosh, 'osha_dose_pct': osha,
            'niosh_allowed_minutes': niosh_allowed_minutes(level), 'osha_allowed_minutes': osha_allowed_minutes(level),
            'max_session_minutes': min(PLAY_CAP_MIN, niosh_allowed_minutes(level))}
    reasons = []
    if minutes > PLAY_CAP_MIN:
        reasons.append(f'{minutes:g} min is longer than the play cap of {PLAY_CAP_MIN:g} min')
    if _tidy(niosh) >= DOSE_FAIL_PCT:
        reasons.append(f'{niosh:.4g} % of the daily NIOSH dose')
    if reasons:
        return dose, [_finding('HEARING_DOSE_EXCEEDED', 'FAIL', f"At {level:g} dB: {' and '.join(reasons)}.")]
    if _tidy(niosh) >= DOSE_WARN_PCT:
        reasons.append(f'{niosh:.4g} % of the daily NIOSH dose')
    if level > SUSTAINED_WARN_DB:
        reasons.append(f'the sustained level is above {SUSTAINED_WARN_DB:g} dB')
    if reasons:
        return dose, [_finding('HEARING_DOSE_WARN', 'WARN', f"At {level:g} dB: {' and '.join(reasons)}.")]
    return dose, []


# ---- configuration -------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class EngineConfig:
    """The stated values, validated. The high-pass and the quiet hours are filled in if they are not given."""

    target_spl_db: float = 65.0
    reference_spl_db: float = 80.0
    strength: float = 0.75
    standard: str = '2003'
    sample_rate_hz: int = 48000
    enclosure: str = 'sealed'
    port_tuning_hz: Optional[float] = None
    subsonic_hpf_hz: Optional[float] = None
    limiter_dbfs: float = -1.0
    trim_db: float = 0.0
    delay_ms: float = 0.0
    source_peak_dbfs: float = 0.0
    channels: int = 2
    session_minutes: float = 120.0
    steps_spl_db: tuple = DEFAULT_STEPS
    extra_bands: tuple = ()
    quiet_start: Optional[str] = None
    quiet_end: Optional[str] = None
    quiet_max_spl_db: Optional[float] = None
    quiet_mode: Optional[str] = None
    at: Optional[str] = None

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)

        for name in ('target_spl_db', 'reference_spl_db', 'strength', 'source_peak_dbfs', 'session_minutes'):
            put(name, _number(getattr(self, name), name))
        _choice(self.standard, 'standard', STANDARDS)
        _sample_rate(self.sample_rate_hz)
        _whole(self.channels, 'channels', 1, MAX_CHANNELS)
        put('steps_spl_db', self._steps())
        if type(self.extra_bands) not in (list, tuple) or len(self.extra_bands) > MAX_EXTRA_BANDS:
            raise LoudnessEngineError(f'extra_bands: must be a list of at most {MAX_EXTRA_BANDS} bands')
        put('extra_bands', tuple(check_band(band, f'extra_bands[{index}]')
                                 for index, band in enumerate(self.extra_bands)))
        put('trim_db', check_cut_db(self.trim_db, 'trim_db'))
        put('limiter_dbfs', check_limiter_dbfs(self.limiter_dbfs))
        put('delay_ms', check_delay_ms(self.delay_ms))
        put('subsonic_hpf_hz', resolve_subsonic_hpf_hz(self.enclosure, self.port_tuning_hz, self.subsonic_hpf_hz))
        if self.port_tuning_hz is not None:
            put('port_tuning_hz', float(self.port_tuning_hz))
        if any(getattr(self, name) is not None for name in QUIET_DEFAULTS):
            for name, value in QUIET_DEFAULTS.items():
                if getattr(self, name) is None:
                    put(name, value)
            put('quiet_max_spl_db', _number(self.quiet_max_spl_db, 'quiet_max_spl_db'))
            _choice(self.quiet_mode, 'quiet_mode', QUIET_MODES)
            if parse_clock(self.quiet_start, 'quiet_start') == parse_clock(self.quiet_end, 'quiet_end'):
                raise LoudnessEngineError('quiet_end: must differ from quiet_start')
        if self.at is not None:
            parse_clock(self.at)

    def _steps(self):
        steps = self.steps_spl_db
        if type(steps) not in (list, tuple) or not 1 <= len(steps) <= MAX_STEPS:
            raise LoudnessEngineError(f'steps_spl_db: must be a list of 1 to {MAX_STEPS} levels')
        steps = tuple(_number(value, 'steps_spl_db') for value in steps)
        if any(low >= high for low, high in zip(steps, steps[1:])):
            raise LoudnessEngineError('steps_spl_db: the levels must rise')
        return steps

    def to_dict(self):
        """The values as plain JSON."""
        return _plain(dataclasses.asdict(self))


FIELDS = tuple(field.name for field in dataclasses.fields(EngineConfig))


def build_config(preset=None, **values):
    """An EngineConfig from a preset, if one is given, with the values that replace its own."""
    base = {}
    if preset is not None:
        base = {key: value for key, value in PRESETS[_choice(preset, 'preset', tuple(PRESETS))].items()
                if key != 'description'}
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise LoudnessEngineError(f"unknown field: {', '.join(ascii(name[:64]) for name in unknown[:8])}")
    if values.get('enclosure') == 'sealed' and base.get('enclosure') == 'ported':
        base = {key: value for key, value in base.items() if key not in ('port_tuning_hz', 'subsonic_hpf_hz')}
    return EngineConfig(**{**base, **values})


def list_presets():
    """{name: values} of all presets, as a copy."""
    return {name: _plain(values) for name, values in PRESETS.items()}


def _no_constant(name):
    raise LoudnessEngineError(f'configuration: {name} is not a finite number', 'invalid_json')


def _no_duplicates(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise LoudnessEngineError('configuration: a key is given twice', 'invalid_json')
    return found


def parse_json_config(data):
    """The JSON object in ``data`` (bytes or text): at most 1 MiB, 32 levels deep, no NaN and no key twice."""
    if isinstance(data, str):
        data = data.encode('utf-8', 'surrogatepass')
    if len(data) > MAX_JSON_BYTES:
        raise LoudnessEngineError(f'configuration: larger than {MAX_JSON_BYTES} bytes', 'json_too_large')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise LoudnessEngineError('configuration: not valid UTF-8', 'invalid_json') from None
    depth = 0                               # before it is parsed, as the parser is recursive
    for token in re.finditer(r'"(?:[^"\\]|\\.)*+(?:"|\Z)|[][{}]', text, re.S):
        depth += {'[': 1, '{': 1, ']': -1, '}': -1}.get(token[0], 0)
        if depth > MAX_JSON_DEPTH:
            raise LoudnessEngineError(f'configuration: nested deeper than {MAX_JSON_DEPTH} levels', 'json_too_deep')
    try:
        value = json.loads(text, parse_constant=_no_constant, object_pairs_hook=_no_duplicates)
    except LoudnessEngineError:
        raise
    except (ValueError, RecursionError):
        raise LoudnessEngineError('configuration: not valid JSON', 'invalid_json') from None
    if type(value) is not dict:
        raise LoudnessEngineError('configuration: must be a JSON object', 'invalid_json')
    return value


def load_json_config(path):
    """The JSON object in a regular file, or on the standard input for ``-``."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise LoudnessEngineError('configuration: there is no standard input', 'file_unreadable')
            return parse_json_config(sys.stdin.buffer.read(MAX_JSON_BYTES + 1))
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise LoudnessEngineError('configuration: not a regular file', 'file_unreadable')
            return parse_json_config(stream.read(MAX_JSON_BYTES + 1))
    except LoudnessEngineError:
        raise
    except OSError as error:
        raise LoudnessEngineError(f'configuration: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    except ValueError:                      # a null byte in the path
        raise LoudnessEngineError('configuration: not a usable path', 'file_unreadable') from None


# ---- quiet hours ---------------------------------------------------------------------------------
def quiet_overlap(start, end, at, minutes=0.0):
    """Whether a session from ``at``, for ``minutes``, touches the daily window from ``start`` to ``end``."""
    first, last, begin = parse_clock(start, 'quiet_start'), parse_clock(end, 'quiet_end'), parse_clock(at)
    return (begin - first) % 1440 < (last - first) % 1440 or (first - begin) % 1440 < minutes


def apply_quiet_hours(config, level):
    """(level to use, status, findings). A session that runs into the quiet hours counts as one in them."""
    if config.quiet_max_spl_db is None:
        return level, 'off', []
    ceiling, window = config.quiet_max_spl_db, f'{config.quiet_start} to {config.quiet_end}'
    if config.at is None:
        return level, 'unverified', [_finding(
            'QUIET_HOURS_UNVERIFIED', 'WARN',
            f'Without the time of the session (at), the quiet hours from {window} are not enforced.')]
    if not quiet_overlap(config.quiet_start, config.quiet_end, config.at, config.session_minutes):
        return level, 'inactive', []
    if level <= ceiling:
        return level, 'within_ceiling', []
    text = f'{level:g} dB is above the {ceiling:g} dB allowed in the quiet hours from {window}'
    if config.quiet_mode == 'flag':
        return level, 'exceeded', [_finding('QUIET_HOURS_EXCEEDED', 'FAIL', f'{text}.')]
    return ceiling, 'clamped', [_finding('QUIET_HOURS_CLAMPED', 'WARN', f'{text}, so {ceiling:g} dB is used.')]


# ---- evaluation ----------------------------------------------------------------------------------
def _verdict(findings):
    return max((item['severity'] for item in findings), key=SEVERITIES.index, default='PASS')


def _report(kind, config, findings, **parts):
    verdict = _verdict(findings)
    return _plain({'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
                   'ok': verdict != 'FAIL', 'verdict': verdict, 'inputs': config.to_dict(), **parts,
                   'findings': findings, 'notes': list(NOTES), 'safety_note': SAFETY_NOTE})


def evaluate_level(config, level_spl_db):
    """Filters, master gain, response, headroom, dose and findings for one level."""
    requested = _number(level_spl_db, 'target_spl_db')
    level, quiet, findings = apply_quiet_hours(config, requested)
    reference, rate = config.reference_spl_db, config.sample_rate_hz
    peak, goal = _curve(level, reference, config.strength, config.standard)
    fitted = fit_bands(level, reference, config.strength, config.standard, rate)
    sections = _chain(fitted, None, rate)
    # The master gain without the trim puts 1000 Hz at the target, as far as cuts can do that.
    volume = min(0.0, level - reference - _chain_db(sections, 0.0, REFERENCE_HZ, rate))
    volume = math.floor(volume * 1000 + 1e-6) / 1000 + 0.0
    offset = min(0.0, level - reference + peak)
    errors = [_chain_db(sections, volume, freq, rate) - offset - value for freq, value in zip(FIT_HZ, goal)]
    worst = max(range(len(errors)), key=lambda index: abs(errors[index]))

    bands = fitted + [{'name': f'extra_{index}', **band} for index, band in enumerate(config.extra_bands, 1)]
    master = volume + config.trim_db
    checks = verify_cut_only(bands, master, config.subsonic_hpf_hz)
    top = max(check['peak_db'] for check in checks.values())
    if any(gain > 0 for gain in (master, *(band['gain_db'] for band in bands))) \
            or not all(check['cut_only'] for check in checks.values()):
        findings.append(_finding('CUT_ONLY_VIOLATION', 'FAIL', f'The chain reaches {top:+.6f} dB; at most 0 dB is '
                                 'allowed.'))
    whole = _chain(bands, config.subsonic_hpf_hz, rate)
    net = _chain_db(whole, master, REFERENCE_HZ, rate)
    reached = reference + _chain_db(sections, volume, REFERENCE_HZ, rate)
    if reached < level - 0.05:
        findings.append(_finding('TARGET_NOT_REACHABLE', 'WARN', f'{level:g} dB is above what cuts can reach from a '
                                 f'reference of {reference:g} dB. This chain stops at {reached:.1f} dB.'))
    headroom = config.limiter_dbfs - config.source_peak_dbfs - top
    if headroom < -1e-9:
        findings.append(_finding('LIMITER_HEADROOM_LOW', 'WARN', f'Peaks of {config.source_peak_dbfs:g} dBFS in the '
                                 f'source exceed the limiter ceiling by {-headroom:.2f} dB, so it works on them.'))
    if config.port_tuning_hz is not None and config.subsonic_hpf_hz > config.port_tuning_hz:
        findings.append(_finding('SUBSONIC_ABOVE_TUNING', 'WARN', f'The high-pass at {config.subsonic_hpf_hz:g} Hz is '
                                 f'above the port tuning of {config.port_tuning_hz:g} Hz and takes bass away.'))
    dose, judged = judge_dose(level, config.session_minutes)
    findings += judged
    return {
        'requested_spl_db': requested, 'level_spl_db': level, 'verdict': _verdict(findings), 'quiet_hours': quiet,
        'peak_delta_db': peak, 'eq_bands': bands, 'master_gain_db': _tidy(master), 'net_gain_1khz_db': net,
        'expected_spl_1khz_db': reference + net, 'peak_response_db': top, 'verification': checks,
        'headroom_db': headroom,
        'fit': {'rms_error_db': math.sqrt(math.fsum(error * error for error in errors) / len(errors)),
                'max_error_db': abs(errors[worst]), 'max_error_freq_hz': FIT_HZ[worst]},
        'dose': dose, 'findings': findings}


def contour_report(config):
    """The contours, the curve and the filters for the target level."""
    step = evaluate_level(config, config.target_spl_db)
    level, reference, rate = step['level_spl_db'], config.reference_spl_db, config.sample_rate_hz
    fitted = [band for band in step['eq_bands'] if not band['name'].startswith('extra_')]
    eq, whole = _chain(fitted, None, rate), _chain(step['eq_bands'], config.subsonic_hpf_hz, rate)
    curve = []
    for freq in ANCHORS_HZ:
        delta = _delta_db(freq, level, reference, config.standard)
        curve.append({
            'freq_hz': freq, 'contour_target_db': _spl_db(freq, level, config.standard),
            'contour_reference_db': _spl_db(freq, reference, config.standard), 'delta_db': delta,
            'compensation_db': config.strength * delta,
            'shifted_target_db': min(0.0, config.strength * delta - step['peak_delta_db']),
            'eq_db': _chain_db(eq, 0.0, freq, rate),
            'composite_db': _chain_db(whole, step['master_gain_db'], freq, rate)})
    findings = step.pop('findings')
    return _report('contour', config, findings, step=step, curve=curve)


def ladder_report(config):
    """The filters, the levels and the dose of every step. Its verdict is the worst of them."""
    steps = [evaluate_level(config, level) for level in config.steps_spl_db]
    unique = {(item['code'], item['message']): item for step in steps for item in step['findings']}
    return _report('ladder', config, list(unique.values()), steps=steps)


def dose_report(config, level_db=None):
    """The exposure of the session, at ``level_db`` or at the target level."""
    requested = config.target_spl_db if level_db is None else _number(level_db, 'level_db')
    level, quiet, findings = apply_quiet_hours(config, requested)
    dose, judged = judge_dose(level, config.session_minutes)
    return _report('dose', config, findings + judged, requested_level_db=requested, quiet_hours=quiet, dose=dose)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(config, step):
    """The CamillaDSP configuration of an evaluated level, as a dict. The device names are placeholders."""
    filters = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': config.subsonic_hpf_hz, 'order': HPF_ORDER}}}
    for band in step['eq_bands']:
        filters[band['name']] = {'type': 'Biquad', 'parameters': {
            'type': band['type'], 'freq': band['freq_hz'], 'q': band['q'], 'gain': band['gain_db']}}
    filters['master_gain'] = {'type': 'Gain', 'parameters': {
        'gain': step['master_gain_db'], 'inverted': False, 'mute': False, 'scale': 'dB'}}
    if config.delay_ms > 0:
        filters['alignment_delay'] = {'type': 'Delay', 'parameters': {
            'delay': config.delay_ms, 'unit': 'ms', 'subsample': False}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': config.limiter_dbfs, 'soft_clip': False}}

    def device(name):
        return {'type': 'Alsa', 'channels': config.channels, 'device': f'hw:{name}_PLACEHOLDER', 'format': 'S32_LE'}

    return {'devices': {'samplerate': config.sample_rate_hz, 'chunksize': 1024, 'capture': device('CAPTURE'),
                        'playback': device('PLAYBACK')},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': list(range(config.channels)), 'names': list(filters)}]}


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    if type(value) is float:
        if not math.isfinite(value):
            raise LoudnessEngineError('yaml: a number is not finite')
        text = repr(value + 0.0)
        return f'{value:.12f}' if 'e' in text else text     # YAML 1.1 takes 1e-05 as a text
    if type(value) is str:
        plain = re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', value) and value.lower() not in (
            'true', 'false', 'yes', 'no', 'on', 'off', 'y', 'n', 'null')
        return value if plain else json.dumps(value)
    raise LoudnessEngineError(f'yaml: cannot write {type(value).__name__}')


def _yaml_lines(value, indent):
    space = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict) and item:
            yield f'{space}{_scalar(key)}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, (list, tuple)) and item and all(isinstance(entry, dict) and entry for entry in item):
            yield f'{space}{_scalar(key)}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{space}  - {first[indent + 4:]}'
                yield from rest
        elif isinstance(item, (list, tuple)):
            yield f"{space}{_scalar(key)}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{space}{_scalar(key)}: {_scalar(item)}'


def to_yaml(value):
    """A dict of dicts, lists, texts, bools and finite numbers as YAML."""
    if type(value) is not dict or not value:
        raise LoudnessEngineError('yaml: must be an object that is not empty')
    return '\n'.join(_yaml_lines(value, 0)) + '\n'


def _yaml_header(config, step):
    lines = ['Cut-only loudness-compensated volume, from garage_audio.loudness_contour_engine.',
             f"{step['level_spl_db']:g} dB SPL at 1 kHz, with {config.reference_spl_db:g} dB SPL at 0 dB. "
             f'ISO 226:{config.standard}, strength {config.strength:g}.',
             'It fits this one level. Never raise a gain above 0 dB and keep the limiter last.',
             'Replace both device names. Turn the amplifier down before you load it, and raise it slowly.',
             *(f"{item['severity']} {item['code']}: {item['message']}" for item in step['findings'])]
    return ''.join(f'# {line}\n' for line in lines)


def emit_yaml_report(config):
    """The CamillaDSP configuration for the target level as a dict and as YAML; both are None if anything fails."""
    step = evaluate_level(config, config.target_spl_db)
    findings, graph, text, linter = step.pop('findings'), None, None, None
    if _verdict(findings) != 'FAIL':
        graph = camilladsp_config(config, step)
        ported = config.enclosure == 'ported'
        checked = lint_dsp_config(graph, ported_sub_channels=list(range(config.channels)) if ported else None,
                                  port_tuning_hz=config.port_tuning_hz)
        linter = {key: checked[key] for key in ('verdict', 'violations', 'warnings')}
        if checked['verdict'] == 'fail':
            findings = [*findings, _finding('LINTER_REJECTED', 'FAIL', ' '.join(checked['violations']))]
            graph = None
        else:
            text = _yaml_header(config, {**step, 'findings': findings}) + '---\n' + to_yaml(graph)
    report = _report('camilladsp', config, findings, step=step, linter=linter)
    return {**report, 'config': graph, 'yaml': text}


# ---- command line --------------------------------------------------------------------------------
def _finding_lines(report):
    return [f"Verdict: {report['verdict']}",
            *(f"  {item['severity']} {item['code']}: {item['message']}" for item in report['findings'])]


def _band_text(band):
    return (f"{band['name']:<20} {band['type']:<9} {band['freq_hz']:>8g} Hz  Q {band['q']:<6g} "
            f"{band['gain_db']:>7.2f} dB")


def _contour_text(report):
    step, inputs = report['step'], report['inputs']
    yield (f"Loudness contour for {step['level_spl_db']:g} dB SPL, reference {inputs['reference_spl_db']:g} dB SPL "
           f"(ISO 226:{inputs['standard']}, strength {inputs['strength']:g}, {inputs['sample_rate_hz']} Hz)")
    yield '       Hz  delta dB  target dB     EQ dB  whole chain dB'
    for row in report['curve']:
        yield (f"  {row['freq_hz']:>7g}  {row['delta_db']:>8.2f}  {row['shifted_target_db']:>9.2f}  "
               f"{row['eq_db']:>8.2f}  {row['composite_db']:>14.2f}")
    yield 'Filters, cuts only:'
    yield from (f'  {_band_text(band)}' for band in step['eq_bands'])
    yield f"  {'subsonic_highpass':<20} Butterworth 24 dB/octave at {inputs['subsonic_hpf_hz']:g} Hz"
    yield (f"Master gain {step['master_gain_db']:.2f} dB, net {step['net_gain_1khz_db']:.2f} dB at 1 kHz, peak "
           f"{step['peak_response_db']:.2f} dB, limiter {inputs['limiter_dbfs']:g} dBFS, headroom "
           f"{step['headroom_db']:.2f} dB")
    yield (f"Fit error {step['fit']['rms_error_db']:.2f} dB RMS, at most {step['fit']['max_error_db']:.2f} dB at "
           f"{step['fit']['max_error_freq_hz']:.4g} Hz")


def _ladder_text(report):
    inputs = report['inputs']
    yield (f"Volume ladder, reference {inputs['reference_spl_db']:g} dB SPL, {inputs['session_minutes']:g} min "
           f"(ISO 226:{inputs['standard']}, strength {inputs['strength']:g})")
    yield '  dB SPL    used  master dB  1 kHz dB  peak dB  headroom dB  NIOSH %  OSHA %  bands  verdict'
    for step in report['steps']:
        yield (f"  {step['requested_spl_db']:>6g}  {step['level_spl_db']:>6g}  {step['master_gain_db']:>9.2f}  "
               f"{step['net_gain_1khz_db']:>8.2f}  {step['peak_response_db']:>7.2f}  {step['headroom_db']:>11.2f}  "
               f"{step['dose']['niosh_dose_pct']:>7.2f}  {step['dose']['osha_dose_pct']:>6.2f}  "
               f"{len(step['eq_bands']):>5}  {step['verdict']}")


def _dose_text(report):
    dose = report['dose']
    yield f"Exposure at {dose['level_db']:g} dB for {dose['session_minutes']:g} min"
    yield (f"  NIOSH (85 dB, 3 dB): {dose['niosh_dose_pct']:.4g} % of the day, 100 % after "
           f"{dose['niosh_allowed_minutes']:.4g} min")
    yield (f"  OSHA (90 dB, 5 dB): {dose['osha_dose_pct']:.4g} % of the day, 100 % after "
           f"{dose['osha_allowed_minutes']:.4g} min")
    yield f"  Longest session: {dose['max_session_minutes']:.4g} min (play cap {dose['play_cap_minutes']:g} min)"
    if report['quiet_hours'] != 'off':
        yield f"  Quiet hours: {report['quiet_hours']}"


def _presets_text(presets):
    for name, values in presets.items():
        yield f"{name}: {values['description']}"
        yield '  ' + ', '.join(f'{key} {value}' for key, value in values.items() if key != 'description')


class _OutputError(Exception):
    """The report cannot be written, for example to a full disk."""


def _emit(text, name='stdout'):
    """Print a text to ``stdout`` or ``stderr``. False if its reader, like head, has left; the verdict still counts."""
    stream = getattr(sys, name)
    if stream is None:                              # closed from the start
        return True
    try:
        print(text, file=stream, flush=True)
        return True
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if name == 'stdout' and not isinstance(error, BrokenPipeError):
            raise _OutputError(error.strerror or 'unknown reason') from None
        return False


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _one_line(text):
    return ''.join(char if char.isprintable() else '?' for char in ' '.join(text.split()))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f'error: {_one_line(message)}', 'stderr')
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _list(text):
    """The numbers in 55,60,65."""
    try:
        return [float(part) for part in text.split(',')]
    except ValueError:
        raise argparse.ArgumentTypeError('must be numbers like 55,60,65') from None


def _band(text):
    """TYPE:FREQ:Q:GAIN as a band; its values are checked with the others."""
    parts = text.split(':')
    try:
        kind, freq, q, gain = parts
        return {'type': kind, 'freq_hz': float(freq), 'q': float(q), 'gain_db': float(gain)}
    except ValueError:
        raise argparse.ArgumentTypeError('must be TYPE:FREQ:Q:GAIN, like Peaking:63:4:-3') from None


# Field: (type, placeholder, help).
_OPTIONS = {
    'target_spl_db': (float, 'DB', 'listening level at 1 kHz, 45 to 95 dB SPL (default 65)'),
    'reference_spl_db': (float, 'DB', 'level at 1 kHz with 0 dB in this chain (default 80)'),
    'strength': (float, 'N', 'share of the compensation, 0 to 1 (default 0.75)'),
    'standard': (str, 'YEAR', 'edition of ISO 226: 2003 (default) or 2023'),
    'sample_rate_hz': (int, 'HZ', '44100, 48000 (default) or 96000'),
    'enclosure': (str, 'TYPE', 'sealed (default) or ported'),
    'port_tuning_hz': (float, 'HZ', 'tuning Fb of a ported box'),
    'subsonic_hpf_hz': (float, 'HZ', 'subsonic high-pass: at least 20 Hz sealed, 0.7 * Fb ported'),
    'limiter_dbfs': (float, 'DBFS', 'limiter ceiling, -12.0 to -0.1 (default -1)'),
    'trim_db': (float, 'DB', 'further cut of the master gain, 0 or below'),
    'delay_ms': (float, 'MS', 'delay of all channels, 0 to 20'),
    'source_peak_dbfs': (float, 'DBFS', 'highest peak in the source (default 0)'),
    'channels': (int, 'N', 'number of channels (default 2)'),
    'session_minutes': (float, 'MIN', 'length of the session (default 120, play cap 240)'),
    'steps_spl_db': (_list, 'DB,DB', 'levels of the ladder (default 55,60,65,70,75,80,85)'),
    'quiet_start': (str, 'HH:MM', 'start of the quiet hours (default 22:00 if any quiet option is given)'),
    'quiet_end': (str, 'HH:MM', 'end of the quiet hours (default 07:00)'),
    'quiet_max_spl_db': (float, 'DB', 'highest level in the quiet hours (default 68)'),
    'quiet_mode': (str, 'MODE', 'clamp (default) lowers a level that is too high, flag fails'),
    'at': (str, 'HH:MM', 'start of the session, for the quiet hours'),
}
_COMMANDS = {'contour': 'the contours, the curve and the filters for one level',
             'ladder': 'filters, gain, headroom and dose for several levels',
             'dose': 'the exposure of a session', 'emit-yaml': 'a CamillaDSP configuration for one level'}


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.loudness_contour_engine', allow_abbrev=False,
                     description='Cut-only loudness-compensated volume after ISO 226. Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 a safety limit is violated, 2 unusable input.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for command, text in _COMMANDS.items():
        sub = commands.add_parser(command, help=text, description=text, allow_abbrev=False, epilog=parser.epilog)
        sub.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        sub.add_argument('--config', metavar='FILE', help='JSON object with the fields of the options, - for stdin')
        for name, (kind, placeholder, words) in _OPTIONS.items():
            flag = 'steps' if name == 'steps_spl_db' else name.removesuffix('_db') if '_spl_' in name else name
            sub.add_argument('--' + flag.replace('_', '-'), dest=name, type=kind, metavar=placeholder, help=words)
        sub.add_argument('--band', dest='extra_bands', type=_band, action='append', metavar='TYPE:FREQ:Q:GAIN',
                         help='further cut, may be repeated')
        if command == 'dose':
            sub.add_argument('--level-db', type=float, metavar='DB', help='level to judge instead of the target')
        sub.add_argument('--json', action='store_true', help='print JSON')
    sub = commands.add_parser('presets', help='list the presets', description='list the presets', allow_abbrev=False)
    sub.add_argument('name', nargs='?', metavar='NAME', help='only this one')
    sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run(command, options):
    """(report, lines of text) of one command."""
    if command == 'presets':
        presets, name = list_presets(), options['name']
        if name is not None:
            presets = {name: presets[_choice(name, 'preset', tuple(PRESETS))]}
        return {'schema_version': SCHEMA_VERSION, 'kind': 'presets', 'ok': True, 'presets': presets}, \
            _presets_text(presets)
    level, preset, path = options.pop('level_db', None), options.pop('preset'), options.pop('config')
    values = load_json_config(path) if path is not None else {}
    stated = values.pop('preset', None)
    config = build_config(stated if preset is None else preset,
                          **{**values, **{key: value for key, value in options.items() if value is not None}})
    if command == 'dose':
        report = dose_report(config, level)
        return report, [*_dose_text(report), *_finding_lines(report), SAFETY_NOTE]
    if command == 'emit-yaml':
        report = emit_yaml_report(config)
        return report, [] if report['yaml'] is None else [report['yaml'].rstrip('\n')]
    make, text = {'contour': (contour_report, _contour_text), 'ladder': (ladder_report, _ladder_text)}[command]
    report = make(config)
    return report, [*text(report), *_finding_lines(report), SAFETY_NOTE]


def _main(argv):
    options = vars(_parser().parse_args(argv))
    command, as_json = options.pop('command'), options.pop('json')
    try:
        report, lines = _run(command, options)
    except LoudnessEngineError as error:
        violated, message = error.exit_status == 1, _one_line(error.message)
        read = _emit(_json(error_payload(error))) if as_json else True
        if violated and command != 'emit-yaml' and not as_json:
            _emit(f'Verdict: FAIL\n  FAIL {error.code}: {message}')
        elif read and not (as_json and violated):
            _emit(f'error: {message}', 'stderr')
        return error.exit_status
    if as_json:
        _emit(_json(report))
    elif command == 'emit-yaml' and not report['ok']:   # stdout stays empty, so that no file gets half a configuration
        _emit('error: nothing was written: ' + _one_line(' '.join(
            f"{item['code']}: {item['message']}" for item in report['findings'] if item['severity'] == 'FAIL')),
            'stderr')
    else:
        _emit('\n'.join(lines))
    return 0 if report['ok'] else 1


def main(argv=None):
    """Run one command and print its report. 0 is pass or warn, 1 a violated safety limit, 2 unusable input."""
    try:
        return _main(argv)
    except _OutputError as error:
        _emit(f'error: the output cannot be written: {error}', 'stderr')
        return 2


if __name__ == '__main__':
    sys.exit(main())
