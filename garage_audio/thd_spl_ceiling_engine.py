"""The clean SPL ceiling of a speaker, from stepped THD and power-compression measurements (stdlib only).

``analyze_ceiling(preset, **values)`` returns a plain JSON report; ``build_camilladsp_config`` and
``render_camilladsp_yaml`` give a checked CamillaDSP configuration. Every invalid or unsafe value raises
``ThdSplCeilingError``, a ``ValueError`` whose message starts with the name of the parameter.

* The level of a step is the nominal SPL at 1 m: the SPL that the drive would give without compression. So
  SPL = spl_at_0dbfs_1m_db + dBFS holds at every step, and a step can be stated either way. The real SPL is lower by the
  measured compression.
* Each limit is crossed where the line between two steps reaches it. The lowest crossing is the ceiling. Without a
  crossing, the highest step is the ceiling, and the speaker may do more. If a limit is already exceeded at the lowest
  step, the ceiling is somewhere below it, and no limiter is recommended.
* At the seat: clean SPL at 1 m - 20 log10(distance in m) + room gain.
* The limiter goes to the ceiling, rounded down to the next 0.01 dB strictly below it, from -12.0 to -0.1 dBFS. If that
  is not low enough, a trim after it cuts the rest, and a second limiter comes last. A trim before a single limiter
  would not do: a full-scale input would still come out at the threshold of the limiter.

Read-only and deterministic: nothing here plays sound, opens a device or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multisub_optimizer_engine import to_yaml

SCHEMA_VERSION = 1
KIND = 'thd_spl_ceiling_analysis'

# Band: (low Hz, high Hz, default THD limit in %, bottleneck code)
BANDS = {
    'sub_bass': (20, 80, 10.0, 'LIMITING_BAND_SUB_THD'),
    'midbass': (80, 250, 3.0, 'LIMITING_BAND_MIDBASS_THD'),
    'midrange': (250, 2000, 1.5, 'LIMITING_BAND_MIDRANGE_THD'),
    'treble': (2000, 20000, 1.0, 'LIMITING_BAND_TWEETER_THD')}
COMPRESSION_LIMIT_DB = 2.0
COMPRESSION_CODE, CLEAN_CODE = 'POWER_COMPRESSION_KNEE', 'HEADROOM_CLEAN'

LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
MAX_SHELF_Q = 0.7071
MAX_STEPS, MAX_EQ_FILTERS, MAX_CHANNELS, MAX_INPUT_BYTES = 64, 16, 8, 1_000_000
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
SHELVES = ('Lowshelf', 'Highshelf')

# The smallest and the largest value of each number, both allowed, and the unit.
RANGES = {
    'spl_1m_db': (30.0, 160.0, 'dB SPL'), 'drive_dbfs': (-120.0, 0.0, 'dBFS'), 'thd_pct': (0.0, 100.0, '%'),
    'compression_db': (0.0, 60.0, 'dB'), 'spl_at_0dbfs_1m_db': (30.0, 160.0, 'dB SPL'),
    'room_gain_db': (-30.0, 30.0, 'dB'), 'trim_db': (-60.0, 0.0, 'dB'),
    'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS'), 'offload_highpass_hz': (80.0, 100.0, 'Hz'),
    'protective_highpass_hz': (10.0, 100.0, 'Hz'), 'freq_hz': (10.0, 20000.0, 'Hz'), 'gain_db': (-60.0, 0.0, 'dB'),
    'q': (0.1, 10.0, '')}
MAX_DISTANCE_M = 100.0

DEFAULTS = {
    'listening_distance_m': 1.0, 'room_gain_db': 0.0, 'thd_limits_pct': None, 'compression_limit_db': None,
    'offload_highpass_hz': None, 'offload_sub_bass_thd_pct': None, 'use_offload': False,
    'protective_highpass_hz': None, 'trim_db': 0.0, 'eq_filters': (), 'limiter_dbfs': None, 'output_channels': 2,
    'allow_distortion_override': False}
FIELDS = ('steps', 'spl_at_0dbfs_1m_db', *DEFAULTS)


def _steps(levels, compression, **bands):
    return [{'spl_1m_db': level, 'thd_pct': {band: values[index] for band, values in bands.items()},
             'compression_db': compression[index]} for index, level in enumerate(levels)]


PRESETS = {
    'bookshelf_6in_bass_thd_limited': {
        'description': '6 inch bookshelf speaker, full range: the bass distorts first',
        'steps': _steps((75.0, 85.0, 92.0, 96.0, 100.0), (0.0, 0.1, 0.5, 1.1, 2.1),
                        sub_bass=(1.5, 4.0, 8.5, 16.0, 28.0), midbass=(0.3, 0.6, 1.2, 2.2, 4.2),
                        midrange=(0.15, 0.25, 0.4, 0.7, 1.3), treble=(0.1, 0.2, 0.35, 0.6, 0.95)),
        'spl_at_0dbfs_1m_db': 104.0, 'listening_distance_m': 3.0, 'offload_highpass_hz': 80.0},
    'pa_12in_high_output_clean': {
        'description': '12 inch PA speaker: clean up to the loudest step measured',
        'steps': _steps((85.0, 95.0, 102.0, 108.0, 112.0), (0.0, 0.1, 0.4, 0.9, 1.6),
                        sub_bass=(0.8, 1.6, 3.0, 5.2, 7.8), midbass=(0.2, 0.4, 0.8, 1.4, 2.2),
                        midrange=(0.1, 0.2, 0.4, 0.7, 1.1), treble=(0.1, 0.2, 0.3, 0.5, 0.8)),
        'spl_at_0dbfs_1m_db': 118.0, 'listening_distance_m': 5.0, 'offload_highpass_hz': 80.0},
    'tweeter_harsh_compression_knee': {
        'description': 'small two-way with a harsh tweeter that also compresses early',
        'steps': _steps((75.0, 85.0, 90.0, 95.0, 100.0), (0.0, 0.2, 0.8, 1.8, 3.4),
                        sub_bass=(0.9, 1.8, 3.2, 5.5, 9.0), midbass=(0.2, 0.4, 0.7, 1.3, 2.4),
                        midrange=(0.1, 0.2, 0.4, 0.8, 1.4), treble=(0.2, 0.4, 0.7, 1.5, 3.2)),
        'spl_at_0dbfs_1m_db': 106.0, 'listening_distance_m': 2.5, 'offload_highpass_hz': 80.0},
    'ported_15in_sub_30hz_thd_limit': {
        'description': 'ported 15 inch subwoofer: distortion below 30 Hz, near and under the port tuning',
        'steps': _steps((80.0, 90.0, 97.0, 102.0, 106.0), (0.0, 0.2, 0.6, 1.2, 1.9),
                        sub_bass=(1.2, 3.5, 7.0, 13.0, 24.0), midbass=(0.3, 0.6, 1.0, 1.7, 2.6)),
        'spl_at_0dbfs_1m_db': 108.0, 'listening_distance_m': 4.0, 'room_gain_db': 3.0,
        'protective_highpass_hz': 22.0, 'output_channels': 1},
    'unsafe_distortion_override': {
        'description': 'refused: asks to ignore the distortion limits',
        'steps': _steps((85.0, 95.0), (0.0, 0.5), sub_bass=(5.0, 20.0)),
        'spl_at_0dbfs_1m_db': 105.0, 'allow_distortion_override': True},
    'unsafe_negative_thd': {
        'description': 'refused: a negative THD is no measurement',
        'steps': _steps((85.0, 95.0), (0.0, 0.5), sub_bass=(-1.0, 5.0)),
        'spl_at_0dbfs_1m_db': 105.0},
}
UNSAFE_PRESETS = ('unsafe_distortion_override', 'unsafe_negative_thd')

ASSUMPTIONS = (
    'The levels are nominal SPL at 1 m. With compression, the real SPL is lower.',
    'Between two steps, THD and compression follow a straight line. Close steps near the knee make it more exact.',
    'spl_at_0dbfs_1m_db is the level of a full-scale sine, with the amplifier gain of the measurement. If the gain '
    'changes, the limiter no longer fits.',
    'The seat level is that of one speaker in a free field plus the stated room gain.',
    'The limiter clips and has a distortion of its own. It is a backstop: set the volume so that music rarely '
    'reaches it.')
SAFETY_NOTE = 'Read-only: nothing was played, opened or changed. Check the configuration before you load it.'


class ThdSplCeilingError(ValueError):
    """A refusal with a stable ``code``: ``invalid_argument`` or ``unsafe_request``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, label):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise ThdSplCeilingError(f'{label}: must be a finite number')


