"""Harmonic distortion, intermodulation and rub-and-buzz diagnostics of measured speaker sweeps (stdlib only).

``diagnose(data)`` judges one measurement and ``compare(baseline, current)`` two of them. Both take plain dicts, as
``parse_measurement(text)`` reads them from JSON, and return a dict that is plain JSON. The parts are there on their
own: ``dbc_to_percent``, ``percent_to_dbc``, ``rss``, ``clean_spl``, ``band_of``, ``thresholds`` and ``list_presets``.

A measurement:

* ``sweep_level_dbfs`` and ``points`` are required. A point has ``freq_hz``, ``spl_db`` of the fundamental and
  ``harmonics`` H2 to H9, of which H2 and H3 are required. A harmonic is a number in the ``unit`` of its point or of the
  measurement, or {'value', 'unit'}. The unit is dBc or percent and is never guessed.
* Optional: ``name``, ``imd``, ``target_spl_db`` (one number or one per band), ``identify_level_dbfs``, ``eq``,
  ``limiter_dbfs``, ``active_tweeter``, ``tweeter_hpf_hz``, ``delays_ms`` and ``play_cap_min``. What is not given is
  listed in ``not_judged`` and never counts as passed.

Physics:

* All distortion is relative to the fundamental: percent = 100 * 10^(dBc / 20). THD is the root of the summed squares
  of the measured harmonics, rub and buzz that of H4 to H9. No distortion at all has no level in dB and is None.
* IMD from sidebands is the root of their summed squares. The dBc are relative to the 7 kHz tone for SMPTE (60 Hz and
  7 kHz, 4:1) and to one of the two equal tones for CCIF (19 and 20 kHz, 1:1). An analyzer that refers CCIF to the sum
  of both tones shows 6 dB less.
* Clean SPL is the level at which THD reaches the clean limit of the band, estimated from one sweep. Upwards the
  harmonic of order n is taken to grow by n - 1 dB per dB, and never more than 12 dB are extrapolated, as a driver at
  its stops is far worse than any such law. Downwards only 1 dB per dB is credited. Both err on the safe side. The
  value of a band is that of its worst point.

Judgements: the limits in ``thresholds()`` are conventions of this engine for garage speakers and no standard. A
distortion exactly at its limit is still on the better side. A classification names the likely cause and is no proof.

Refusals and verdicts: a value that is no finite number, an unknown field or a frequency outside 20 Hz to 20 kHz raises
``DistortionDiagnosticsError``. A finite value outside of a safety bound is a valid statement about an unsafe system: it
is a finding with the severity FAIL. Safety bounds are compared exactly, without any tolerance.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only the command line reads
the file that it is given.
"""
from __future__ import annotations

import argparse
import bisect
import copy
import dataclasses
import json
import math
import os
import re
import sys

SCHEMA_VERSION = 1

SEVERITIES = ('PASS', 'WARN', 'FAIL')
FREQ_HZ = (20.0, 20000.0)
SPL_DB = (0.0, 160.0)
DBC = (-200.0, 20.0)
PERCENT = (0.0, 1000.0)                     # 1000 % is +20 dBc
UNITS = {'dBc': 'dBc', 'dbc': 'dBc', 'percent': 'percent', '%': 'percent'}
ORDERS = tuple(range(2, 10))
HARMONICS = tuple(f'H{order}' for order in ORDERS)
EVEN, ODD, H3_H5, RUB_BUZZ = (2, 4, 6, 8), (3, 5, 7, 9), (3, 5), (4, 5, 6, 7, 8, 9)

# The lower edge belongs to a band, the upper one to the next band; 20 kHz belongs to the tweeter.
BANDS = {'subwoofer': (20.0, 100.0), 'midwoofer': (100.0, 2000.0), 'tweeter': (2000.0, 20000.0)}
# (warn, fail) in percent. The warn limit of THD is also the limit of clean SPL.
LIMITS = {
    'thd_percent': {'subwoofer': (5.0, 15.0), 'midwoofer': (3.0, 10.0), 'tweeter': (1.5, 5.0)},
    'rub_buzz_percent': {'subwoofer': (1.0, 3.0), 'midwoofer': (0.5, 1.5), 'tweeter': (0.5, 1.5)},
    'h2_percent': {'subwoofer': (4.0, 12.0), 'midwoofer': (2.5, 8.0), 'tweeter': (1.2, 4.0)},
    'h3_h5_percent': {'subwoofer': (3.0, 10.0), 'midwoofer': (2.0, 6.0), 'tweeter': (1.0, 3.0)}}
IMD_LIMITS = {'smpte': (1.0, 3.0), 'ccif': (1.0, 3.0)}
IMD_TONES = {'smpte': '60 Hz and 7 kHz, 4:1', 'ccif': '19 kHz and 20 kHz, 1:1'}
ODD_DOMINANCE = 1.5                         # odd over even harmonics, for symmetrical clipping
H2_DOMINANCE = 2.0                          # H2 over H3, for an offset
RATTLE_HZ = (40.0, 300.0)
RATTLE_HALF_WIDTH_OCTAVES = 0.4             # wide enough for the neighbours in a third-octave sweep
STEEP_DB_PER_OCTAVE = 6.0
MAX_EXTRAPOLATION_DB = 12.0
HEADROOM_WARN_DB, HEADROOM_FAIL_DB = 0.0, -6.0

# Regression: a rise must exceed both, the ratio and the share of the warn limit of the band.
REGRESSION_DB = (3.0, 6.0)
REGRESSION_SHARE = (0.25, 1.0)
HEADROOM_LOSS_DB = (3.0, 6.0)
SPL_SHIFT_DB = 3.0
LEVEL_MISMATCH_DB = 0.5
MATCH_OCTAVES = 1 / 48

# Safety bounds.
SWEEP_CEILING_DBFS = -12.0
IDENTIFY_CEILING_DBFS = -20.0
MAX_EQ_GAIN_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
MIN_TWEETER_HPF_HZ = 800.0
DELAY_MS = (0.0, 20.0)
PLAY_CAP_MIN = 240.0

MAX_INPUT_BYTES = 2 * 1024 * 1024
MAX_DEPTH = 32
MAX_POINTS, MAX_EQ, MAX_DELAYS, MAX_SIDEBANDS, MAX_TEXT = 2000, 256, 64, 64, 120

_TOLERANCE = 1e-9                           # for calculated percentages and dB, never for safety bounds

FIELDS = ('name', 'unit', 'sweep_level_dbfs', 'points', 'imd', 'target_spl_db', 'identify_level_dbfs', 'eq',
          'limiter_dbfs', 'active_tweeter', 'tweeter_hpf_hz', 'delays_ms', 'play_cap_min')
IMD_FIELDS = tuple(f'{method}_{kind}' for method in IMD_LIMITS for kind in ('percent', 'sidebands_dbc'))

SAFETY_NOTE = ('Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below '
               '-12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.')

