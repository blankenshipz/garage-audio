"""SPL exposure, NIOSH/OSHA hearing dose and listening fatigue protection engine for garages (stdlib only).

``analyze(profile)`` judges a whole day, ``budget(profile)`` only its noise dose, ``compare(before, after)`` two days,
and ``dsp_config(profile)`` makes a protective, cut-only CamillaDSP configuration. All take a plain dict, as ``--input``
does, and return plain JSON data. An invalid value raises ``FatigueEngineError``, whose message starts with the name of
the parameter. Bools, NaN, infinities and texts are no numbers.

Dose, with the level L in dBA at the ear. Dose = 100 * duration / T, and the segments of the day add up:

* NIOSH REL: T = 8 h / 2^((L - 85) / 3). Every level counts, without a threshold, which is the cautious choice.
* OSHA PEL: T = 8 h / 2^((L - 90) / 5). Only levels of 90 dBA and more count.
* OSHA action level: T = 8 h / 2^((L - 85) / 5). Only levels of 80 dBA and more count. 100 % here is the same exposure
  as the 50 % dose of 29 CFR 1910.95, a time-weighted average of 85 dBA.
* Music and ambient noise of one segment are added as energy, 10 log10(10^(M / 10) + 10^(A / 10)).

Judgement; the overall verdict is the worst check, and a check without data is skipped:

* NIOSH dose: WARN from 50 %, FAIL from 100 %. OSHA PEL dose: FAIL from 100 %. OSHA action level: WARN from 100 %.
* Level at the ear: WARN above 85 dBA, FAIL above 100 dBA, whatever the duration.
* Bass ratio, dBC - dBA: below 5 dB balanced, 5 to below 10 moderate bass (both PASS), 10 to 15 heavy sub-bass (WARN),
  above 15 dB excessive sub-bass (FAIL).
* Harshness, how far 2 to 5 kHz is above the target slope: below 3 dB PASS, from 3 dB WARN, from 6 dB FAIL. The target
  is a line in dB per octave through the mean of the points at 200 Hz to 10 kHz outside 2 to 5 kHz.
* Crest factor, peak - RMS: from 12 dB dynamic, from 8 dB moderate (both PASS), from 6 dB compressed, from 3 dB heavily
  compressed (both WARN), below 3 dB, which is less than a sine wave, clipped (FAIL).
* Driver heat: WARN for music from 100 dBA, or from 95 dBA with a crest factor below 8 dB.

These fatigue limits are practical values of this engine; only the dose formulas come from a standard. ``fatigue_index``
is a weighted mean of the scores, 0 to 100, for comparisons. It is never judged.

Playback: a music segment above 240 min, or more than 240 min of music in one day, is refused, not judged. Advice on the
remaining music time never takes the day above 240 min of music, nor to a dose limit. The highest safe music level is
one level for all music of the day, with the ambient noise as it is, and also keeps the level at the ear at 100 dBA or
less. A day without music is worked out for 240 min of it, or for the rest of the day, in a quiet garage. The advised
volume change is a cut of the music as it was, by the same dB in every segment, and 0 dB if the day is below the limits.

Hard limits, all inclusive: limiter -12.0 to -0.1 dBFS, EQ gain 0 dB or less, measurement sweep -12.0 dBFS or less,
direct identify -20.0 dBFS or less, bi-amp tweeter high-pass 800 Hz or more, sub delay 0 to 20 ms, playback 240 min or
less. A shelf has a Q of 0.7071 or less: a steeper one boosts next to its corner, even with a negative gain.

Read-only: nothing here opens an audio device, writes a file or applies a setting. Only the ``--input`` file is read.

Command line exit codes: 0 PASS or WARN, 1 FAIL, 2 invalid input. ``--all`` uses the worst verdict and ``compare`` the
one of the second day. ``dsp-config`` gives 0 if the configuration was made. With ``--json`` a refused value is reported
on stdout instead of stderr; wrong usage always is one line on stderr. A closed stdout or stderr changes no exit code.
Ctrl-C gives 130.
"""
import argparse
import copy
from decimal import Decimal
from fractions import Fraction
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
PASS, WARN, FAIL, SKIPPED = 'PASS', 'WARN', 'FAIL', 'SKIPPED'
_RANK = {SKIPPED: 0, PASS: 0, WARN: 1, FAIL: 2}

LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071                        # above 1 / sqrt(2) a cut-only shelf overshoots into a boost
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
MIN_TWEETER_HPF_HZ = 800.0
MAX_SUB_DELAY_MS = 20.0
MAX_PLAYBACK_MIN, MAX_DAY_MIN = 240.0, 1440.0

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'music_spl_dba': (0.0, 140.0, 'dBA'), 'ambient_spl_dba': (0.0, 140.0, 'dBA'), 'level_dba': (0.0, 160.0, 'dBA'),
    'measured_dba': (0.0, 140.0, 'dBA'), 'measured_dbc': (0.0, 160.0, 'dBC'), 'target_dba': (0.0, 100.0, 'dBA'),
    'duration_min': (0.0, MAX_DAY_MIN, 'min'), 'music_duration_min': (0.0, MAX_PLAYBACK_MIN, 'min'),
    'crest_factor_db': (0.0, 60.0, 'dB'), 'peak_dbfs': (-120.0, 6.0, 'dBFS'), 'rms_dbfs': (-140.0, 6.0, 'dBFS'),
    'harshness_excess_db': (-60.0, 60.0, 'dB'), 'target_slope_db_per_oct': (-6.0, 0.0, 'dB/octave'),
    'freq_hz': (10.0, 24000.0, 'Hz'), 'level_db': (-200.0, 200.0, 'dB'),
    'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS'), 'gain_db': (-24.0, MAX_EQ_GAIN_DB, 'dB'),
    'q': (0.1, 10.0, ''), 'shelf_q': (0.1, MAX_SHELF_Q, 'for a shelf'),
    'sweep_dbfs': (-120.0, MAX_SWEEP_DBFS, 'dBFS'),
    'identify_dbfs': (-120.0, MAX_IDENTIFY_DBFS, 'dBFS'), 'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, 10000.0, 'Hz'),
    'sub_delay_ms': (0.0, MAX_SUB_DELAY_MS, 'ms'), 'sub_lpf_hz': (40.0, 200.0, 'Hz'), 'subsonic_hz': (15.0, 35.0, 'Hz')}
MAX_SEGMENTS, MAX_SPECTRUM, MAX_PEQ, MAX_LABEL = 100, 1024, 16, 80
MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 1024 * 1024, 32

NIOSH = (85.0, 3.0, None)                   # criterion level, exchange rate, threshold
OSHA_PEL = (90.0, 5.0, 90.0)
OSHA_AL = (85.0, 5.0, 80.0)
SHIFT_HOURS = 8.0
DOSE_WARN_PCT, DOSE_FAIL_PCT, DOSE_TOLERANCE = 50.0, 100.0, 1e-6
SPL_WARN_DBA, SPL_FAIL_DBA = 85.0, 100.0
BASS_MODERATE_DB, BASS_HEAVY_DB, BASS_EXCESSIVE_DB = 5.0, 10.0, 15.0
MIN_BASS_RATIO_DB = -3.0                    # the curves differ by about -2 dB at most in this direction
HARSH_LOW_HZ, HARSH_HIGH_HZ, REFERENCE_LOW_HZ, REFERENCE_HIGH_HZ = 2000.0, 5000.0, 200.0, 10000.0
HARSH_WARN_DB, HARSH_FAIL_DB = 3.0, 6.0
CREST_DYNAMIC_DB, CREST_MODERATE_DB, CREST_HEAVY_DB, CREST_CLIPPED_DB = 12.0, 8.0, 6.0, 3.0
HEAT_DBA, HEAT_COMPRESSED_DBA = 100.0, 95.0
DEFAULT_TARGET_DBA, DEFAULT_SLOPE = 80.0, -1.0
SCORE_WEIGHTS = {'dose': 0.35, 'spl': 0.2, 'harshness': 0.2, 'bass_ratio': 0.125, 'crest_factor': 0.125}

LAYOUTS = ('stereo', '2.1', 'biamp')
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
PEQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
SAFETY_NOTE = ('Read-only: nothing was changed. Stated values are judged; this is no measurement and no medical '
               'advice. If your ears ring or sound feels dull, stop and rest them.')