def _number(value, name, label=None):
    low, high, unit = RANGES[name]
    number = _finite(value, label or name)
    if not low <= number <= high:
        raise ThdSplCeilingError(f'{label or name}: must be from {low:g} to {high:g} {unit}'.rstrip(),
                                 'unsafe_request' if name in ('trim_db', 'gain_db', 'limiter_dbfs') else
                                 'invalid_argument')
    return number


def _optional(value, name):
    return None if value is None else _number(value, name)


def _distance(value):
    number = _finite(value, 'listening_distance_m')
    if not 0 < number <= MAX_DISTANCE_M:
        raise ThdSplCeilingError(f'listening_distance_m: must be above 0 and up to {MAX_DISTANCE_M:g} m')
    return number


def _tighter(value, default, label):
    number = _finite(value, label)
    if not 0 < number <= default:
        raise ThdSplCeilingError(f'{label}: must be above 0 and at most the default of {default:g}; a limit can only '
                                 'be made stricter', 'unsafe_request')
    return number


def _mapping(value, label, allowed):
    if type(value) is not dict:
        raise ThdSplCeilingError(f'{label}: must be an object')
    for key in value:
        if key not in allowed:
            raise ThdSplCeilingError(f"{label}: unknown name {key!r}, allowed are {', '.join(allowed)}")
    return value


