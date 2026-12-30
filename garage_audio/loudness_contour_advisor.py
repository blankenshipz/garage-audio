"""ISO 226:2003 equal-loudness contours and cut-only compensation for low-volume listening in a garage (stdlib only).

``audit_loudness_contour(...)`` judges a compensation for one listening level. It takes the fields of
``LoudnessContourSetup`` and an optional ``preset``, and returns a frozen ``LoudnessContourReport``; ``to_dict()`` is
plain JSON. The parts are also there on their own: ``iso226_spl_db``, ``differential_contour_db``,
``differential_curve``, ``compensation_db``, ``target_db``, ``midrange_cut_db``, ``recommended_subsonic_hpf_hz``,
``camilladsp_filters``, ``camilladsp_yaml``, ``filter_response_db``, ``assert_cut_only`` and ``list_presets``.

Every invalid value raises ``LoudnessContourAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

The listening level and the reference level, for which the sound was mixed or tuned, are required. What is assumed for
a value that is not given is listed in ``not_judged``.

Contours, after ISO 226:2003:

* A_f = 4.47e-3 * (10^(0.025 L_N) - 1.15) + (0.4 * 10^((T_f + L_U) / 10 - 9))^alpha_f and
  L_p = 10 / alpha_f * log10(A_f) - L_U + 94, for a loudness level L_N in phon.
* At 1000 Hz, L_p is L_N by the definition of the phon. The rounded table gives up to 0.02 dB more, so the definition is
  used there instead of the formula.
* Between the 29 frequencies of the table, L_p is interpolated linearly over the logarithm of the frequency.
* Differential = (L_p(f, listening) - listening) - (L_p(f, reference) - reference). This is how much more level a
  frequency needs, relative to 1000 Hz, to sound as at the reference level. It is above 0 dB for the bass if you listen
  below the reference level.

Cut-only target:

* The target is the differential minus its largest value in the usable band. So its peak, mostly the lowest bass, stays
  at 0 dB and the midrange is attenuated by ``midrange_cut_db``. You turn the volume up instead.
* The usable band begins at ``f3_hz``, or at 31.5 Hz if that is not given. What is below never sets the peak, so a
  higher f3 never costs more midrange.
* Below f3 the compensation falls linearly over two octaves, by all of it but at most 12 dB. The filters do this with a
  low shelf one octave below f3, or with the subsonic high-pass if there is one at 0.75 * f3 or higher.
* Above the reference level nothing is compensated: the target is 0 dB everywhere, and it warns.

Filters: two high shelves for the bass slope, two broad peaking cuts that leave the treble standing, the low shelf or a
high-pass, and exactly one limiter. The gains are fitted to the target by least squares and are never above 0 dB. The
largest deviation from the target is reported as ``max_fit_error_db``.

Ported boxes: below the tuning, the air no longer holds the cone. f3 stands for the tuning here.

* A Butterworth high-pass of 24 dB/octave at 0.8 * f3 is recommended and put into the filters.
* A stated high-pass below 0.75 * f3 warns and below 0.5 * f3 fails; the filters get the recommended one instead. None
  at all warns if there is something to compensate, and so does a stated one without f3. For every box, a
  high-pass above f3 warns, as it takes bass away.

Judgements, all limits inclusive on the better side:

* Midrange cut: above 12 dB warns, above 20 dB fails.
* Residual SNR = system SNR - midrange cut: below 75 dB warns, below 60 dB fails.
* Headroom = limiter ceiling - peak level, with peak level = -6 dBFS + listening - reference + midrange cut. This takes
  6 dB of headroom at the reference level as given. Below 0 dB warns, as the limiter then works on the peaks.
* Ambient noise: a listening level less than 10 dB above it warns.
* Session: more than 240 min warns, the 4-hour play cap of Garage Audio.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are
taken as stated.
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
import sys
from typing import Optional

SCHEMA_VERSION = 1

# f_hz, alpha_f, L_U, T_f of ISO 226:2003, table 1.
ISO226_TABLE = (
    (20.0, 0.532, -31.6, 78.5), (25.0, 0.506, -27.2, 68.7), (31.5, 0.480, -23.0, 59.5), (40.0, 0.455, -19.1, 51.1),
    (50.0, 0.432, -15.9, 44.0), (63.0, 0.409, -13.0, 37.5), (80.0, 0.387, -10.3, 31.5), (100.0, 0.367, -8.1, 26.5),
    (125.0, 0.349, -6.2, 22.1), (160.0, 0.330, -4.5, 17.9), (200.0, 0.315, -3.1, 14.4), (250.0, 0.301, -2.0, 11.4),
    (315.0, 0.288, -1.1, 8.6), (400.0, 0.276, -0.4, 6.2), (500.0, 0.267, 0.0, 4.4), (630.0, 0.259, 0.3, 3.0),
    (800.0, 0.253, 0.5, 2.2), (1000.0, 0.250, 0.0, 2.4), (1250.0, 0.246, -2.7, 3.5), (1600.0, 0.244, -4.1, 1.7),
    (2000.0, 0.243, -1.0, -1.3), (2500.0, 0.243, 1.7, -4.2), (3150.0, 0.243, 2.5, -6.0), (4000.0, 0.242, 1.2, -5.4),
    (5000.0, 0.242, -2.1, -1.5), (6300.0, 0.245, -7.1, 6.0), (8000.0, 0.254, -11.2, 12.6),
    (10000.0, 0.271, -10.7, 13.9), (12500.0, 0.301, -3.1, 12.3))
ANCHORS_HZ = tuple(row[0] for row in ISO226_TABLE)
REFERENCE_HZ = 1000.0
KEY_BANDS_HZ = (31.5, 63.0, 125.0, 250.0, 1000.0, 4000.0, 8000.0, 12500.0)

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'listening_spl_db': (20.0, 90.0, 'dB'), 'reference_spl_db': (20.0, 90.0, 'dB'), 'phon': (20.0, 90.0, 'phon'),
    'freq_hz': (ANCHORS_HZ[0], ANCHORS_HZ[-1], 'Hz'), 'f3_hz': (20.0, 200.0, 'Hz'),
    'subsonic_hpf_hz': (10.0, 200.0, 'Hz'), 'system_snr_db': (50.0, 140.0, 'dB'),
    'ambient_noise_dba': (0.0, 120.0, 'dBA'), 'session_minutes': (0.1, 1440.0, 'min'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS')}
ENCLOSURES = ('sealed', 'ported')
DEFAULT_SYSTEM_SNR_DB, DEFAULT_LIMITER_DBFS = 96.0, -1.0

# Judgements.
WARN_CUT_DB, FAIL_CUT_DB = 12.0, 20.0
WARN_SNR_DB, FAIL_SNR_DB = 75.0, 60.0
REFERENCE_PEAK_DBFS = -6.0                  # the least headroom that audio_config.py takes
MIN_AMBIENT_MARGIN_DB = 10.0                # as in headphone_monitor_advisor
PLAY_CAP_MIN = 240.0                        # as in headphone_monitor_advisor
ISO_FULL_RANGE_PHON = 80.0                  # above it ISO 226 ends at 4000 Hz
HPF_RATIO, WARN_HPF_RATIO, FAIL_HPF_RATIO = 0.8, 0.75, 0.5
SAFE_HPF_HZ = (15.0, 160.0)

# The target and the filters that follow it.
DEFAULT_LOW_EDGE_HZ = 31.5
TAPER_OCTAVES, MAX_TAPER_DB = 2.0, 12.0
SHELF_POSITIONS, SHELF_Q = (0.25, 0.7), 0.7                         # between the low edge and 1000 Hz, on a log scale
PEAKS = ((1000.0, 0.5), (5500.0, 0.7))
MIN_CUT_DB = 0.05                           # a smaller cut is left out
SAMPLE_RATE_HZ = 48000.0
MAX_EQ_FILTERS = 8

# A shelf of a higher Q rises above 0 dB.
FILTER_LIMITS = {'Highshelf': {'freq': (10.0, 20000.0), 'q': (0.4, 0.7071), 'gain': (-24.0, 0.0)},
                 'Lowshelf': {'freq': (10.0, 20000.0), 'q': (0.4, 0.7071), 'gain': (-24.0, 0.0)},
                 'Peaking': {'freq': (10.0, 20000.0), 'q': (0.3, 10.0), 'gain': (-24.0, 0.0)}}
HPF_TYPES, HPF_ORDERS = ('ButterworthHighpass', 'LinkwitzRileyHighpass'), (2, 4)
MAX_CHANNEL = 63

PRESETS = {
    'late-night-workshop-pass': {
        'description': 'quiet late-night work with sealed speakers down to 55 Hz',
        'listening_spl_db': 65.0, 'reference_spl_db': 80.0, 'f3_hz': 55.0, 'enclosure_type': 'sealed',
        'system_snr_db': 96.0, 'session_minutes': 90.0, 'limiter_dbfs': -1.0},
    'reference-level-flat-pass': {
        'description': 'listening at the reference level, where nothing is to be compensated',
        'listening_spl_db': 82.0, 'reference_spl_db': 82.0, 'f3_hz': 45.0, 'enclosure_type': 'sealed',
        'system_snr_db': 96.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
    'nearfield-workbench-bookshelf-pass': {
        'description': 'sealed bookshelf speakers close to the workbench',
        'listening_spl_db': 68.0, 'reference_spl_db': 80.0, 'f3_hz': 65.0, 'enclosure_type': 'sealed',
        'system_snr_db': 100.0, 'ambient_noise_dba': 45.0, 'session_minutes': 120.0, 'limiter_dbfs': -1.0},
    'garage-sub-low-volume-pass': {
        'description': 'a ported garage subwoofer at low volume, with a subsonic high-pass',
        'listening_spl_db': 65.0, 'reference_spl_db': 80.0, 'f3_hz': 32.0, 'enclosure_type': 'ported',
        'subsonic_hpf_hz': 26.0, 'system_snr_db': 105.0, 'session_minutes': 120.0, 'limiter_dbfs': -1.0},
    'midnight-whisper-deep-cut-warn': {
        'description': 'whisper level on a full-range system down to 30 Hz, which takes a deep midrange cut',
        'listening_spl_db': 50.0, 'reference_spl_db': 82.0, 'f3_hz': 30.0, 'enclosure_type': 'sealed',
        'system_snr_db': 110.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
    'long-workshop-session-warn': {
        'description': 'five hours of quiet music, longer than the 4-hour play cap',
        'listening_spl_db': 68.0, 'reference_spl_db': 80.0, 'f3_hz': 50.0, 'enclosure_type': 'sealed',
        'system_snr_db': 96.0, 'session_minutes': 300.0, 'limiter_dbfs': -1.0},
    'ported-sub-unprotected-warn': {
        'description': 'a ported subwoofer without a subsonic high-pass',
        'listening_spl_db': 60.0, 'reference_spl_db': 80.0, 'f3_hz': 35.0, 'enclosure_type': 'ported',
        'system_snr_db': 100.0, 'session_minutes': 90.0, 'limiter_dbfs': -1.0},
    'noisy-dac-whisper-fail': {
        'description': 'whisper level through a noisy converter with only 72 dB of SNR',
        'listening_spl_db': 45.0, 'reference_spl_db': 85.0, 'f3_hz': 40.0, 'enclosure_type': 'sealed',
        'system_snr_db': 72.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
    'extreme-attenuation-fail': {
        'description': 'barely audible music, compensated down to 25 Hz',
        'listening_spl_db': 35.0, 'reference_spl_db': 85.0, 'f3_hz': 25.0, 'enclosure_type': 'sealed',
        'system_snr_db': 110.0, 'session_minutes': 60.0, 'limiter_dbfs': -1.0},
}

SEVERITIES = ('PASS', 'WARN', 'FAIL')
EQ_WARNINGS = (
    'The filters only cut. Turn the volume up to get the midrange back to the listening level, and turn it down before '
    'you take the filters out: without them everything but the bass is louder at once.',
    'They fit one listening level. For another one, calculate them again.',
    'Never raise a gain above 0 dB. The headroom of the bass is what this design protects.',
    'Put them before a crossover, on all channels alike, with the limiter last.')
ASSUMPTIONS = (
    'ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to 25 years. Music '
    'in a garage is none of that, so take the curve as a starting point and trust your ears.',
    'The levels are taken as phon, so as the dB SPL of a 1000 Hz tone that is as loud.',
    'The sound is balanced as wanted at the reference level.',
    f'Peaks reach {REFERENCE_PEAK_DBFS:g} dBFS at the reference level.',
    f'The filter responses are calculated for a sample rate of {SAMPLE_RATE_HZ:g} Hz.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the '
               'volume down before you load or remove the filters, and raise it slowly.')


class LoudnessContourAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a LoudnessContourAdvisorError."""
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
        raise LoudnessContourAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _optional(value, name):
    return None if value is None else _number(value, name)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise LoudnessContourAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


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
    """One decimal, rounded up: 12.04 dB must not be printed as the 12.0 dB that it exceeds."""
    return _one(math.ceil(_tidy(value * 10)) / 10)