# Typical values at the operator, in dBA; a meter at the ear is better.
AMBIENT_PRESETS = {
    'quiet_garage': 45.0, 'fan_hvac': 62.0, 'open_door_street': 60.0, 'shop_vac': 82.0, 'dust_collector': 85.0,
    'drill_press': 86.0, 'air_compressor': 88.0, 'random_orbit_sander': 90.0, 'router': 97.0, 'table_saw': 98.0,
    'miter_saw': 100.0, 'planer': 101.0, 'impact_wrench': 102.0, 'angle_grinder': 104.0}


def _spectrum(*levels):
    freqs = (250, 500, 1000, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000)
    return [{'freq_hz': float(freq), 'level_db': level} for freq, level in zip(freqs, levels, strict=True)]


PRESETS = {
    'morning-workshop-background': {
        'label': 'Quiet background music at the bench', 'segments': [
            {'label': 'bench work', 'duration_min': 180.0, 'music_spl_dba': 68.0, 'ambient_preset': 'fan_hvac'}],
        'measured_dba': 68.0, 'measured_dbc': 74.0, 'crest_factor_db': 14.0,
        'spectrum': _spectrum(70.0, 69.0, 68.0, 67.3, 67.0, 66.7, 66.3, 66.0, 65.7, 65.3, 65.0),
        'dsp': {'layout': 'stereo'}},
    'woodshop-dust-collector-day': {
        'label': 'Woodworking with a dust collector, saw and router', 'segments': [
            {'label': 'dust collector', 'duration_min': 60.0, 'ambient_preset': 'dust_collector'},
            {'label': 'table saw cuts', 'duration_min': 6.0, 'ambient_preset': 'table_saw'},
            {'label': 'router pass', 'duration_min': 3.0, 'ambient_preset': 'router'},
            {'label': 'assembly with music', 'duration_min': 150.0, 'music_spl_dba': 76.0,
             'ambient_preset': 'fan_hvac'}],
        'measured_dba': 76.0, 'measured_dbc': 83.0, 'crest_factor_db': 11.0, 'dsp': {'layout': 'stereo'}},
    'high-spl-garage-party': {
        'label': 'Party with subwoofer', 'segments': [
            {'label': 'warm-up', 'duration_min': 120.0, 'music_spl_dba': 84.0, 'ambient_spl_dba': 70.0},
            {'label': 'peak hour', 'duration_min': 60.0, 'music_spl_dba': 92.0, 'ambient_spl_dba': 74.0}],
        'measured_dba': 92.0, 'measured_dbc': 105.0, 'crest_factor_db': 7.5, 'harshness_excess_db': 2.0,
        'dsp': {'layout': '2.1', 'limiter_dbfs': -3.0, 'sub_delay_ms': 4.0}},
    'harsh-horn-tweeter-fatigue': {
        'label': 'Bi-amped horn speakers with a hot upper midrange', 'segments': [
            {'label': 'listening', 'duration_min': 120.0, 'music_spl_dba': 82.0, 'ambient_preset': 'quiet_garage'}],
        'measured_dba': 82.0, 'measured_dbc': 85.0, 'crest_factor_db': 10.0,
        'spectrum': _spectrum(80.0, 79.0, 78.0, 78.0, 80.0, 82.0, 83.0, 82.0, 79.0, 76.0, 75.0),
        'dsp': {'layout': 'biamp', 'tweeter_hpf_hz': 1500.0}},
    'home-gym-hiit-session': {
        'label': 'Loud and compressed workout playlist', 'segments': [
            {'label': 'intervals', 'duration_min': 45.0, 'music_spl_dba': 88.0, 'ambient_preset': 'fan_hvac'}],
        'measured_dba': 88.0, 'measured_dbc': 97.0, 'peak_dbfs': -0.1, 'rms_dbfs': -5.6, 'harshness_excess_db': 3.5,
        'dsp': {'layout': '2.1', 'limiter_dbfs': -2.0}},
    'driveway-open-door-session': {
        'label': 'Open garage door, listening in the driveway', 'segments': [
            {'label': 'driveway', 'duration_min': 180.0, 'music_spl_dba': 78.0, 'ambient_preset': 'open_door_street'}],
        'measured_dba': 78.0, 'measured_dbc': 87.0, 'crest_factor_db': 12.0, 'harshness_excess_db': 1.0,
        'dsp': {'layout': '2.1', 'sub_delay_ms': 6.5}},
    'late-night-low-level': {
        'label': 'Low level after the neighbors went to bed', 'segments': [
            {'label': 'late session', 'duration_min': 120.0, 'music_spl_dba': 55.0, 'ambient_spl_dba': 35.0}],
        'measured_dba': 55.0, 'measured_dbc': 59.0, 'crest_factor_db': 15.0, 'harshness_excess_db': -1.0,
        'dsp': {'layout': 'stereo', 'limiter_dbfs': -12.0}},
    'biamp-critical-listening': {
        'label': 'Active two-way speakers, short critical session', 'segments': [
            {'label': 'critical listening', 'duration_min': 60.0, 'music_spl_dba': 78.0, 'ambient_spl_dba': 40.0}],
        'measured_dba': 78.0, 'measured_dbc': 82.0, 'crest_factor_db': 16.0, 'harshness_excess_db': 0.5,
        'dsp': {'layout': 'biamp', 'tweeter_hpf_hz': 2000.0}},
    'unsafe-overdose-violation': {
        'label': 'Counterexample: far too loud for far too long', 'segments': [
            {'label': 'impact wrench', 'duration_min': 5.0, 'ambient_preset': 'impact_wrench'},
            {'label': 'music at full power', 'duration_min': 180.0, 'music_spl_dba': 104.0, 'ambient_spl_dba': 80.0}],
        'measured_dba': 104.0, 'measured_dbc': 121.0, 'crest_factor_db': 5.0, 'harshness_excess_db': 8.0,
        'dsp': {'layout': 'biamp', 'tweeter_hpf_hz': 1800.0, 'limiter_dbfs': -0.1}}}


class FatigueEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    """{'code', 'message'} of a FatigueEngineError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def check_number(name, value, label=None):
    """The value as a finite float inside ``LIMITS[name]``, or a refusal that starts with ``label`` or the name."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise FatigueEngineError(f'{label or name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _fields(value, label, allowed):
    if type(value) is not dict:
        raise FatigueEngineError(f'{label}: must be an object')
    for key in value:
        if type(key) is not str or key not in allowed:
            raise FatigueEngineError(f'{label}: unknown field {ascii(key)[:60]}', 'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _items(value, label, low, high):
    if type(value) not in (list, tuple) or not low <= len(value) <= high:
        raise FatigueEngineError(f'{label}: must be a list of {low} to {high} items')
    return value


def _choice(value, label, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise FatigueEngineError(f"{label}: must be one of {', '.join(map(str, allowed))}")
    return value


def _label(value, name):
    if type(value) is not str or not 1 <= len(value) <= MAX_LABEL or not value.isprintable():
        raise FatigueEngineError(f'{name}: must be 1 to {MAX_LABEL} printable characters')
    return value


def _conflict(name, other):
    raise FatigueEngineError(f'{name}: cannot be given together with {other}', 'conflict')


def _segment(value, index):
    path = f'segments[{index}]'
    value = _fields(value, path, ('label', 'duration_min', 'music_spl_dba', 'ambient_spl_dba', 'ambient_preset'))
    if 'duration_min' not in value:
        raise FatigueEngineError(f'{path}.duration_min: is required', 'missing_field')
    music = 'music_spl_dba' in value
    if 'ambient_preset' in value:
        if 'ambient_spl_dba' in value:
            _conflict(f'{path}.ambient_preset', 'ambient_spl_dba')
        name = _choice(value['ambient_preset'], f'{path}.ambient_preset', tuple(AMBIENT_PRESETS))
        value['ambient_spl_dba'] = AMBIENT_PRESETS[name]
    if not music and 'ambient_spl_dba' not in value:
        raise FatigueEngineError(f'{path}: needs music_spl_dba, ambient_spl_dba or ambient_preset', 'missing_field')
    result = {'label': _label(value.get('label', f'segment {index + 1}'), f'{path}.label'),
              'duration_min': check_number('music_duration_min' if music else 'duration_min', value['duration_min'],
                                           f'{path}.duration_min')}
    for name in ('music_spl_dba', 'ambient_spl_dba'):
        result[name] = check_number(name, value[name], f'{path}.{name}') if name in value else None
    return result


def _peq(value, index):
    path = f'dsp.peq[{index}]'
    value = _fields(value, path, ('type', 'freq_hz', 'q', 'gain_db'))
    for name in ('freq_hz', 'gain_db'):
        if name not in value:
            raise FatigueEngineError(f'{path}.{name}: is required', 'missing_field')
    freq = check_number('freq_hz', value['freq_hz'], f'{path}.freq_hz')
    if freq > 20000:
        raise FatigueEngineError(f'{path}.freq_hz: must be 20000 Hz or less')
    kind = _choice(value.get('type', 'Peaking'), f'{path}.type', PEQ_TYPES)
    peak = kind == 'Peaking'
    return {'type': kind, 'freq_hz': freq,
            'q': check_number('q' if peak else 'shelf_q', value.get('q', 1.0 if peak else 0.7), f'{path}.q'),
            'gain_db': check_number('gain_db', value['gain_db'], f'{path}.gain_db')}


_DSP_FIELDS = ('layout', 'sample_rate_hz', 'limiter_dbfs', 'tweeter_hpf_hz', 'sub_lpf_hz', 'subsonic_hz',
               'sub_delay_ms', 'sweep_dbfs', 'identify_dbfs', 'peq')


def _dsp(value):
    value = _fields(value, 'dsp', _DSP_FIELDS)
    layout = _choice(value.get('layout', 'stereo'), 'dsp.layout', LAYOUTS)
    for name, wanted in (('tweeter_hpf_hz', 'biamp'), ('sub_lpf_hz', '2.1'), ('subsonic_hz', '2.1'),
                         ('sub_delay_ms', '2.1')):
        if name in value:
            check_number(name, value[name], f'dsp.{name}')
            if layout != wanted:
                raise FatigueEngineError(f'dsp.{name}: is only for layout {wanted}', 'conflict')

    def number(name, default=None):
        return None if value.get(name, default) is None else check_number(name, value.get(name, default), f'dsp.{name}')

    peq = _items(value.get('peq', []), 'dsp.peq', 0, MAX_PEQ)
    return {'layout': layout,
            'sample_rate_hz': _choice(value.get('sample_rate_hz', 48000), 'dsp.sample_rate_hz', SAMPLE_RATES),
            'limiter_dbfs': number('limiter_dbfs', DEFAULT_LIMITER_DBFS),
            'tweeter_hpf_hz': number('tweeter_hpf_hz', 2000.0) if layout == 'biamp' else None,
            'sub_lpf_hz': number('sub_lpf_hz', 80.0) if layout == '2.1' else None,
            'subsonic_hz': number('subsonic_hz', 25.0) if layout == '2.1' else None,
            'sub_delay_ms': number('sub_delay_ms', 0.0) if layout == '2.1' else None,
            'sweep_dbfs': number('sweep_dbfs'), 'identify_dbfs': number('identify_dbfs'),
            'peq': [_peq(item, index) for index, item in enumerate(peq)]}


_PROFILE_FIELDS = ('label', 'segments', 'measured_dba', 'measured_dbc', 'crest_factor_db', 'peak_dbfs', 'rms_dbfs',
                   'harshness_excess_db', 'spectrum', 'target_slope_db_per_oct', 'target_dba', 'dsp')


def validate_profile(profile):
    """The profile with every value checked and every default filled in."""
    value = _fields(profile, 'profile', _PROFILE_FIELDS)
    if 'segments' not in value:
        raise FatigueEngineError('segments: is required', 'missing_field')
    segments = [_segment(item, index) for index, item in enumerate(_items(value['segments'], 'segments', 1,
                                                                          MAX_SEGMENTS))]
    if _minutes(segments) > MAX_DAY_MIN:
        raise FatigueEngineError('segments: the day must be 1440 min or less')
    if _minutes(segments, only_music=True) > MAX_PLAYBACK_MIN:
        raise FatigueEngineError('segments: all music together must be 240 min or less')
    result = {'label': _label(value.get('label', 'custom day'), 'label'), 'segments': segments}
    for name in ('measured_dba', 'measured_dbc', 'crest_factor_db', 'peak_dbfs', 'rms_dbfs', 'harshness_excess_db'):
        result[name] = check_number(name, value[name]) if name in value else None
    result['target_dba'] = check_number('target_dba', value.get('target_dba', DEFAULT_TARGET_DBA))
    result['target_slope_db_per_oct'] = check_number('target_slope_db_per_oct',
                                                     value.get('target_slope_db_per_oct', DEFAULT_SLOPE))
    for one, two in (('measured_dba', 'measured_dbc'), ('peak_dbfs', 'rms_dbfs')):
        if (one in value) != (two in value):
            missing, given = (one, two) if two in value else (two, one)
            raise FatigueEngineError(f'{missing}: is required with {given}', 'missing_field')
    if 'crest_factor_db' in value and 'peak_dbfs' in value:
        _conflict('crest_factor_db', 'peak_dbfs')
    if 'harshness_excess_db' in value and 'spectrum' in value:
        _conflict('harshness_excess_db', 'spectrum')
    if 'measured_dba' in value:
        bass_ratio(result['measured_dba'], result['measured_dbc'])
    if 'peak_dbfs' in value:
        result['crest_factor_db'] = crest_factor_db(result['peak_dbfs'], result['rms_dbfs'])
    result['harshness'] = None
    if 'spectrum' in value:
        result['harshness'] = spectral_harshness(value['spectrum'], result['target_slope_db_per_oct'])
        result['harshness_excess_db'] = result['harshness']['excess_db']
    result['dsp'] = _dsp(value.get('dsp', {}))
    return result


# ---- dose ----------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return None if value is None else round(value, digits) + 0.0


def _allowed_hours(standard, level_dba):
    criterion, exchange, threshold = standard
    level = check_number('level_dba', level_dba)
    return None if threshold is not None and level < threshold else SHIFT_HOURS / 2 ** ((level - criterion) / exchange)


def niosh_allowed_hours(level_dba):
    """T = 8 / 2^((L - 85) / 3) in hours."""
    return _allowed_hours(NIOSH, level_dba)


def osha_pel_allowed_hours(level_dba):
    """T = 8 / 2^((L - 90) / 5) in hours, or None for no limit below 90 dBA."""
    return _allowed_hours(OSHA_PEL, level_dba)


def osha_al_allowed_hours(level_dba):
    """T = 8 / 2^((L - 85) / 5) in hours, or None for no limit below 80 dBA."""
    return _allowed_hours(OSHA_AL, level_dba)


def _dose(standard, level_dba, duration_min):
    allowed = _allowed_hours(standard, level_dba)
    minutes = check_number('duration_min', duration_min)
    return 0.0 if allowed is None else 100.0 * (minutes / 60.0) / allowed


def niosh_dose_pct(level_dba, duration_min):
    """The share in % of the daily NIOSH limit."""
    return _dose(NIOSH, level_dba, duration_min)


def osha_pel_dose_pct(level_dba, duration_min):
    """The share in % of the OSHA permissible exposure."""
    return _dose(OSHA_PEL, level_dba, duration_min)


def osha_al_dose_pct(level_dba, duration_min):
    """The share in % of the OSHA action level."""
    return _dose(OSHA_AL, level_dba, duration_min)


def combine_spl_dba(*levels):
    """10 log10(sum of 10^(L / 10)) of the levels; None is no source."""
    levels = [check_number('level_dba', level) for level in levels if level is not None]
    if not levels:
        raise FatigueEngineError('level_dba: at least one level is required', 'missing_field')
    top = max(levels)                       # so that one level alone comes back unchanged
    return top + 10 * math.log10(math.fsum(10 ** ((level - top) / 10) for level in levels))


def _minutes(segments, only_music=False):
    """The exact sum of the durations as they are written, so that the caps need no tolerance."""
    return sum(Fraction(repr(item['duration_min'])) for item in segments
               if not only_music or item['music_spl_dba'] is not None)


def _total_dose(standard, segments, music_dba=None):
    """The dose of the day, on request with all music at another level."""
    return math.fsum(_dose(standard, _at_ear(item, music_dba), item['duration_min']) for item in segments)


def _at_ear(item, music_dba=None):
    music = item['music_spl_dba']
    return combine_spl_dba(music if music is None or music_dba is None else music_dba, item['ambient_spl_dba'])


def _largest(top, allowed):
    """The largest of 0, 0.1, ... top / 10 that is allowed, or None. All below an allowed one are allowed."""
    if not allowed(0.0):
        return None
    low, high = 0, top + 1
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if allowed(middle / 10) else (low, middle)
    return low / 10


def max_safe_music_dba(segments, limit_pct=DOSE_FAIL_PCT):
    """The highest music level in steps of 0.1 dBA with a NIOSH dose below the limit, or None if there is none."""
    if _total_dose(NIOSH, [item for item in segments if item['music_spl_dba'] is None]) >= limit_pct - DOSE_TOLERANCE:
        return None
    music = [item for item in segments if item['music_spl_dba'] is not None and item['duration_min'] > 0]
    if not music:
        rest = float(min(MAX_PLAYBACK_MIN, int(MAX_DAY_MIN) - _minutes(segments)))
        if rest <= 0:
            return None                     # no time is left for music, so no level is advised
        music = [{'duration_min': rest, 'music_spl_dba': 0.0, 'ambient_spl_dba': None}]
        segments = [*segments, *music]
    return _largest(int(SPL_FAIL_DBA * 10), lambda level: (
        _total_dose(NIOSH, segments, level) < limit_pct - DOSE_TOLERANCE
        and all(_at_ear(item, level) <= SPL_FAIL_DBA for item in music)))


def music_volume_change_db(segments):
    """The cut of all music, 0 dB or less in steps of 0.1 dB, that keeps the NIOSH dose below 100 % and the music
    segments at 100 dBA or less. None if no cut is enough."""
    top = LIMITS['music_spl_dba'][1]

    def allowed(value):
        day = [item if item['music_spl_dba'] is None
               else {**item, 'music_spl_dba': max(0.0, item['music_spl_dba'] - round(top - value, 1))}
               for item in segments]
        return _total_dose(NIOSH, day) < DOSE_FAIL_PCT - DOSE_TOLERANCE and all(
            _at_ear(item) <= SPL_FAIL_DBA for item in day if item['music_spl_dba'] is not None
            and item['duration_min'] > 0)

    if not any(item['music_spl_dba'] is not None and item['duration_min'] > 0 for item in segments):
        return 0.0
    found = _largest(int(top * 10), allowed)
    return None if found is None else round(found - top, 1) + 0.0


def remaining_music_min(segments, target_dba=DEFAULT_TARGET_DBA, limit_pct=DOSE_FAIL_PCT):
    """How many more minutes of music at this level, in steps of 0.1, keep the day below the dose and inside 240 min."""
    target = check_number('target_dba', target_dba)
    dose = _total_dose(NIOSH, segments)
    if dose >= limit_pct - DOSE_TOLERANCE:
        return 0.0
    rest = min(int(MAX_PLAYBACK_MIN) - _minutes(segments, only_music=True), int(MAX_DAY_MIN) - _minutes(segments))
    top = max(0, math.floor(rest * 10))
    return _largest(top, lambda minutes: dose + _dose(NIOSH, target, minutes) < limit_pct - DOSE_TOLERANCE)


# ---- diagnostics ---------------------------------------------------------------------------------
def _score(value, zero, full):
    """0 to 100 between two values."""
    return round(min(100.0, max(0.0, 100.0 * (value - zero) / (full - zero))), 1) + 0.0


def bass_ratio(measured_dba, measured_dbc):
    """dBC - dBA of one measurement: its class, status and score."""
    ratio = _tidy(check_number('measured_dbc', measured_dbc) - check_number('measured_dba', measured_dba))
    if ratio < MIN_BASS_RATIO_DB:
        raise FatigueEngineError('measured_dbc: is more than 3 dB below measured_dba, which no real sound is')
    if ratio < BASS_MODERATE_DB:
        name, status = 'balanced', PASS
    elif ratio < BASS_HEAVY_DB:
        name, status = 'moderate_bass', PASS
    elif ratio <= BASS_EXCESSIVE_DB:
        name, status = 'heavy_sub_bass', WARN
    else:
        name, status = 'excessive_sub_bass', FAIL
    return {'value': ratio, 'unit': 'dB', 'class': name, 'status': status,
            'score': _score(ratio, BASS_MODERATE_DB, BASS_EXCESSIVE_DB)}


def spectral_harshness(spectrum, target_slope_db_per_oct=DEFAULT_SLOPE):
    """How far the points at 2 to 5 kHz are above the target line: the mean, and the highest point."""
    slope = check_number('target_slope_db_per_oct', target_slope_db_per_oct)
    points = []
    for index, item in enumerate(_items(spectrum, 'spectrum', 3, MAX_SPECTRUM)):
        item = _fields(item, f'spectrum[{index}]', ('freq_hz', 'level_db'))
        points.append(tuple(check_number(name, item.get(name), f'spectrum[{index}].{name}')
                            for name in ('freq_hz', 'level_db')))
        if index and points[-1][0] <= points[-2][0]:
            raise FatigueEngineError(f'spectrum[{index}].freq_hz: must be above the one before it')
    # What is left without the slope is flat if the spectrum follows the target.
    flat = [(freq, level - slope * math.log2(freq / 1000.0)) for freq, level in points]
    band = [item for item in flat if HARSH_LOW_HZ <= item[0] <= HARSH_HIGH_HZ]
    outside = [level for freq, level in flat if REFERENCE_LOW_HZ <= freq < HARSH_LOW_HZ
               or HARSH_HIGH_HZ < freq <= REFERENCE_HIGH_HZ]
    if not band:
        raise FatigueEngineError('spectrum: needs a point at 2000 to 5000 Hz')
    if len(outside) < 2:
        raise FatigueEngineError('spectrum: needs 2 points at 200 to 10000 Hz outside 2000 to 5000 Hz')
    reference = math.fsum(outside) / len(outside)
    peak = max(band, key=lambda item: item[1])
    return {'excess_db': _tidy(math.fsum(level for _, level in band) / len(band) - reference),
            'peak_excess_db': _tidy(peak[1] - reference), 'peak_freq_hz': peak[0]}


def harshness(excess_db):
    """The class, status and score of an excess at 2 to 5 kHz."""
    excess = check_number('harshness_excess_db', excess_db)
    name, status = (('harsh', FAIL) if excess >= HARSH_FAIL_DB else ('forward', WARN) if excess >= HARSH_WARN_DB
                    else ('smooth', PASS))
    return {'value': _tidy(excess), 'unit': 'dB', 'class': name, 'status': status,
            'score': _score(excess, 0.0, HARSH_FAIL_DB)}


def crest_factor_db(peak_dbfs, rms_dbfs):
    """Peak - RMS in dB; a peak below the RMS level is refused."""
    peak, rms = check_number('peak_dbfs', peak_dbfs), check_number('rms_dbfs', rms_dbfs)
    if peak < rms:
        raise FatigueEngineError('peak_dbfs: must not be below rms_dbfs')
    return check_number('crest_factor_db', _tidy(peak - rms))


def crest_factor(value_db):
    """The class, status and score of a crest factor."""
    value = check_number('crest_factor_db', value_db)
    for limit, name, status in ((CREST_DYNAMIC_DB, 'dynamic', PASS), (CREST_MODERATE_DB, 'moderate', PASS),
                                (CREST_HEAVY_DB, 'compressed', WARN), (CREST_CLIPPED_DB, 'heavily_compressed', WARN),
                                (0.0, 'clipped', FAIL)):
        if value >= limit:
            break
    return {'value': _tidy(value), 'unit': 'dB', 'class': name, 'status': status,
            'score': _score(value, CREST_DYNAMIC_DB, CREST_CLIPPED_DB)}


def spl_risk(level_dba):
    """The class, status and score of the highest level at the ear."""
    level = check_number('level_dba', level_dba)
    name, status = (('extreme', FAIL) if level > SPL_FAIL_DBA else ('high', WARN) if level > SPL_WARN_DBA
                    else ('moderate', PASS) if level > 75.0 else ('low', PASS))
    return {'value': _tidy(level), 'unit': 'dBA', 'class': name, 'status': status,
            'score': _score(level, 75.0, SPL_FAIL_DBA)}


def driver_heat(music_dba, crest_db=None):
    """Whether music is so loud and dense that voice coils get hot and the ear no pause."""
    level = check_number('music_spl_dba', music_dba)
    dense = crest_db is not None and check_number('crest_factor_db', crest_db) < CREST_MODERATE_DB
    high = level >= HEAT_DBA or dense and level >= HEAT_COMPRESSED_DBA
    return {'value': _tidy(level), 'unit': 'dBA', 'class': 'high' if high else 'low', 'status': WARN if high else PASS,
            'score': None}


def _skipped(reason):
    return {'value': None, 'unit': None, 'class': reason, 'status': SKIPPED, 'score': None}


def worst(statuses):
    """The worst status; skipped ones do not count."""
    rank = max((_RANK[status] for status in statuses), default=0)
    return (PASS, WARN, FAIL)[rank]


# ---- reports -------------------------------------------------------------------------------------
def _dose_check(dose, warn, fail):
    status = (FAIL if fail is not None and dose >= fail - DOSE_TOLERANCE
              else WARN if warn is not None and dose >= warn - DOSE_TOLERANCE else PASS)
    return {'value': _tidy(dose), 'unit': '%', 'class': {PASS: 'within', WARN: 'elevated', FAIL: 'exceeded'}[status],
            'status': status, 'score': round(min(100.0, dose), 1)}


def _head(action, label):
    return {'schema_version': SCHEMA_VERSION, 'action': action, 'read_only': True, 'label': label}


def _budget(day):
    segments = day['segments']
    niosh, pel, action = (_total_dose(standard, segments) for standard in (NIOSH, OSHA_PEL, OSHA_AL))
    rows = []
    for item in segments:
        level, minutes = _at_ear(item), item['duration_min']
        rows.append({**item, 'total_spl_dba': _tidy(level),
                     'niosh_allowed_min': _tidy(60 * niosh_allowed_hours(level), 3),
                     'niosh_dose_pct': _tidy(niosh_dose_pct(level, minutes)),
                     'osha_pel_dose_pct': _tidy(osha_pel_dose_pct(level, minutes)),
                     'osha_al_dose_pct': _tidy(osha_al_dose_pct(level, minutes))})
    music_min = float(_minutes(segments, only_music=True))
    levels = [_at_ear(item) for item in segments if item['duration_min'] > 0]
    checks = {'niosh_dose': _dose_check(niosh, DOSE_WARN_PCT, DOSE_FAIL_PCT),
              'osha_pel_dose': _dose_check(pel, None, DOSE_FAIL_PCT),
              'osha_al_dose': _dose_check(action, DOSE_FAIL_PCT, None),
              'spl': spl_risk(max(levels)) if levels else _skipped('no_exposure')}
    safe = {limit: max_safe_music_dba(segments, limit) for limit in (DOSE_FAIL_PCT, DOSE_WARN_PCT)}
    share = niosh / 100.0
    return checks, {
        'segments': rows, 'total_min': _tidy(float(_minutes(segments))),
        'music_min': _tidy(music_min), 'music_cap_min': MAX_PLAYBACK_MIN,
        'music_cap_left_min': _tidy(max(0.0, MAX_PLAYBACK_MIN - music_min)),
        'niosh_dose_pct': _tidy(niosh), 'osha_pel_dose_pct': _tidy(pel), 'osha_al_dose_pct': _tidy(action),
        'niosh_twa_dba': _tidy(max(0.0, 85.0 + 3.0 * math.log2(share)), 3) if share > 0 else 0.0,
        'remaining_music': {'target_dba': day['target_dba'],
                            'dose_100_min': remaining_music_min(segments, day['target_dba'], DOSE_FAIL_PCT),
                            'dose_50_min': remaining_music_min(segments, day['target_dba'], DOSE_WARN_PCT)},
        'max_music_dba': {'dose_100': safe[100.0], 'dose_50': safe[50.0]},
        'music_volume_change_db': music_volume_change_db(segments)}


def _budget_advice(checks, day):
    advice, safe = [], day['max_music_dba']
    if day['music_volume_change_db'] is None:
        advice.append('Play no more music today: the other noise alone uses up the dose or is too loud.')
    elif day['music_volume_change_db'] < 0:
        advice.append(f"Turn the music down by {-day['music_volume_change_db']:.1f} dB. The day is too loud.")
    elif checks['niosh_dose']['status'] == WARN and day['music_min'] > 0 and safe['dose_50'] is not None:
        advice.append(f"For half of the NIOSH dose, keep the music at {safe['dose_50']:.1f} dBA or less.")
    elif checks['niosh_dose']['status'] == FAIL:
        advice.append('Play no music today: the noise alone uses up the dose. Shorten or split the loud work.')
    if any(item['ambient_spl_dba'] is not None and item['ambient_spl_dba'] > SPL_WARN_DBA for item in day['segments']):
        advice.append('Wear hearing protection at tools above 85 dBA; it is not counted here.')
    return advice


def budget(profile):
    """The noise dose of a day, the music time that is left and the highest safe music level."""
    day = validate_profile(profile)
    checks, result = _budget(day)
    return {**_head('budget', day['label']), 'verdict': worst(item['status'] for item in checks.values()),
            'checks': checks, 'budget': result, 'recommendations': _budget_advice(checks, result), 'note': SAFETY_NOTE}


def assert_cut_only(filters):
    """Refuse any EQ filter with a gain above 0 dB; gives the filters back."""
    for index, item in enumerate(filters):
        check_number('gain_db', item['gain_db'], f'eq[{index}].gain_db')
    return filters


def _protection(day, checks, result):
    """The limiter, the volume and the EQ cuts that are advised."""
    cut = result['music_volume_change_db']
    stated = day['dsp']['limiter_dbfs']
    wanted = math.floor(round((stated + (0.0 if cut is None else cut)) * 100, 6)) / 100     # never above the stated one
    limiter = max(LIMITER_MIN_DBFS, min(LIMITER_MAX_DBFS, wanted))
    filters = []
    excess = day['harshness_excess_db']
    if checks['harshness']['status'] in (WARN, FAIL):
        found = day['harshness']
        filters.append({'type': 'Peaking', 'freq_hz': found['peak_freq_hz'] if found else 3200.0, 'q': 1.0,
                        'gain_db': -round(min(6.0, excess), 1)})
    if checks['crest_factor']['status'] in (WARN, FAIL) and checks['spl']['status'] in (WARN, FAIL):
        filters.append({'type': 'Highshelf', 'freq_hz': 8000.0, 'q': 0.7, 'gain_db': -1.5})
    if checks['bass_ratio']['status'] in (WARN, FAIL):
        over = checks['bass_ratio']['value'] - BASS_HEAVY_DB
        filters.append({'type': 'Lowshelf', 'freq_hz': 100.0, 'q': 0.7, 'gain_db': -round(min(6.0, max(1.0, over)), 1)})
    return {'stated_limiter_dbfs': stated, 'limiter_dbfs': check_number('limiter_dbfs', limiter),
            'volume_change_db': cut, 'relief_eq': assert_cut_only(filters)}


def _analyze(day):
    checks, result = _budget(day)
    music = [item['music_spl_dba'] for item in day['segments'] if item['music_spl_dba'] is not None
             and item['duration_min'] > 0]
    crest = day['crest_factor_db']
    checks['bass_ratio'] = (_skipped('no_data') if day['measured_dba'] is None
                            else bass_ratio(day['measured_dba'], day['measured_dbc']))
    checks['harshness'] = (_skipped('no_data') if day['harshness_excess_db'] is None
                           else harshness(day['harshness_excess_db']))
    checks['crest_factor'] = _skipped('no_data') if crest is None else crest_factor(crest)
    checks['driver_heat'] = driver_heat(max(music), crest) if music else _skipped('no_music')
    scores = {'dose': checks['niosh_dose']['score'],
              **{name: checks[name]['score'] for name in ('spl', 'harshness', 'bass_ratio', 'crest_factor')}}
    used = {name: score for name, score in scores.items() if score is not None}
    index = sum(SCORE_WEIGHTS[name] * score for name, score in used.items()) / sum(SCORE_WEIGHTS[name] for name in used)
    protection = _protection(day, checks, result)
    advice = _budget_advice(checks, result)
    for name, text in (('harshness', 'Cut 2 to 5 kHz as in relief_eq; never boost the rest instead.'),
                       ('bass_ratio', 'Turn the subwoofer down: dBA hides how much bass there is.'),
                       ('crest_factor', 'Choose less compressed tracks or take breaks; dense music never pauses.'),
                       ('driver_heat', 'Turn down or pause: voice coils get hot at this level.')):
        if checks[name]['status'] in (WARN, FAIL):
            advice.append(text)
    return {**_head('analyze', day['label']), 'verdict': worst(item['status'] for item in checks.values()),
            'fatigue_index': round(index, 1), 'checks': checks, 'budget': result, 'harshness_detail': day['harshness'],
            'protection': protection, 'recommendations': advice, 'note': SAFETY_NOTE}


def analyze(profile):
    """The dose, the level, the fatigue diagnostics and the advised protection of a day."""
    return _analyze(validate_profile(profile))


def compare(before, after):
    """Two days next to each other. The verdict is that of ``after``."""
    old, new = analyze(before), analyze(after)
    rows = {}
    for name, unit, get in (
            ('niosh_dose', '%', lambda report: report['budget']['niosh_dose_pct']),
            ('osha_pel_dose', '%', lambda report: report['budget']['osha_pel_dose_pct']),
            ('osha_al_dose', '%', lambda report: report['budget']['osha_al_dose_pct']),
            ('spl', 'dBA', lambda report: report['checks']['spl']['value']),
            ('bass_ratio', 'dB', lambda report: report['checks']['bass_ratio']['value']),
            ('harshness', 'dB', lambda report: report['checks']['harshness']['value']),
            ('crest_factor', 'dB', lambda report: report['checks']['crest_factor']['value']),
            ('fatigue_index', '', lambda report: report['fatigue_index'])):
        one, two = get(old), get(new)
        rows[name] = {'before': one, 'after': two, 'unit': unit,
                      'change': None if one is None or two is None else _tidy(two - one)}
    keys = [(_RANK[report['verdict']], report['budget']['niosh_dose_pct'], report['fatigue_index'])
            for report in (old, new)]
    return {**_head('compare', f"{old['label']} -> {new['label']}"), 'verdict': new['verdict'],
            'before': {'label': old['label'], 'verdict': old['verdict']},
            'after': {'label': new['label'], 'verdict': new['verdict']},
            'result': 'safer' if keys[1] < keys[0] else 'riskier' if keys[1] > keys[0] else 'same', 'metrics': rows,
            'note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _build(dsp, protection):
    """(configuration, options for the linter)."""
    layout = dsp['layout']
    outputs = {'stereo': ['left', 'right'], '2.1': ['main_left', 'main_right', 'sub'],
               'biamp': ['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right']}[layout]
    filters = {}
    if protection['volume_change_db'] < 0:
        filters['volume_cut'] = {'type': 'Gain', 'parameters': {'gain': protection['volume_change_db'], 'scale': 'dB'}}
    for prefix, items in (('relief', protection['relief_eq']), ('peq', dsp['peq'])):
        for index, item in enumerate(assert_cut_only(items), 1):
            filters[f'{prefix}_{index}'] = {'type': 'Biquad', 'parameters': {
                'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    first = list(filters)
    limiter = {'type': 'Limiter', 'parameters': {'clip_limit': protection['limiter_dbfs'], 'soft_clip': True}}
    config = {'devices': {
        'samplerate': dsp['sample_rate_hz'], 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                     'format': 'S32_LE'}}, 'filters': filters}
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': first}] if first else []
    options = {'speaker_mode': layout}
    if layout == 'stereo':
        chains = [([0, 1], [])]
    else:
        if layout == '2.1':
            sources = [[(0, 0.0)], [(1, 0.0)], [(0, -6.03), (1, -6.03)]]    # L + R stays below 0 dB
            filters['main_highpass'] = _combo('LinkwitzRileyHighpass', dsp['sub_lpf_hz'])
            filters['sub_subsonic'] = _combo('ButterworthHighpass', dsp['subsonic_hz'])
            filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', dsp['sub_lpf_hz'])
            filters['sub_delay'] = {'type': 'Delay', 'parameters': {
                'delay': check_number('sub_delay_ms', dsp['sub_delay_ms']), 'unit': 'ms'}}
            chains = [([0, 1], ['main_highpass']), ([2], ['sub_subsonic', 'sub_lowpass', 'sub_delay'])]
        else:
            corner = check_number('tweeter_hpf_hz', dsp['tweeter_hpf_hz'])
            sources = [[(0, 0.0)], [(1, 0.0)], [(0, 0.0)], [(1, 0.0)]]
            filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', corner)
            filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', corner)
            chains = [([0, 1], ['tweeter_highpass']), ([2, 3], ['woofer_lowpass'])]
            options['tweeter_channels'] = [0, 1]
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': len(outputs)}, 'labels': outputs,
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in source]}
                        for index, source in enumerate(sources)]}}
        pipeline.append({'type': 'Mixer', 'name': 'outputs'})
    filters['output_limiter'] = limiter
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']}
                 for channels, names in chains]
    config['pipeline'] = pipeline
    return config, options