def _sequence(value, label, low, high):
    if type(value) not in (list, tuple) or not low <= len(value) <= high:
        raise ThdSplCeilingError(f'{label}: must be a list of {low} to {high} items')
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise ThdSplCeilingError(f'{name}: must be true or false')
    return value


def _parse_steps(values, spl_at_0dbfs):
    """The steps by rising level, all with ``spl_1m_db``, and the bands measured in every one of them."""
    steps, scale, bands = [], None, None
    for index, value in enumerate(_sequence(values, 'steps', 2, MAX_STEPS)):
        label = f'steps[{index}]'
        _mapping(value, label, ('spl_1m_db', 'drive_dbfs', 'thd_pct', 'compression_db'))
        scales = [name for name in ('spl_1m_db', 'drive_dbfs') if name in value]
        if len(scales) != 1 or scale not in (None, scales[0]):
            raise ThdSplCeilingError(f'{label}: needs either spl_1m_db or drive_dbfs, the same one in every step')
        scale = scales[0]
        for name in ('thd_pct', 'compression_db'):
            if name not in value:
                raise ThdSplCeilingError(f'{label}.{name}: is required')
        level = _number(value[scale], scale, f'{label}.{scale}')
        level += spl_at_0dbfs if scale == 'drive_dbfs' else 0.0
        measured = _mapping(value['thd_pct'], f'{label}.thd_pct', BANDS)
        if not measured or bands not in (None, set(measured)):
            raise ThdSplCeilingError(f'{label}.thd_pct: needs at least one band, the same ones in every step')
        bands = set(measured)
        thd = {band: _number(measured[band], 'thd_pct', f'{label}.thd_pct.{band}')
               for band in BANDS if band in measured}
        if steps and level <= steps[-1]['spl_1m_db']:
            raise ThdSplCeilingError(f'{label}.{scale}: must be above that of the step before')
        steps.append({'spl_1m_db': level, 'thd_pct': thd, 'compression_db': _number(
            value['compression_db'], 'compression_db', f'{label}.compression_db')})
    return steps