def _down(value):
    """One decimal, rounded down: 74.96 dB must not be printed as the 75.0 dB that it misses."""
    return _one(math.floor(_tidy(value * 10)) / 10)


# ---- contours ------------------------------------------------------------------------------------
def _anchor_spl_db(row, phon):
    freq, alpha, transfer, threshold = row
    if freq == REFERENCE_HZ:                # the definition of the phon
        return phon
    loudness = (4.47e-3 * (10 ** (0.025 * phon) - 1.15)
                + (0.4 * 10 ** ((threshold + transfer) / 10 - 9)) ** alpha)
    return 10 / alpha * math.log10(loudness) - transfer + 94


def _spl_db(freq, phon):
    for low, high in zip(ISO226_TABLE, ISO226_TABLE[1:]):
        if freq <= high[0]:
            break
    if freq in (low[0], high[0]):
        return _anchor_spl_db(low if freq == low[0] else high, phon)
    part = math.log(freq / low[0]) / math.log(high[0] / low[0])
    return (1 - part) * _anchor_spl_db(low, phon) + part * _anchor_spl_db(high, phon)


def iso226_spl_db(freq_hz, phon):
    """The sound pressure level in dB at which a tone of ``freq_hz`` is as loud as ``phon``."""
    return _spl_db(_number(freq_hz, 'freq_hz'), _number(phon, 'phon'))