def _scalar(value):
    # A JSON string is a YAML string as well. Some YAML readers take 1e-05 for a text, so no exponent is written.
    if isinstance(value, (str, bool)):
        return json.dumps(value)
    if not math.isfinite(value):
        raise FatigueEngineError('yaml: a number must be finite')
    return format(Decimal(repr(value)), 'f')


def to_yaml(value, indent=0):
    """Block YAML of dicts, lists, texts, bools and numbers, in the order given."""
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) or isinstance(item, list) and any(isinstance(part, dict) for part in item):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 2)]
            elif isinstance(item, list):
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            lines.append(f'{pad}- {to_yaml(item, indent + 2).lstrip()}')
    return '\n'.join(lines)


def dsp_config(profile):
    """A linted CamillaDSP configuration with the advised volume, EQ cuts and limiter, as a dict and as YAML."""
    day = validate_profile(profile)
    report = _analyze(day)
    protection = report['protection']
    if protection['volume_change_db'] is None:
        raise FatigueEngineError('segments: no music level is safe on this day, so there is no configuration for it',
                                 'no_safe_level')
    config, options = _build(day['dsp'], protection)
    lint = lint_dsp_config(config, **options)
    if lint['verdict'] != 'pass' or lint['warnings']:
        raise FatigueEngineError('dsp: the linter refuses this configuration: '
                                 + ' '.join([*lint['violations'], *lint['warnings']])[:400], 'lint_failed')
    text = ('# Made by garage_audio.listening_fatigue_hearing_engine. It was not applied.\n'
            '# Replace both device names, keep every gain at 0 dB or below and keep the limiter last.\n'
            '# Start with the amplifiers turned down.\n---\n' + to_yaml(config) + '\n')
    return {**_head('dsp-config', day['label']), 'verdict': PASS, 'exposure_verdict': report['verdict'],
            'layout': day['dsp']['layout'], 'protection': protection,
            'lint': {'verdict': lint['verdict'], 'warnings': len(lint['warnings']), 'options': options},
            'config': config, 'yaml': text, 'note': SAFETY_NOTE}


