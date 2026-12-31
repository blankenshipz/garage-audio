"""ISO 226:2023 equal-loudness contours, cut-only loudness compensation and a volume ladder (stdlib only).

``analyze(...)`` designs and judges the compensation for one listening level and returns a frozen
``EqualLoudnessReport``. ``volume_ladder(...)`` does the same for the four steps of PRESETS and returns a frozen
``VolumeLadderReport``. ``to_dict()`` of both is plain JSON. The parts are also there on their own: ``iso226_spl_db``,
``within_iso226``, ``differential_db``, ``target_db``, ``midrange_cut_db``, ``required_subsonic_hpf_hz``,
``camilladsp_filters``, ``filter_response_db``, ``assert_cut_only``, ``camilladsp_config``, ``assert_safe_config``,
``camilladsp_yaml`` and ``list_presets``.

Every invalid value raises ``EqualLoudnessContourError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Contours, after ISO 226:2023, formula (1) and table 1:

* L_f = 10 / alpha_f * log10((4e-10)^(0.3 - alpha_f) * (10^(0.03 L_N) - 10^0.072) + 10^(alpha_f (T_f + L_U) / 10)) - L_U
  for a loudness level L_N of 20 to 90 phon.
* At 1000 Hz, L_f is L_N by the definition of the phon.
* Between the 29 frequencies of the table, L_f is interpolated linearly over the logarithm of the frequency.
* ISO 226 ends at 12.5 kHz, and at 4 kHz for more than 80 phon. The formula is used beyond both, as it stays smooth.
  From 12.5 to 20 kHz the value of 12.5 kHz is held, so the compensation does not grow there. ``within_iso226`` and
  ``notes`` tell which part this is.

Compensation:

* Differential = (L_f(f, listening) - listening) - (L_f(f, reference) - reference): how much more level a frequency
  needs than 1000 Hz, to sound as at the reference level.
* Target = differential - its largest value in the usable band, so the peak is at 0 dB and all else is cut. The midrange
  cut is how far 1000 Hz is lowered. You turn the volume up by as much.
* The usable band goes from ``low_edge_hz`` to 20 kHz. Not given, it begins at the port tuning, but within 20 to 80 Hz, or
  else at 31.5 Hz. Below it the target stays at 0 dB, so what the speaker cannot play never costs midrange.
* At or above the reference level the target is 0 dB everywhere.

Filters: two high shelves and three broad peaking cuts, fitted by least squares with gains that are never above 0 dB, a
Butterworth high-pass if one is needed, and exactly one limiter at the end. Shelves have a Q of 0.5, which has no overshoot.

Ported boxes: below its tuning Fb the port no longer holds the cone. A 24 dB/octave high-pass at max(18, 0.7 * Fb) Hz or
higher is required. Without a stated one, or with one that is too low, the filters get one at this frequency.

Verdicts, all limits inclusive on the better side:

* Midrange cut: above 15 dB warns, above 20 dB fails.
* Fit error, the RMS of filters minus target without the high-pass: above 1 dB warns, above 2 dB fails.
* Headroom = limiter - peak, with peak = program peak + listening - reference + midrange cut of the filters + their highest
  gain. The program peak is taken at the reference level, -6 dBFS if not given. Below 0 dB warns: the limiter then works.
* Stated high-pass of a ported box: below the required frequency warns, below 0.7 of it fails. Above both the tuning and
  the required frequency it warns, as it takes bass away.
* A listening level above the reference warns, as nothing is compensated there.

Low-volume mode after ISO 226:2003: ``low_volume_compensation_2003(...)`` returns a plain dict. It has its own formula and
table (``iso226_2003_spl_db``, ``ISO226_2003_TABLE``), a strength, a limit for the deepest cut and its own presets in
``LOW_VOLUME_2003_PRESETS``. It is just as cut-only, and nothing of the above depends on it.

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
import re
import sys
from typing import Optional

SCHEMA_VERSION = 1
KIND = 'equal_loudness_contour'

# f_hz, alpha_f, L_U, T_f of ISO 226:2023, table 1.
ISO226_TABLE = (
    (20.0, 0.635, -31.5, 78.1), (25.0, 0.602, -27.2, 68.7), (31.5, 0.569, -23.1, 59.5), (40.0, 0.537, -19.3, 51.1),
    (50.0, 0.509, -16.1, 44.0), (63.0, 0.482, -13.1, 37.5), (80.0, 0.456, -10.4, 31.5), (100.0, 0.433, -8.2, 26.5),
    (125.0, 0.412, -6.3, 22.1), (160.0, 0.391, -4.6, 17.9), (200.0, 0.373, -3.2, 14.4), (250.0, 0.357, -2.1, 11.4),
    (315.0, 0.343, -1.2, 8.6), (400.0, 0.330, -0.5, 6.2), (500.0, 0.320, 0.0, 4.4), (630.0, 0.311, 0.4, 3.0),
    (800.0, 0.303, 0.5, 2.2), (1000.0, 0.300, 0.0, 2.4), (1250.0, 0.295, -2.7, 3.5), (1600.0, 0.292, -4.2, 1.7),
    (2000.0, 0.290, -1.2, -1.3), (2500.0, 0.290, 1.4, -4.2), (3150.0, 0.289, 2.3, -6.0), (4000.0, 0.289, 1.0, -5.4),
    (5000.0, 0.289, -2.3, -1.5), (6300.0, 0.293, -7.2, 6.0), (8000.0, 0.303, -11.2, 12.6), (10000.0, 0.323, -10.9, 13.9),
    (12500.0, 0.354, -3.5, 12.3))
# f_hz, alpha_f, L_U, T_f of ISO 226:2003, table 1.
ISO226_2003_TABLE = (
    (20.0, 0.532, -31.6, 78.5), (25.0, 0.506, -27.2, 68.7), (31.5, 0.480, -23.0, 59.5), (40.0, 0.455, -19.1, 51.1),
    (50.0, 0.432, -15.9, 44.0), (63.0, 0.409, -13.0, 37.5), (80.0, 0.387, -10.3, 31.5), (100.0, 0.367, -8.1, 26.5),
    (125.0, 0.349, -6.2, 22.1), (160.0, 0.330, -4.5, 17.9), (200.0, 0.315, -3.1, 14.4), (250.0, 0.301, -2.0, 11.4),
    (315.0, 0.288, -1.1, 8.6), (400.0, 0.276, -0.4, 6.2), (500.0, 0.267, 0.0, 4.4), (630.0, 0.259, 0.3, 3.0),
    (800.0, 0.253, 0.5, 2.2), (1000.0, 0.250, 0.0, 2.4), (1250.0, 0.246, -2.7, 3.5), (1600.0, 0.244, -4.1, 1.7),
    (2000.0, 0.243, -1.0, -1.3), (2500.0, 0.243, 1.7, -4.2), (3150.0, 0.243, 2.5, -6.0), (4000.0, 0.242, 1.2, -5.4),
    (5000.0, 0.242, -2.1, -1.5), (6300.0, 0.245, -7.1, 6.0), (8000.0, 0.254, -11.2, 12.6), (10000.0, 0.271, -10.7, 13.9),
    (12500.0, 0.301, -3.1, 12.3))
ANCHORS_HZ = tuple(row[0] for row in ISO226_TABLE)
REFERENCE_HZ, ISO_TOP_HZ, TOP_HZ = 1000.0, 12500.0, 20000.0
ISO_LOUD_PHON, ISO_LOUD_TOP_HZ = 80.0, 4000.0       # above 80 phon the standard ends at 4 kHz

# Limits of the accepted values.
LIMITS = {
    'freq_hz': (20.0, TOP_HZ, 'Hz'), 'phon': (20.0, 90.0, 'phon'),
    'listening_spl_db': (45.0, 90.0, 'dB SPL'), 'reference_spl_db': (75.0, 90.0, 'dB SPL'),
    'port_tuning_hz': (10.0, 120.0, 'Hz'), 'subsonic_hpf_hz': (10.0, 120.0, 'Hz'), 'low_edge_hz': (20.0, 80.0, 'Hz'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'program_peak_dbfs': (-40.0, 0.0, 'dBFS')}
SAMPLE_RATES = (44100, 48000, 88200, 96000, 192000)
DEFAULT_REFERENCE_SPL_DB, DEFAULT_LIMITER_DBFS, DEFAULT_PROGRAM_PEAK_DBFS = 82.0, -1.0, -6.0
DEFAULT_LOW_EDGE_HZ, DEFAULT_SAMPLE_RATE_HZ = 31.5, 48000

# Filters.
MAX_SHELF_Q, SHELF_Q, HPF_ORDER = 0.7071, 0.5, 4
SHELF_POSITIONS = (0.25, 0.7)               # from the low edge to 1000 Hz, on a log scale
PEAKS = ((700.0, 0.5), (3000.0, 0.5), (6500.0, 0.8))
FILTER_NAMES = ('loudness_shelf_1', 'loudness_shelf_2', 'loudness_mid', 'loudness_presence', 'loudness_treble')
MIN_GAIN_DB, MAX_FILTERS = -24.0, 16
FILTER_LOW_HZ, PEAK_Q_LIMITS, HPF_ORDERS = 10.0, (0.1, 10.0), (2, 4, 6, 8)
POINTS_PER_OCTAVE, CHECK_LOW_HZ, TOLERANCE_DB = 48, 5.0, 1e-9
FIT_POINTS_PER_OCTAVE = 8

# Verdicts.
WARN_CUT_DB, FAIL_CUT_DB = 15.0, 20.0
WARN_FIT_RMS_DB, FAIL_FIT_RMS_DB = 1.0, 2.0
HPF_FLOOR_HZ, HPF_RATIO, FAIL_HPF_SHARE = 18.0, 0.7, 0.7
BANDS_HZ = {'bass': (20.0, 250.0), 'mid': (250.0, 4000.0), 'treble': (4000.0, TOP_HZ)}
REPORT_HZ = (20.0, 31.5, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 12500.0, 16000.0, 20000.0)
VERDICTS = ('pass', 'warn', 'fail')

# name: (label, listening level, description)
PRESETS = {
    'late-night': ('Late-Night', 55.0, 'Everybody else is asleep.'),
    'background': ('Background', 65.0, 'Music under a conversation.'),
    'workshop': ('Workshop', 75.0, 'Hand tools and light work.'),
    'reference': ('Reference', 82.0, 'The calibration level. Nothing is compensated.')}

# Low-volume mode after ISO 226:2003.
MODES = ('iso226-2023', 'iso226-2003')
LOW_VOLUME_KIND = KIND + '_low_volume_2003'
LOW_VOLUME_DEFAULTS = {
    'reference_spl_db': 80.0, 'compensation_strength': 0.7, 'max_cut_db': -9.0, 'shelf_q': SHELF_Q, 'sub_f3_hz': None,
    'limiter_dbfs': DEFAULT_LIMITER_DBFS, 'allow_positive_bass_boost': False, 'sample_rate_hz': DEFAULT_SAMPLE_RATE_HZ}
MIN_SPL_2003, MAX_SPL_2003 = 20.0, 115.0            # a level has to be above the first
DEEPEST_CUT_LIMIT_DB, DEEP_CUT_NOTE_DB = -18.0, -12.0
BYPASS_MARGIN_DB = 2.0
LOW_VOLUME_EDGE_HZ, LOW_VOLUME_EDGE_LIMITS_HZ = 40.0, (20.0, 120.0)
LOW_VOLUME_BANDS_HZ = {'bass': (40.0, 120.0), 'midrange': (300.0, 4000.0), 'air': (6000.0, ISO_TOP_HZ)}
LOW_VOLUME_2003_PRESETS = {
    'late_night_wrenching_58db_from_80db': {
        'description': 'Quiet wrenching at night.', 'listening_spl_db': 58.0, 'reference_spl_db': 80.0},
    'early_morning_coffee_65db_from_82db': {
        'description': 'First coffee, others still asleep.', 'listening_spl_db': 65.0, 'reference_spl_db': 82.0},
    'daytime_reference_80db_bypass': {
        'description': 'At the reference level. Bypassed.', 'listening_spl_db': 80.0, 'reference_spl_db': 80.0},
    'ultra_quiet_50db_clamped_cut': {
        'description': 'Whisper level at full strength. The cut is clamped.', 'listening_spl_db': 50.0,
        'reference_spl_db': 80.0, 'compensation_strength': 1.0, 'max_cut_db': -9.0},
    'unsafe_positive_bass_boost': {
        'description': 'UNSAFE, always refused: asks for a bass boost.', 'listening_spl_db': 58.0,
        'reference_spl_db': 80.0, 'allow_positive_bass_boost': True},
    'unsafe_shelf_q_1_1': {
        'description': 'UNSAFE, always refused: a shelf that overshoots.', 'listening_spl_db': 58.0,
        'reference_spl_db': 80.0, 'shelf_q': 1.1}}
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the '
               'volume down before you load or remove the filters, and raise it slowly.')


class EqualLoudnessContourError(ValueError):
    """An invalid value. The message starts with the name of the parameter."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False, 'verdict': 'fail',
            'error': {'code': error.code, 'message': error.message}, 'safety_note': SAFETY_NOTE}