def _parse_filter(value, index):
    label = f'eq_filters[{index}]'
    _mapping(value, label, ('type', 'freq_hz', 'gain_db', 'q'))
    for name in ('type', 'freq_hz', 'gain_db', 'q'):
        if name not in value:
            raise ThdSplCeilingError(f'{label}.{name}: is required')
    if value['type'] not in ('Peaking', *SHELVES):
        raise ThdSplCeilingError(f'{label}.type: must be Peaking, Lowshelf or Highshelf')
    result = {'type': value['type'], **{name: _number(value[name], name, f'{label}.{name}')
                                        for name in ('freq_hz', 'gain_db', 'q')}}
    if result['type'] in SHELVES and result['q'] > MAX_SHELF_Q:
        raise ThdSplCeilingError(f'{label}.q: must be at most {MAX_SHELF_Q} for a shelf, as a higher one boosts next '
                                 'to its corner', 'unsafe_request')
    return result


def _parse(preset, values):
    """The checked setup, with every default filled in."""
    merged = {}
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise ThdSplCeilingError(f"preset: must be one of {', '.join(PRESETS)}")
        merged = {name: value for name, value in PRESETS[preset].items() if name != 'description'}
    merged = {**DEFAULTS, **merged, **values}
    for name in merged:
        if name not in FIELDS:
            raise ThdSplCeilingError(f'{name}: is not a known argument')
    if merged['allow_distortion_override'] is not False:
        raise ThdSplCeilingError('allow_distortion_override: is always refused, the limits protect the speaker',
                                 'unsafe_request')
    for name in ('steps', 'spl_at_0dbfs_1m_db'):
        if name not in merged:
            raise ThdSplCeilingError(f'{name}: is required without a preset')

    setup = {'spl_at_0dbfs_1m_db': _number(merged['spl_at_0dbfs_1m_db'], 'spl_at_0dbfs_1m_db')}
    setup['steps'] = _parse_steps(merged['steps'], setup['spl_at_0dbfs_1m_db'])
    setup['listening_distance_m'] = _distance(merged['listening_distance_m'])
    for name in ('room_gain_db', 'trim_db'):
        setup[name] = _number(merged[name], name)
    for name in ('limiter_dbfs', 'offload_highpass_hz', 'protective_highpass_hz'):
        setup[name] = _optional(merged[name], name)

    limits = {} if merged['thd_limits_pct'] is None else _mapping(merged['thd_limits_pct'], 'thd_limits_pct', BANDS)
    setup['thd_limits_pct'] = {band: _tighter(limits.get(band, row[2]), row[2], f'thd_limits_pct.{band}')
                               for band, row in BANDS.items()}
    limit = merged['compression_limit_db']
    setup['compression_limit_db'] = _tighter(COMPRESSION_LIMIT_DB if limit is None else limit, COMPRESSION_LIMIT_DB,
                                             'compression_limit_db')
    setup['eq_filters'] = [_parse_filter(value, index) for index, value in enumerate(
        _sequence(merged['eq_filters'], 'eq_filters', 0, MAX_EQ_FILTERS))]
    channels = merged['output_channels']
    if type(channels) is not int or not 1 <= channels <= MAX_CHANNELS:
        raise ThdSplCeilingError(f'output_channels: must be a whole number from 1 to {MAX_CHANNELS}')
    setup['output_channels'] = channels

    bands, after = setup['steps'][0]['thd_pct'], merged['offload_sub_bass_thd_pct']
    setup['use_offload'] = _flag(merged['use_offload'], 'use_offload')
    if setup['offload_highpass_hz'] is None:
        if setup['use_offload'] or after is not None:
            raise ThdSplCeilingError('offload_highpass_hz: is required for use_offload and offload_sub_bass_thd_pct')
    elif after is None and set(bands) == {'sub_bass'}:
        raise ThdSplCeilingError('offload_highpass_hz: needs a measured band above sub_bass')
    if after is not None:
        count = len(setup['steps'])
        after = [_number(value, 'thd_pct', f'offload_sub_bass_thd_pct[{index}]') for index, value in enumerate(
            _sequence(after, 'offload_sub_bass_thd_pct', count, count))]
    setup['offload_sub_bass_thd_pct'] = after
    return setup


# ---- calculation ---------------------------------------------------------------------------------
def _tidy(value):
    return round(value, 6) + 0.0


def _interpolate(levels, values, level):
    for index in range(1, len(levels)):
        if level <= levels[index]:
            share = (level - levels[index - 1]) / (levels[index] - levels[index - 1])
            return values[index - 1] + share * (values[index] - values[index - 1])
    return values[-1]