# ---- listings ------------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset."""
    return copy.deepcopy(PRESETS[_choice(name, 'preset', tuple(PRESETS))])


def list_presets(names=None, full=False):
    """Names and labels of the presets, in full with the profile, and the typical levels of tools."""
    rows = []
    for name in PRESETS if names is None else names:
        profile = get_preset(name)
        rows.append({'name': name, 'label': profile['label'], 'verdict': analyze(profile)['verdict'],
                     **({'profile': profile} if full else {})})
    return {**_head('presets', 'presets'), 'presets': rows, 'ambient_presets_dba': dict(AMBIENT_PRESETS)}


def thresholds():
    """Every limit and threshold of the engine."""
    def dose(standard, warn, fail):
        return {'criterion_dba': standard[0], 'criterion_hours': SHIFT_HOURS, 'exchange_db': standard[1],
                'threshold_dba': standard[2], 'warn_pct': warn, 'fail_pct': fail}

    return {**_head('thresholds', 'thresholds'), 'dose': {
        'niosh_rel': dose(NIOSH, DOSE_WARN_PCT, DOSE_FAIL_PCT), 'osha_pel': dose(OSHA_PEL, None, DOSE_FAIL_PCT),
        'osha_action_level': dose(OSHA_AL, DOSE_FAIL_PCT, None)},
        'spl_dba': {'warn_above': SPL_WARN_DBA, 'fail_above': SPL_FAIL_DBA},
        'bass_ratio_db': {'moderate_from': BASS_MODERATE_DB, 'warn_from': BASS_HEAVY_DB,
                          'fail_above': BASS_EXCESSIVE_DB},
        'harshness_excess_db': {'warn_from': HARSH_WARN_DB, 'fail_from': HARSH_FAIL_DB},
        'crest_factor_db': {'dynamic_from': CREST_DYNAMIC_DB, 'warn_below': CREST_MODERATE_DB,
                            'heavily_compressed_below': CREST_HEAVY_DB, 'fail_below': CREST_CLIPPED_DB},
        'driver_heat_dba': {'warn_from': HEAT_DBA, 'warn_from_if_compressed': HEAT_COMPRESSED_DBA},
        'safety': {'limiter_min_dbfs': LIMITER_MIN_DBFS, 'limiter_max_dbfs': LIMITER_MAX_DBFS,
                   'eq_gain_max_db': MAX_EQ_GAIN_DB, 'shelf_q_max': MAX_SHELF_Q,
                   'sweep_max_dbfs': MAX_SWEEP_DBFS, 'identify_max_dbfs': MAX_IDENTIFY_DBFS,
                   'tweeter_hpf_min_hz': MIN_TWEETER_HPF_HZ, 'sub_delay_min_ms': 0.0,
                   'sub_delay_max_ms': MAX_SUB_DELAY_MS, 'playback_max_min': MAX_PLAYBACK_MIN},
        'input': {'max_bytes': MAX_INPUT_BYTES, 'max_depth': MAX_INPUT_DEPTH, 'max_segments': MAX_SEGMENTS}}


