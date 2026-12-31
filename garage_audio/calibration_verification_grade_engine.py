"""Closed-loop calibration verification: before/after grading and a rollback for a regression (stdlib only).

``verify_calibration(...)`` takes four aligned curves (frequencies, before, after, target) and the cut-only filters that
were applied between the two measurements. It returns a plain JSON dict with the error against the target, a score, a
grade, findings, one recommended action and a checked CamillaDSP configuration. ``verify_preset`` does it for a preset.

Metrics, over the points of the full band and of each band ([20, 80), [80, 250), [250, 2000), [2000, 20000] Hz):

* RMS error = sqrt(mean((curve - target)^2)). Every point counts the same, so use log-spaced points.
* rms_improvement_db = before_rms_db - after_rms_db. Peak excess = max(0, highest curve - target).
* The levels are not aligned here: a level offset between the curves counts as an error.

Score = 100 - 10 * after_rms_db + 2 * improvement (held to -5..+5 dB), held to 0..100 and rounded to 0.1.
Grades: A from 90, B from 75, C from 60, else D. A regression is FAIL_REGRESS, with a score of at most 40.

Action, the first that applies: ROLLBACK_IMMEDIATELY (regression), RE_MEASURE_MIC_SHIFT (mic shift suspected),
ACCEPT_WITH_NOTES (any other finding, or grade C or D), ACCEPT_CALIBRATION.

Every invalid or unsafe value raises ``CalibrationVerificationError``, a ``ValueError``. Read-only and deterministic:
nothing here plays sound, opens a device, writes a file or applies a setting.
"""
import argparse
import copy
import json
import math
import os
import re
import sys

from .dsp_linter import lint_dsp_config
from .ops_mcp.room import to_yaml
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
KIND = 'calibration_verification_grade'
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
FREQUENCY_HZ, LEVEL_DB = (20.0, 20000.0), (-200.0, 200.0)
CUT_DB, Q, SHELF_Q_MAX, LIMITER_DBFS = (-40.0, 0.0), (0.1, 30.0), 0.7071, (-12.0, -0.1)
MIN_POINTS, MAX_POINTS, MAX_FILTERS, MAX_NAME = 5, 20000, 48, 64
MAX_INPUT_BYTES = 4 * 1024 * 1024

# (name, low, high): low belongs to the band, high does not, except for the last band.
BANDS = (('sub_bass', 20.0, 80.0), ('midbass', 80.0, 250.0), ('midrange', 250.0, 2000.0), ('treble', 2000.0, 20000.0))
GRADES = (('A', 90.0), ('B', 75.0), ('C', 60.0), ('D', 0.0))
POINTS_PER_RMS_DB, POINTS_PER_IMPROVEMENT_DB, MAX_IMPROVEMENT_DB, REGRESSION_SCORE_MAX = 10.0, 2.0, 5.0, 40.0
REGRESSION_DB, BOOST_DB, DIP_TARGET_DB, DIP_CHANGE_DB = 0.5, 1.5, -4.0, -3.5
MIC_SHIFT_FROM_HZ, MIC_SHIFT_DB, MIC_SHIFT_FILTER_HZ, HEADROOM_COST_DB = 4000.0, 3.0, 2000.0, 12.0
TOLERANCE = 1e-9                            # so that 2.2 - 0.7 is not above 1.5

FILTER_TYPES = {'peaking': 'Peaking', 'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
FILTER_FIELDS = ('name', 'freq_hz', 'gain_db', 'q', 'filter_type')
CURVES = ('before_db', 'after_db', 'target_db')
FIELDS = ('frequencies_hz', *CURVES, 'applied_filters', 'sample_rate', 'limiter_dbfs', 'allow_positive_eq_filters')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Set the device names, check the configuration '
               'with camilladsp --check and turn the volume down before you load it.')


def _cut(name, freq_hz, gain_db, q, filter_type='Peaking'):
    return {'name': name, 'freq_hz': freq_hz, 'gain_db': gain_db, 'q': q, 'filter_type': filter_type}