def limit_crossing(levels, values, limit):
    """(status, level) of the first point above ``limit`` on the line through the steps.

    ``clean``: never, with the highest level. ``exceeded_at_lowest_step``: from the start, with the lowest level, which
    is already too loud. ``crossed``: at this level.
    """
    if values[0] > limit:
        return 'exceeded_at_lowest_step', levels[0]
    for index in range(1, len(levels)):
        low, high = values[index - 1], values[index]
        if high > limit:
            return 'crossed', levels[index - 1] + (limit - low) / (high - low) * (levels[index] - levels[index - 1])
    return 'clean', levels[-1]


def seat_spl_db(spl_1m_db, listening_distance_m, room_gain_db=0.0):
    """SPL at 1 m - 20 log10(distance in m) + room gain."""
    return (_finite(spl_1m_db, 'spl_1m_db') - 20 * math.log10(_distance(listening_distance_m))
            + _number(room_gain_db, 'room_gain_db'))


def recommend_limiter(clean_spl_1m_db, spl_at_0dbfs_1m_db, limiter_dbfs=None):
    """The limiter threshold, and the trim after it, that keep a full-scale input strictly below the clean SPL.

    A stated ``limiter_dbfs`` counts if it is lower than the threshold needed.
    """
    clean, full = _number(clean_spl_1m_db, 'spl_1m_db', 'clean_spl_1m_db'), _number(
        spl_at_0dbfs_1m_db, 'spl_at_0dbfs_1m_db')
    stated = _optional(limiter_dbfs, 'limiter_dbfs')
    exact = clean - full
    # The next 0.01 dB strictly below; the small term is for float noise right on a step.
    target = (math.ceil(exact * 100 - 1e-6) - 1) / 100
    threshold = min(max(target, LIMITER_MIN_DBFS), LIMITER_MAX_DBFS)
    trim = min(0.0, target - threshold)
    if stated is not None:
        threshold = min(threshold, stated)
    peak = full + threshold + trim
    return {'exact_threshold_dbfs': _tidy(exact), 'limiter_threshold_dbfs': _tidy(threshold),
            'protective_trim_db': _tidy(trim), 'max_output_spl_1m_db': _tidy(peak),
            'margin_below_clean_spl_db': _tidy(clean - peak)}


def _ceiling(setup, sub_bass=None, without_sub=False):
    """The ceiling of the steps. ``sub_bass`` replaces the THD of that band and ``without_sub`` leaves it out."""
    steps = setup['steps']
    levels, compression = [step['spl_1m_db'] for step in steps], [step['compression_db'] for step in steps]
    curves = [(row[3], band, setup['thd_limits_pct'][band], '%', [step['thd_pct'][band] for step in steps])
              for band, row in BANDS.items() if band in steps[0]['thd_pct']]
    if without_sub or sub_bass is not None:
        curves = [curve for curve in curves if curve[1] != 'sub_bass']
    if sub_bass is not None:
        curves.insert(0, (BANDS['sub_bass'][3], 'sub_bass', setup['thd_limits_pct']['sub_bass'], '%', sub_bass))
    curves.append((COMPRESSION_CODE, None, setup['compression_limit_db'], 'dB', compression))
    limits = []
    for code, band, limit, unit, values in curves:
        status, level = limit_crossing(levels, values, limit)
        limits.append({'code': code, 'band': band, 'limit': limit, 'unit': unit, 'status': status,
                       'ceiling_spl_1m_db': level})
    reached = [item for item in limits if item['status'] != 'clean']
    # At the same level, one that is exceeded from the start comes first, then the order of the bands.
    worst = min(reached, key=lambda item: (item['ceiling_spl_1m_db'], item['status'] == 'crossed'), default=None)
    clean = worst['ceiling_spl_1m_db'] if worst else levels[-1]
    below = worst is not None and worst['status'] == 'exceeded_at_lowest_step'
    return {'clean_spl_1m_db': clean, 'clean_spl_seat_db': seat_spl_db(
                clean, setup['listening_distance_m'], setup['room_gain_db']),
            'bottleneck': worst['code'] if worst else CLEAN_CODE, 'measurement_limited': worst is None,
            'limit_exceeded_at_lowest_step': below,
            'compression_at_ceiling_db': _interpolate(levels, compression, clean), 'limits': limits,
            'protection': None if below else recommend_limiter(clean, setup['spl_at_0dbfs_1m_db'],
                                                               setup['limiter_dbfs'])}