# (root cause, remediation) of each code.
ADVICE = {
    'RUB_BUZZ_MECHANICAL_FAULT': (
        'High-order harmonics H4 to H9 point to a mechanical fault in the driver: a rubbing voice coil, a torn '
        'surround, a loose dust cap or workshop sawdust in the gap.',
        ('Stop loud playback on this driver until it is checked.',
         'With the amplifier off, push the cone evenly with spread fingers: scraping means a rubbing voice coil.',
         'Look at the surround and the dust cap for tears and loose glue; re-glue them or have the driver reconed.',
         'Vacuum sawdust from around the driver with a soft brush, never with compressed air, and keep the grille on.',
         'Repeat the same sweep at the same level and compare.')),
    'ENCLOSURE_OR_GARAGE_RATTLE': (
        'A sharp peak of the harmonics at one bass frequency points to something that rattles along: the garage door '
        'track, a tool drawer or a loose cabinet screw.',
        ('Play a quiet tone at this frequency, at or below -20 dBFS, and hold the door track, drawers and shelves one '
         'after another until the noise stops.',
         'Tighten the cabinet and driver screws evenly and by hand.',
         'Put felt or foam tape on the part that rattles, and move loose tools away from the speaker.',
         'Repeat the sweep with the microphone close to the cone. If the peak stays, treat it as a driver fault.')),
    'SYMMETRICAL_CLIPPING_OR_XMAX': (
        'Dominant odd harmonics H3 and H5 point to symmetrical limiting: the amplifier clips or the driver reaches '
        'its excursion limit Xmax.',
        ('Lower the level by 3 to 6 dB and repeat the sweep: a steep fall of H3 confirms it.',
         'Look for the clip light of the amplifier and check its supply voltage and gain setting.',
         'Below the tuning of a ported box, add a subsonic high-pass; cut the bass instead of raising it.',
         'Lower the limiter ceiling so that the amplifier stays out of clipping.')),
    'ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET': (
        'A dominant second harmonic points to an asymmetrical motor or suspension: a voice-coil offset, a sagging '
        'suspension or a shift of the rest position by heat.',
        ('Let the driver cool down and repeat the sweep: if H2 falls, the shift was thermal.',
         'Check that the cone rests centred; turn a woofer that is mounted facing up or down by 180 degrees.',
         'Check the amplifier output for DC with a multimeter: more than about 50 mV needs repair.',
         'Check the box for leaks and the driver for a sagging spider.')),
    'TWEETER_THERMAL_STRESS': (
        'High distortion above 2 kHz points to a tweeter under thermal or excursion stress.',
        ('Lower the tweeter level now and let the voice coil cool down.',
         'Check that the tweeter high-pass is at 800 Hz or above, and better one octave above the resonance of the '
         'tweeter.',
         'Check that the limiter ceiling is from -12.0 to -0.1 dBFS and lower it if the tweeter runs loud for long.',
         'If the distortion stays at a low level, replace the diaphragm or the tweeter.')),
    'IMD_CLIPPING': (
        'Two-tone intermodulation is high: the amplifier clips, or a driver modulates high tones with its bass '
        'excursion.',
        ('Lower the level by 3 dB and repeat the test: a steep fall means clipping.',
         'Check the gain stages before the amplifier for overload and set the limiter lower.',
         'Take the bass away from the small speakers with a high-pass and leave it to the subwoofer.')),
    'THD_HIGH': (
        'The total harmonic distortion is above the clean limit of the band, without a typical pattern.',
        ('Repeat the sweep at a lower level and with the microphone closer, to rule out noise and the room.',
         'Compare the left and the right speaker to find the one that differs.',
         'Check the wiring, the amplifier and the driver one by one.')),
    'CLEAN_HEADROOM_LOW': (
        'The band cannot reach the target level with clean sound.',
        ('Lower the target level or sit closer to the speakers.',
         'Move the crossover so that the weaker driver gets less of the band.',
         'Use a driver with more output. Do not raise the EQ.')),
    'UNSAFE_SWEEP_LEVEL': (
        'The measurement sweep is louder than the ceiling of -12 dBFS and can destroy a driver.',
        ('Set the sweep to -12 dBFS or lower and measure again.',
         'If the result is too noisy, use a longer sweep or a closer microphone, not a louder sweep.')),
    'UNSAFE_IDENTIFY_LEVEL': (
        'The identify tone is louder than the ceiling of -20 dBFS.',
        ('Set the identify tone to -20 dBFS or lower.',)),
    'POSITIVE_EQ_GAIN': (
        'An EQ filter raises the level. A boost takes headroom and drives the amplifier and the driver into '
        'distortion.',
        ('Set every EQ gain to 0 dB or below: cut the peaks instead of filling the dips.',
         'Correct dips by moving the speaker or the seat.')),
    'LIMITER_OUT_OF_RANGE': (
        'The limiter ceiling is outside of -12.0 to -0.1 dBFS.',
        ('Set the limiter ceiling from -12.0 to -0.1 dBFS.',)),
    'TWEETER_HPF_MISSING': (
        'An active tweeter has no stated high-pass, so bass can reach it and destroy it.',
        ('Mute the tweeter channel until its high-pass is in place.',
         'Set a high-pass of at least 800 Hz, as the manufacturer of the tweeter recommends, and state it.')),
    'TWEETER_HPF_TOO_LOW': (
        'The high-pass of the tweeter is below 800 Hz.',
        ('Mute the tweeter channel until its high-pass is corrected.',
         'Raise the high-pass to 800 Hz or above, as the manufacturer of the tweeter recommends.')),
    'DELAY_OUT_OF_RANGE': (
        'An alignment delay is outside of 0 to 20 ms.',
        ('Set the delay from 0 to 20 ms. Instead of a negative delay, delay the other branch.',)),
    'PLAY_CAP_OUT_OF_RANGE': (
        'The play cap is not above 0 and up to 240 minutes.',
        ('Set the play cap to 240 minutes or less.',)),
    'THD_REGRESSION': (
        'The total harmonic distortion has risen since the baseline: wear of the driver or a weaker amplifier.',
        ('Repeat both measurements with the same microphone position and level to confirm the change.',
         'Exchange the amplifier channels: if the rise moves along, it is the amplifier, otherwise the driver.')),
    'RUB_BUZZ_REGRESSION': (
        'Rub and buzz has risen since the baseline: beginning wear, a loose part or sawdust in the gap.',
        ('Vacuum the driver with a soft brush and check the surround and the dust cap.',
         'Tighten the cabinet screws and look for new rattles in the garage.',
         'Measure again within a week and replace the driver if it rises further.')),
    'H2_REGRESSION': (
        'The second harmonic has risen since the baseline: the rest position of the voice coil is shifting.',
        ('Measure again with a cold driver to rule out heat.',
         'Check for a sagging suspension and for DC at the amplifier output.')),
    'ODD_ORDER_REGRESSION': (
        'H3 and H5 have risen since the baseline: less excursion reserve or an amplifier that clips earlier.',
        ('Check the supply voltage and the gain settings of the amplifier.',
         'Check that the subsonic high-pass and the limiter are still active.')),
    'IMD_REGRESSION': (
        'Intermodulation has risen since the baseline: a sign of a degrading amplifier.',
        ('Repeat the two-tone test on another amplifier channel.',
         'Check the power supply and the temperature of the amplifier.')),
    'HEADROOM_REGRESSION': (
        'The clean SPL of the band has fallen since the baseline.',
        ('Lower the target level until the cause is found.',
         'Check the driver and the amplifier of this band.')),
    'SPL_SHIFT': (
        'The level of the fundamental has changed since the baseline: another microphone position or gain, or a '
        'failing driver.',
        ('Check the microphone position and all gains, then repeat the sweep.',
         'If the level stays low, check the wiring and the resistance of the driver.')),
    'SWEEP_LEVEL_MISMATCH': (
        'Both sweeps were made at different levels, and distortion depends on the level.',
        ('Repeat the current sweep at the level of the baseline, never above -12 dBFS.',)),
    'BAND_NOT_COMPARED': (
        'The baseline covers a band for which the current sweep has no matching frequency.',
        ('Repeat the current sweep with the frequencies of the baseline.',)),
    'DISTORTION_OK': ('No distortion fault was found in the measured points.', ()),
    'SAFETY_BOUNDS_OK': ('All stated settings are within the safety bounds.', ()),
    'REGRESSION_OK': ('No regression was found in the points that were compared.', ()),
}