# ---- input ---------------------------------------------------------------------------------------
def parse_json(data):
    """JSON from bytes, with limits on size and depth, and without duplicate names, NaN or infinities."""
    def refuse(text):
        raise FatigueEngineError(f'input: {text}', 'invalid_input')

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            refuse('a name is there twice in one object')
        return result

    if len(data) > MAX_INPUT_BYTES:
        refuse(f'must be {MAX_INPUT_BYTES} bytes or less')
    depth, inside, escaped = 0, False, False
    for char in data:                       # before the parser, which recurses
        if inside:
            if escaped:
                escaped = False
            elif char == 0x5c:
                escaped = True
            elif char == 0x22:
                inside = False
        elif char == 0x22:
            inside = True
        elif char in b'[{':
            depth += 1
            if depth > MAX_INPUT_DEPTH:
                refuse(f'must not be nested deeper than {MAX_INPUT_DEPTH} levels')
        elif char in b']}':
            depth -= 1
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=lambda name: refuse(f'{name} is not allowed'))
    except FatigueEngineError:
        raise
    except (ValueError, RecursionError):
        refuse('is not valid JSON in UTF-8')


def read_input(path):
    """The JSON of a file, or of stdin for '-'."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError, AttributeError) as error:      # a NUL in the name; stdin is None
        reason = getattr(error, 'strerror', None) or 'not readable'
        raise FatigueEngineError(f'input: cannot be read ({reason})', 'input_unreadable') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def _shown(value):
    return '-' if value is None else f'{value:.2f}'


def _checks_text(checks):
    return [f"  {item['status']:<8}{name:<15}{_shown(item['value']):>9} {item['unit'] or '':<4} {item['class']}"
            for name, item in checks.items()]


def _budget_text(day):
    left, safe = day['remaining_music'], day['max_music_dba']
    lines = ['Segments:']
    for item in day['segments']:
        lines.append(f"  {item['label']}: {item['duration_min']:g} min at {item['total_spl_dba']:.1f} dBA, NIOSH "
                     f"{item['niosh_dose_pct']:.2f} %, OSHA PEL {item['osha_pel_dose_pct']:.2f} %, OSHA AL "
                     f"{item['osha_al_dose_pct']:.2f} %")
    return lines + [
        f"Music: {day['music_min']:g} of {day['music_cap_min']:g} min",
        f"More music at {left['target_dba']:g} dBA: {left['dose_100_min']:.1f} min (below 100 %), "
        f"{left['dose_50_min']:.1f} min (below 50 %)",
        f"Highest music level: {_shown(safe['dose_100'])} dBA (below 100 %), "
        f"{_shown(safe['dose_50'])} dBA (below 50 %)"]


def _text(report):
    action = report['action']
    if action == 'presets':
        lines = [f"{item['verdict']}  {item['name']:<30}{item['label']}" for item in report['presets']]
        for item in report['presets']:
            if 'profile' in item:
                lines += ['', f"{item['name']}:", json.dumps(item['profile'], indent=2, allow_nan=False)]
        return '\n'.join([*lines, '', 'Ambient presets (dBA): ' + ', '.join(
            f'{name} {level:g}' for name, level in report['ambient_presets_dba'].items())])
    if action == 'thresholds':
        lines = []
        for group in ('dose', 'spl_dba', 'bass_ratio_db', 'harshness_excess_db', 'crest_factor_db', 'driver_heat_dba',
                      'safety', 'input'):
            lines.append(f'{group}:')
            for name, value in report[group].items():
                if isinstance(value, dict):
                    value = ', '.join(f"{key}={'none' if item is None else format(item, 'g')}"
                                      for key, item in value.items())
                lines.append(f'  {name}: {value}')
        return '\n'.join(lines)
    if action == 'dsp-config':
        return report['yaml'].rstrip('\n')
    lines = [f"{report['verdict']}: {report['label']}"]
    if action == 'compare':
        lines.append(f"Result: {report['result']} ({report['before']['verdict']} -> {report['after']['verdict']})")
        for name, item in report['metrics'].items():
            lines.append(f"  {name:<15}{_shown(item['before']):>9} -> {_shown(item['after']):>9} {item['unit']:<4}"
                         f"({'-' if item['change'] is None else format(item['change'], '+.2f')})")
        return '\n'.join([*lines, report['note']])
    lines += ['Checks:', *_checks_text(report['checks']), *_budget_text(report['budget'])]
    if action == 'analyze':
        plan = report['protection']
        change = 'no safe level' if plan['volume_change_db'] is None else f"{plan['volume_change_db']:.1f} dB"
        lines += [f"Fatigue index: {report['fatigue_index']:.1f} of 100",
                  f"Protection: limiter {plan['limiter_dbfs']:g} dBFS, volume {change}"]
        lines += [f"  EQ {item['type']} {item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB"
                  for item in plan['relief_eq']]
    return '\n'.join([*lines, *(f'Advice: {text}' for text in report['recommendations']), report['note']])


def _silence(stream):
    """Send what is left in a broken stream to nowhere, so that the flush of the interpreter at its end is silent."""
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, stream.fileno())
    os.close(sink)


def _complain(message):
    """One line on stderr. A closed or broken stderr changes neither stdout nor the exit code."""
    if sys.stderr is None:
        return                              # print would use stdout instead
    try:
        print(f'error: {message}', file=sys.stderr, flush=True)
    except OSError:
        _silence(sys.stderr)


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        print(text.encode(encoding, 'backslashreplace').decode(encoding), flush=True)
    except OSError as error:
        _silence(sys.stdout)
        if not isinstance(error, BrokenPipeError):
            raise FatigueEngineError('output: cannot be written', 'output_failed') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(' '.join(message.split()))
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _segment_option(text):
    """'label,duration_min=30,ambient_preset=table_saw' as a dict; its values are checked with the others."""
    result = {}
    for index, part in enumerate(text.split(',')):
        name, equals, value = part.partition('=')
        name = name.strip()
        if not equals and not index:
            name, value = 'label', part
        elif not equals or name in result:
            raise argparse.ArgumentTypeError(f'must be LABEL,name=value,... with each name once, not {ascii(text)}')
        try:
            result[name] = value.strip() if name in ('label', 'ambient_preset') else float(value)
        except ValueError:
            raise argparse.ArgumentTypeError(f'{ascii(name)} must be a number, not {ascii(value)}') from None
    return result


def _peq_option(text):
    """type:freq:q:gain_db as a dict."""
    parts = text.split(':')
    try:
        kind, freq, q, gain = parts[0], *map(float, parts[1:])
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be type:freq:q:gain_db, such as Peaking:3200:1:-3, not {ascii(text)}'
                                         ) from None
    return {'type': kind, 'freq_hz': freq, 'q': q, 'gain_db': gain}


_SESSION = ('music_spl_dba', 'ambient_spl_dba', 'ambient_preset', 'duration_min')
_DIAGNOSTICS = ('measured_dba', 'measured_dbc', 'crest_factor_db', 'peak_dbfs', 'rms_dbfs', 'harshness_excess_db')
_DSP_NUMBERS = ('limiter_dbfs', 'tweeter_hpf_hz', 'sub_lpf_hz', 'subsonic_hz', 'sub_delay_ms', 'sweep_dbfs',
                'identify_dbfs')


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.listening_fatigue_hearing_engine', allow_abbrev=False,
                     description='Noise dose, listening fatigue and protective DSP for a garage. Read-only.',
                     epilog='Exit codes: 0 PASS or WARN, 1 FAIL, 2 invalid input.')
    commands = parser.add_subparsers(dest='action', metavar='COMMAND', required=True)

    def add(name, text):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        return command

    def flag(name):
        return '--' + name.replace('_', '-')

    for name, text in (('analyze', 'Judge dose, level, bass, harshness and dynamics of a day.'),
                       ('budget', 'Add up the noise dose of a day and show what music is left.'),
                       ('dsp-config', 'Print a protective, cut-only CamillaDSP configuration. Nothing is applied.')):
        command = add(name, text)
        base = command.add_mutually_exclusive_group()
        base.add_argument('--preset', metavar='NAME', help='a built-in day; see presets')
        base.add_argument('--input', metavar='FILE', help='a day as JSON, or - for stdin')
        base.add_argument('--all', action='store_true', help='every preset')
        command.add_argument('--segment', action='append', type=_segment_option, metavar='LABEL,name=value,...',
                             help=f"part of the day, repeatable; names: {', '.join(_SESSION)}")
        for option in _SESSION:
            number = option != 'ambient_preset'
            command.add_argument(flag(option), type=float if number else str, metavar=None if number else 'NAME',
                                 help='for a day with one segment')
        command.add_argument('--target-dba', type=float, help='level for the remaining music time (default 80)')
        if name != 'budget':
            for option in _DIAGNOSTICS:
                command.add_argument(flag(option), type=float)
            command.add_argument('--layout', help=f"{', '.join(LAYOUTS)} (default stereo)")
            command.add_argument('--sample-rate-hz', type=int, help='default 48000')
            for option in _DSP_NUMBERS:
                command.add_argument(flag(option), type=float)
            command.add_argument('--peq', action='append', type=_peq_option, metavar='TYPE:FREQ:Q:GAIN',
                                 help='another EQ cut, 0 dB or less, repeatable')
    command = add('compare', 'Compare two days. The exit code is that of the second one.')
    base = command.add_mutually_exclusive_group(required=True)
    base.add_argument('--preset', action='append', metavar='NAME', help='give it twice: before and after')
    base.add_argument('--input', metavar='FILE', help='JSON with before and after, or - for stdin')
    base.add_argument('--all', action='store_true', help='every preset, ordered by NIOSH dose')
    command = add('presets', 'List the built-in days and tools.')
    base = command.add_mutually_exclusive_group()
    base.add_argument('--preset', metavar='NAME', help='one of them in full')
    base.add_argument('--all', action='store_true', help='all of them in full')
    add('thresholds', 'List every limit and threshold.')
    return parser


def _profile(options):
    """The profile of --preset or --input, with the other options on top."""
    given = {name: value for name, value in options.items() if value is not None}
    profile = {}
    if 'preset' in given:
        profile = get_preset(given['preset'])
    elif 'input' in given:
        profile = read_input(given['input'])
        if type(profile) is not dict:
            raise FatigueEngineError('input: must be an object', 'invalid_input')
    session = {name: given[name] for name in _SESSION if name in given}
    if session and 'segment' in given:
        _conflict(next(iter(session)), 'segment')
    segments = given.get('segment') or ([{'label': 'session', **session}] if session else None)
    if segments:
        if 'segments' in profile:
            _conflict('segment' if 'segment' in given else next(iter(session)), 'preset or input')
        profile['segments'] = segments
    profile.update({name: given[name] for name in ('target_dba', *_DIAGNOSTICS) if name in given})
    dsp = {name: given[name] for name in ('layout', 'sample_rate_hz', *_DSP_NUMBERS, 'peq') if name in given}
    if dsp:
        base = profile.get('dsp')
        profile['dsp'] = {**_fields({} if base is None else base, 'dsp', _DSP_FIELDS), **dsp}
    if not profile:
        raise FatigueEngineError('segments: give --preset, --input, --all, --segment or a level and a duration',
                                 'missing_field')
    return profile


def _run(options):
    """The report of a command."""
    action, every = options.pop('action'), options.pop('all', False)
    if action == 'thresholds':
        return thresholds()
    if action == 'presets':
        name = options['preset']
        return list_presets(None if name is None else [name], every or name is not None)
    if action == 'compare':
        if every:
            rows = sorted(((name, analyze(profile)) for name, profile in PRESETS.items()),
                          key=lambda row: (row[1]['budget']['niosh_dose_pct'], row[0]))
            return {**_head('compare-all', 'all presets'), 'verdict': worst(row[1]['verdict'] for row in rows),
                    'rows': [{'name': name, 'verdict': row['verdict'],
                              'niosh_dose_pct': row['budget']['niosh_dose_pct'],
                              'osha_pel_dose_pct': row['budget']['osha_pel_dose_pct'],
                              'max_spl_dba': row['checks']['spl']['value'], 'fatigue_index': row['fatigue_index']}
                             for name, row in rows]}
        if options['preset'] is not None:
            if len(options['preset']) != 2:
                raise FatigueEngineError('preset: must be given twice, before and after')
            return compare(*map(get_preset, options['preset']))
        both = _fields(read_input(options['input']), 'input', ('before', 'after'))
        if len(both) != 2:
            raise FatigueEngineError('input: needs before and after', 'missing_field')
        return compare(both['before'], both['after'])
    work = {'analyze': analyze, 'budget': budget, 'dsp-config': dsp_config}[action]
    if not every:
        return work(_profile(options))
    extra = next((name for name, value in options.items() if value is not None), None)
    if extra:
        _conflict(extra, 'all')
    reports = [{'preset': name, **work(get_preset(name))} for name in PRESETS]
    return {**_head(f'{action}-all', 'all presets'), 'verdict': worst(item['verdict'] for item in reports),
            'reports': reports}


def _render(report):
    if report['action'] == 'compare-all':
        return '\n'.join([f"{'preset':<30}{'verdict':<9}{'NIOSH %':>10}{'PEL %':>10}{'dBA':>8}{'fatigue':>9}", *(
            f"{row['name']:<30}{row['verdict']:<9}{row['niosh_dose_pct']:>10.2f}{row['osha_pel_dose_pct']:>10.2f}"
            f"{row['max_spl_dba']:>8.1f}{row['fatigue_index']:>9.1f}" for row in report['rows'])])
    if 'reports' in report:
        return '\n\n'.join(f"# {item['preset']}\n{_text(item)}" for item in report['reports'])
    return _text(report)


def main(argv=None):
    """Run a command and print its report. 0 is PASS or WARN, 1 FAIL, 2 invalid input."""
    as_json = False
    try:
        options = vars(_parser().parse_args(argv))
        as_json = options.pop('json')
        report = _run(options)
        _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _render(report))
        return 1 if report.get('verdict') == FAIL else 0
    except FatigueEngineError as error:
        try:
            if as_json and error.code != 'output_failed':
                _emit(json.dumps({'error': error_payload(error)}, indent=2, allow_nan=False))
                return 2
        except FatigueEngineError as second:
            error = second
        _complain(error.message)
        return 2
    except KeyboardInterrupt:               # such as at --input - without a pipe
        return 130


if __name__ == '__main__':
    sys.exit(main())