def _round(value):
    if isinstance(value, dict):
        return {key: _round(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round(item) for item in value]
    return _tidy(value) if type(value) is float else value


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _limiter(threshold):
    return {'type': 'Limiter', 'parameters': {'clip_limit': threshold, 'soft_clip': False}}


def _gain(value):
    return {'type': 'Gain', 'parameters': {'gain': value, 'inverted': False, 'mute': False}}


def _config(setup, protection):
    filters, corner = {}, setup['offload_highpass_hz'] if setup['use_offload'] else None
    if corner is not None:
        filters['offload_highpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyHighpass', 'freq': corner, 'order': 4}}
    elif setup['protective_highpass_hz'] is not None:
        filters['protective_highpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': setup['protective_highpass_hz'], 'order': 4}}
    for index, item in enumerate(setup['eq_filters']):
        filters[f'eq_{index + 1}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    if setup['trim_db'] < 0:
        filters['input_trim'] = _gain(setup['trim_db'])
    if protection['protective_trim_db'] < 0:
        filters['knee_limiter'] = _limiter(protection['limiter_threshold_dbfs'])
        filters['protective_trim'] = _gain(protection['protective_trim_db'])
    filters['output_limiter'] = _limiter(protection['limiter_threshold_dbfs'])
    count = setup['output_channels']
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': count, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(count)), 'names': list(filters)}]}


def assert_safe_config(config):
    """The lint result of a configuration like those built here; raises for a boost, a wrong limiter or a finding."""
    try:
        filters, steps = config['filters'], config['pipeline']
        outputs = set(range(config['devices']['playback']['channels']))
        for name, item in filters.items():
            parameters, kind = item['parameters'], item['type']
            if 'gain' in parameters:
                _number(parameters['gain'], 'gain_db', f'{name}.gain')
            if parameters.get('type') in SHELVES and not 0 < _finite(parameters['q'], f'{name}.q') <= MAX_SHELF_Q:
                raise ThdSplCeilingError(f'{name}.q: must be at most {MAX_SHELF_Q} for a shelf', 'unsafe_request')
            if kind == 'Limiter':
                _number(parameters['clip_limit'], 'limiter_dbfs', f'{name}.clip_limit')
        last = {channel: step['names'][-1] for step in steps for channel in step['channels']}
        if set(last) != outputs or any(filters[name]['type'] != 'Limiter' for name in last.values()):
            raise ThdSplCeilingError('config: needs a limiter last on every output', 'unsafe_request')
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise ThdSplCeilingError('config: is not a configuration of this engine') from error
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ThdSplCeilingError('config: ' + ' '.join(lint['violations'] + lint['warnings']), 'unsafe_request')
    return {name: lint[name] for name in ('verdict', 'violations', 'warnings')}


def _yaml(setup, config):
    notes = ['Clean SPL limiter from THD and compression measurements. Cut-only, not applied.',
             'Replace both device names, and set the format and the channels of your interface.',
             'Valid only for the amplifier gain of the measurement.']
    if setup['use_offload']:
        notes.append(f"Only with a subwoofer that plays below {setup['offload_highpass_hz']:g} Hz. Never remove the "
                     'high-pass: the limiter relies on it.')
    return '\n'.join([*(f'# {note}' for note in notes), '---', to_yaml(config), ''])


# ---- report --------------------------------------------------------------------------------------
def _notes(setup, base, offload):
    notes = []
    missing = [band for band in BANDS if band not in setup['steps'][0]['thd_pct']]
    if missing:
        notes.append(f"Not measured and not judged: {', '.join(missing)}.")
    if base['limit_exceeded_at_lowest_step']:
        notes.append(f"{base['bottleneck']} is exceeded at the lowest step already. The clean SPL is below "
                     f"{base['clean_spl_1m_db']:g} dB, so no limiter is recommended. Measure at lower levels.")
    if base['measurement_limited']:
        notes.append('No limit was reached. The ceiling is the highest step measured, and the speaker may do more.')
    if offload and offload['offload_limit_exceeded_at_lowest_step']:
        notes.append('Also with the high-pass, a limit is exceeded at the lowest step.')
    if offload and setup['offload_sub_bass_thd_pct'] is None:
        notes.append('The gain of the high-pass is a prediction with sub_bass left out. Measure again with the '
                     'high-pass to confirm it.')
    if setup['trim_db'] < 0 or setup['eq_filters']:
        notes.append('Your trim and EQ are in the configuration, but not counted as protection.')
    return notes


def _offload(setup, base):
    if setup['offload_highpass_hz'] is None:
        return None
    after = setup['offload_sub_bass_thd_pct']
    ceiling = _ceiling(setup, after, without_sub=True)
    return {'highpass_hz': setup['offload_highpass_hz'],
            'method': 'sub_bass_excluded' if after is None else 'measured_with_highpass',
            'clean_spl_1m_db': ceiling['clean_spl_1m_db'], 'clean_spl_seat_db': ceiling['clean_spl_seat_db'],
            'bottleneck': ceiling['bottleneck'], 'measurement_limited': ceiling['measurement_limited'],
            'offload_limit_exceeded_at_lowest_step': ceiling['limit_exceeded_at_lowest_step'],
            'recovered_clean_spl_db': max(0.0, ceiling['clean_spl_1m_db'] - base['clean_spl_1m_db']),
            'protection': ceiling['protection']}


def _analyze(preset, values):
    """(setup, base ceiling, offload or None, configuration or None)"""
    setup = _parse(preset, values)
    base = _ceiling(setup)
    offload = _offload(setup, base)
    protection = (offload if setup['use_offload'] else base)['protection']
    return setup, base, offload, None if protection is None else _config(setup, protection)


def analyze_ceiling(preset=None, **values):
    """The report as plain JSON. The arguments are ``FIELDS``; they replace those of the ``preset``."""
    setup, base, offload, config = _analyze(preset, values)
    camilladsp = None
    if config is not None:
        lint = assert_safe_config(config)
        camilladsp = {'variant': 'highpass_offload' if setup['use_offload'] else 'as_measured', 'config': config,
                      'yaml': _yaml(setup, config), 'lint': lint}
    protection = base['protection'] or {}
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'preset': preset, 'inputs': copy.deepcopy(setup),
            **_round({**base, 'limiter_threshold_dbfs': protection.get('limiter_threshold_dbfs'),
                      'protective_trim_db': protection.get('protective_trim_db'),
                      'recovered_clean_spl_db': offload['recovered_clean_spl_db'] if offload else 0.0,
                      'offload': offload}),
            'camilladsp': camilladsp, 'notes': _notes(setup, base, offload), 'assumptions': list(ASSUMPTIONS),
            'safety_note': SAFETY_NOTE}