class DistortionDiagnosticsError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DistortionDiagnosticsError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise DistortionDiagnosticsError(f'{name}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _number(value, name, limits, unit):
    low, high = limits
    if not _is_finite(value) or not low <= value <= high:
        raise DistortionDiagnosticsError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0


def _shown(key):
    """A key from the input for a message: short and ASCII."""
    text = ascii(key) if type(key) in (str, int, float, bool, type(None)) else type(key).__name__
    return text if len(text) <= 60 else text[:57] + '...'


def _object(value, name, fields=None):
    if type(value) is not dict:
        raise DistortionDiagnosticsError(f'{name}: must be an object')
    for key in value:
        if type(key) is not str or fields is not None and key not in fields:
            raise DistortionDiagnosticsError(f'{name}: has an unknown field {_shown(key)}', 'unknown_field')
    return value


def _list(value, name, low, high):
    if type(value) not in (list, tuple) or not low <= len(value) <= high:
        raise DistortionDiagnosticsError(f'{name}: must be a list of {low} to {high} items')
    return value


def _text(value, name):
    if type(value) is not str or not 1 <= len(value) <= MAX_TEXT or not (value.isascii() and value.isprintable()):
        raise DistortionDiagnosticsError(f'{name}: must be printable ASCII text of 1 to {MAX_TEXT} characters')
    return value


def _unit(value, name):
    if type(value) is not str or value not in UNITS:
        raise DistortionDiagnosticsError(f'{name}: must be dBc or percent')
    return UNITS[value]


# ---- physics -------------------------------------------------------------------------------------
def dbc_to_percent(dbc):
    """A level relative to the fundamental in percent: -40 dBc is 1 %."""
    return 100 * 10 ** (_number(dbc, 'dbc', DBC, 'dBc') / 20)


def percent_to_dbc(percent):
    """Percent of the fundamental in dBc. None for 0 %, which has no level."""
    value = _finite(percent, 'percent')
    if value < 0:
        raise DistortionDiagnosticsError('percent: must not be negative')
    return 20 * (math.log10(value) - 2) if value > 0 else None      # value / 100 could underflow to 0


def rss(values):
    """The root of the summed squares, which adds up components of different frequencies."""
    return math.hypot(*[_finite(value, 'values') for value in values])


def band_of(freq_hz):
    """The name of the band of a frequency. 100 Hz is midwoofer and 2000 Hz tweeter."""
    freq = _number(freq_hz, 'freq_hz', FREQ_HZ, 'Hz')
    return next(name for name, (_, high) in BANDS.items() if freq < high or high == FREQ_HZ[1])


def _ratio(over, under):
    """A ratio, or None if it has no finite value."""
    ratio = over / under if under > 0 else math.inf
    return ratio if math.isfinite(ratio) else None


def _ratio_db(over, under):
    """The ratio of two values above 0 in dB. The quotient itself could overflow or underflow."""
    return 20 * (math.log10(over) - math.log10(under))


def clean_spl(spl_db, harmonics, limit_percent):
    """(SPL in dB at which THD reaches the limit, 'thd' or 'extrapolation').

    ``harmonics`` is {order: percent}. 'extrapolation' means that the limit is not reached within the 12 dB above the
    measured level that are extrapolated at most.
    """
    spl, limit = _number(spl_db, 'spl_db', SPL_DB, 'dB'), _finite(limit_percent, 'limit_percent')
    if limit <= 0:
        raise DistortionDiagnosticsError('limit_percent: must be above 0')
    if type(harmonics) is not dict or any(type(order) is not int or order not in ORDERS for order in harmonics):
        raise DistortionDiagnosticsError('harmonics: must be an object of percentages by order from 2 to 9')
    levels = [(order, _number(value, f'harmonics.H{order}', PERCENT, '%')) for order, value in harmonics.items()]

    def thd(gain_db):
        return math.hypot(*[value * 10 ** ((order - 1) * gain_db / 20) for order, value in levels])

    now = thd(0.0)
    if now >= limit:
        return spl - _ratio_db(now, limit), 'thd'
    if thd(MAX_EXTRAPOLATION_DB) <= limit:
        return spl + MAX_EXTRAPOLATION_DB, 'extrapolation'
    low, high = 0.0, MAX_EXTRAPOLATION_DB
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if thd(middle) <= limit else (low, middle)
    return spl + low, 'thd'


@dataclasses.dataclass(frozen=True)
class Point:
    """One checked frequency of a sweep. ``harmonics`` is {order: percent} of the measured harmonics."""
    freq_hz: float
    spl_db: float
    harmonics: dict

    @property
    def band(self):
        """The name of its band."""
        return band_of(self.freq_hz)

    def total(self, orders=ORDERS):
        """The RSS in percent of the measured ones of these orders, None if none of them was measured."""
        found = [self.harmonics[order] for order in orders if order in self.harmonics]
        return rss(found) if found else None

    def clean_spl(self):
        """``clean_spl`` at the clean limit of its band."""
        return clean_spl(self.spl_db, self.harmonics, LIMITS['thd_percent'][self.band][0])

    def metric(self, name):
        """One of the metrics of LIMITS in percent."""
        return self.total(METRIC_ORDERS[name])

    def to_dict(self):
        """The metrics as plain JSON."""
        thd, rub, even, odd = self.total(), self.total(RUB_BUZZ), self.total(EVEN), self.total(ODD)
        spl, limited_by = self.clean_spl()
        return {
            'freq_hz': self.freq_hz, 'band': self.band, 'spl_db': self.spl_db,
            'harmonics_percent': {f'H{order}': self.harmonics.get(order) for order in ORDERS},
            'harmonics_dbc': {f'H{order}': percent_to_dbc(self.harmonics[order]) if order in self.harmonics else None
                              for order in ORDERS},
            'thd_percent': thd, 'thd_db': percent_to_dbc(thd),
            'h2_percent': self.harmonics[2], 'even_rms_percent': even,
            'h2_h3_ratio': _ratio(self.harmonics[2], self.harmonics[3]), 'even_odd_ratio': _ratio(even, odd),
            'h3_percent': self.harmonics[3], 'h5_percent': self.harmonics.get(5),
            'h3_h5_percent': self.total(H3_H5), 'odd_rms_percent': odd,
            'rub_buzz_percent': rub, 'rub_buzz_dbc': None if rub is None else percent_to_dbc(rub),
            'max_clean_spl_db': spl, 'clean_spl_limited_by': limited_by}


METRIC_ORDERS = {'thd_percent': ORDERS, 'rub_buzz_percent': RUB_BUZZ, 'h2_percent': (2,), 'h3_h5_percent': H3_H5}


# ---- input ---------------------------------------------------------------------------------------
def _harmonic(value, name, unit):
    """A harmonic in percent."""
    if type(value) is dict:
        _object(value, name, ('value', 'unit'))
        if 'unit' in value:
            unit = _unit(value['unit'], f'{name}.unit')
        value = value.get('value')
    if unit is None:
        raise DistortionDiagnosticsError(f'{name}: has no unit; state "unit" as dBc or percent')
    if unit == 'percent':
        return _number(value, name, PERCENT, '%')
    return dbc_to_percent(_number(value, name, DBC, 'dBc'))


def _point(value, name, unit):
    _object(value, name, ('freq_hz', 'spl_db', 'unit', 'harmonics'))
    if value.get('unit') is not None:
        unit = _unit(value['unit'], f'{name}.unit')
    stated = _object(value.get('harmonics'), f'{name}.harmonics', HARMONICS)
    harmonics = {order: _harmonic(stated[f'H{order}'], f'{name}.harmonics.H{order}', unit)
                 for order in ORDERS if stated.get(f'H{order}') is not None}
    for order in (2, 3):
        if order not in harmonics:
            raise DistortionDiagnosticsError(f'{name}.harmonics.H{order}: is required')
    return Point(_number(value.get('freq_hz'), f'{name}.freq_hz', FREQ_HZ, 'Hz'),
                 _number(value.get('spl_db'), f'{name}.spl_db', SPL_DB, 'dB'), harmonics)


def _imd(value):
    """{method: percent}, None for a method that is not given."""
    stated = {key: item for key, item in _object(value, 'imd', IMD_FIELDS).items() if item is not None}
    result = {}
    for method in IMD_LIMITS:
        direct, sidebands = f'{method}_percent', f'{method}_sidebands_dbc'
        if direct in stated and sidebands in stated:
            raise DistortionDiagnosticsError(f'imd: state {direct} or {sidebands}, not both')
        result[method] = None
        if direct in stated:
            result[method] = _number(stated[direct], f'imd.{direct}', PERCENT, '%')
        elif sidebands in stated:
            levels = _list(stated[sidebands], f'imd.{sidebands}', 1, MAX_SIDEBANDS)
            result[method] = rss(dbc_to_percent(_number(level, f'imd.{sidebands}[{index}]', DBC, 'dBc'))
                                 for index, level in enumerate(levels))
    return result


def _targets(value):
    if type(value) is dict:
        _object(value, 'target_spl_db', BANDS)
        return {band: None if value.get(band) is None
                else _number(value[band], f'target_spl_db.{band}', SPL_DB, 'dB') for band in BANDS}
    return dict.fromkeys(BANDS, None if value is None else _number(value, 'target_spl_db', SPL_DB, 'dB'))


def _eq(value):
    """The filters with checked numbers. Their gains are judged later."""
    filters = []
    for index, item in enumerate(_list(value, 'eq', 0, MAX_EQ)):
        name = f'eq[{index}]'
        _object(item, name, ('freq_hz', 'gain_db', 'q'))
        checked = {'freq_hz': None, 'gain_db': _finite(item.get('gain_db'), f'{name}.gain_db'), 'q': None}
        if item.get('freq_hz') is not None:
            checked['freq_hz'] = _number(item['freq_hz'], f'{name}.freq_hz', FREQ_HZ, 'Hz')
        if item.get('q') is not None:
            checked['q'] = _number(item['q'], f'{name}.q', (0.1, 100.0), '')
        filters.append(checked)
    return filters


def _checked(data):
    """A measurement with checked types: points in the order of frequency, distortion in percent."""
    _object(data, 'measurement', FIELDS)
    given = {key: value for key, value in data.items() if value is not None}
    for name in ('sweep_level_dbfs', 'points'):
        if name not in given:
            raise DistortionDiagnosticsError(f'{name}: is required')
    unit = _unit(given['unit'], 'unit') if 'unit' in given else None
    points = sorted((_point(item, f'points[{index}]', unit)
                     for index, item in enumerate(_list(given['points'], 'points', 1, MAX_POINTS))),
                    key=lambda point: point.freq_hz)
    for before, after in zip(points, points[1:]):
        if before.freq_hz == after.freq_hz:
            raise DistortionDiagnosticsError(f'points: {after.freq_hz:g} Hz is there more than once')
    if type(given.get('active_tweeter', False)) is not bool:
        raise DistortionDiagnosticsError('active_tweeter: must be true or false')
    delays = _object(given.get('delays_ms', {}), 'delays_ms')
    if len(delays) > MAX_DELAYS:
        raise DistortionDiagnosticsError(f'delays_ms: must have at most {MAX_DELAYS} entries')
    checked = {
        'name': _text(given['name'], 'name') if 'name' in given else None, 'points': points,
        'imd': _imd(given.get('imd', {})), 'target_spl_db': _targets(given.get('target_spl_db')),
        'eq': _eq(given['eq']) if 'eq' in given else None, 'active_tweeter': given.get('active_tweeter'),
        'delays_ms': {_text(key, 'delays_ms'): _finite(value, f'delays_ms.{key}') for key, value in delays.items()}}
    for name in ('sweep_level_dbfs', 'identify_level_dbfs', 'limiter_dbfs', 'tweeter_hpf_hz', 'play_cap_min'):
        checked[name] = _finite(given[name], name) if name in given else None
    return checked


def _no_constant(text):
    raise DistortionDiagnosticsError(f'input: {text} is not a finite number', 'invalid_json')


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise DistortionDiagnosticsError('input: a field is there more than once', 'invalid_json')
    return found


def _depth(text):
    """The deepest nesting of brackets outside of strings, found without recursion."""
    depth = deepest = 0
    for found in re.finditer(r'"(?:[^"\\]|\\.)*+"?|[\[{]|[\]}]', text, re.DOTALL):
        if found[0] in '[{':
            depth += 1
            deepest = max(deepest, depth)
        elif found[0] in ']}':
            depth -= 1
    return deepest


def parse_measurement(content):
    """Read a measurement from JSON as bytes or text. The size and the depth are checked before parsing."""
    raw = content.encode('utf-8', 'surrogatepass') if type(content) is str else content
    if type(raw) is not bytes:
        raise DistortionDiagnosticsError('input: must be JSON text')
    if len(raw) > MAX_INPUT_BYTES:
        raise DistortionDiagnosticsError(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'too_large')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise DistortionDiagnosticsError('input: is not UTF-8 text', 'invalid_json') from None
    if _depth(text) > MAX_DEPTH:
        raise DistortionDiagnosticsError(f'input: is nested deeper than {MAX_DEPTH} levels', 'too_large')
    try:
        data = json.loads(text, parse_constant=_no_constant, object_pairs_hook=_unique)
    except DistortionDiagnosticsError:
        raise
    except json.JSONDecodeError as error:
        raise DistortionDiagnosticsError(
            f'input: is not valid JSON at line {error.lineno}, column {error.colno}', 'invalid_json') from None
    except ValueError:                      # an integer with too many digits
        raise DistortionDiagnosticsError('input: has a number that is too long', 'invalid_json') from None
    return _object(data, 'measurement', FIELDS)


# ---- findings ------------------------------------------------------------------------------------
def _severity(value, limits):
    """(severity, the limit that is exceeded or else the warn limit)."""
    warn, fail = limits
    if value > fail + _TOLERANCE:
        return 'FAIL', fail
    return ('WARN' if value > warn + _TOLERANCE else 'PASS'), warn


def _above(value, limit, digits=2):
    """A value above a limit as text, with as many digits as it takes to show that it is above."""
    while digits < 10 and round(value, digits) <= limit:
        digits += 1
    return f'{value:.{digits}f}'


def _finding(code, severity, message, *, advice=None, band=None, freq_hz=None, metric=None, value=None,
             threshold=None, affected_hz=()):
    root_cause, remediation = ADVICE[advice or code]
    return {'code': code, 'severity': severity, 'band': band, 'freq_hz': freq_hz, 'metric': metric, 'value': value,
            'threshold': threshold, 'message': message, 'root_cause': root_cause, 'remediation': list(remediation),
            'affected_hz': list(affected_hz)}


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


def _by_severity(findings):
    """The worst first, otherwise in the order in which they were found."""
    return sorted(findings, key=lambda item: -SEVERITIES.index(item['severity']))


@dataclasses.dataclass(frozen=True)
class _Hit:
    """One point at which one metric exceeds its limit."""
    code: str
    point: Point
    metric: str
    value: float
    severity: str
    threshold: float

    @property
    def rank(self):
        return SEVERITIES.index(self.severity), self.value / self.threshold


def _hit(code, point, metric):
    """A hit, or None if the metric was not measured or is within its limits."""
    value = point.metric(metric)
    if value is None:
        return None
    severity, threshold = _severity(value, LIMITS[metric][point.band])
    return None if severity == 'PASS' else _Hit(code, point, metric, value, severity, threshold)


def _is_odd_dominant(point):
    odd, even = point.total(ODD), point.total(EVEN)
    return point.harmonics[3] >= point.harmonics[2] and odd >= ODD_DOMINANCE * even


def _clipping(points):
    """(hits, indexes of the points whose high-order harmonics are the tail of the clipping)."""
    hits, explained = [], set()
    for index, point in enumerate(points):
        hit = _hit('SYMMETRICAL_CLIPPING_OR_XMAX', point, 'h3_h5_percent')
        if hit is None or not _is_odd_dominant(point):
            continue
        hits.append(hit)
        # Clipping has high odd harmonics, too, but no even ones, and H3 exceeds the sum of the others.
        rub, high_even = point.total(RUB_BUZZ), point.total((4, 6, 8)) or 0.0
        if rub is not None and point.harmonics[3] >= rub and high_even <= LIMITS['rub_buzz_percent'][point.band][0]:
            explained.add(index)
            tail = _hit('SYMMETRICAL_CLIPPING_OR_XMAX', point, 'rub_buzz_percent')
            if tail is not None:            # the severity of the high orders must not get lost
                hits.append(tail)
    return hits, explained


def _octaves(point, other):
    return abs(math.log2(point.freq_hz / other.freq_hz))


def _rattle_span(points, levels, peak):
    """The indexes around a sharp peak that belong to it.

    None if it is not sharp, if an edge is not measured or if it is only the shoulder of a higher peak.
    """
    if not RATTLE_HZ[0] <= points[peak].freq_hz <= RATTLE_HZ[1]:
        return None
    span = {peak}
    for step in (-1, 1):
        fell, falling, index = False, True, peak + step
        while (0 <= index < len(points) and levels[index] is not None
               and _octaves(points[index], points[peak]) <= RATTLE_HALF_WIDTH_OCTAVES):
            if not fell and levels[index] > levels[peak]:
                return None
            fell = fell or levels[index] <= levels[peak] / 2
            falling = falling and levels[index] <= levels[index - step]
            if falling:
                span.add(index)
            elif fell:
                break
            index += step
        if not fell:
            return None
    return span


def _high_order(points, explained):
    """Rub and buzz: a sharp peak in the bass is a rattle, everything else a fault of the driver."""
    levels = [point.total(RUB_BUZZ) for point in points]
    hits = {index: hit for index, point in enumerate(points) if index not in explained
            and (hit := _hit('RUB_BUZZ_MECHANICAL_FAULT', point, 'rub_buzz_percent'))}
    result = []
    for index in sorted(hits, key=lambda item: -levels[item]):
        if index not in hits:               # belongs to a higher peak
            continue
        span = _rattle_span(points, levels, index)
        if span is None:
            result.append(hits[index])
        else:
            result += [dataclasses.replace(hits.pop(item), code='ENCLOSURE_OR_GARAGE_RATTLE')
                       for item in sorted(span & hits.keys())]
    return result


def _is_steep(points, hit):
    """Whether H3 and H5 rise by 6 dB per octave or more towards this point from a neighbour."""
    index = points.index(hit.point)
    for other in points[max(index - 1, 0):index] + points[index + 1:index + 2]:
        before = other.metric('h3_h5_percent')
        rise = math.inf if before == 0 else _ratio_db(hit.point.metric('h3_h5_percent'), before)
        if rise >= STEEP_DB_PER_OCTAVE * _octaves(hit.point, other) and rise > 0:
            return True
    return False


METRIC_TEXT = {'thd_percent': 'THD', 'rub_buzz_percent': 'H4 to H9', 'h2_percent': 'H2', 'h3_h5_percent': 'H3 and H5'}


def _grouped(hits, points):
    """One finding for each code and band, with its worst point."""
    groups = {}
    for hit in hits:
        groups.setdefault((hit.code, hit.point.band), []).append(hit)
    findings = []
    for (code, band), members in groups.items():
        worst = max(members, key=lambda hit: hit.rank)
        message = (f'{METRIC_TEXT[worst.metric]} at {worst.point.freq_hz:g} Hz: '
                   f'{_above(worst.value, worst.threshold)} %, above the limit of {worst.threshold:g} %.')
        if code == 'SYMMETRICAL_CLIPPING_OR_XMAX' and _is_steep(points, worst):
            message += ' The odd harmonics rise steeply towards this frequency.'
        findings.append(_finding(
            f'{code}_{worst.severity}' if code == 'TWEETER_THERMAL_STRESS' else code, worst.severity, message,
            advice=code, band=band, freq_hz=worst.point.freq_hz, metric=worst.metric, value=worst.value,
            threshold=worst.threshold, affected_hz=sorted({hit.point.freq_hz for hit in members})))
    return findings


def _judge_harmonics(points):
    hits, explained = _clipping(points)
    hits = _high_order(points, explained) + hits
    for point in points:
        if point.harmonics[2] >= H2_DOMINANCE * point.harmonics[3]:
            hits.append(_hit('ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET', point, 'h2_percent'))
        if point.band == 'tweeter':
            hits.append(_hit('TWEETER_THERMAL_STRESS', point, 'thd_percent'))
    hits = [hit for hit in hits if hit is not None]
    # THD that no pattern explains with at least the same severity at the same point.
    severities = {}
    for hit in hits:
        severities.setdefault(hit.point.freq_hz, []).append(hit.severity)
    for point in points:
        hit = _hit('THD_HIGH', point, 'thd_percent')
        if hit and SEVERITIES.index(hit.severity) > SEVERITIES.index(_worst(severities.get(point.freq_hz, ()))):
            hits.append(hit)
    return _grouped(hits, points)


def _judge_imd(imd):
    findings = []
    for method, value in imd.items():
        severity, threshold = ('PASS', None) if value is None else _severity(value, IMD_LIMITS[method])
        if severity != 'PASS':
            findings.append(_finding(
                f'IMD_CLIPPING_{severity}', severity, f'{method.upper()} intermodulation ({IMD_TONES[method]}): '
                f'{_above(value, threshold)} %, above the limit of {threshold:g} %.', advice='IMD_CLIPPING',
                metric=f'{method}_percent', value=value, threshold=threshold))
    return findings


def _proven_clean_spl(points):
    """[(clean SPL, frequency)] of the points that reach the limit of THD, which are no mere lower bounds."""
    return [(spl, point.freq_hz) for point in points for spl, limited_by in (point.clean_spl(),) if limited_by == 'thd']


def _judge_headroom(bands, points):
    findings = []
    for band, summary in bands.items():
        margin, target = summary['headroom_margin_db'], summary['target_spl_db']
        if margin is None or margin >= HEADROOM_WARN_DB - _TOLERANCE:
            continue
        spl, freq = summary['max_clean_spl_db'], summary['clean_spl_freq_hz']
        extrapolated = summary['clean_spl_limited_by'] == 'extrapolation'
        if extrapolated:                    # it must not hide another point that is proven to fail
            proven = min(_proven_clean_spl(point for point in points if point.band == band), default=None)
            if proven and proven[0] - target < HEADROOM_FAIL_DB - _TOLERANCE:
                (spl, freq), extrapolated = proven, False
                margin = spl - target
        failed = margin < HEADROOM_FAIL_DB - _TOLERANCE and not extrapolated
        message = (f'Clean up to {spl:.1f} dB at {freq:g} Hz, {_above(-margin, -HEADROOM_FAIL_DB if failed else 0, 1)} '
                   f'dB below the target of {target:g} dB.')
        if extrapolated:
            message += ' The sweep was too quiet to tell more.'
        findings.append(_finding(
            'CLEAN_HEADROOM_LOW', 'FAIL' if failed else 'WARN', message, band=band, freq_hz=freq,
            metric='headroom_margin_db', value=margin, threshold=HEADROOM_FAIL_DB if failed else HEADROOM_WARN_DB))
    return findings


def _judge_safety(data):
    """FAIL for every stated setting outside of its safety bound."""
    findings = []

    def fail(code, metric, value, threshold, message, **more):
        findings.append(_finding(code, 'FAIL', message, metric=metric, value=value, threshold=threshold, **more))

    for name, code, ceiling in (('sweep_level_dbfs', 'UNSAFE_SWEEP_LEVEL', SWEEP_CEILING_DBFS),
                                ('identify_level_dbfs', 'UNSAFE_IDENTIFY_LEVEL', IDENTIFY_CEILING_DBFS)):
        if data[name] is not None and data[name] > ceiling:
            fail(code, name, data[name], ceiling, f'{data[name]!r} dBFS is above the ceiling of {ceiling:g} dBFS.')
    for index, item in enumerate(data['eq'] or ()):
        if item['gain_db'] > MAX_EQ_GAIN_DB:
            fail('POSITIVE_EQ_GAIN', f'eq[{index}].gain_db', item['gain_db'], MAX_EQ_GAIN_DB,
                 f"EQ filter {index + 1} has a gain of {item['gain_db']!r} dB; only cuts are allowed.",
                 freq_hz=item['freq_hz'], band=band_of(item['freq_hz']) if item['freq_hz'] is not None else None)
    ceiling = data['limiter_dbfs']
    if ceiling is not None and not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
        fail('LIMITER_OUT_OF_RANGE', 'limiter_dbfs', ceiling, LIMITER_DBFS[ceiling > LIMITER_DBFS[1]],
             f'The limiter ceiling is {ceiling!r} dBFS.')
    corner = data['tweeter_hpf_hz']
    if corner is None and data['active_tweeter']:
        fail('TWEETER_HPF_MISSING', 'tweeter_hpf_hz', None, MIN_TWEETER_HPF_HZ,
             'The active tweeter has no stated high-pass.', band='tweeter')
    elif corner is not None and corner < MIN_TWEETER_HPF_HZ:
        fail('TWEETER_HPF_TOO_LOW', 'tweeter_hpf_hz', corner, MIN_TWEETER_HPF_HZ,
             f'The tweeter high-pass is at {corner!r} Hz.', band='tweeter')
    for name, delay in data['delays_ms'].items():
        if not DELAY_MS[0] <= delay <= DELAY_MS[1]:
            fail('DELAY_OUT_OF_RANGE', f'delays_ms.{name}', delay, DELAY_MS[delay > DELAY_MS[1]],
                 f'The delay of {name} is {delay!r} ms.')
    cap = data['play_cap_min']
    if cap is not None and not 0 < cap <= PLAY_CAP_MIN:
        fail('PLAY_CAP_OUT_OF_RANGE', 'play_cap_min', cap, PLAY_CAP_MIN if cap > 0 else 0.0,
             f'The play cap is {cap!r} min.')
    return findings


# ---- diagnosis -----------------------------------------------------------------------------------
def _band_summary(band, points, target):
    low, high = BANDS[band]
    summary = dict.fromkeys((
        'peak_thd_percent', 'peak_thd_db', 'worst_freq_hz', 'peak_rub_buzz_percent', 'peak_rub_buzz_dbc',
        'peak_rub_buzz_freq_hz', 'rms_rub_buzz_percent', 'max_clean_spl_db', 'clean_spl_freq_hz',
        'clean_spl_limited_by', 'headroom_margin_db'))
    summary = {'low_hz': low, 'high_hz': high, 'points': len(points),
               'clean_thd_limit_percent': LIMITS['thd_percent'][band][0], 'target_spl_db': target, **summary}
    if not points:
        return summary
    worst = max(points, key=Point.total)
    summary.update(peak_thd_percent=worst.total(), peak_thd_db=percent_to_dbc(worst.total()),
                   worst_freq_hz=worst.freq_hz)
    rubs = [(point.total(RUB_BUZZ), point.freq_hz) for point in points if point.total(RUB_BUZZ) is not None]
    if rubs:
        peak, freq = max(rubs, key=lambda item: item[0])
        summary.update(peak_rub_buzz_percent=peak, peak_rub_buzz_dbc=percent_to_dbc(peak), peak_rub_buzz_freq_hz=freq,
                       rms_rub_buzz_percent=rss(value for value, _ in rubs) / math.sqrt(len(rubs)))
    (spl, limited_by), freq = min(((point.clean_spl(), point.freq_hz) for point in points),
                                   key=lambda item: item[0][0])
    summary.update(max_clean_spl_db=spl, clean_spl_freq_hz=freq, clean_spl_limited_by=limited_by,
                   headroom_margin_db=None if target is None else spl - target)
    return summary


def _not_judged(data):
    points, notes = data['points'], []
    for band in BANDS:
        if not any(point.band == band for point in points):
            notes.append(f'{band}: no point was measured')
        elif data['target_spl_db'][band] is None:
            notes.append(f'{band}: headroom, as no target_spl_db is given')
    for text, missing in (('rub and buzz, as no harmonic from H4 to H9 is given',
                           [point for point in points if point.total(RUB_BUZZ) is None]),
                          ('some harmonics from H4 to H9 are not given, so THD and rub and buzz are lower bounds',
                           [point for point in points if point.total(RUB_BUZZ) is not None
                            and len(point.harmonics) < len(ORDERS)])):
        if missing:
            notes.append(f'{len(missing)} of {len(points)} points: {text}')
    notes += [f'{method}: intermodulation is not given' for method, value in data['imd'].items() if value is None]
    notes += [f'{name}: is not given' for name in ('identify_level_dbfs', 'eq', 'limiter_dbfs', 'play_cap_min')
              if data[name] is None]
    if not data['delays_ms']:
        notes.append('delays_ms: is not given')
    if data['active_tweeter'] is None and data['tweeter_hpf_hz'] is None:
        notes.append('tweeter_hpf_hz: is required if the tweeter has its own amplifier; state active_tweeter')
    return notes


def _judge(data):
    """(bands, distortion findings, safety findings) of a checked measurement."""
    points = data['points']
    bands = {band: _band_summary(band, [point for point in points if point.band == band],
                                 data['target_spl_db'][band]) for band in BANDS}
    distortion = _judge_harmonics(points) + _judge_imd(data['imd']) + _judge_headroom(bands, points)
    return bands, distortion, _judge_safety(data)


def _plain(value):
    """JSON types, with calculated numbers rounded to 6 digits. Findings keep the exact value of a setting."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 6) + 0.0 if type(value) is float else value


def _plain_findings(findings):
    keep = ('value', 'threshold')
    return [{**_plain(item), **({} if item['code'] not in _SAFETY_CODES else {key: item[key] for key in keep})}
            for item in findings]


_SAFETY_CODES = ('UNSAFE_SWEEP_LEVEL', 'UNSAFE_IDENTIFY_LEVEL', 'POSITIVE_EQ_GAIN', 'LIMITER_OUT_OF_RANGE',
                 'TWEETER_HPF_MISSING', 'TWEETER_HPF_TOO_LOW', 'DELAY_OUT_OF_RANGE', 'PLAY_CAP_OUT_OF_RANGE')


def _report(kind, findings, **fields):
    status = _worst(item['severity'] for item in findings)
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'status': status, 'ok': status != 'FAIL', **fields,
            'findings': _plain_findings(_by_severity(findings)), 'safety_note': SAFETY_NOTE}


def diagnose(data):
    """Judge one measurement and return a report as plain JSON. Raises DistortionDiagnosticsError for invalid input."""
    checked = _checked(data)
    bands, distortion, safety = _judge(checked)
    findings = [
        *(safety or [_finding('SAFETY_BOUNDS_OK', 'PASS', 'The stated levels and settings are safe.')]),
        *(distortion or [_finding('DISTORTION_OK', 'PASS', 'The measured distortion is within all limits.')])]
    imd = {method: {'percent': value, 'dbc': None if value is None else percent_to_dbc(value)}
           for method, value in checked['imd'].items()}
    settings = {name: checked[name] for name in (
        'sweep_level_dbfs', 'identify_level_dbfs', 'eq', 'limiter_dbfs', 'active_tweeter', 'tweeter_hpf_hz',
        'delays_ms', 'play_cap_min')}
    return _report('diagnosis', findings, name=checked['name'], settings=settings,
                   points=_plain([point.to_dict() for point in checked['points']]), bands=_plain(bands),
                   imd=_plain(imd), not_judged=_not_judged(checked))


# ---- comparison ----------------------------------------------------------------------------------
def _matches(baseline, current):
    """[(baseline point, current point)] of the nearest frequencies that are no more than 1/48 octave apart."""
    freqs = [point.freq_hz for point in baseline]
    pairs = []
    for point in current:
        index = bisect.bisect_left(freqs, point.freq_hz)
        near = min(baseline[max(index - 1, 0):index + 1], key=lambda other: _octaves(point, other))
        if _octaves(point, near) <= MATCH_OCTAVES + _TOLERANCE:
            pairs.append((near, point))
    return pairs


def _change(before, after):
    """Both values, their difference and their ratio in dB, which is None if one of them is zero."""
    if before is None or after is None:
        return None
    return {'baseline': before, 'current': after, 'delta': after - before,
            'delta_db': _ratio_db(after, before) if before > 0 and after > 0 else None}


def _regression(change, warn_limit):
    """(severity, the exceeded rise in percentage points) of a change. Both, ratio and rise, must be exceeded."""
    result = 'PASS', REGRESSION_SHARE[0] * warn_limit
    if change['delta'] <= 0:
        return result
    ratio = math.inf if change['delta_db'] is None else change['delta_db']      # a rise from zero
    for severity, decibels, share in zip(('WARN', 'FAIL'), REGRESSION_DB, REGRESSION_SHARE):
        if ratio > decibels + _TOLERANCE and change['delta'] > share * warn_limit + _TOLERANCE:
            result = severity, share * warn_limit
    return result


def _same_orders(before, after, orders):
    """Whether the same harmonics of these orders, and at least one, were measured at both points."""
    first, second = ({order for order in orders if order in point.harmonics} for point in (before, after))
    return first == second and bool(first)


_POINT_CHANGES = {**METRIC_ORDERS, 'h3_percent': (3,), 'h5_percent': (5,)}
_REGRESSION_CODES = {'thd_percent': 'THD_REGRESSION', 'rub_buzz_percent': 'RUB_BUZZ_REGRESSION',
                     'h2_percent': 'H2_REGRESSION', 'h3_h5_percent': 'ODD_ORDER_REGRESSION'}


def _point_changes(before, after):
    changes = {name: _change(before.total(orders), after.total(orders))
               if _same_orders(before, after, orders) else None for name, orders in _POINT_CHANGES.items()}
    thd = changes['thd_percent']
    changes['thd_db'] = None if thd is None else {
        'baseline': percent_to_dbc(thd['baseline']), 'current': percent_to_dbc(thd['current']),
        'delta': thd['delta_db']}
    changes['spl_db'] = {'baseline': before.spl_db, 'current': after.spl_db, 'delta': after.spl_db - before.spl_db}
    return changes


def _band_comparison(band, rows):
    """(summary, findings, notes) of the matched points of one band."""
    summary, findings, notes = {'points': len(rows)}, [], []
    for metric in (*_POINT_CHANGES, 'thd_db'):
        found = [(freq, changes[metric]) for freq, _, _, changes in rows
                 if changes[metric] is not None and changes[metric]['delta'] is not None]
        if not found:
            summary[metric] = None
            continue
        freq, change = max(found, key=lambda item: item[1]['delta'])
        summary[metric] = {'freq_hz': freq, **{key: change[key] for key in ('baseline', 'current', 'delta')}}
        if metric not in _REGRESSION_CODES:
            continue
        limit = LIMITS[metric][band][0]
        judged = [(freq, change, *_regression(change, limit)) for freq, change in found]
        judged = [item for item in judged if item[2] != 'PASS']
        if judged:
            freq, change, severity, threshold = max(
                judged, key=lambda item: (SEVERITIES.index(item[2]), item[1]['delta']))
            findings.append(_finding(
                _REGRESSION_CODES[metric], severity, f"{METRIC_TEXT[metric]} at {freq:g} Hz rose from "
                f"{change['baseline']:.2f} % to {change['current']:.2f} %.", band=band, freq_hz=freq, metric=metric,
                value=change['delta'], threshold=threshold, affected_hz=[item[0] for item in judged]))
    # From the points that are in both sweeps only, so that another choice of frequencies is no regression.
    same = [(before, after) for _, before, after, changes in rows if changes['thd_percent'] is not None]
    summary['max_clean_spl_db'] = None
    if same:
        first, second = (min(pair[side].clean_spl()[0] for pair in same) for side in (0, 1))
        summary['max_clean_spl_db'] = {'baseline': first, 'current': second, 'delta': second - first}
        # A sweep that is too quiet to reach the limit of THD gives a lower bound, which proves no loss.
        proven, _ = min(_proven_clean_spl(after for _, after in same), default=(first, None))
        severity, threshold = _severity(first - proven, HEADROOM_LOSS_DB)
        if severity == 'PASS' and _severity(first - second, HEADROOM_LOSS_DB)[0] != 'PASS':
            notes.append(f'{band}: loss of clean SPL, as the current sweep was too quiet to tell')
        if severity != 'PASS':
            findings.append(_finding(
                'HEADROOM_REGRESSION', severity, f'The clean SPL fell from {first:.1f} dB to {proven:.1f} dB.',
                band=band, metric='max_clean_spl_db', value=proven - first, threshold=-threshold))
    return summary, findings, notes


def _compare_imd(before, after):
    changes, findings = {}, []
    for method in IMD_LIMITS:
        change = changes[method] = _change(before[method], after[method])
        severity, threshold = ('PASS', None) if change is None else _regression(change, IMD_LIMITS[method][0])
        if severity != 'PASS':
            findings.append(_finding(
                'IMD_REGRESSION', severity, f"{method.upper()} intermodulation rose from {change['baseline']:.2f} % "
                f"to {change['current']:.2f} %.", metric=f'{method}_percent', value=change['delta'],
                threshold=threshold))
    return changes, findings


def _checked_as(name, data):
    try:
        return _checked(data)
    except DistortionDiagnosticsError as error:
        raise DistortionDiagnosticsError(f'{name}: {error.message}', error.code) from None


def compare(baseline, current):
    """Compare two measurements of the same speaker and return a report as plain JSON.

    ``regression_status`` is about the change alone. ``status`` is the worst of it, of the diagnosis of the current
    measurement and of the safety bounds of the baseline. An unchanged fault is no regression, but still a fault.
    """
    first, second = _checked_as('baseline', baseline), _checked_as('current', current)
    pairs = _matches(first['points'], second['points'])
    if not pairs:
        raise DistortionDiagnosticsError('current: has no frequency in common with the baseline', 'not_comparable')
    rows = [(after.freq_hz, before, after, _point_changes(before, after)) for before, after in pairs]
    bands, regressions, notes = {}, [], []
    for band in BANDS:
        members = [row for row in rows if row[2].band == band]
        bands[band], found, quiet = _band_comparison(band, members)
        regressions += found
        notes += quiet
        if not members and any(point.band == band for point in first['points']):
            regressions.append(_finding('BAND_NOT_COMPARED', 'WARN', f'No {band} frequency is in both sweeps.',
                                        band=band))
    imd, found = _compare_imd(first['imd'], second['imd'])
    regressions += found

    # The difference of two absurd but finite levels can overflow. Their FAIL must not turn into a crash.
    most = sys.float_info.max
    level_change = min(max(second['sweep_level_dbfs'] - first['sweep_level_dbfs'], -most), most)
    if abs(level_change) > LEVEL_MISMATCH_DB + _TOLERANCE:
        regressions.append(_finding(
            'SWEEP_LEVEL_MISMATCH', 'WARN', f'The sweep levels differ by {abs(level_change):.1f} dB.',
            metric='sweep_level_dbfs', value=level_change, threshold=LEVEL_MISMATCH_DB))
    freq, shift = max(((row[0], row[3]['spl_db']['delta'] - level_change) for row in rows),
                      key=lambda item: abs(item[1]))
    if abs(shift) > SPL_SHIFT_DB + _TOLERANCE:
        regressions.append(_finding(
            'SPL_SHIFT', 'WARN', f'The fundamental at {freq:g} Hz changed by {shift:+.1f} dB, apart from the sweep '
            'level.', band=band_of(freq), freq_hz=freq, metric='spl_db', value=shift, threshold=SPL_SHIFT_DB))

    if len(pairs) < len(second['points']):
        notes.append(f"{len(second['points']) - len(pairs)} of {len(second['points'])} current points have no "
                     'baseline within 1/48 octave')
    lost = len(first['points']) - len({before.freq_hz for before, _ in pairs})
    if lost:
        notes.append(f"{lost} of {len(first['points'])} baseline points are not the nearest match of any current point")
    unlike = sum(row[3]['thd_percent'] is None for row in rows)
    if unlike:
        notes.append(f'{unlike} of {len(rows)} matched points: THD, as different harmonics were measured')
    blind = sum(row[3]['rub_buzz_percent'] is None for row in rows)
    if blind:
        notes.append(f'{blind} of {len(rows)} matched points: rub and buzz, as H4 to H9 are missing or differ')
    notes += [f'{method}: intermodulation is not given in both' for method in IMD_LIMITS if imd[method] is None]

    regression_status = _worst(item['severity'] for item in regressions)
    _, distortion, safety = _judge(second)
    faults = distortion + safety
    baseline_safety = _judge_safety(first)
    findings = [{**item, 'source': source} for source, items in (
        ('regression', regressions or [_finding('REGRESSION_OK', 'PASS', 'Nothing got notably worse.')]),
        ('current', faults), ('baseline', baseline_safety)) for item in items]
    return _report('comparison', findings, regression_status=regression_status,
                   baseline={'name': first['name'], 'status': _worst(
                       item['severity'] for items in _judge(first)[1:] for item in items)},
                   current={'name': second['name'], 'status': _worst(item['severity'] for item in faults)},
                   matched_points=len(pairs), bands=_plain(bands), imd=_plain(imd),
                   points=_plain([{'freq_hz': freq, 'baseline_freq_hz': before.freq_hz, 'band': after.band, **changes}
                                  for freq, before, after, changes in rows]), not_compared=notes)


# ---- thresholds and presets ----------------------------------------------------------------------
def thresholds():
    """All limits of this engine as plain JSON."""
    def pair(values):
        return {'warn_above': values[0], 'fail_above': values[1]}

    return {
        'schema_version': SCHEMA_VERSION,
        'bands_hz': {name: list(edges) for name, edges in BANDS.items()},
        'distortion': {metric: {band: pair(values) for band, values in bands.items()}
                       for metric, bands in LIMITS.items()},
        'imd_percent': {method: pair(values) for method, values in IMD_LIMITS.items()},
        'classification': {
            'odd_over_even_min': ODD_DOMINANCE, 'h2_over_h3_min': H2_DOMINANCE, 'rattle_hz': list(RATTLE_HZ),
            'rattle_half_width_octaves': RATTLE_HALF_WIDTH_OCTAVES, 'steep_db_per_octave': STEEP_DB_PER_OCTAVE},
        'headroom_margin_db': {'warn_below': HEADROOM_WARN_DB, 'fail_below': HEADROOM_FAIL_DB,
                               'max_extrapolation_db': MAX_EXTRAPOLATION_DB},
        'regression': {
            'rise_db': pair(REGRESSION_DB), 'rise_share_of_warn_limit': pair(REGRESSION_SHARE),
            'clean_spl_loss_db': pair(HEADROOM_LOSS_DB), 'spl_shift_db': SPL_SHIFT_DB,
            'sweep_level_mismatch_db': LEVEL_MISMATCH_DB, 'match_octaves': round(MATCH_OCTAVES, 6)},
        'safety': {
            'max_sweep_level_dbfs': SWEEP_CEILING_DBFS, 'max_identify_level_dbfs': IDENTIFY_CEILING_DBFS,
            'max_eq_gain_db': MAX_EQ_GAIN_DB, 'limiter_dbfs': list(LIMITER_DBFS),
            'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'delay_ms': list(DELAY_MS), 'max_play_cap_min': PLAY_CAP_MIN},
        'input': {'max_bytes': MAX_INPUT_BYTES, 'max_depth': MAX_DEPTH, 'max_points': MAX_POINTS}}


# Frequency, SPL and H2 to H9 in dBc of a healthy 2.1 system.
_HEALTHY = {
    25.0: (88, -36, -37, -50, -52, -58, -60, -64, -66), 31.5: (90, -38, -39, -52, -54, -60, -62, -66, -68),
    40.0: (92, -40, -42, -54, -57, -62, -64, -68, -70), 50.0: (92, -42, -44, -56, -59, -64, -66, -70, -72),
    62.0: (92, -43, -46, -57, -60, -65, -67, -71, -73), 80.0: (91, -44, -47, -58, -61, -66, -68, -72, -74),
    100.0: (90, -45, -48, -60, -62, -67, -69, -73, -75), 125.0: (90, -46, -49, -61, -63, -68, -70, -74, -76),
    160.0: (89, -46, -50, -62, -64, -69, -71, -75, -77), 200.0: (89, -47, -51, -63, -65, -70, -72, -76, -78),
    250.0: (89, -48, -52, -64, -66, -70, -72, -76, -78), 500.0: (88, -50, -54, -66, -68, -72, -74, -78, -80),
    1000.0: (88, -50, -55, -66, -68, -72, -74, -78, -80), 2000.0: (87, -49, -54, -65, -68, -72, -74, -78, -80),
    3150.0: (87, -48, -54, -66, -69, -73, -75, -79, -81), 5000.0: (86, -49, -55, -67, -70, -74, -76, -80, -82),
    8000.0: (85, -50, -56, -68, -71, -75, -77, -81, -83), 12500.0: (83, -51, -57, -69, -72, -76, -78, -82, -84)}


def _measurement(name, changed=None, **fields):
    """The healthy system with other rows and settings."""
    points = [{'freq_hz': freq, 'spl_db': float(spl), 'harmonics': dict(zip(HARMONICS, map(float, levels)))}
              for freq, (spl, *levels) in {**_HEALTHY, **(changed or {})}.items()]
    return {'name': name, 'unit': 'dBc', 'sweep_level_dbfs': -18.0, 'points': points,
            'imd': {'smpte_percent': 0.4, 'ccif_sidebands_dbc': [-56.0, -58.0, -60.0]},
            'target_spl_db': {'subwoofer': 90.0, 'midwoofer': 90.0, 'tweeter': 85.0}, 'identify_level_dbfs': -26.0,
            'eq': [{'freq_hz': 45.0, 'gain_db': -4.0, 'q': 4.0}], 'limiter_dbfs': -3.0, 'active_tweeter': False,
            'delays_ms': {'subwoofer': 0.0, 'mains': 3.5}, 'play_cap_min': 240.0, **fields}


_PRESETS = {
    'healthy_garage_2_1_clean': (
        'PASS', '2.1 system with a healthy subwoofer and healthy mains', {}),
    'sub_xmax_odd_harmonic_warn': (
        'WARN', 'subwoofer close to Xmax: H3 and H5 rise steeply below 32 Hz', {'changed': {
            25.0: (94, -34, -23.5, -47, -36, -54, -46, -60, -54), 31.5: (95, -36, -29, -50, -42, -57, -52, -63, -60)}}),
    'voice_coil_rub_buzz_fail': (
        'FAIL', 'midwoofer with a rubbing voice coil: high orders from 100 to 250 Hz', {'changed': {
            100.0: (90, -42, -44, -42, -41, -43, -42, -45, -46), 125.0: (90, -41, -42, -36, -35, -36, -37, -39, -41),
            160.0: (89, -41, -42, -34, -33, -35, -35, -37, -39), 200.0: (89, -42, -43, -36, -36, -37, -38, -40, -42),
            250.0: (89, -44, -46, -44, -44, -45, -46, -48, -50)}}),
    'garage_door_rattle_62hz_warn': (
        'WARN', 'garage door track that rattles at 62 Hz only', {'changed': {
            62.0: (92, -42, -43, -42, -41, -42, -43, -45, -47)}}),
    'tweeter_stress_distortion_fail': (
        'FAIL', 'bi-amped tweeter that is driven far too hard', {'changed': {
            2000.0: (95, -31, -34, -52, -55, -62, -64, -70, -72),
            3150.0: (97, -25, -27, -48, -50, -58, -60, -68, -70),
            5000.0: (97, -24, -25, -47, -48, -57, -58, -66, -68),
            8000.0: (96, -29, -31, -51, -54, -61, -63, -70, -72)}, 'active_tweeter': True, 'tweeter_hpf_hz': 1800.0}),
    'amp_clipping_imd_fail': (
        'FAIL', 'amplifier that clips: odd harmonics and strong intermodulation', {'changed': {
            250.0: (95, -46, -27, -60, -34, -66, -40, -72, -45), 500.0: (95, -47, -26, -61, -33, -67, -39, -73, -44),
            1000.0: (95, -47, -26, -61, -33, -67, -39, -73, -44)},
            'imd': {'smpte_sidebands_dbc': [-26.0, -26.0, -34.0, -34.0], 'ccif_percent': 4.2}}),
    'unsafe_sweep_level_fail': (
        'FAIL', 'healthy system that was swept at -6 dBFS', {'sweep_level_dbfs': -6.0}),
    'positive_gain_fail': (
        'FAIL', 'healthy system with an EQ boost of 3 dB', {
            'eq': [{'freq_hz': 45.0, 'gain_db': -4.0, 'q': 4.0}, {'freq_hz': 70.0, 'gain_db': 3.0, 'q': 2.0}]}),
    'asymmetrical_suspension_offset_warn': (
        'WARN', 'subwoofer with a sagging suspension: dominant H2', {'changed': {
            31.5: (90, -26, -38, -48, -54, -60, -62, -66, -68), 40.0: (92, -25, -40, -48, -57, -62, -64, -68, -70),
            50.0: (92, -27, -42, -50, -59, -64, -66, -70, -72)}}),
    'biamp_tweeter_hpf_missing_fail': (
        'FAIL', 'bi-amped tweeter without a stated high-pass', {'active_tweeter': True}),
}
PRESETS = {name: {'expected_status': status, 'description': text, 'measurement': _measurement(name, **changes)}
           for name, (status, text, changes) in _PRESETS.items()}


def list_presets():
    """All presets by name with the expected status, the description and the measurement, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_measurement(name):
    """The measurement of a preset, as a copy."""
    if type(name) is not str or name not in PRESETS:
        raise DistortionDiagnosticsError(f"preset: must be one of {', '.join(PRESETS)}")
    return copy.deepcopy(PRESETS[name]['measurement'])


# ---- command line --------------------------------------------------------------------------------
def _cell(value, digits=2):
    return '-' if value is None else f'{round(value, digits) + 0.0:.{digits}f}'


def _findings_text(findings):
    lines = ['Findings:']
    for item in findings:
        source = f" ({item['source']})" if item.get('source') in ('current', 'baseline') else ''
        lines.append(f"  [{item['severity']}] {item['code']}{source}" + (f", {item['band']}" if item['band'] else '')
                     + f": {item['message']}")
        if item['severity'] != 'PASS':
            lines.append(f"      Cause: {item['root_cause']}")
            lines += [f'      - {step}' for step in item['remediation']]
    return lines


def _notes_text(title, notes):
    return [title, *(f'  - {note}' for note in notes)] if notes else []


def _diagnosis_text(report):
    lines = [f"Distortion diagnosis: {report['status']}" + (f" ({report['name']})" if report['name'] else ''),
             f"  Sweep level {report['settings']['sweep_level_dbfs']:g} dBFS, {len(report['points'])} points",
             '  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB']
    for band, item in report['bands'].items():
        worst = '-' if item['worst_freq_hz'] is None else f"{item['worst_freq_hz']:g}"
        lines.append(f"  {band:<11}{_cell(item['peak_thd_percent']):>10}{worst:>10}"
                     f"{_cell(item['peak_rub_buzz_percent']):>13}{_cell(item['max_clean_spl_db'], 1):>14}"
                     f"{_cell(item['headroom_margin_db'], 1):>11}")
    lines.append('  IMD         ' + ', '.join(f"{method.upper()} {_cell(item['percent'])} %"
                                              for method, item in report['imd'].items()))
    lines.append('       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %')
    lines += [f"  {item['freq_hz']:>7g}{_cell(item['spl_db'], 1):>8}{_cell(item['thd_percent']):>8}"
              f"{_cell(item['thd_db'], 1):>8}{_cell(item['h2_percent']):>8}{_cell(item['h3_percent']):>8}"
              f"{_cell(item['h5_percent']):>8}{_cell(item['rub_buzz_percent']):>9}" for item in report['points']]
    return '\n'.join([*lines, *_findings_text(report['findings']),
                      *_notes_text('Not judged:', report['not_judged']), report['safety_note']])


def _comparison_text(report):
    def delta(item, digits=2):
        return '-' if item is None else f"{round(item['delta'], digits) + 0.0:+.{digits}f}"

    lines = [f"Distortion comparison: {report['status']}, regression {report['regression_status']}"]
    lines += [f"  {side.capitalize():<10}{report[side]['status']}"
              + (f" ({report[side]['name']})" if report[side]['name'] else '') for side in ('baseline', 'current')]
    lines += [f"  {report['matched_points']} matched points; the largest rise in percentage points and dB:",
              '  Band           THD  THD dB  H4-H9      H2   H3+H5  clean SPL dB']
    lines += [f"  {band:<11}{delta(item['thd_percent']):>7}{delta(item['thd_db'], 1):>8}"
              f"{delta(item['rub_buzz_percent']):>7}{delta(item['h2_percent']):>8}{delta(item['h3_h5_percent']):>8}"
              f"{delta(item['max_clean_spl_db'], 1):>14}" for band, item in report['bands'].items()]
    lines.append('  IMD         ' + ', '.join(f'{method.upper()} {delta(item)}'
                                              for method, item in report['imd'].items()))
    return '\n'.join([*lines, *_findings_text(report['findings']),
                      *_notes_text('Not compared:', report['not_compared']), report['safety_note']])


def _thresholds_text():
    def lines(value, indent):
        for key, item in value.items():
            if isinstance(item, dict):
                yield f"{'  ' * indent}{key}:"
                yield from lines(item, indent + 1)
            else:
                shown = ' to '.join(f'{part:g}' for part in item) if isinstance(item, list) else f'{item:.10g}'
                yield f"{'  ' * indent}{key}: {shown}"

    return '\n'.join(['Thresholds:', *lines(thresholds(), 1)])


def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<37}{item['expected_status']}  {item['description']}"
                                    for name, item in PRESETS.items())])