_GRID = (25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 400.0, 630.0, 1000.0, 1600.0, 2500.0,
         4000.0, 6300.0, 10000.0, 16000.0)
_TARGET = (80.0, 80.0, 80.0, 80.0, 79.5, 79.0, 78.0, 77.0, 76.0, 75.5, 75.0, 75.0, 75.0, 75.0, 75.0, 74.5, 74.0, 73.0,
           72.0, 70.0)
_BEFORE = (81.0, 83.0, 88.0, 90.5, 86.0, 81.5, 80.0, 82.5, 80.0, 77.0, 76.0, 75.5, 74.5, 75.5, 75.0, 75.0, 74.5, 72.5,
           71.5, 69.0)
_GARAGE_CUTS = (_cut('slab_mode_48', 48.0, -9.0, 2.0), _cut('door_mode_130', 130.0, -4.5, 3.0))


def _preset(description, after, filters, before=_BEFORE, **options):
    return {'description': description, 'frequencies_hz': _GRID, 'before_db': before, 'after_db': after,
            'target_db': _TARGET, 'applied_filters': filters, **options}


_CLEAN_AFTER = (80.5, 81.0, 80.5, 80.8, 80.0, 79.5, 78.5, 77.8, 77.0, 76.0, 75.5, 75.5, 74.5, 75.5, 75.0, 75.0, 74.5,
                72.5, 71.5, 69.0)
# Synthetic examples, not measurements of a real garage.
PRESETS = {
    'clean_grade_a_garage_calibration': _preset(
        'slab and door modes cut, the second sweep is on target', _CLEAN_AFTER, _GARAGE_CUTS),
    'overcut_regression_rollback': _preset(
        'a mild room, cut far too deep and wide: worse than before',
        (74.0, 72.0, 70.0, 69.0, 69.5, 71.0, 71.5, 70.0, 69.0, 71.0, 73.0, 74.5, 74.0, 75.0, 74.5, 74.5, 74.0, 72.5, 71.5,
         69.0),
        (_cut('overcut_low_shelf', 90.0, -8.0, 0.7, 'LowShelf'), _cut('overcut_135', 135.0, -7.0, 0.8)),
        before=(80.5, 81.0, 82.5, 83.0, 81.0, 80.0, 79.0, 79.5, 77.5, 76.0, 75.5, 75.5, 74.5, 75.5, 75.0, 75.0, 74.5,
                72.5, 71.5, 69.0)),
    'mic_shifted_during_verification': _preset(
        'the bass is fixed, but the treble moved and no filter explains it',
        (*_CLEAN_AFTER[:16], 72.0, 68.8, 66.5, 63.0), _GARAGE_CUTS),
    'unexpected_boost_mismatch': _preset(
        'better overall, but 250 to 630 Hz got louder although every filter cuts',
        (*_CLEAN_AFTER[:10], 78.2, 78.5, 77.0, *_CLEAN_AFTER[13:]), _GARAGE_CUTS),
    'unsafe_positive_eq_filter': _preset(
        'refused: a filter that boosts a null by 6 dB', _CLEAN_AFTER, (*_GARAGE_CUTS, _cut('fill_null', 80.0, 6.0, 2.0))),
    'unsafe_shelf_q_high': _preset(
        'refused: a shelf with a Q of 1.4, which overshoots into a boost', _CLEAN_AFTER,
        (_cut('resonant_shelf', 100.0, -6.0, 1.4, 'LowShelf'),)),
}


class CalibrationVerificationError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a CalibrationVerificationError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits, unit, code='out_of_range'):
    """A finite float within the limits; a bool, NaN, an infinity or a text is no number."""
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        finite = False
    if not finite:
        raise CalibrationVerificationError(f'{name}: must be a finite number', 'not_a_number')
    low, high = limits
    if not low <= value <= high:
        raise CalibrationVerificationError(f'{name}: must be from {low:g} to {high:g} {unit}'.rstrip(), code)
    return float(value) + 0.0               # no -0.0