def _differential(freq, listening, reference):
    return (_spl_db(freq, listening) - listening) - (_spl_db(freq, reference) - reference) + 0.0


def differential_contour_db(freq_hz, listening_spl_db, reference_spl_db):
    """How much more level a frequency needs than 1000 Hz, to sound as at the reference level."""
    return _differential(_number(freq_hz, 'freq_hz'), _number(listening_spl_db, 'listening_spl_db'),
                         _number(reference_spl_db, 'reference_spl_db'))


def differential_curve(listening_spl_db, reference_spl_db, frequencies_hz=KEY_BANDS_HZ):
    """{frequency: differential in dB}, for the 8 key bands unless other frequencies are given."""
    if type(frequencies_hz) not in (list, tuple):
        raise LoudnessContourAdvisorError('frequencies_hz: must be a list')
    return {_number(freq, 'freq_hz'): differential_contour_db(freq, listening_spl_db, reference_spl_db)
            for freq in frequencies_hz}


# ---- cut-only target -----------------------------------------------------------------------------
def _levels(listening_spl_db, reference_spl_db, f3_hz):
    return (_number(listening_spl_db, 'listening_spl_db'), _number(reference_spl_db, 'reference_spl_db'),
            _optional(f3_hz, 'f3_hz'))


def _band(f3):
    """The low edge of the usable band and all table frequencies above it.

    The differential is linear between them on a log scale, so its largest value is at one of them.
    """
    edge = DEFAULT_LOW_EDGE_HZ if f3 is None else f3
    return (edge, *(freq for freq in ANCHORS_HZ if freq > edge))


def _peak(listening, reference, f3):
    """The largest compensation in the usable band and its frequency, or 0 dB and None."""
    if listening >= reference:
        return 0.0, None
    return max((_differential(freq, listening, reference), freq) for freq in _band(f3))


def _taper_db(listening, reference, f3):
    """How far the compensation falls below f3 in all."""
    if f3 is None or listening >= reference:
        return 0.0
    return min(MAX_TAPER_DB, max(0.0, _differential(f3, listening, reference)))


def _compensation(freq, listening, reference, f3):
    if listening >= reference:
        return 0.0
    edge = _band(f3)[0]
    if freq >= edge:
        return _differential(freq, listening, reference)
    octaves = min(TAPER_OCTAVES, math.log2(edge / freq))
    return (_differential(edge, listening, reference)
            - _taper_db(listening, reference, f3) * octaves / TAPER_OCTAVES)


def compensation_db(freq_hz, listening_spl_db, reference_spl_db, f3_hz=None):
    """The differential that is used: tapered below f3, and 0 dB at or above the reference level."""
    return _compensation(_number(freq_hz, 'freq_hz'), *_levels(listening_spl_db, reference_spl_db, f3_hz))


def target_db(freq_hz, listening_spl_db, reference_spl_db, f3_hz=None):
    """The cut-only target, the compensation minus its peak. Never above 0 dB."""
    freq, levels = _number(freq_hz, 'freq_hz'), _levels(listening_spl_db, reference_spl_db, f3_hz)
    return min(0.0, _compensation(freq, *levels) - _peak(*levels)[0]) + 0.0


def midrange_cut_db(listening_spl_db, reference_spl_db, f3_hz=None):
    """How far 1000 Hz is attenuated so that the peak of the target stays at 0 dB. Never below 0 dB."""
    return _tidy(_peak(*_levels(listening_spl_db, reference_spl_db, f3_hz))[0])