def _emit(text, stream):
    """Print a text and return whether nothing got lost by an error.

    If the reader, like head, has stopped, that is no error, and the verdict still counts. A full disk is one.
    """
    if stream is None:                              # a closed stdout or stderr
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if isinstance(error, BrokenPipeError):
            return True
        if stream is not sys.stderr:
            _emit(f'error: output: cannot write: {error.strerror}', sys.stderr)
        return False
    return True


def _emit_json(value):
    return _emit(json.dumps(value, indent=2, allow_nan=False), sys.stdout)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", sys.stderr)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            if not _emit(self.format_help().rstrip('\n'), sys.stdout):
                self.exit(2)
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.distortion_diagnostics_engine', allow_abbrev=False,
        description='Diagnose speaker faults from measured harmonic and intermodulation distortion. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values, wrong arguments or a write error.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, text):
        added = commands.add_parser(name, help=text, description=text, allow_abbrev=False, epilog=parser.epilog)
        added.add_argument('--json', action='store_true', help='print JSON')
        return added

    one = command('diagnose', 'Judge one measurement.').add_mutually_exclusive_group(required=True)
    one.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    one.add_argument('--all', action='store_true', help='judge all presets; the exit status is that of the worst')
    one.add_argument('--input', metavar='FILE', help='a measurement as JSON, - for stdin')
    two = command('compare', 'Compare a current measurement with a baseline.')
    for side in ('baseline', 'current'):
        group = two.add_mutually_exclusive_group(required=True)
        group.add_argument(f'--{side}', metavar='FILE', help=f'the {side} measurement as JSON, - for stdin')
        group.add_argument(f'--{side}-preset', metavar='NAME', help=f'a preset as the {side} measurement')
    command('thresholds', 'Print all limits.')
    command('presets', 'Print the presets; with --json with their measurements, as templates.')
    return parser