# ---- values --------------------------------------------------------------------------------------
def _is_finite(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    low, high, unit = LIMITS[name]
    if not _is_finite(value):
        raise EqualLoudnessContourError(f'{name}: must be a finite number')
    if not low <= value <= high:
        raise EqualLoudnessContourError(f'{name}: must be from {low:g} to {high:g} {unit}')
    return float(value)


def _optional(value, name):
    return None if value is None else _number(value, name)


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES:
        raise EqualLoudnessContourError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    return value


def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A value as JSON types, with rounded numbers."""
    if dataclasses.is_dataclass(value):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


# ---- contours ------------------------------------------------------------------------------------
def _anchor_spl_db(row, phon):
    freq, alpha, transfer, threshold = row
    if freq == REFERENCE_HZ:                # the definition of the phon
        return phon
    loudness = (4e-10 ** (0.3 - alpha) * (10 ** (0.03 * phon) - 10 ** 0.072)
                + 10 ** (alpha * (threshold + transfer) / 10))
    return 10 / alpha * math.log10(loudness) - transfer


def _anchor_2003_spl_db(row, phon):
    freq, alpha, transfer, threshold = row
    if freq == REFERENCE_HZ:                # the definition of the phon; the rounded table is up to 0.02 dB off
        return phon
    loudness = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** ((threshold + transfer) / 10 - 9)) ** alpha
    return 10 / alpha * math.log10(loudness) - transfer + 94


def _spl_db(freq, phon, table=ISO226_TABLE, anchor=_anchor_spl_db):
    if freq >= ISO_TOP_HZ:                  # held above the table
        return anchor(table[-1], phon)
    for low, high in zip(table, table[1:]):
        if freq < high[0]:
            break
    part = math.log(freq / low[0]) / math.log(high[0] / low[0])
    return (1 - part) * anchor(low, phon) + part * anchor(high, phon)


def iso226_spl_db(freq_hz, phon):
    """The sound pressure level in dB at which a tone of ``freq_hz`` is as loud as ``phon``."""
    return _spl_db(_number(freq_hz, 'freq_hz'), _number(phon, 'phon'))


def within_iso226(freq_hz, phon):
    """Whether ISO 226:2023 covers this point: up to 12.5 kHz, and only up to 4 kHz above 80 phon."""
    freq, level = _number(freq_hz, 'freq_hz'), _number(phon, 'phon')
    return freq <= (ISO_TOP_HZ if level <= ISO_LOUD_PHON else ISO_LOUD_TOP_HZ)


def _differential(freq, listening, reference):
    return (_spl_db(freq, listening) - listening) - (_spl_db(freq, reference) - reference) + 0.0


def _levels(listening_spl_db, reference_spl_db):
    return _number(listening_spl_db, 'listening_spl_db'), _number(reference_spl_db, 'reference_spl_db')


def differential_db(freq_hz, listening_spl_db, reference_spl_db=DEFAULT_REFERENCE_SPL_DB):
    """How much more level a frequency needs than 1000 Hz, to sound as at the reference level."""
    return _differential(_number(freq_hz, 'freq_hz'), *_levels(listening_spl_db, reference_spl_db))


# ---- cut-only target -----------------------------------------------------------------------------
def _peak(listening, reference, edge):
    """The largest differential in the usable band. It is linear between the anchors, so it is at one or at the edge."""
    if listening >= reference:
        return 0.0
    return max(_differential(freq, listening, reference) for freq in (edge, *ANCHORS_HZ) if freq >= edge)


def _target(freq, listening, reference, peak):
    return 0.0 if listening >= reference else min(0.0, _differential(freq, listening, reference) - peak) + 0.0


def target_db(freq_hz, listening_spl_db, reference_spl_db=DEFAULT_REFERENCE_SPL_DB, low_edge_hz=DEFAULT_LOW_EDGE_HZ):
    """The differential minus its peak in the usable band. Never above 0 dB."""
    freq, levels = _number(freq_hz, 'freq_hz'), _levels(listening_spl_db, reference_spl_db)
    return _target(freq, *levels, _peak(*levels, _number(low_edge_hz, 'low_edge_hz')))


def midrange_cut_db(listening_spl_db, reference_spl_db=DEFAULT_REFERENCE_SPL_DB, low_edge_hz=DEFAULT_LOW_EDGE_HZ):
    """How far the target lowers 1000 Hz, as a positive number. 0 dB at or above the reference level."""
    return _peak(*_levels(listening_spl_db, reference_spl_db), _number(low_edge_hz, 'low_edge_hz')) + 0.0


def required_subsonic_hpf_hz(port_tuning_hz):
    """The lowest high-pass that protects a ported speaker: max(18, 0.7 * tuning) Hz."""
    return _tidy(max(HPF_FLOOR_HZ, HPF_RATIO * _number(port_tuning_hz, 'port_tuning_hz')))


def _low_edge(low_edge, tuning):
    if low_edge is not None:
        return low_edge
    low, high, _ = LIMITS['low_edge_hz']
    return DEFAULT_LOW_EDGE_HZ if tuning is None else max(low, min(high, tuning))


# ---- filters -------------------------------------------------------------------------------------
def _biquad_sections(kind, corner, q, gain, rate):
    """Numerator and denominator of one Biquad of CamillaDSP, after the Audio EQ Cookbook."""
    a, w = 10 ** (gain / 40), 2 * math.pi * corner / rate
    cosine, alpha = math.cos(w), math.sin(w) / (2 * q)
    if kind == 'Peaking':
        return ((1 + alpha * a, -2 * cosine, 1 - alpha * a), (1 + alpha / a, -2 * cosine, 1 - alpha / a))
    side = 1 if kind == 'Lowshelf' else -1          # a high shelf is the mirrored low shelf
    cosine, root = side * cosine, 2 * math.sqrt(a) * alpha
    return ((a * (a + 1 - (a - 1) * cosine + root), side * 2 * a * (a - 1 - (a + 1) * cosine),
             a * (a + 1 - (a - 1) * cosine - root)),
            (a + 1 + (a - 1) * cosine + root, side * -2 * (a - 1 + (a + 1) * cosine),
             a + 1 + (a - 1) * cosine - root))


def _biquad_db(kind, corner, q, gain, rate, freq):
    z = cmath.exp(-2j * math.pi * freq / rate)
    above, below = (abs(first + second * z + third * z * z)
                    for first, second, third in _biquad_sections(kind, corner, q, gain, rate))
    return 20 * math.log10(above / below)


def _highpass_db(corner, order, rate, freq):
    """A Butterworth high-pass as CamillaDSP makes it, with the bilinear transform."""
    ratio = math.tan(math.pi * corner / rate) / math.tan(math.pi * freq / rate)
    return -10 * math.log10(1 + ratio ** (2 * order))


def _grid(low, high, per_octave=POINTS_PER_OCTAVE):
    steps = math.ceil(per_octave * math.log2(high / low))
    return [low * (high / low) ** (step / steps) for step in range(steps)] + [high]


def _fit_gains(parts, points, wanted, rate):
    """The gains, none above 0 dB, with which the (type, freq, q) of ``parts`` follow ``wanted`` at ``points``.

    The shape of a filter in dB changes only little with its gain. So the shapes at the last gains give a linear least
    squares problem, which is solved one gain at a time within the limits, and this settles after a few rounds.
    """
    gains = [-1.0] * len(parts)
    for _ in range(6):
        at = [min(gain, -0.5) for gain in gains]
        shapes = [[_biquad_db(*part, gain, rate, freq) / gain for freq in points] for part, gain in zip(parts, at)]
        products = [[math.fsum(x * y for x, y in zip(one, two)) for two in shapes] for one in shapes]
        aims = [math.fsum(x * y for x, y in zip(shape, wanted)) for shape in shapes]
        for _ in range(500):
            moved = 0.0
            for index, row in enumerate(products):
                others = math.fsum(x * y for x, y in zip(row, gains)) - row[index] * gains[index]
                gain = max(MIN_GAIN_DB, min(0.0, (aims[index] - others) / row[index]))
                moved, gains[index] = max(moved, abs(gain - gains[index])), gain
            if moved < 1e-6:
                break
    return gains


@functools.lru_cache(maxsize=512)
def _fitted(listening, reference, edge, rate):
    """((name, type, freq, q, gain), ...) of the shelves and peaks that follow the target."""
    if listening >= reference:
        return ()
    peak, points = _peak(listening, reference, edge), _grid(edge, TOP_HZ, FIT_POINTS_PER_OCTAVE)
    wanted = [_target(freq, listening, reference, peak) for freq in points]
    parts = [('Highshelf', _tidy(edge * (REFERENCE_HZ / edge) ** position, 1), SHELF_Q) for position in SHELF_POSITIONS]
    parts += [('Peaking', *item) for item in PEAKS]
    gains = _fit_gains(parts, points, wanted, rate)
    return tuple((name, *part, _tidy(gain, 2)) for name, part, gain in zip(FILTER_NAMES, parts, gains)
                 if _tidy(gain, 2) < 0)


def _filter(kind, **parameters):
    return {'type': kind, 'parameters': parameters}


def _filters(listening, reference, edge, corner, limit, rate):
    filters = {}
    if corner is not None:
        filters['subsonic_highpass'] = _filter('BiquadCombo', type='ButterworthHighpass', freq=corner, order=HPF_ORDER)
    for name, kind, freq, q, gain in _fitted(listening, reference, edge, rate):
        filters[name] = _filter('Biquad', type=kind, freq=freq, q=q, gain=gain)
    filters['output_limiter'] = _filter('Limiter', clip_limit=limit, soft_clip=False)
    assert_cut_only(filters, rate)
    return filters


def _used_hpf(tuning, stated):
    """The corner that goes into the filters, or None. For a ported box, one that is too low is replaced."""
    if tuning is None:
        return stated
    required = required_subsonic_hpf_hz(tuning)
    return required if stated is None else max(stated, required)


def camilladsp_filters(listening_spl_db, reference_spl_db=DEFAULT_REFERENCE_SPL_DB, port_tuning_hz=None,
                       subsonic_hpf_hz=None, low_edge_hz=None, limiter_dbfs=DEFAULT_LIMITER_DBFS,
                       sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The cut-only CamillaDSP filters, in the order in which they belong into the pipeline."""
    tuning = _optional(port_tuning_hz, 'port_tuning_hz')
    return _filters(*_levels(listening_spl_db, reference_spl_db),
                    _low_edge(_optional(low_edge_hz, 'low_edge_hz'), tuning),
                    _used_hpf(tuning, _optional(subsonic_hpf_hz, 'subsonic_hpf_hz')),
                    _number(limiter_dbfs, 'limiter_dbfs'), _sample_rate(sample_rate_hz))


def _require(condition, name, reason):
    if not condition:
        raise EqualLoudnessContourError(f'{name}: {reason}', 'unsafe_filter')


def _between(value, low, high):
    return _is_finite(value) and low <= value <= high


def _check_filter(name, entry, rate):
    _require(type(entry) is dict and set(entry) == {'type', 'parameters'} and type(entry['parameters']) is dict, name,
             'must have a type and parameters')
    kind, values = entry['type'], entry['parameters']
    # Only known keys, so that nothing else, like a bandwidth or a scale, can change what was checked.
    wanted = {'Biquad': {'type', 'freq', 'q', 'gain'}, 'BiquadCombo': {'type', 'freq', 'order'},
              'Limiter': {'clip_limit', 'soft_clip'}}
    _require(type(kind) is str and kind in wanted, name, f"must be a {', '.join(wanted)}")
    _require(set(values) == wanted[kind], name, f"must have exactly {', '.join(sorted(wanted[kind]))}")
    if kind == 'Limiter':
        low, high, _ = LIMITS['limiter_dbfs']
        _require(_between(values['clip_limit'], low, high), name, f'clip_limit must be from {low:g} to {high:g} dBFS')
        _require(type(values['soft_clip']) is bool, name, 'soft_clip must be true or false')
        return
    _require(_between(values['freq'], FILTER_LOW_HZ, min(TOP_HZ, 0.49 * rate)), name, 'freq is out of range')
    if kind == 'BiquadCombo':
        _require(values['type'] == 'ButterworthHighpass', name, 'must be a ButterworthHighpass')
        _require(type(values['order']) is int and values['order'] in HPF_ORDERS, name, 'order must be 2, 4, 6 or 8')
        return
    _require(values['type'] in ('Highshelf', 'Lowshelf', 'Peaking'), name, 'must be a shelf or a peaking cut')
    _require(_between(values['gain'], MIN_GAIN_DB, 0.0), name, f'gain must be from {MIN_GAIN_DB:g} to 0 dB')
    low, high = PEAK_Q_LIMITS if values['type'] == 'Peaking' else (PEAK_Q_LIMITS[0], MAX_SHELF_Q)
    _require(_between(values['q'], low, high), name, f'q must be from {low:g} to {high:g}')


def _response(filters, rate, freq, highpass=True):
    total = 0.0
    for entry in filters.values():
        values = entry['parameters']
        if entry['type'] == 'Biquad':
            total += _biquad_db(values['type'], values['freq'], values['q'], values['gain'], rate, freq)
        elif entry['type'] == 'BiquadCombo' and highpass:
            total += _highpass_db(values['freq'], values['order'], rate, freq)
    return total


def _peak_response(filters, rate):
    return max(_response(filters, rate, freq) for freq in _grid(CHECK_LOW_HZ, TOP_HZ))


def assert_cut_only(filters, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """Refuse filters that could make anything louder, and return them otherwise.

    Every gain is 0 dB or below, every shelf has a Q of 0.7071 or below, there is exactly one limiter, at -12 to -0.1 dBFS,
    and it is the last one. The sum is also calculated from 5 Hz to 20 kHz, 48 times per octave.
    """
    rate = _sample_rate(sample_rate_hz)
    _require(type(filters) is dict and 0 < len(filters) <= MAX_FILTERS, 'filters',
             f'must be 1 to {MAX_FILTERS} named filters')
    for name, entry in filters.items():
        _require(type(name) is str and re.fullmatch(r'[a-z][a-z0-9_]{0,63}', name), 'filters',
                 'a name must be lower case letters, digits and underscores')
        _check_filter(f'filters[{name}]', entry, rate)
    kinds = [entry['type'] for entry in filters.values()]
    _require(kinds.count('Limiter') == 1 and kinds[-1] == 'Limiter', 'filters',
             'exactly one limiter is required, as the last filter')
    _require(_peak_response(filters, rate) <= TOLERANCE_DB, 'filters', 'the response is above 0 dB')
    return filters


def filter_response_db(filters, freq_hz, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ, highpass=True):
    """The summed response of checked filters at one frequency, without the limiter."""
    freq = _number(freq_hz, 'freq_hz')
    return _response(assert_cut_only(filters, sample_rate_hz), sample_rate_hz, freq, highpass) + 0.0


# ---- CamillaDSP configuration --------------------------------------------------------------------
def camilladsp_config(filters, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """A complete stereo configuration with checked filters, as a dict. Set the names of your devices."""
    assert_cut_only(filters, sample_rate_hz)
    return {
        'devices': {
            'samplerate': sample_rate_hz, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32LE'}},
        'filters': {name: _filter(entry['type'], **entry['parameters']) for name, entry in filters.items()},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def assert_safe_config(config):
    """Check a whole configuration: its filters, and that all of them, the limiter last, are on both channels."""
    try:
        devices, filters, steps = config['devices'], config['filters'], config['pipeline']
        limit, rate = devices['volume_limit'], devices['samplerate']
        sides = [devices[side]['channels'] for side in ('capture', 'playback')]
    except (KeyError, TypeError, IndexError):       # a part is missing or of another type
        _require(False, 'config', 'is not complete')
    assert_cut_only(filters, rate)
    _require(_is_finite(limit) and limit <= 0, 'config', 'volume_limit must be 0 dB or below')
    _require(set(config) == {'devices', 'filters', 'pipeline'} and sides == [2, 2], 'config',
             'must be plain stereo without mixers or processors')
    _require(steps == [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}], 'config',
             'the pipeline must be one step with all filters, in their order, on both channels')
    return config


def _yaml_scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # never with an exponent, which YAML 1.1 can read as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    if type(value) is list:
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if type(item) is dict:
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def camilladsp_yaml(config):
    """The YAML of a configuration that ``assert_safe_config`` accepts."""
    assert_safe_config(config)
    lines = _yaml_lines({'devices': config['devices'], 'filters': config['filters']}) + ['pipeline:']
    for step in config['pipeline']:
        first, *rest = _yaml_lines(step, 4)
        lines += [f'  - {first.lstrip()}', *rest]
    return '\n'.join(lines) + '\n'


# ---- reports -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement: pass, warn or fail."""

    check: str
    verdict: str
    message: str


@dataclasses.dataclass(frozen=True)
class ContourPoint:
    """The curves at one frequency."""

    freq_hz: float
    listening_contour_db: float
    reference_contour_db: float
    differential_db: float
    target_db: float
    realized_db: float
    within_iso226: bool


@dataclasses.dataclass(frozen=True)
class RestorationError:
    """The RMS in dB of filters minus target, over the usable band. Without the high-pass unless it says otherwise."""

    overall_rms_db: float
    bass_rms_db: float
    mid_rms_db: float
    treble_rms_db: float
    largest_db: float
    overall_with_highpass_rms_db: float


@dataclasses.dataclass(frozen=True)
class Headroom:
    """Digital levels. The volume is 0 dB at the reference level.

    ``headroom_delta_db`` is what the filters add to the headroom if the volume is left alone, never below 0.
    ``volume_makeup_db`` is how far the volume is turned up to get the midrange back, and ``required_volume_db`` where it
    then is. ``headroom_remaining_db`` is from the peaks to the limiter at that volume.
    """

    headroom_delta_db: float
    volume_makeup_db: float
    required_volume_db: float
    peak_dbfs: float
    headroom_remaining_db: float


@dataclasses.dataclass(frozen=True)
class EqualLoudnessReport:
    """The compensation for one listening level."""

    preset: Optional[str]
    verdict: str
    inputs: dict
    low_edge_hz: float
    midrange_cut_db: float
    realized_midrange_cut_db: float
    peak_response_db: float
    required_subsonic_hpf_hz: Optional[float]
    subsonic_hpf_hz: Optional[float]
    restoration_error: RestorationError
    headroom: Headroom
    findings: tuple
    not_judged: tuple
    notes: tuple
    points: tuple
    camilladsp_config: dict
    camilladsp_yaml: str

    @property
    def ok(self):
        return self.verdict != 'fail'

    def to_dict(self):
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': self.ok, **_plain(self), 'safety_note': SAFETY_NOTE}


@dataclasses.dataclass(frozen=True)
class LadderStep:
    """One listening level of the volume ladder."""

    preset: str
    label: str
    listening_spl_db: float
    midrange_cut_db: float
    fit_error_rms_db: float
    headroom_delta_db: float
    headroom_remaining_db: float
    required_volume_db: float
    verdict: str
    filters: dict


@dataclasses.dataclass(frozen=True)
class VolumeLadderReport:
    """The steps of PRESETS, from the quietest to the loudest."""

    verdict: str
    reference_spl_db: float
    steps: tuple

    @property
    def ok(self):
        return self.verdict != 'fail'

    def to_dict(self):
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_ladder', 'ok': self.ok, **_plain(self),
                'safety_note': SAFETY_NOTE}


def _worst(verdicts):
    return max(verdicts, key=VERDICTS.index)


def _above(value, warn, fail):
    value = _tidy(value)
    return 'fail' if value > fail else 'warn' if value > warn else 'pass'


def subsonic_verdict(subsonic_hpf_hz, port_tuning_hz):
    """The verdict for a stated high-pass of a ported box."""
    stated, required = _number(subsonic_hpf_hz, 'subsonic_hpf_hz'), required_subsonic_hpf_hz(port_tuning_hz)
    if _tidy(stated) < _tidy(FAIL_HPF_SHARE * required):
        return 'fail'
    return 'warn' if _tidy(stated) < required or stated > max(port_tuning_hz, required) else 'pass'


def _restoration(filters, rate, edge, target):
    rows = []
    for freq in _grid(edge, TOP_HZ):
        cuts = _response(filters, rate, freq, highpass=False) - target(freq)
        rows.append((freq, cuts, _response(filters, rate, freq) - target(freq)))

    def rms(values):
        return math.sqrt(math.fsum(value * value for value in values) / len(values))

    bands = {f'{name}_rms_db': rms([cuts for freq, cuts, _ in rows if low <= freq <= high])
             for name, (low, high) in BANDS_HZ.items()}
    return RestorationError(overall_rms_db=rms([row[1] for row in rows]), **bands,
                            largest_db=max(abs(row[1]) for row in rows),
                            overall_with_highpass_rms_db=rms([row[2] for row in rows]))


def _subsonic_finding(stated, tuning):
    required = required_subsonic_hpf_hz(tuning)
    needed = f'a port tuned to {tuning:g} Hz needs one at {required:g} Hz or higher'
    if stated is None:
        return Finding('subsonic_highpass', 'pass', f'No high-pass was stated, and {needed}. The filters contain it.')
    verdict = subsonic_verdict(stated, tuning)
    if stated > required and verdict == 'warn':
        text = f'The high-pass at {stated:g} Hz is above the port tuning of {tuning:g} Hz and takes bass away.'
    elif verdict == 'pass':
        text = f'The high-pass at {stated:g} Hz protects the cone: {needed}.'
    else:
        text = (f'The high-pass at {stated:g} Hz is too low: {needed}. The cone is not held below the tuning. The filters '
                f'contain one at {required:g} Hz instead.')
    return Finding('subsonic_highpass', verdict, text)


def _preset(name):
    if type(name) is not str or name not in PRESETS:
        raise EqualLoudnessContourError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return PRESETS[name]


def analyze(listening_spl_db=None, reference_spl_db=DEFAULT_REFERENCE_SPL_DB, *, preset=None, port_tuning_hz=None,
            subsonic_hpf_hz=None, low_edge_hz=None, limiter_dbfs=DEFAULT_LIMITER_DBFS,
            program_peak_dbfs=DEFAULT_PROGRAM_PEAK_DBFS, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """Design and judge the compensation for one listening level. A given level replaces the one of the preset."""
    if preset is not None:
        level = _preset(preset)[1]
        listening_spl_db = level if listening_spl_db is None else listening_spl_db
    if listening_spl_db is None:
        raise EqualLoudnessContourError('listening_spl_db: is required without a preset', 'missing_field')
    listening, reference = _levels(listening_spl_db, reference_spl_db)
    tuning, stated = _optional(port_tuning_hz, 'port_tuning_hz'), _optional(subsonic_hpf_hz, 'subsonic_hpf_hz')
    edge = _low_edge(_optional(low_edge_hz, 'low_edge_hz'), tuning)
    limit, program = _number(limiter_dbfs, 'limiter_dbfs'), _number(program_peak_dbfs, 'program_peak_dbfs')
    rate, corner = _sample_rate(sample_rate_hz), _used_hpf(tuning, stated)

    filters = _filters(listening, reference, edge, corner, limit, rate)
    peak = _peak(listening, reference, edge)
    target = functools.partial(_target, listening=listening, reference=reference, peak=peak)
    error = _restoration(filters, rate, edge, target)
    highest = min(0.0, _peak_response(filters, rate))
    realized = -_response(filters, rate, REFERENCE_HZ, highpass=False) + 0.0
    volume = listening - reference + realized
    level = program + volume + highest
    headroom = Headroom(headroom_delta_db=-highest + 0.0, volume_makeup_db=realized, required_volume_db=volume,
                        peak_dbfs=level, headroom_remaining_db=limit - level)

    findings = []
    if listening > reference:
        findings.append(Finding('listening_level', 'warn', f'{listening:g} dB is louder than the reference of '
                                f'{reference:g} dB. Nothing is compensated.'))
    elif listening == reference:
        findings.append(Finding('listening_level', 'pass', 'This is the reference level. Nothing is compensated.'))
    else:
        findings.append(Finding('listening_level', 'pass', f'{listening:g} dB is {reference - listening:g} dB below the '
                                f'reference. {edge:g} Hz stays at 0 dB, and the rest is cut.'))
    findings += [
        Finding('midrange_cut', _above(peak, WARN_CUT_DB, FAIL_CUT_DB),
                f'The midrange is cut by {peak:.2f} dB. Up to {WARN_CUT_DB:g} dB is good, above {FAIL_CUT_DB:g} dB fails.'),
        Finding('fit_error', _above(error.overall_rms_db, WARN_FIT_RMS_DB, FAIL_FIT_RMS_DB),
                f'The filters miss the target by {error.overall_rms_db:.2f} dB RMS and {error.largest_db:.2f} dB at most.'),
        Finding('headroom', 'warn' if _tidy(headroom.headroom_remaining_db) < 0 else 'pass',
                f'Peaks reach {level:.1f} dBFS, and the limiter is at {limit:g} dBFS.')]
    not_judged = []
    if tuning is None:
        not_judged.append('port_tuning_hz: not given, so the excursion of a ported speaker is not judged. A sealed box '
                          'needs no value.')
    else:
        findings.append(_subsonic_finding(stated, tuning))
    notes = ['Above 12.5 kHz this is an extension beyond ISO 226: the contour value of 12.5 kHz is held up to 20 kHz.']
    if max(listening, reference) > ISO_LOUD_PHON:
        notes.append('Above 80 phon ISO 226 ends at 4 kHz. The formula is used beyond that for these levels.')
    notes += [
        'The levels are taken as phon. ISO 226 holds for pure tones in a free field, so music in a garage only '
        'follows it roughly.',
        f'Turn the volume up by {realized:.1f} dB to get the midrange back to the listening level, and turn it down again '
        'before you take the filters out.',
        'Set the device names and check with camilladsp --check before use.']
    points = tuple(ContourPoint(
        freq, _spl_db(freq, listening), _spl_db(freq, reference), _differential(freq, listening, reference), target(freq),
        _response(filters, rate, freq), within_iso226(freq, max(listening, reference))) for freq in REPORT_HZ)
    config = camilladsp_config(filters, rate)
    return EqualLoudnessReport(
        preset=preset, verdict=_worst(item.verdict for item in findings),
        inputs={'listening_spl_db': listening, 'reference_spl_db': reference, 'port_tuning_hz': tuning,
                'subsonic_hpf_hz': stated, 'low_edge_hz': low_edge_hz, 'limiter_dbfs': limit,
                'program_peak_dbfs': program, 'sample_rate_hz': rate},
        low_edge_hz=edge, midrange_cut_db=peak, realized_midrange_cut_db=realized, peak_response_db=highest,
        required_subsonic_hpf_hz=None if tuning is None else required_subsonic_hpf_hz(tuning), subsonic_hpf_hz=corner,
        restoration_error=error, headroom=headroom, findings=tuple(findings), not_judged=tuple(not_judged),
        notes=tuple(notes), points=points, camilladsp_config=config, camilladsp_yaml=camilladsp_yaml(config))


def volume_ladder(reference_spl_db=DEFAULT_REFERENCE_SPL_DB, **values):
    """The report of every preset in one table. Takes the values of ``analyze`` except the listening level and preset."""
    for name in ('listening_spl_db', 'preset'):
        if name in values:
            raise EqualLoudnessContourError(f'{name}: is set by the steps of the ladder')
    steps = []
    for name, (label, listening, _) in PRESETS.items():
        report = analyze(listening, reference_spl_db, preset=name, **values)
        steps.append(LadderStep(
            preset=name, label=label, listening_spl_db=listening, midrange_cut_db=report.midrange_cut_db,
            fit_error_rms_db=report.restoration_error.overall_rms_db,
            headroom_delta_db=report.headroom.headroom_delta_db,
            headroom_remaining_db=report.headroom.headroom_remaining_db,
            required_volume_db=report.headroom.required_volume_db, verdict=report.verdict,
            filters=report.camilladsp_config['filters']))
    return VolumeLadderReport(_worst(step.verdict for step in steps), float(reference_spl_db), tuple(steps))


def list_presets():
    """Every preset with its label, listening level and description."""
    return [{'name': name, 'label': label, 'listening_spl_db': level, 'description': text}
            for name, (label, level, text) in PRESETS.items()]


# ---- low-volume mode, ISO 226:2003 ---------------------------------------------------------------
def _spl_2003(freq, phon):
    return _spl_db(freq, phon, ISO226_2003_TABLE, _anchor_2003_spl_db)


def _bounded(value, name, low, high, unit='', above=False):
    """``value`` as a float from ``low`` to ``high``. With ``above``, ``low`` itself is refused as well."""
    if not _is_finite(value):
        raise EqualLoudnessContourError(f'{name}: must be a finite number')
    if not low <= value <= high or above and value == low:
        raise EqualLoudnessContourError(f"{name}: must be {'above' if above else 'from'} {low:g} "
                                        f"{'and up ' if above else ''}to {high:g}{unit}")
    return float(value)


def _level_2003(value, name):
    return _bounded(value, name, MIN_SPL_2003, MAX_SPL_2003, ' dB SPL', above=True)


def iso226_2003_spl_db(freq_hz, phon):
    """The level in dB SPL at which a tone is as loud as ``phon`` (20 to 115), after ISO 226:2003, formula (1).

    The standard itself ends at 12.5 kHz and at 90 phon, and above 80 phon at 4 kHz. Beyond, this is an extension.
    """
    return _spl_2003(_number(freq_hz, 'freq_hz'), _bounded(phon, 'phon', MIN_SPL_2003, MAX_SPL_2003, ' phon'))


def _deficit_2003(freq, listening, reference):
    return (_spl_2003(freq, listening) - listening) - (_spl_2003(freq, reference) - reference) + 0.0


def deficit_2003_db(freq_hz, listening_spl_db, reference_spl_db=LOW_VOLUME_DEFAULTS['reference_spl_db']):
    """How much a frequency loses against 1000 Hz when the level drops from the reference to the listening level."""
    return _deficit_2003(_number(freq_hz, 'freq_hz'), _level_2003(listening_spl_db, 'listening_spl_db'),
                         _level_2003(reference_spl_db, 'reference_spl_db'))


def _mean(values):
    return math.fsum(values) / len(values)


def _low_volume_values(given, preset):
    """The checked values: what is given, else what the preset has, else the default."""
    values = dict(LOW_VOLUME_DEFAULTS)
    if preset is not None:
        if type(preset) is not str or preset not in LOW_VOLUME_2003_PRESETS:
            raise EqualLoudnessContourError(f"preset: must be one of {', '.join(LOW_VOLUME_2003_PRESETS)}",
                                            'unknown_preset')
        values.update(LOW_VOLUME_2003_PRESETS[preset])
        del values['description']
    values.update({name: value for name, value in given.items() if value is not None})
    if 'listening_spl_db' not in values:
        raise EqualLoudnessContourError('listening_spl_db: is required without a preset', 'missing_field')
    if values['allow_positive_bass_boost'] is not False:
        raise EqualLoudnessContourError('allow_positive_bass_boost: must be false, this engine only cuts',
                                        'unsafe_request')
    f3 = values['sub_f3_hz']
    if f3 is not None and not (_is_finite(f3) and f3 > 0):
        raise EqualLoudnessContourError('sub_f3_hz: must be a finite number above 0 Hz')
    limit_low, limit_high, unit = LIMITS['limiter_dbfs']
    return {
        'listening_spl_db': _level_2003(values['listening_spl_db'], 'listening_spl_db'),
        'reference_spl_db': _level_2003(values['reference_spl_db'], 'reference_spl_db'),
        'compensation_strength': _bounded(values['compensation_strength'], 'compensation_strength', 0.0, 1.0),
        'max_cut_db': _bounded(values['max_cut_db'], 'max_cut_db', DEEPEST_CUT_LIMIT_DB, 0.0, ' dB'),
        'shelf_q': _bounded(values['shelf_q'], 'shelf_q', PEAK_Q_LIMITS[0], MAX_SHELF_Q),
        'sub_f3_hz': None if f3 is None else float(f3),
        'limiter_dbfs': _bounded(values['limiter_dbfs'], 'limiter_dbfs', limit_low, limit_high, f' {unit}'),
        'allow_positive_bass_boost': False, 'sample_rate_hz': _sample_rate(values['sample_rate_hz'])}


def _low_volume_filters(target, deepest, edge, shelf_q, limit, rate):
    """The fitted filters and the limiter. Together they never cut deeper than ``deepest``."""
    filters = {}
    if deepest < 0:
        points = _grid(edge, TOP_HZ, FIT_POINTS_PER_OCTAVE)
        parts = [('Highshelf', _tidy(edge * (REFERENCE_HZ / edge) ** position, 1), shelf_q)
                 for position in SHELF_POSITIONS]
        parts += [('Peaking', *item) for item in PEAKS]
        gains = _fit_gains(parts, points, [target(freq) for freq in points], rate)
        while True:
            filters = {name: _filter('Biquad', type=kind, freq=freq, q=q, gain=_tidy(gain, 2))
                       for name, (kind, freq, q), gain in zip(FILTER_NAMES, parts, gains) if _tidy(gain, 2) < 0}
            lowest = min(_response(filters, rate, freq) for freq in _grid(CHECK_LOW_HZ, TOP_HZ))
            if lowest >= deepest:
                break
            gains = [gain * 0.999 * deepest / lowest for gain in gains]
    filters['output_limiter'] = _filter('Limiter', clip_limit=limit, soft_clip=False)
    return assert_cut_only(filters, rate)


def _require_clean_lint(config):
    from garage_audio.dsp_linter import lint_dsp_config
    found = lint_dsp_config(config)
    _require(found['verdict'] == 'pass' and not found['violations'] and not found['warnings'], 'config',
             'the DSP linter does not accept it')
    return {'verdict': found['verdict'], 'violations': 0, 'warnings': 0}


def low_volume_compensation_2003(listening_spl_db=None, reference_spl_db=None, *, preset=None, compensation_strength=None,
                                 max_cut_db=None, shelf_q=None, sub_f3_hz=None, limiter_dbfs=None,
                                 allow_positive_bass_boost=None, sample_rate_hz=None):
    """Cut-only compensation for quiet listening after ISO 226:2003, as a plain dict.

    * deficit(f) = (Lp(f, listening) - listening) - (Lp(f, reference) - reference)
    * target(f) = compensation_strength * (deficit(f) - its largest value in the band). Its peak is 0 dB. The band goes from
      40 Hz, or from ``sub_f3_hz`` within 20 to 120 Hz, to 12.5 kHz.
    * If the target is deeper than ``max_cut_db``, all of it is scaled so that its deepest cut is ``max_cut_db``.
    * Below the band the target is held at 0 dB: it is never raised for bass that the speaker cannot play. This is no
      high-pass, so a ported speaker needs one of its own.
    * From 2 dB below the reference level on, only the limiter is left.

    ``net_spl_reduction_db`` is the mean cut of the filters from 300 to 4000 Hz, as a positive number, and
    ``perceived_bass_restoration_db`` how far their mean response in the bass is above that in the midrange.

    A value that is not given, or None, is taken from the preset and then from LOW_VOLUME_DEFAULTS. Unsafe or invalid values
    raise EqualLoudnessContourError.
    """
    values = _low_volume_values({
        'listening_spl_db': listening_spl_db, 'reference_spl_db': reference_spl_db,
        'compensation_strength': compensation_strength, 'max_cut_db': max_cut_db, 'shelf_q': shelf_q,
        'sub_f3_hz': sub_f3_hz, 'limiter_dbfs': limiter_dbfs, 'allow_positive_bass_boost': allow_positive_bass_boost,
        'sample_rate_hz': sample_rate_hz}, preset)
    listening, reference, f3 = values['listening_spl_db'], values['reference_spl_db'], values['sub_f3_hz']
    strength, max_cut, rate = values['compensation_strength'], values['max_cut_db'], values['sample_rate_hz']
    low, high = LOW_VOLUME_EDGE_LIMITS_HZ
    edge = LOW_VOLUME_EDGE_HZ if f3 is None else max(low, min(high, f3))
    bypassed = listening >= reference - BYPASS_MARGIN_DB

    # The deficit is linear between the anchors, so its extremes are at one or at the edge.
    deficits = [_deficit_2003(freq, listening, reference) for freq in (edge, *ANCHORS_HZ) if freq >= edge]
    largest = max(deficits)
    required = 0.0 if bypassed else strength * (min(deficits) - largest) + 0.0
    clamped = required < max_cut
    used = 0.0 if bypassed else strength * (max_cut / required if clamped else 1.0)
    deepest = max(required, max_cut)

    def target(freq):
        return 0.0 if freq < edge else min(0.0, used * (_deficit_2003(freq, listening, reference) - largest)) + 0.0

    filters = _low_volume_filters(target, deepest, edge, values['shelf_q'], values['limiter_dbfs'], rate)
    config = camilladsp_config(filters, rate)
    text, lint = camilladsp_yaml(config), _require_clean_lint(config)

    bands = {}
    for name, (start, end) in LOW_VOLUME_BANDS_HZ.items():
        points = _grid(max(start, edge), end)
        bands[name] = {'from_hz': points[0], 'to_hz': end,
                       'deficit_db': _mean([_deficit_2003(freq, listening, reference) for freq in points]),
                       'target_db': _mean([target(freq) for freq in points]),
                       'filters_db': _mean([_response(filters, rate, freq) for freq in points])}
    residual = math.sqrt(_mean([(_response(filters, rate, freq) - target(freq)) ** 2 for freq in _grid(edge, ISO_TOP_HZ)]))
    reduction = -bands['midrange']['filters_db'] + 0.0

    flags = []
    if bypassed:
        flags.append('COMPENSATION_BYPASSED_NEAR_REF')
    elif deepest < 0:
        flags.append('QUIET_LISTENING_COMPENSATION_ACTIVE')
    if clamped:
        flags.append('DEEP_NIGHT_CUT_CLAMPED')
    if f3 is not None:
        flags.append('SUB_ROLLOFF_PROTECTED')
    flags.append('SAFE_CUT_ONLY_VERIFIED')          # assert_cut_only and the linter have passed

    notes = []
    if deepest < 0:
        notes.append(f'Turn the volume up by {reduction:.1f} dB to get the midrange back to the listening level, and turn it '
                     'down again before you take the filters out.')
    if clamped:
        notes.append(f'Without the limit the deepest cut would be {required:.1f} dB. The compensation is weaker than asked '
                     'for.')
    if f3 is not None:
        notes.append(f'Below {edge:g} Hz the target is held at 0 dB. This is no high-pass: a ported speaker needs one of '
                     'its own.')
        if edge != f3:
            notes.append(f'sub_f3_hz is outside of {low:g} to {high:g} Hz, so the band begins at {edge:g} Hz.')
    if max_cut < DEEP_CUT_NOTE_DB:
        notes.append(f'A max_cut_db below {DEEP_CUT_NOTE_DB:g} dB costs a lot of level and raises the noise floor.')
    if max(listening, reference) > ISO_LOUD_PHON:
        notes.append('Above 80 phon ISO 226 ends at 4 kHz, and above 90 phon altogether. The formula is used beyond.')
    notes.append('Set the device names and check with camilladsp --check before use.')
    return {
        'schema_version': SCHEMA_VERSION, 'kind': LOW_VOLUME_KIND, 'ok': True, 'standard': 'ISO 226:2003', 'preset': preset,
        **_plain({
            'inputs': values, 'bypassed': bypassed, 'flags': flags, 'low_edge_hz': edge, 'effective_strength': used,
            'required_deepest_cut_db': required, 'deepest_target_cut_db': deepest, 'bands': bands,
            'curve': [{'freq_hz': freq, 'listening_contour_db': _spl_2003(freq, listening),
                       'reference_contour_db': _spl_2003(freq, reference),
                       'deficit_db': _deficit_2003(freq, listening, reference), 'target_db': target(freq),
                       'filters_db': _response(filters, rate, freq)} for freq in ANCHORS_HZ],
            'residual_rms_db': residual, 'perceived_bass_restoration_db': bands['bass']['filters_db'] + reduction,
            'net_spl_reduction_db': reduction, 'filters': filters, 'lint': lint}),
        'notes': notes, 'camilladsp_config': config, 'camilladsp_yaml': text, 'safety_note': SAFETY_NOTE}


def list_low_volume_2003_presets():
    """Every preset of the low-volume mode with its name, description and values."""
    return [{'name': name, **values} for name, values in LOW_VOLUME_2003_PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise EqualLoudnessContourError(f'arguments: {message}', 'invalid_arguments')


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.equal_loudness_contour_engine', allow_abbrev=False,
                     description='Cut-only loudness compensation after ISO 226:2023, with a low-volume mode after '
                                 'ISO 226:2003. Read-only.',
                     epilog='Exit status: 0 for pass or warn, 1 for fail, 2 for invalid values.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join((*PRESETS, *LOW_VOLUME_2003_PRESETS)))
    parser.add_argument('--mode', choices=MODES, help='iso226-2003 is the low-volume mode. Its presets and options select it')
    for name, text in (
            ('listening-spl-db', 'level at the seat, 45 to 90'),
            ('reference-spl-db', 'level of the calibration, 75 to 90 (default 82)'),
            ('port-tuning-hz', 'tuning of a ported speaker'),
            ('subsonic-hpf-hz', 'high-pass that the speaker has or shall get'),
            ('low-edge-hz', 'lowest frequency that is compensated, 20 to 80'),
            ('limiter-dbfs', 'limiter, -12 to -0.1 (default -1)'),
            ('program-peak-dbfs', 'peaks at the reference level (default -6)')):
        parser.add_argument(f'--{name}', type=float, metavar='NUMBER', help=text)
    low_volume = parser.add_argument_group('low-volume mode, ISO 226:2003', 'Levels are above 20 and up to 115 here.')
    for name, text in (
            ('compensation-strength', '0 to 1 (default 0.7)'), ('max-cut-db', 'deepest cut, -18 to 0 (default -9)'),
            ('shelf-q', '0.1 to 0.7071 (default 0.5)'), ('sub-f3-hz', 'lowest frequency that the speaker plays')):
        low_volume.add_argument(f'--{name}', type=float, metavar='NUMBER', help=text)
    low_volume.add_argument('--allow-positive-bass-boost', action='store_true', default=None, help='always refused')
    parser.add_argument('--sample-rate-hz', type=int, metavar='NUMBER', help=', '.join(map(str, SAMPLE_RATES)))
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--ladder', action='store_true', help='all presets in one table')
    actions.add_argument('--yaml', action='store_true', help='only the CamillaDSP configuration')
    actions.add_argument('--emit-yaml', dest='yaml', action='store_true', help='the same as --yaml')
    actions.add_argument('--list-presets', action='store_true', help='the presets')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _report_text(report):
    error, room = report.restoration_error, report.headroom
    lines = [f"Equal-loudness compensation: {report.verdict.upper()}",
             f"  Listening {report.inputs['listening_spl_db']:g} dB, reference {report.inputs['reference_spl_db']:g} dB, "
             f'from {report.low_edge_hz:g} Hz',
             f'  Midrange cut {report.midrange_cut_db:.2f} dB, volume {room.required_volume_db:+.1f} dB, '
             f'headroom left {room.headroom_remaining_db:.1f} dB',
             f'  Fit error RMS {error.overall_rms_db:.2f} dB (bass {error.bass_rms_db:.2f}, mid {error.mid_rms_db:.2f}, '
             f'treble {error.treble_rms_db:.2f})',
             *(f'  [{item.verdict.upper()}] {item.check}: {item.message}' for item in report.findings),
             '      Hz  needed dB  target dB  filters dB']
    lines += [f'{point.freq_hz:8g}{_tidy(point.differential_db, 1):11.1f}{_tidy(point.target_db, 1):11.1f}'
              f'{_tidy(point.realized_db, 1):12.1f}' for point in report.points]
    lines += [f'Not judged: {text}' for text in report.not_judged] + [f'Note: {text}' for text in report.notes]
    return '\n'.join([*lines, SAFETY_NOTE])


def _filter_lines(filters):
    lines = []
    for name, entry in filters.items():
        values = entry['parameters']
        detail = (f"{values['clip_limit']:g} dBFS" if entry['type'] == 'Limiter' else
                  f"{values['type']} {values['freq']:g} Hz" + (
                      f", Q {values['q']:g}, {values['gain']:.2f} dB" if 'gain' in values else ''))
        lines.append(f'  {name:<18} {detail}')
    return lines


def _ladder_text(report):
    lines = [f'Volume ladder: {report.verdict.upper()}, reference {report.reference_spl_db:g} dB',
             'Step         dB SPL  mid cut  fit RMS  volume  headroom  verdict']
    lines += [f'{step.label:<11}{step.listening_spl_db:8g}{step.midrange_cut_db:9.2f}{step.fit_error_rms_db:9.2f}'
              f'{_tidy(step.required_volume_db, 1):8.1f}{step.headroom_remaining_db:10.1f}  {step.verdict.upper()}'
              for step in report.steps]
    for step in report.steps:
        lines.append(f'{step.label}:')
        lines += _filter_lines(step.filters)
    return '\n'.join([*lines, SAFETY_NOTE])


def _low_volume_text(report):
    values = report['inputs']
    lines = ['Low-volume compensation, ISO 226:2003: ' + ('BYPASSED' if report['bypassed'] else 'CUT-ONLY'),
             f"  Listening {values['listening_spl_db']:g} dB, reference {values['reference_spl_db']:g} dB, "
             f"strength {values['compensation_strength']:g}, max cut {values['max_cut_db']:g} dB",
             f"  Net SPL reduction {report['net_spl_reduction_db']:.2f} dB, perceived bass restoration "
             f"{report['perceived_bass_restoration_db']:.2f} dB, residual RMS {report['residual_rms_db']:.2f} dB",
             f"  Flags: {', '.join(report['flags'])}",
             'Band            Hz         deficit dB  target dB  filters dB']
    for name, band in report['bands'].items():
        span = f"{band['from_hz']:g}-{band['to_hz']:g}"
        lines.append(f"{name:<11}{span:<14}{band['deficit_db']:12.2f}{band['target_db']:11.2f}{band['filters_db']:12.2f}")
    lines += ['Filters:', *_filter_lines(report['filters'])]
    return '\n'.join([*lines, *(f'Note: {text}' for text in report['notes']), SAFETY_NOTE])


def _list_presets_text(presets, low_volume):
    """The presets of one mode. The other ones go to stderr, so that stdout keeps one line for each preset."""
    first = [f"{item['name']:<12}{item['listening_spl_db']:4g} dB  {item['description']}" for item in presets]
    second = [f"{item['name']:<37}{item['listening_spl_db']:3g} dB  {item['description']}" for item in low_volume]
    if not presets:
        return '\n'.join(second)
    if low_volume:
        print('\n'.join(['Low-volume mode, ISO 226:2003:', *second]), file=sys.stderr)
    return '\n'.join(first)


LOW_VOLUME_ONLY = ('compensation_strength', 'max_cut_db', 'shelf_q', 'sub_f3_hz', 'allow_positive_bass_boost')
FULL_RANGE_ONLY = ('port_tuning_hz', 'subsonic_hpf_hz', 'low_edge_hz', 'program_peak_dbfs')


def _is_low_volume(mode, values, ladder):
    """Whether the options are for the low-volume mode. Options of both modes together are refused, never ignored."""
    preset = values.get('preset')
    if preset is not None and preset not in PRESETS and preset not in LOW_VOLUME_2003_PRESETS:
        raise EqualLoudnessContourError(f"preset: must be one of {', '.join((*PRESETS, *LOW_VOLUME_2003_PRESETS))}",
                                        'unknown_preset')
    new = [f'--preset {preset}'] if preset in LOW_VOLUME_2003_PRESETS else []
    new += [f"--{name.replace('_', '-')}" for name in LOW_VOLUME_ONLY if name in values]
    old = [f'--preset {preset}'] if preset in PRESETS else []
    old += ['--ladder'] * ladder + [f"--{name.replace('_', '-')}" for name in FULL_RANGE_ONLY if name in values]
    chosen = mode or (MODES[1] if new else MODES[0])
    wrong = old if chosen == MODES[1] else new
    if wrong:
        raise EqualLoudnessContourError(f"arguments: {', '.join(wrong)} cannot be used in the mode {chosen}",
                                        'invalid_arguments')
    return chosen == MODES[1]


def _execute(options):
    """(text, exit status) of the parsed options."""
    as_json, mode = options.pop('json'), options.pop('mode')
    actions = {name: options.pop(name) for name in ('ladder', 'yaml', 'list_presets')}
    values = {name: value for name, value in options.items() if value is not None}
    if actions['list_presets']:
        if values:
            raise EqualLoudnessContourError('arguments: --list-presets takes no other values', 'invalid_arguments')
        presets = [] if mode == MODES[1] else list_presets()
        low_volume = [] if mode == MODES[0] else list_low_volume_2003_presets()
        if as_json:
            return json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'ok': True,
                               'presets': presets, 'low_volume_2003_presets': low_volume}, indent=2), 0
        return _list_presets_text(presets, low_volume), 0
    if _is_low_volume(mode, values, actions['ladder']):
        report = low_volume_compensation_2003(**values)
        if as_json:
            return json.dumps(report, indent=2, allow_nan=False), 0
        return report['camilladsp_yaml'].rstrip('\n') if actions['yaml'] else _low_volume_text(report), 0
    report = volume_ladder(**values) if actions['ladder'] else analyze(**values)
    if as_json:
        text = json.dumps(report.to_dict(), indent=2, allow_nan=False)
    elif actions['yaml']:
        text = report.camilladsp_yaml.rstrip('\n')
    else:
        text = _ladder_text(report) if actions['ladder'] else _report_text(report)
    return text, 0 if report.ok else 1


def main(argv=None):
    """Run the command. 0 is pass or warn, 1 fail, 2 invalid values.

    A refusal is one line on stderr, or with ``--json`` an object on stdout.
    """
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        text, status = _execute(vars(_parser().parse_args(argv)))
    except EqualLoudnessContourError as error:
        if '--json' in argv:
            print(json.dumps(error_payload(error), indent=2))
        else:
            print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