def _sample_rate(value):
    if type(value) not in (int, float) or value not in SAMPLE_RATES_HZ:
        raise CalibrationVerificationError(
            f"sample_rate: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}", 'invalid_sample_rate')
    return int(value)


def _frequency(value, name, rate):
    found = _number(value, name, FREQUENCY_HZ, 'Hz', 'frequency_out_of_range')
    if found >= rate / 2:                   # cannot happen with the rates of today; it is a rule of its own
        raise CalibrationVerificationError(f'{name}: must be below half the sample rate', 'frequency_out_of_range')
    return found


def _list(value, name, most):
    if type(value) not in (list, tuple):
        raise CalibrationVerificationError(f'{name}: must be a list', 'invalid_type')
    if len(value) > most:
        raise CalibrationVerificationError(f'{name}: must have at most {most} entries', 'too_many_entries')
    return value


def _frequencies(values, rate):
    values = _list(values, 'frequencies_hz', MAX_POINTS)
    if len(values) < MIN_POINTS:
        raise CalibrationVerificationError(f'frequencies_hz: needs at least {MIN_POINTS} points', 'too_few_points')
    found = [_frequency(value, f'frequencies_hz[{index}]', rate) for index, value in enumerate(values)]
    if any(high <= low for low, high in zip(found, found[1:])):
        raise CalibrationVerificationError('frequencies_hz: must be strictly increasing', 'not_increasing')
    return found


def _curve(values, name, count):
    values = _list(values, name, MAX_POINTS)
    if len(values) != count:
        raise CalibrationVerificationError(
            f'{name}: has {len(values)} points and frequencies_hz has {count}', 'length_mismatch')
    return [_number(value, f'{name}[{index}]', LEVEL_DB, 'dB') for index, value in enumerate(values)]


def _filter(value, label, rate):
    if type(value) is not dict or set(value) != set(FILTER_FIELDS):
        raise CalibrationVerificationError(
            f"{label}: must be an object with exactly {', '.join(FILTER_FIELDS)}", 'malformed_filter')
    name, kind = value['name'], value['filter_type']
    if type(name) is not str or not name.strip() or len(name) > MAX_NAME or not name.isprintable():
        raise CalibrationVerificationError(
            f'{label}.name: must be printable text of 1 to {MAX_NAME} characters', 'malformed_filter')
    if type(kind) is not str or kind.lower() not in FILTER_TYPES:
        raise CalibrationVerificationError(
            f'{label}.filter_type: must be Peaking, LowShelf or HighShelf', 'malformed_filter')
    gain = _number(value['gain_db'], f'{label}.gain_db', (-math.inf, math.inf), 'dB')
    if gain > 0:
        raise CalibrationVerificationError(
            f'{label}.gain_db: {gain:+g} dB is a boost; only cuts (0 dB or less) are allowed', 'positive_gain')
    gain = _number(gain, f'{label}.gain_db', CUT_DB, 'dB')
    width = _number(value['q'], f'{label}.q', Q, '')
    if kind.lower() != 'peaking' and width > SHELF_Q_MAX:
        raise CalibrationVerificationError(
            f'{label}.q: a shelf with a Q above {SHELF_Q_MAX} overshoots into a boost', 'shelf_q_too_high')
    return {'name': name, 'freq_hz': _frequency(value['freq_hz'], f'{label}.freq_hz', rate), 'gain_db': gain,
            'q': width, 'filter_type': FILTER_TYPES[kind.lower()]}


def _filters(values, rate):
    found = [_filter(value, f'applied_filters[{index}]', rate)
             for index, value in enumerate(_list(values, 'applied_filters', MAX_FILTERS))]
    if len({item['name'] for item in found}) != len(found):
        raise CalibrationVerificationError('applied_filters: every name must be different', 'malformed_filter')
    return found