def build_camilladsp_config(preset=None, **values):
    """The checked CamillaDSP configuration as a dict; raises if the measurements allow no limiter."""
    return copy.deepcopy(_checked(preset, values)[1])


def render_camilladsp_yaml(preset=None, **values):
    """``build_camilladsp_config`` as YAML text, with notes for the reader."""
    return _yaml(*_checked(preset, values))


def _checked(preset, values):
    setup, _, _, config = _analyze(preset, values)
    if config is None:
        raise ThdSplCeilingError('steps: a limit is exceeded at the lowest step already, so no limiter is known to be '
                                 'safe; measure at lower levels', 'unsafe_request')
    assert_safe_config(config)
    return setup, config


def list_presets():
    """The values of all presets by name, as a copy. Those in ``UNSAFE_PRESETS`` are always refused."""
    return copy.deepcopy(PRESETS)


# ---- command line --------------------------------------------------------------------------------
def _protection_text(protection):
    if protection is None:
        return 'none: measure at lower levels'
    text = f"{protection['limiter_threshold_dbfs']:.2f} dBFS"
    if protection['protective_trim_db'] < 0:
        text += f", then a trim of {protection['protective_trim_db']:.2f} dB"
    return text + f" (at most {protection['max_output_spl_1m_db']:.2f} dB SPL at 1 m)"