# ---- filters -------------------------------------------------------------------------------------
def _biquad_db(kind, corner, q, gain, freq):
    """The response in dB of one Biquad of CamillaDSP, after the Audio EQ Cookbook."""
    a, w = 10 ** (gain / 40), 2 * math.pi * corner / SAMPLE_RATE_HZ
    cosine, alpha = math.cos(w), math.sin(w) / (2 * q)
    if kind == 'Peaking':
        above = (1 + alpha * a, -2 * cosine, 1 - alpha * a)
        below = (1 + alpha / a, -2 * cosine, 1 - alpha / a)
    else:
        cosine = cosine if kind == 'Lowshelf' else -cosine          # a high shelf is the mirrored low shelf
        side, root = 1 if kind == 'Lowshelf' else -1, 2 * math.sqrt(a) * alpha
        above = (a * (a + 1 - (a - 1) * cosine + root), side * 2 * a * (a - 1 - (a + 1) * cosine),
                 a * (a + 1 - (a - 1) * cosine - root))
        below = (a + 1 + (a - 1) * cosine + root, side * -2 * (a - 1 + (a + 1) * cosine),
                 a + 1 + (a - 1) * cosine - root)
    z = cmath.exp(-2j * math.pi * freq / SAMPLE_RATE_HZ)
    size = [abs(first + second * z + third * z * z) for first, second, third in (above, below)]
    return 20 * math.log10(size[0] / size[1])


def _highpass_db(kind, corner, order, freq):
    if kind == 'ButterworthHighpass':
        return -10 * math.log10(1 + (corner / freq) ** (2 * order))
    return -20 * math.log10(1 + (corner / freq) ** order)


@functools.lru_cache(maxsize=1024)
def _fitted(listening, reference, f3, tapered):
    """((name, type, freq, q, gain), ...) of the shelves and peaks that follow the target.

    Every gain in turn is set to the least-squares best for the rest that is left, within its limits. The shape of a
    filter changes only little with its gain, so this settles after a few rounds.
    """
    peak = _peak(listening, reference, f3)[0]
    if peak < MIN_CUT_DB:
        return ()
    band = _band(f3)
    edge, rest = band[0], [_compensation(freq, listening, reference, f3) - peak for freq in band]
    found, taper = [], _tidy(-_taper_db(listening, reference, f3), 1)
    if tapered and taper < 0:
        corner = _tidy(edge / 2, 1)
        found.append(('loudness_taper', 'Lowshelf', corner, SHELF_Q, taper))
        rest = [value - _biquad_db('Lowshelf', corner, SHELF_Q, taper, freq) for value, freq in zip(rest, band)]
    parts = [('Highshelf', _tidy(edge * (REFERENCE_HZ / edge) ** position, 1), SHELF_Q)
             for position in SHELF_POSITIONS] + [('Peaking', *item) for item in PEAKS]
    gains, curves = [0.0] * len(parts), [[0.0] * len(band) for _ in parts]
    low = FILTER_LIMITS['Peaking']['gain'][0]
    for _ in range(100):
        moved = 0.0
        for index, part in enumerate(parts):
            guess = min(gains[index], -1.0)
            shape = [_biquad_db(*part, guess, freq) / guess for freq in band]
            wanted = [value + curve for value, curve in zip(rest, curves[index])]
            gain = math.fsum(x * y for x, y in zip(shape, wanted)) / math.fsum(x * x for x in shape)
            gain = max(low, min(0.0, gain))
            moved = max(moved, abs(gain - gains[index]))
            curve = [_biquad_db(*part, gain, freq) for freq in band]
            rest = [value - new for value, new in zip(wanted, curve)]
            gains[index], curves[index] = gain, curve
        if moved < 0.005:
            break
    names = ('loudness_shelf_1', 'loudness_shelf_2', 'loudness_mid', 'loudness_presence')
    for name, part, gain in zip(names, parts, gains):
        if gain <= -MIN_CUT_DB:
            found.append((name, *part, _tidy(gain, 1)))
    return tuple(found)


def recommended_subsonic_hpf_hz(f3_hz):
    """0.8 * f3, the corner for a ported box, from 15 to 160 Hz."""
    low, high = SAFE_HPF_HZ
    return _tidy(max(low, min(high, HPF_RATIO * _number(f3_hz, 'f3_hz'))), 1)


def _used_hpf(f3, enclosure, stated):
    """The corner that goes into the filters, or None. For a ported box, one that is too low is replaced."""
    if enclosure != 'ported' or f3 is None:
        return stated
    if stated is None or _tidy(stated / f3) < WARN_HPF_RATIO:
        return recommended_subsonic_hpf_hz(f3)
    return stated


def _needs_taper(f3, corner):
    """Whether the low shelf is needed: a high-pass far below f3 leaves the bass under f3 standing."""
    return corner is None or f3 is not None and _tidy(corner / f3) < WARN_HPF_RATIO


def _unsafe(name, reason):
    raise LoudnessContourAdvisorError(f'{name}: {reason}', 'unsafe_filter')


def _parameters(entry, name, keys):
    """The parameters of a filter, which must be exactly these: an unknown one could be a gain."""
    parameters = entry.get('parameters')
    if set(entry) != {'type', 'parameters'} or type(parameters) is not dict or set(parameters) != set(keys):
        _unsafe(name, f"must have exactly the parameters {', '.join(keys)}")
    return parameters


def _check_biquad(entry, name):
    values = _parameters(entry, name, ('type', 'freq', 'q', 'gain'))
    if type(values['type']) is not str or values['type'] not in FILTER_LIMITS:
        _unsafe(name, f"a Biquad must be of type {', '.join(FILTER_LIMITS)}")
    for key, (low, high) in FILTER_LIMITS[values['type']].items():
        if not _is_finite(values[key]) or not low <= values[key] <= high:
            _unsafe(name, f'{key} must be a finite number from {low:g} to {high:.5g}')