# ---- metrics -------------------------------------------------------------------------------------
def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


def rms_error_db(curve, target):
    """The RMS of curve - target over all points, in dB. Both are lists of numbers of the same length."""
    if not curve or len(curve) != len(target):
        raise CalibrationVerificationError('curve: must have as many points as target, at least one', 'length_mismatch')
    return math.sqrt(math.fsum((level - goal) ** 2 for level, goal in zip(curve, target)) / len(curve))


def peak_excess_db(curve, target):
    """How far the curve gets above the target at its worst point, in dB; 0 if it never does."""
    if not curve or len(curve) != len(target):
        raise CalibrationVerificationError('curve: must have as many points as target, at least one', 'length_mismatch')
    return max(0.0, *(level - goal for level, goal in zip(curve, target)))


def _metrics(before, after, target):
    if not target:
        return dict.fromkeys(('before_rms_db', 'after_rms_db', 'rms_improvement_db', 'before_peak_excess_db',
                              'after_peak_excess_db'))
    first, second = rms_error_db(before, target), rms_error_db(after, target)
    return {'before_rms_db': first, 'after_rms_db': second, 'rms_improvement_db': first - second,
            'before_peak_excess_db': peak_excess_db(before, target),
            'after_peak_excess_db': peak_excess_db(after, target)}


def band_of(freq_hz):
    """The name of the band a frequency from 20 to 20000 Hz belongs to."""
    freq_hz = _number(freq_hz, 'freq_hz', FREQUENCY_HZ, 'Hz', 'frequency_out_of_range')
    return next((name for name, _, high in BANDS if freq_hz < high), BANDS[-1][0])


def score_calibration(after_rms_db, rms_improvement_db):
    """The score from 0 to 100, before the cap of a regression."""
    after = _number(after_rms_db, 'after_rms_db', (0.0, 400.0), 'dB')
    gained = _number(rms_improvement_db, 'rms_improvement_db', (-400.0, 400.0), 'dB')
    gained = max(-MAX_IMPROVEMENT_DB, min(MAX_IMPROVEMENT_DB, gained))
    return _tidy(max(0.0, min(100.0, 100 - POINTS_PER_RMS_DB * after + POINTS_PER_IMPROVEMENT_DB * gained)), 1)


def grade_for_score(score):
    """A, B, C or D for a score from 0 to 100."""
    score = _number(score, 'score', (0.0, 100.0), '')
    return next(grade for grade, lowest in GRADES if score >= lowest)


# ---- findings ------------------------------------------------------------------------------------
def _finding(code, severity, message, **values):
    return {'code': code, 'severity': severity, 'message': message, **values}


def _worst_point(points, frequencies, values, pick):
    index = pick(points, key=lambda item: values[item])
    return {'worst_freq_hz': frequencies[index], 'worst_db': _tidy(values[index]),
            'affected_freq_hz': [frequencies[item] for item in points]}