def _load(path):
    """The measurement in a file. No more than the size limit is read."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise DistortionDiagnosticsError('input: stdin is closed', 'unreadable')
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                raw = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:          # ValueError: a null byte in the path
        if isinstance(error, DistortionDiagnosticsError):
            raise
        reason = getattr(error, 'strerror', None) or 'invalid path'
        raise DistortionDiagnosticsError(f'input: cannot read {_shown(path)}: {reason}', 'unreadable') from None
    return parse_measurement(raw)


def _stated(path, preset):
    return _load(path) if path is not None else preset_measurement(preset)


def _run(options):
    """(report as JSON, report as text, whether nothing failed) of a command."""
    if options.command == 'thresholds':
        return thresholds(), _thresholds_text(), True
    if options.command == 'presets':
        return list_presets(), _presets_text(), True
    if options.command == 'compare':
        if options.baseline == options.current == '-':
            raise DistortionDiagnosticsError('input: only one of both measurements can come from stdin')
        report = compare(_stated(options.baseline, options.baseline_preset),
                         _stated(options.current, options.current_preset))
        return report, _comparison_text(report), report['ok']
    if options.all:
        reports = {name: diagnose(preset_measurement(name)) for name in PRESETS}
        status = _worst(report['status'] for report in reports.values())
        text = '\n\n'.join([*map(_diagnosis_text, reports.values()), '\n'.join(
            [f'All presets: {status}', *(f"  {name:<37}{report['status']}" for name, report in reports.items())])])
        return {'schema_version': SCHEMA_VERSION, 'kind': 'diagnoses', 'status': status, 'ok': status != 'FAIL',
                'reports': reports}, text, status != 'FAIL'
    report = diagnose(_stated(options.input, options.preset))
    return report, _diagnosis_text(report), report['ok']


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail, 2 invalid values, wrong arguments or a report that got lost."""
    options = _parser().parse_args(argv)
    try:
        value, text, ok = _run(options)
    except DistortionDiagnosticsError as error:
        if options.json:
            _emit_json(error_payload(error))
        _emit(f'error: {error.message}', sys.stderr)
        return 2
    if not (_emit_json(value) if options.json else _emit(text, sys.stdout)):
        return 2
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