def _check_highpass(entry, name):
    values = _parameters(entry, name, ('type', 'freq', 'order'))
    low, high, _ = LIMITS['subsonic_hpf_hz']
    if (type(values['type']) is not str or values['type'] not in HPF_TYPES or type(values['order']) is not int
            or values['order'] not in HPF_ORDERS or not _is_finite(values['freq'])
            or not low <= values['freq'] <= high):
        _unsafe(name, f'must be a Butterworth or Linkwitz-Riley high-pass of order 2 or 4 from {low:g} to {high:g} Hz')


def _check_limiter(entry, name):
    values = _parameters(entry, name, ('clip_limit', 'soft_clip'))
    low, high, _ = LIMITS['limiter_dbfs']
    if not _is_finite(values['clip_limit']) or not low <= values['clip_limit'] <= high:
        _unsafe(name, f'clip_limit must be a finite number from {low:g} to {high:g} dBFS')
    if values['soft_clip'] is not False:
        _unsafe(name, 'soft_clip must be false')


def assert_cut_only(filters):
    """Return ``filters``, a dict of CamillaDSP filters, or raise if they could boost or are outside the safe bounds.

    Allowed are at most 8 Highshelf, Lowshelf or Peaking cuts, at most one high-pass and exactly one limiter.
    """
    if type(filters) is not dict:
        _unsafe('filters', 'must be an object')
    checks = {'Biquad': _check_biquad, 'BiquadCombo': _check_highpass, 'Limiter': _check_limiter}
    counts = dict.fromkeys(checks, 0)
    for key, entry in filters.items():
        if type(key) is not str or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', key):
            _unsafe('filters', 'a name must begin with a letter and have at most 64 letters, digits and underscores')
        name = f'filters[{key}]'
        kind = entry.get('type') if type(entry) is dict else None
        if type(kind) is not str or kind not in checks:
            _unsafe(name, f"must be a {', '.join(checks)}")
        checks[kind](entry, name)
        counts[kind] += 1
    if counts['Biquad'] > MAX_EQ_FILTERS:
        _unsafe('filters', f'at most {MAX_EQ_FILTERS} shelves and peaks are allowed')
    if counts['BiquadCombo'] > 1:
        _unsafe('filters', 'at most one high-pass is allowed')
    if counts['Limiter'] != 1:
        _unsafe('filters', 'exactly one limiter is required')
    return filters