def _find(frequencies, before, after, target, filters, full, cost):
    change = [new - old for new, old in zip(after, before)]
    error = [level - goal for level, goal in zip(after, target)]
    points, found = range(len(frequencies)), []

    if -full['rms_improvement_db'] > REGRESSION_DB + TOLERANCE:
        found.append(_finding(
            'CALIBRATION_REGRESSION_ROLLBACK', 'critical',
            f"The RMS error rose from {full['before_rms_db']:.2f} to {full['after_rms_db']:.2f} dB. The filters made the "
            'match worse: go back to the baseline.'))

    high = [index for index in points if frequencies[index] >= MIC_SHIFT_FROM_HZ]
    sizes = [abs(change[index]) for index in high]
    # The largest value is never below the mean, so it decides alone.
    if high and max(sizes) > MIC_SHIFT_DB + TOLERANCE \
            and not any(item['freq_hz'] >= MIC_SHIFT_FILTER_HZ for item in filters):
        mean = math.fsum(sizes) / len(sizes)
        found.append(_finding(
            'MIC_SHIFT_SUSPECTED', 'warning',
            f'From {MIC_SHIFT_FROM_HZ:g} Hz up the level moved by {mean:.2f} dB on average and {max(sizes):.2f} dB at '
            f'most, and no filter is at {MIC_SHIFT_FILTER_HZ:g} Hz or above. Check the position and angle of the '
            'microphone and measure again.', mean_abs_shift_db=_tidy(mean), max_abs_shift_db=_tidy(max(sizes))))

    louder = [index for index in points if change[index] > BOOST_DB + TOLERANCE]
    if louder:
        worst = _worst_point(louder, frequencies, change, max)
        found.append(_finding(
            'UNEXPECTED_BOOST_DETECTED', 'warning',
            f"The level rose by {worst['worst_db']:.2f} dB at {worst['worst_freq_hz']:g} Hz although every filter only "
            'cuts. Check the volume, the sweep level, the position and other active EQ.', **worst))

    dips = [index for index in points
            if error[index] <= DIP_TARGET_DB + TOLERANCE and change[index] <= DIP_CHANGE_DB + TOLERANCE]
    if dips:
        worst = _worst_point(dips, frequencies, error, min)
        found.append(_finding(
            'NEW_DEEP_DIP_INTRODUCED', 'warning',
            f"At {worst['worst_freq_hz']:g} Hz the level is now {-worst['worst_db']:.2f} dB below the target. "
            'Make cuts that reach there smaller or narrower, or check the measurement; do not fill the dip with a '
            'boost.', **worst))

    if cost > HEADROOM_COST_DB + TOLERANCE:
        found.append(_finding(
            'HEADROOM_COST_EXCESSIVE', 'warning',
            f'The calibration costs {cost:.2f} dB of level on average, more than {HEADROOM_COST_DB:g} dB. Turning up the '
            'amplifier to make up for it heats the drivers: use fewer or smaller cuts.'))
    return found


def _decide(codes, grade):
    if 'CALIBRATION_REGRESSION_ROLLBACK' in codes:
        return 'ROLLBACK_IMMEDIATELY'
    if 'MIC_SHIFT_SUSPECTED' in codes:
        return 'RE_MEASURE_MIC_SHIFT'
    return 'ACCEPT_WITH_NOTES' if codes or grade in ('C', 'D') else 'ACCEPT_CALIBRATION'


def _notes(bands, filters, grade, action):
    found = [f"{name}: the RMS error rose by {-item['rms_improvement_db']:.2f} dB in this band."
             for name, item in bands.items()
             if item['points'] and -item['rms_improvement_db'] > REGRESSION_DB + TOLERANCE]
    if grade in ('C', 'D'):
        found.append(f'Grade {grade}: the result is still far from the target.')
    if not filters:
        found.append('No filter was given, so any change between the two sweeps has another cause.')
    if action == 'ROLLBACK_IMMEDIATELY':
        found.append('The rollback has no EQ at all, so it can play louder than the calibration it replaces.')
    if action == 'RE_MEASURE_MIC_SHIFT':
        found.append('The configuration is provisional: the grade holds only after a new measurement.')
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(filters, sample_rate=48000, limiter_dbfs=-1.0, rollback=False):
    """A stereo configuration with the cuts and a limiter as the last filter, as a dict.

    With ``rollback`` the cuts are checked but left out, and a Gain of 0 dB takes their place.
    """
    rate = _sample_rate(sample_rate)
    ceiling = _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'dBFS', 'limiter_out_of_range')
    items = _filters(filters, rate)
    chain = {}
    if rollback:
        chain['rollback_unity'] = {'type': 'Gain', 'parameters': {'gain': 0.0, 'scale': 'dB'}}
    else:
        for number, item in enumerate(items, 1):
            # The number keeps the names different, the prefix keeps them from being a YAML keyword.
            name = f"eq_{number:02d}_{re.sub(r'[^A-Za-z0-9_]', '_', item['name'])}"
            chain[name] = {'type': 'Biquad', 'parameters': {
                'type': item['filter_type'], 'freq': _tidy(item['freq_hz'], 3), 'gain': _tidy(item['gain_db'], 2),
                'q': _tidy(item['q'])}}
    # Rounded down, so never louder than asked for.
    chain['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': math.floor(round(ceiling * 100, 6)) / 100, 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': rate, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': chain,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(chain)}]}