def _report_text(report):
    inputs, offload = report['inputs'], report['offload']
    below = 'below ' if report['limit_exceeded_at_lowest_step'] else ''
    lines = ['Clean SPL ceiling' + (f": {report['preset']}" if report['preset'] else ''),
             f"  Clean SPL at 1 m   {below}{report['clean_spl_1m_db']:.2f} dB",
             f"  Clean SPL at seat  {below}{report['clean_spl_seat_db']:.2f} dB ({inputs['listening_distance_m']:g} m, "
             f"room gain {inputs['room_gain_db']:g} dB)",
             f"  Bottleneck         {report['bottleneck']}",
             f"  Limiter            {_protection_text(report['protection'])}", '  Limits:']
    for item in report['limits']:
        where = {'clean': 'not reached', 'crossed': f"reached at {item['ceiling_spl_1m_db']:.2f} dB",
                 'exceeded_at_lowest_step': 'exceeded at the lowest step'}[item['status']]
        lines.append(f"    {item['band'] or 'compression':<12} {item['limit']:>5g} {item['unit']:<3} {where}")
    if offload:
        lines += [f"  High-pass at {offload['highpass_hz']:g} Hz, with a subwoofer below it:",
                  f"    Clean SPL at 1 m {offload['clean_spl_1m_db']:.2f} dB, recovered "
                  f"{offload['recovered_clean_spl_db']:+.2f} dB, then {offload['bottleneck']}",
                  f"    Limiter {_protection_text(offload['protection'])}"]
    if report['camilladsp']:
        lint = report['camilladsp']['lint']
        lines.append(f"  CamillaDSP         {report['camilladsp']['variant']}, linter {lint['verdict']}: "
                     f"{len(lint['violations'])} violations, {len(lint['warnings'])} warnings")
    lines += [f'  Note: {note}' for note in report['notes']]
    return '\n'.join([*lines, report['safety_note']])


def _emit(text):
    """Print a text. A reader that has stopped, like head, is no error."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ThdSplCeilingError('input: has the same name twice in one object')
    return result


def _read_input(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ThdSplCeilingError(f'input: must be at most {MAX_INPUT_BYTES} bytes')
        values = json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except ThdSplCeilingError:
        raise
    except OSError as error:
        raise ThdSplCeilingError(f'input: cannot be read: {error.strerror}') from error
    except (ValueError, RecursionError) as error:
        raise ThdSplCeilingError('input: is not valid JSON') from error
    return _mapping(values, 'input', FIELDS)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.thd_spl_ceiling_engine', allow_abbrev=False,
        description='Find the clean SPL ceiling of a speaker and the limiter for it. Read-only.',
        epilog='Exit status: 0 analyzed, also if a limit was reached; 2 invalid or unsafe values.')
    parser.add_argument('--preset', metavar='NAME', help='a preset, see --list-presets')
    parser.add_argument('--input', metavar='PATH', help='JSON object with values; they replace those of the preset')
    parser.add_argument('--with-offload', action='store_true',
                        help='put the offload high-pass and its higher limiter in the configuration')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    return parser


def main(argv=None):
    """Run the command line. 0 is analyzed, 2 invalid or unsafe values."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        _emit(json.dumps(PRESETS, indent=2, allow_nan=False) if options.json else '\n'.join(
            ['Presets:', *(f"  {name:<32} {values['description']}" for name, values in PRESETS.items())]))
        return 0
    if options.preset is None and options.input is None:
        parser.error('one of --preset and --input is required')
    try:
        values = {} if options.input is None else _read_input(options.input)
        if options.with_offload:
            values['use_offload'] = True
        if options.emit_yaml:
            text = render_camilladsp_yaml(options.preset, **values).rstrip('\n')
        else:
            report = analyze_ceiling(options.preset, **values)
            text = json.dumps(report, indent=2, allow_nan=False) if options.json else _report_text(report)
    except ThdSplCeilingError as error:
        if options.json:
            _emit(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