def camilladsp_filters(listening_spl_db, reference_spl_db, f3_hz=None, enclosure_type=None, subsonic_hpf_hz=None,
                       limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """The cut-only CamillaDSP filters, in the order in which they belong into the pipeline."""
    listening, reference, f3 = _levels(listening_spl_db, reference_spl_db, f3_hz)
    if enclosure_type is not None:
        _choice(enclosure_type, 'enclosure_type', ENCLOSURES)
    corner = _used_hpf(f3, enclosure_type, _optional(subsonic_hpf_hz, 'subsonic_hpf_hz'))
    limit = _number(limiter_dbfs, 'limiter_dbfs')
    filters = {}
    if corner is not None:
        filters['loudness_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': corner, 'order': 4}}
    for name, kind, freq, q, gain in _fitted(listening, reference, f3, _needs_taper(f3, corner)):
        filters[name] = {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}
    filters['loudness_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limit, 'soft_clip': False}}
    return assert_cut_only(filters)


def filter_response_db(filters, freq_hz, highpass=True):
    """The summed response of checked filters at one frequency, without the limiter. Never above 0 dB."""
    freq, total = _number(freq_hz, 'freq_hz'), 0.0
    for entry in assert_cut_only(filters).values():
        values = entry['parameters']
        if entry['type'] == 'Biquad':
            total += _biquad_db(values['type'], values['freq'], values['q'], values['gain'], freq)
        elif entry['type'] == 'BiquadCombo' and highpass:
            total += _highpass_db(values['type'], values['freq'], values['order'], freq)
    return min(0.0, total) + 0.0


def _scalar(value):
    """A YAML scalar. The names in checked filters are plain words, but one like ``on`` or ``null`` needs quotes."""
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is str:
        return value if '_' in value or value in (*FILTER_LIMITS, *HPF_TYPES) else json.dumps(value)
    if type(value) is int:
        return str(value)
    text = f'{value:.6f}'.rstrip('0')       # never 1e-05, which YAML 1.1 reads as a text
    return text + '0' if text.endswith('.') else text


def camilladsp_yaml(filters, channels=(0, 1)):
    """Checked filters as a CamillaDSP YAML snippet: the filters and one pipeline step for the given channels."""
    assert_cut_only(filters)
    if (type(channels) not in (list, tuple) or not channels
            or any(type(item) is not int or not 0 <= item <= MAX_CHANNEL for item in channels)
            or len(set(channels)) != len(channels)):
        raise LoudnessContourAdvisorError(f'channels: must be a list of different integers from 0 to {MAX_CHANNEL}')
    lines = ['# Cut-only low-volume compensation. Merge it into your configuration, before any crossover.', 'filters:']
    for name, entry in filters.items():
        lines += [f'  {_scalar(name)}:', f"    type: {entry['type']}", '    parameters:',
                  *(f'      {key}: {_scalar(value)}' for key, value in entry['parameters'].items())]
    lines += ['pipeline:', '  - type: Filter', f"    channels: [{', '.join(map(str, channels))}]", '    names:',
              *(f'      - {_scalar(name)}' for name in filters)]
    return '\n'.join(lines) + '\n'


# ---- inputs and results --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class LoudnessContourSetup:
    """The stated values, validated. None stands for a value that is not given."""

    listening_spl_db: Optional[float] = None
    reference_spl_db: Optional[float] = None
    f3_hz: Optional[float] = None
    enclosure_type: Optional[str] = None
    subsonic_hpf_hz: Optional[float] = None
    system_snr_db: float = DEFAULT_SYSTEM_SNR_DB
    ambient_noise_dba: Optional[float] = None
    session_minutes: Optional[float] = None
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS

    def __post_init__(self):
        for name in ('listening_spl_db', 'reference_spl_db'):
            if getattr(self, name) is None:
                raise LoudnessContourAdvisorError(f'{name}: is required', 'missing_field')
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and not (value is None and field.default is None):
                object.__setattr__(self, field.name, _number(value, field.name))
        if self.enclosure_type is not None:
            _choice(self.enclosure_type, 'enclosure_type', ENCLOSURES)

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    category: str
    severity: str
    message: str
    recommendation: str

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class BandPoint:
    """One key band. ``filter_db`` is the response of all filters, with the high-pass and without the limiter."""

    freq_hz: float
    listening_contour_db: float
    reference_contour_db: float
    differential_db: float
    compensation_db: float
    target_db: float
    filter_db: float
    in_usable_band: bool

    def to_dict(self):
        """The band as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Subsonic:
    """The stated, the recommended and the used corner of the subsonic high-pass."""

    enclosure_type: Optional[str]
    stated_hz: Optional[float]
    recommended_hz: Optional[float]
    used_hz: Optional[float]

    def to_dict(self):
        """The high-pass as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class LevelBudget:
    """What the midrange cut costs in SNR and headroom."""

    peak_gain_db: float
    peak_frequency_hz: Optional[float]
    midrange_cut_db: float
    volume_makeup_db: float
    system_snr_db: float
    residual_snr_db: float
    limiter_dbfs: float
    peak_level_dbfs: float
    headroom_margin_db: float
    ambient_margin_db: Optional[float]

    def to_dict(self):
        """The budget as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class PlayCap:
    """The session against the 4-hour play cap. ``within_cap`` is None if no session is given."""

    session_minutes: Optional[float]
    play_cap_minutes: float
    within_cap: Optional[bool]

    def to_dict(self):
        """The play cap as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class LoudnessContourReport:
    """The judged compensation."""

    preset: Optional[str]
    setup: LoudnessContourSetup
    bands: tuple
    levels: LevelBudget
    subsonic: Subsonic
    play_cap: PlayCap
    max_fit_error_db: float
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

    def filters(self):
        """The CamillaDSP filters for these inputs."""
        return _setup_filters(self.setup)

    def recommendations(self):
        """What to do about everything that did not pass, the failures first."""
        return tuple(item.recommendation for level in ('FAIL', 'WARN') for item in self.findings
                     if item.severity == level)

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        filters, levels = self.filters(), self.levels.to_dict()
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        return {'schema_version': SCHEMA_VERSION, 'kind': 'loudness_contour', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status, 'preset': self.preset,
                'inputs': self.setup.to_dict(), **levels, 'bands': [item.to_dict() for item in self.bands],
                'subsonic': self.subsonic.to_dict(), 'play_cap': self.play_cap.to_dict(),
                'eq': {'camilladsp_filters': filters, 'camilladsp_yaml': camilladsp_yaml(filters),
                       'max_fit_error_db': _tidy(self.max_fit_error_db), 'warnings': list(EQ_WARNINGS)},
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- calculation ---------------------------------------------------------------------------------
def _setup_filters(setup):
    return camilladsp_filters(setup.listening_spl_db, setup.reference_spl_db, setup.f3_hz, setup.enclosure_type,
                              setup.subsonic_hpf_hz, setup.limiter_dbfs)


def _band_points(setup, filters):
    listening, reference, f3 = setup.listening_spl_db, setup.reference_spl_db, setup.f3_hz
    return tuple(BandPoint(freq, _spl_db(freq, listening), _spl_db(freq, reference),
                           _differential(freq, listening, reference), _compensation(freq, listening, reference, f3),
                           target_db(freq, listening, reference, f3), filter_response_db(filters, freq),
                           freq >= _band(f3)[0]) for freq in KEY_BANDS_HZ)


def _fit_error(setup, filters):
    levels = setup.listening_spl_db, setup.reference_spl_db, setup.f3_hz
    return max(abs(filter_response_db(filters, freq, highpass=False) - target_db(freq, *levels))
               for freq in _band(setup.f3_hz))


def _level_budget(setup):
    peak, freq = _peak(setup.listening_spl_db, setup.reference_spl_db, setup.f3_hz)
    cut = _tidy(peak)
    level = REFERENCE_PEAK_DBFS + setup.listening_spl_db - setup.reference_spl_db + cut
    ambient = None if setup.ambient_noise_dba is None else setup.listening_spl_db - setup.ambient_noise_dba
    return LevelBudget(cut, freq, cut, cut, setup.system_snr_db, setup.system_snr_db - cut, setup.limiter_dbfs, level,
                       setup.limiter_dbfs - level, ambient)


# ---- judgement -----------------------------------------------------------------------------------
_NOTHING = 'No change is needed for this check.'


def _judge_contour(setup, levels):
    listening, reference = setup.listening_spl_db, setup.reference_spl_db
    if listening > reference:
        return Finding('ABOVE_REFERENCE', 'contour', 'WARN',
                       f'The listening level of {listening:g} dB is above the reference level of {reference:g} dB. '
                       'Loudness compensation would be inverted there, so nothing is compensated.',
                       'Leave the loudness compensation out, or listen at the reference level or below.')
    if levels.peak_gain_db < MIN_CUT_DB:
        return Finding('NO_COMPENSATION_NEEDED', 'contour', 'PASS',
                       f'At {listening:g} dB, with a reference level of {reference:g} dB, the balance is as it should '
                       'be, and nothing is compensated.', _NOTHING)
    return Finding('COMPENSATION_READY', 'contour', 'PASS',
                   f'At {listening:g} dB instead of {reference:g} dB, {levels.peak_frequency_hz:g} Hz needs '
                   f'{_one(levels.peak_gain_db)} dB more than 1000 Hz. It stays at 0 dB, and the midrange is cut.',
                   _NOTHING)


def _judge_depth(levels):
    cut = levels.midrange_cut_db
    if cut > FAIL_CUT_DB:
        return Finding('EXTREME_CUT', 'depth', 'FAIL',
                       f'The midrange is cut by {_up(cut)} dB, more than {FAIL_CUT_DB:g} dB.',
                       'Listen louder, set a lower reference level, or state a higher f3_hz so that the lowest bass is '
                       'not compensated.')
    if cut > WARN_CUT_DB:
        return Finding('DEEP_CUT', 'depth', 'WARN',
                       f'The midrange is cut by {_up(cut)} dB, more than {WARN_CUT_DB:g} dB. That takes much volume '
                       'and brings the noise of the electronics up.',
                       'Listen a little louder, or give up the lowest bass with a higher f3_hz.')
    return Finding('CUT_DEPTH_OK', 'depth', 'PASS', f'The midrange is cut by {_one(cut)} dB, at most '
                   f'{WARN_CUT_DB:g} dB.', _NOTHING)


def _judge_snr(levels):
    residual = levels.residual_snr_db
    text = (f'{_down(residual)} dB of SNR are left, of {levels.system_snr_db:g} dB, after the midrange cut')
    if _tidy(residual) < FAIL_SNR_DB:
        return Finding('SNR_LOST', 'noise', 'FAIL', f'{text}. That is below {FAIL_SNR_DB:g} dB, and noise is heard '
                       'in quiet passages.', 'Use a cleaner converter and amplifier chain, or less compensation.')
    if _tidy(residual) < WARN_SNR_DB:
        return Finding('LOW_SNR', 'noise', 'WARN', f'{text}. That is below {WARN_SNR_DB:g} dB, and hiss can be heard '
                       'close to the speakers.', 'Lower the gain of the amplifier instead of the digital volume, or '
                       'use less compensation.')
    return Finding('SNR_OK', 'noise', 'PASS', f'{text}.', _NOTHING)


def _judge_headroom(levels):
    margin = levels.headroom_margin_db
    text = (f'With the volume turned up by {_one(levels.volume_makeup_db)} dB for the cut, peaks reach '
            f'{_one(levels.peak_level_dbfs)} dBFS, and the limiter is at {levels.limiter_dbfs:g} dBFS')
    if _tidy(margin) < 0:
        return Finding('LIMITER_ACTIVE', 'headroom', 'WARN', f'{text}. It will work on the peaks.',
                       f'Find {_up(-margin)} dB: raise the limiter ceiling, if the speakers allow it, or listen more '
                       'quietly.')
    return Finding('HEADROOM_OK', 'headroom', 'PASS', f'{text}. {_down(margin)} dB are left.', _NOTHING)


def _judge_ambient(setup, levels):
    margin = levels.ambient_margin_db
    distance = f'{_up(-margin)} dB below' if _tidy(margin) < 0 else f'{_down(margin)} dB above'
    text = f'The listening level is {distance} the ambient noise of {setup.ambient_noise_dba:g} dBA'
    if _tidy(margin) < MIN_AMBIENT_MARGIN_DB:
        return Finding('MASKED_BY_AMBIENT', 'ambient', 'WARN', f'{text}. Below {MIN_AMBIENT_MARGIN_DB:g} dB the noise '
                       'covers quiet passages, and compensation does not bring them back.',
                       'Lower the noise first. If that is not possible, listen a little louder.')
    return Finding('AMBIENT_OK', 'ambient', 'PASS', f'{text}.', _NOTHING)


def _judge_play_cap(setup):
    text = f'The session lasts {setup.session_minutes:.10g} min'
    if setup.session_minutes > PLAY_CAP_MIN:
        return Finding('OVER_PLAY_CAP', 'session', 'WARN', f'{text}, more than the 4-hour play cap of '
                       f'{PLAY_CAP_MIN:g} min.', f'Keep the session to {PLAY_CAP_MIN:g} min, with breaks in between.')
    return Finding('PLAY_CAP_OK', 'session', 'PASS', f'{text}, within the 4-hour play cap of {PLAY_CAP_MIN:g} min.',
                   _NOTHING)


def _judge_subsonic(setup, levels, subsonic):
    """The Finding for the high-pass, or None if there is nothing to judge."""
    f3, stated, wanted = setup.f3_hz, setup.subsonic_hpf_hz, subsonic.recommended_hz
    ported = setup.enclosure_type == 'ported'
    if stated is None:
        if not ported:
            return None
        if levels.peak_gain_db < MIN_CUT_DB:
            return Finding('SUBSONIC_NOT_STRESSED', 'subsonic', 'PASS', 'No subsonic high-pass is given for the ported '
                           'box, but nothing is compensated that would stress it more.', _NOTHING)
        advice = ('State f3_hz to get a subsonic high-pass for it.' if wanted is None else
                  f'Keep the high-pass at {wanted:g} Hz that is in the filters.')
        return Finding('SUBSONIC_MISSING', 'subsonic', 'WARN', 'No subsonic high-pass is given for the ported box. '
                       'With the bass left standing and the volume up, the cone moves freely below the tuning.',
                       advice)
    if f3 is None:
        if not ported:
            return None
        return Finding('SUBSONIC_UNVERIFIED', 'subsonic', 'WARN', f'The subsonic high-pass at {stated:g} Hz for the '
                       'ported box cannot be verified without f3_hz.',
                       'State f3_hz so that the high-pass can be checked against the port tuning.')
    ratio, text = _tidy(stated / f3), f'The subsonic high-pass at {stated:g} Hz is at {stated / f3:.2f} of f3'
    if ported and ratio < WARN_HPF_RATIO:
        failed = ratio < FAIL_HPF_RATIO
        limit = FAIL_HPF_RATIO if failed else WARN_HPF_RATIO
        return Finding('SUBSONIC_UNSAFE' if failed else 'SUBSONIC_LOW', 'subsonic', 'FAIL' if failed else 'WARN',
                       f'{text}, below {limit:g}. It does not hold the cone of the ported box below its tuning.',
                       f'Move it up to {wanted:g} Hz, as in the filters here.')
    if ratio > 1:
        return Finding('SUBSONIC_HIGH', 'subsonic', 'WARN', f'{text}, above it. It takes away bass that the speaker '
                       'can play and that is compensated here.',
                       f'Move it below {f3:g} Hz' + (f', to {wanted:g} Hz.' if ported else ', or leave it out.'))
    return Finding('SUBSONIC_OK', 'subsonic', 'PASS', f'{text}.', _NOTHING)


def _not_judged(setup):
    found = []
    if setup.f3_hz is None:
        found.append(f'f3_hz: not given, so the compensation begins at {DEFAULT_LOW_EDGE_HZ:g} Hz. A smaller speaker '
                     'cannot play that, and the midrange is cut more than needed.')
    if setup.enclosure_type is None:
        found.append('enclosure_type: not given, so it is not known if a subsonic high-pass is needed.')
    if setup.f3_hz is None and setup.subsonic_hpf_hz is not None:
        found.append('subsonic_hpf_hz: cannot be judged without f3_hz.')
    if setup.ambient_noise_dba is None:
        found.append('ambient_noise_dba: not given, so it is not known if noise covers quiet passages.')
    if setup.session_minutes is None:
        found.append(f'session_minutes: not given, so the 4-hour play cap of {PLAY_CAP_MIN:g} min is not checked.')
    if max(setup.listening_spl_db, setup.reference_spl_db) > ISO_FULL_RANGE_PHON:
        found.append(f'treble: above {ISO_FULL_RANGE_PHON:g} phon ISO 226 holds only up to 4000 Hz. What is above is '
                     'extrapolated with the same formula.')
    return tuple(found)


def _merge_preset(preset, stated):
    """The stated values over those of the preset."""
    if preset is None:
        return stated
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    return {**base, **stated}


def audit_loudness_contour(preset=None, **values):
    """Judge one low-volume compensation and return a LoudnessContourReport.

    The arguments are the fields of ``LoudnessContourSetup``; they replace those of the ``preset``. None stands for a
    value that is not given. The status is the worst severity of all findings. Raises ValueError for invalid values.
    """
    fields = {field.name for field in dataclasses.fields(LoudnessContourSetup)}
    for name in values:
        if name not in fields:
            raise LoudnessContourAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    stated = {name: value for name, value in values.items() if value is not None}
    setup = LoudnessContourSetup(**_merge_preset(preset, stated))

    filters, levels = _setup_filters(setup), _level_budget(setup)
    ported = setup.enclosure_type == 'ported' and setup.f3_hz is not None
    subsonic = Subsonic(setup.enclosure_type, setup.subsonic_hpf_hz,
                        recommended_subsonic_hpf_hz(setup.f3_hz) if ported else None,
                        _used_hpf(setup.f3_hz, setup.enclosure_type, setup.subsonic_hpf_hz))
    minutes = setup.session_minutes
    findings = [_judge_contour(setup, levels), _judge_depth(levels), _judge_snr(levels), _judge_headroom(levels)]
    if levels.ambient_margin_db is not None:
        findings.append(_judge_ambient(setup, levels))
    if minutes is not None:
        findings.append(_judge_play_cap(setup))
    findings.append(_judge_subsonic(setup, levels, subsonic))
    return LoudnessContourReport(preset, setup, _band_points(setup, filters), levels, subsonic,
                                 PlayCap(minutes, PLAY_CAP_MIN, None if minutes is None else minutes <= PLAY_CAP_MIN),
                                 _fit_error(setup, filters), tuple(item for item in findings if item),
                                 _not_judged(setup))


def list_presets():
    """The values of all presets by name."""
    return {name: dict(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<37} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    inputs = report['inputs']
    session = inputs['session_minutes']
    lines = [f"Loudness contour: {report['status']}",
             f"  Levels             {inputs['listening_spl_db']:g} dB, reference {inputs['reference_spl_db']:g} dB",
             f"  Midrange cut       {_one(report['midrange_cut_db'])} dB",
             f"  SNR                {_one(report['residual_snr_db'])} dB left of {report['system_snr_db']:g} dB",
             f"  Headroom           {_one(report['headroom_margin_db'])} dB below the limiter",
             f"  Play cap           {'no session given' if session is None else f'{session:g} min'}, cap "
             f"{report['play_cap']['play_cap_minutes']:g} min",
             '  Band Hz    needed dB  target dB  filters dB']
    lines += [f"  {item['freq_hz']:<9g} {_one(item['differential_db']):>10} {_one(item['target_db']):>10} "
              f"{_one(item['filter_db']):>11}" for item in report['bands']]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Not judged:', report['not_judged']), ('Recommendations:', report['recommendations']),
                         ('Equalizer:', report['eq']['warnings']), ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    lines += ['CamillaDSP:', *(f'  {line}' for line in report['eq']['camilladsp_yaml'].splitlines())]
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


_HELP = {
    'listening_spl_db': 'level at which you listen', 'reference_spl_db': 'level for which the sound was balanced',
    'f3_hz': 'lowest usable frequency of the speaker or subwoofer',
    'enclosure_type': ' or '.join(ENCLOSURES), 'subsonic_hpf_hz': 'corner of the subsonic high-pass',
    'system_snr_db': f'SNR of converter and amplifier (default {DEFAULT_SYSTEM_SNR_DB:g})',
    'ambient_noise_dba': 'noise in the garage', 'session_minutes': 'length of the session',
    'limiter_dbfs': f'limiter ceiling, -12.0 to -0.1 (default {DEFAULT_LIMITER_DBFS:g})'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.loudness_contour_advisor', allow_abbrev=False,
        description='Work out a cut-only loudness compensation for listening at low volume. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    for name, text in _HELP.items():
        kind = float if name in LIMITS else str
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=kind,
                            metavar='NAME' if kind is str else 'N',
                            help=f'{text}, in {LIMITS[name][2]}' if name in LIMITS else text)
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
        report = audit_loudness_contour(**options).to_dict()
    except LoudnessContourAdvisorError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