def lint_config(config):
    """The verdict, violations and warnings of the DSP linter. Raises if there is anything but a clean pass."""
    report = lint_dsp_config(config)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise CalibrationVerificationError('camilladsp_config: does not pass the DSP linter', 'lint_failed')
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


# ---- verification --------------------------------------------------------------------------------
def verify_calibration(frequencies_hz, before_db, after_db, target_db, applied_filters, *, sample_rate=48000,
                       limiter_dbfs=-1.0, allow_positive_eq_filters=False):
    """Grade a calibration and return the report as a plain JSON dict.

    Each filter is {'name', 'freq_hz', 'gain_db', 'q', 'filter_type'} with the type Peaking, LowShelf or HighShelf.
    Raises CalibrationVerificationError for anything that is invalid or unsafe.
    """
    if allow_positive_eq_filters is not False:
        raise CalibrationVerificationError(
            'allow_positive_eq_filters: must be false; this engine never allows a boost', 'positive_eq_not_allowed')
    rate = _sample_rate(sample_rate)
    ceiling = _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'dBFS', 'limiter_out_of_range')
    frequencies = _frequencies(frequencies_hz, rate)
    before, after, target = (_curve(values, name, len(frequencies))
                             for name, values in zip(CURVES, (before_db, after_db, target_db)))
    filters = _filters(applied_filters, rate)

    full, bands, places = _metrics(before, after, target), {}, [band_of(freq) for freq in frequencies]
    for name, low, high in BANDS:
        inside = [index for index, place in enumerate(places) if place == name]
        bands[name] = {'low_hz': low, 'high_hz': high, 'points': len(inside),
                       **_metrics(*([curve[index] for index in inside] for curve in (before, after, target)))}
    cost = math.fsum(max(0.0, old - new) for old, new in zip(before, after)) / len(frequencies)
    findings = _find(frequencies, before, after, target, filters, full, cost)
    codes = [item['code'] for item in findings]
    score = score_calibration(full['after_rms_db'], full['rms_improvement_db'])
    if 'CALIBRATION_REGRESSION_ROLLBACK' in codes:
        score, grade = min(score, REGRESSION_SCORE_MAX), 'FAIL_REGRESS'
    else:
        grade = grade_for_score(score)
    action = _decide(codes, grade)
    rollback = action == 'ROLLBACK_IMMEDIATELY'
    config = build_camilladsp_config(filters, rate, ceiling, rollback)
    lint = lint_config(config)
    text = (f'# {action}, grade {grade}. Not applied: set the device names and check it first.\n'
            + to_yaml(config).rstrip('\n') + '\n')

    def plain(metrics):
        return {key: _tidy(value) if type(value) is float else value for key, value in metrics.items()}

    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'preset': None,
        'grade': grade, 'score': score, 'recommended_action': action,
        'full_band': {'low_hz': frequencies[0], 'high_hz': frequencies[-1], 'points': len(frequencies), **plain(full)},
        'bands': {name: plain(item) for name, item in bands.items()},
        'headroom': {'mean_attenuation_db': _tidy(cost), 'limit_db': HEADROOM_COST_DB,
                     'total_filter_cut_db': _tidy(-math.fsum(item['gain_db'] for item in filters))},
        'findings': findings, 'notes': _notes(bands, filters, grade, action), 'sample_rate': rate,
        'limiter_dbfs': ceiling, 'applied_filters': filters, 'yaml_kind': 'rollback' if rollback else 'verified_filters',
        'camilladsp_config': config, 'camilladsp_yaml': text, 'lint': lint, 'safety_note': SAFETY_NOTE}


def verify_payload(payload):
    """``verify_calibration`` for one object with its arguments, as from a JSON file."""
    if type(payload) is not dict:
        raise CalibrationVerificationError('input: must be a JSON object', 'invalid_type')
    unknown = [key for key in payload if key not in FIELDS]
    if unknown:
        raise CalibrationVerificationError(
            f"input: unknown field {ascii(unknown[0])[:80]}; known are {', '.join(FIELDS)}", 'unknown_field')
    for name in FIELDS[:5]:
        if name not in payload:
            raise CalibrationVerificationError(f'{name}: is required', 'missing_field')
    return verify_calibration(**payload)


def verify_preset(name):
    """The report of a preset. The unsafe presets raise, as they are meant to."""
    if type(name) is not str or name not in PRESETS:
        raise CalibrationVerificationError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    values = copy.deepcopy(PRESETS[name])
    del values['description']
    return {**verify_payload(values), 'preset': name}


def list_presets():
    """The description of every preset by name."""
    return {name: values['description'] for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    def row(name, item):
        if not item['points']:
            return f'  {name:<10} no points'
        return (f"  {name:<10} {item['before_rms_db']:>7.2f} {item['after_rms_db']:>7.2f} "
                f"{item['rms_improvement_db']:>+8.2f} {item['before_peak_excess_db']:>8.2f} "
                f"{item['after_peak_excess_db']:>7.2f}")

    lines = [f"Calibration: {report['grade']}, score {report['score']:.1f}, {report['recommended_action']}"
             + (f" ({report['preset']})" if report['preset'] else ''),
             f"  {'dB':<10} {'RMS bef':>7} {'after':>7} {'better':>8} {'peak bef':>8} {'after':>7}",
             row('full band', report['full_band']), *(row(name, item) for name, item in report['bands'].items()),
             f"  Level cost {report['headroom']['mean_attenuation_db']:.2f} dB on average, all cuts together "
             f"{report['headroom']['total_filter_cut_db']:.2f} dB",
             'Findings:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    if not report['findings']:
        lines.append('  none')
    if report['notes']:
        lines += ['Notes:', *(f'  - {text}' for text in report['notes'])]
    lines.append(f"CamillaDSP: {report['yaml_kind']}, DSP linter {report['lint']['verdict']}; print it with --emit-yaml")
    return '\n'.join([*lines, report['safety_note']])


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.calibration_verification_grade_engine', allow_abbrev=False,
        description='Grade a calibration from the sweeps before and after it. Read-only.',
        epilog='Exit status: 0 for every analysis, also with a regression; 2 for unsafe or invalid input.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--input', metavar='PATH', help='JSON file with ' + ', '.join(FIELDS))
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON, which includes the YAML; wins over --emit-yaml')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    return parser


def main(argv=None):
    """Run the command line. 0 is any analysis, 2 is unsafe or invalid input."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        presets = list_presets()
        _emit(json.dumps(presets, indent=2) if options.json else
              '\n'.join(['Presets:', *(f'  {name:<34} {text}' for name, text in presets.items())]))
        return 0
    try:
        if options.input is not None:
            try:
                payload = read_json_file(options.input, '--input', MAX_INPUT_BYTES)
            except TargetCurveError as error:
                raise CalibrationVerificationError(str(error), error.code) from None
            report = verify_payload(payload)
        else:
            report = verify_preset(options.preset)
    except CalibrationVerificationError as error:
        if options.json:
            _emit(json.dumps({'error': error_payload(error)}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.json:
        _emit(json.dumps(report, indent=2, allow_nan=False))
    else:
        _emit(report['camilladsp_yaml'].rstrip('\n') if options.emit_yaml else _report_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
