"""Loudness normalization, true-peak headroom, hearing exposure and property-line level of a garage (stdlib only).

``analyze`` takes an inventory of sources (integrated loudness, true peak, loudness range, crest factor) and a listening
profile. It gives cut-only trims, the level at the listener, the NIOSH time limit, the level at the property line and a
cut-only CamillaDSP configuration.

* Trim: the highest loudness a source can have is min(LUFS, LUFS - 1 - true peak), because nothing is boosted and 1 dB
  of true-peak headroom is kept. With ``inventory`` matching every source is cut to the lowest of these and the profile
  target, so that all play equally loud. With ``independent`` matching each source gets as near the target as it can.
* Level: LUFS is taken for the RMS level in dBFS and for the A-weighted level, so
  dBA = LUFS + trim + master gain + sensitivity at 1 m - 20 log10(distance). This is a free field without room gain.
* dBC = dBA + 8 dB + 0.5 dB for each dB of crest factor below 10, held between 4 and 12 dB. A planning estimate: heavily
  limited music tends to carry more sustained bass.
* Exposure: 8 h / 2^((dBA - 85) / 3), and never more than the play cap of 240 min.
* Property line: the 1 m level less 20 log10(distance from the loudspeakers) less the loss of the door state.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import argparse
import copy
import json
import math
import os
import re
import sys

from . import dsp_linter
from .ambient_noise_floor_engine import to_yaml

SCHEMA_VERSION = 1
KIND = 'loudness_normalization_dynamics'

# Limits of the inputs, all inclusive.
LUFS, TRUE_PEAK_DBTP, LRA_LU, CREST_DB = (-70.0, 0.0), (-70.0, 12.0), (0.0, 40.0), (0.0, 40.0)
SENSITIVITY_DB = (60.0, 140.0)
LISTENING_M, PROPERTY_M = (0.25, 100.0), (0.25, 2000.0)
LIMIT_DBA = (20.0, 100.0)
MAX_SOURCES, MAX_EXTRA_FILTERS = 64, 8
SOURCE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.\-]{0,39}')

# The hard bounds, all inclusive.
TRUE_PEAK_MAX_DBTP = -1.0
LIMITER_DBFS = (-12.0, -0.1)
SHELF_MAX_Q = math.sqrt(0.5)
SHELF_Q_DEFAULT = 0.707                     # just under the bound
CUT_DB = (-100.0, 0.0)               # deep enough for the trim of any allowed source
EQ_Q, EQ_FREQ_HZ = (0.1, 10.0), (20.0, 20000.0)
TWEETER_HPF_HZ = (800.0, 10000.0)
MAX_PLAYBACK_DURATION_MIN = 240.0

NIOSH_DBA, NIOSH_HOURS, NIOSH_EXCHANGE_DB = 85.0, 8.0, 3.0
C_OFFSET_DB, C_OFFSET_CREST_DB, C_OFFSET_SLOPE, C_OFFSET_RANGE = 8.0, 10.0, 0.5, (4.0, 12.0)

PROFILES = {
    'workshop_background': {'target_lufs': -23.0, 'max_dba': 80.0, 'max_minutes': 240.0, 'period': 'day'},
    'critical_listening': {'target_lufs': -18.0, 'max_dba': 83.0, 'max_minutes': 120.0, 'period': 'day'},
    'weekend_party': {'target_lufs': -14.0, 'max_dba': 90.0, 'max_minutes': 240.0, 'period': 'day'},
    'late_night_quiet': {'target_lufs': -27.0, 'max_dba': 65.0, 'max_minutes': 120.0, 'period': 'night'}}
# Loss of the garage in dB. Low frequencies leak more, so the C-weighted loss is smaller.
DOOR_STATES = {'door_closed_insulated': {'dba': 25.0, 'dbc': 18.0},
               'door_closed_single_steel': {'dba': 18.0, 'dbc': 12.0},
               'door_open': {'dba': 3.0, 'dbc': 2.0}}
MATCHING = ('inventory', 'independent')
PERIODS = ('auto', 'day', 'night')
LAYOUTS = ('stereo', 'biamp')
SAMPLE_RATE_HZ = 48000

ASSUMPTIONS = (
    'Loudness, true peak, loudness range and crest factor are as typed in. Nothing is measured here.',
    'LUFS stands for the RMS level in dBFS and for the A-weighted level; the C-weighted level is a planning estimate.',
    'Free field from 1 m. A hard, closed garage is often several dB louder at the ear: measure with a meter.',
    'EQ, shelves and the limiter are not credited in the levels, so with them the real level is lower.',
    'The exposure counts this session only. Tools and other noise of the day add to it.',
    'Door losses are typical values. The limits of your town may differ and may also limit dBC.')
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'


class LoudnessNormalizationError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a LoudnessNormalizationError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits, code='invalid_argument'):
    """A finite float inside ``limits``; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise LoudnessNormalizationError(f'{name}: must be a finite number from {low:.10g} to {high:.10g}', code)
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise LoudnessNormalizationError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _cut(value, name):
    if type(value) in (int, float) and value > 0:
        raise LoudnessNormalizationError(f'{name}: a boost is refused, only cuts (0 dB or less) are allowed',
                                         'positive_gain')
    return _number(value, name, CUT_DB)


def _minutes(value):
    if type(value) in (int, float) and value > MAX_PLAYBACK_DURATION_MIN:
        raise LoudnessNormalizationError(f'play_minutes: the play cap is {MAX_PLAYBACK_DURATION_MIN:g} min',
                                         'play_cap_exceeded')
    return _number(value, 'play_minutes', (1.0, MAX_PLAYBACK_DURATION_MIN))


def _rows(value, name, sizes):
    if not isinstance(value, (list, tuple)) or len(value) > MAX_EXTRA_FILTERS \
            or any(not isinstance(row, (list, tuple)) or len(row) not in sizes for row in value):
        raise LoudnessNormalizationError(f'{name}: must be a list of at most {MAX_EXTRA_FILTERS} filters with '
                                         f"{' or '.join(map(str, sizes))} values each")
    return value


def _eq(value):
    return [(_number(freq, 'eq frequency', EQ_FREQ_HZ), _number(q, 'eq Q', EQ_Q), _cut(gain, 'eq gain'))
            for freq, q, gain in _rows(value, 'eq', (3,))]


def _shelves(value):
    result = []
    for kind, freq, gain, *rest in _rows(value, 'shelf', (3, 4)):
        q = rest[0] if rest else SHELF_Q_DEFAULT
        if type(q) in (int, float) and q > SHELF_MAX_Q:
            raise LoudnessNormalizationError('shelf Q: must be at most 0.7071', 'unsafe_q')
        result.append((_choice(kind, 'shelf', ('low', 'high')), _number(freq, 'shelf frequency', EQ_FREQ_HZ),
                       _cut(gain, 'shelf gain'), _number(q, 'shelf Q', (0.1, SHELF_MAX_Q))))
    return result


def _sources(value):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_SOURCES:
        raise LoudnessNormalizationError(f'sources: must be a list of 1 to {MAX_SOURCES} sources')
    result = []
    keys = {'name', 'lufs', 'true_peak_dbtp', 'lra_lu', 'crest_db'}
    for item in value:
        if not isinstance(item, dict) or set(item) != keys:
            raise LoudnessNormalizationError(f"sources: each source needs exactly {', '.join(sorted(keys))}")
        name = item['name']
        if type(name) is not str or not SOURCE_NAME.fullmatch(name):
            raise LoudnessNormalizationError('source name: must be 1 to 40 letters, digits, spaces or _ . -')
        if any(name == other['name'] for other in result):
            raise LoudnessNormalizationError(f'source name: {name} is there twice')
        source = {'name': name, 'lufs': _number(item['lufs'], f'{name} LUFS', LUFS),
                  'true_peak_dbtp': _number(item['true_peak_dbtp'], f'{name} true peak', TRUE_PEAK_DBTP),
                  'lra_lu': _number(item['lra_lu'], f'{name} LRA', LRA_LU),
                  'crest_db': _number(item['crest_db'], f'{name} crest factor', CREST_DB)}
        if source['true_peak_dbtp'] < source['lufs']:
            raise LoudnessNormalizationError(f'{name}: the true peak is below the integrated loudness')
        result.append(source)
    return result


def _distances(listening, line):
    listening = _number(listening, 'listening_distance_m', LISTENING_M)
    line = _number(line, 'property_line_m', PROPERTY_M)
    if line < listening:
        raise LoudnessNormalizationError('property_line_m: is closer than listening_distance_m')
    return listening, line


def _tidy(value, digits=2):
    return round(value, digits) + 0.0       # no -0.0


def _floor(value):
    """Two decimals, rounded down, so that rounding never costs headroom."""
    return math.floor(round(value * 100, 6)) / 100 + 0.0


# ---- model ---------------------------------------------------------------------------------------
def normalize(sources, target_lufs, matching='inventory'):
    """The cut-only trims of an inventory: {'target_lufs', 'matched_lufs', 'matching', 'sources'}."""
    sources = _sources(sources)
    target = _number(target_lufs, 'target_lufs', LUFS)
    _choice(matching, 'matching', MATCHING)
    # The loudest each source can be without a boost and with the headroom.
    reach = [min(item['lufs'], item['lufs'] + TRUE_PEAK_MAX_DBTP - item['true_peak_dbtp']) for item in sources]
    matched = min(target, *reach)
    rows = []
    for item, best in zip(sources, reach):
        goal = matched if matching == 'inventory' else min(target, best)
        trim = min(0.0, _floor(goal - item['lufs']))
        peak = item['true_peak_dbtp'] + trim
        rows.append({**item, 'trim_db': trim, 'result_lufs': _tidy(item['lufs'] + trim),
                     'result_true_peak_dbtp': _tidy(peak), 'headroom_db': _tidy(-peak),
                     'reachable_lufs': _tidy(best), 'target_reachable': best >= target - 1e-9,
                     'limited_by': None if best >= target - 1e-9 else
                     'true_peak' if best < item['lufs'] else 'cut_only'})
    return {'target_lufs': target, 'matching': matching, 'matched_lufs': _tidy(matched), 'sources': rows}


def c_offset_db(crest_db):
    """The estimated dBC - dBA of a source."""
    crest = _number(crest_db, 'crest_db', CREST_DB)
    low, high = C_OFFSET_RANGE
    return min(high, max(low, C_OFFSET_DB + C_OFFSET_SLOPE * (C_OFFSET_CREST_DB - crest)))


def listening_spl(lufs, trim_db, sensitivity_db, distance_m):
    """dBA at a distance from the loudspeakers, in a free field."""
    return (_number(lufs, 'lufs', LUFS) + _cut(trim_db, 'trim_db')
            + _number(sensitivity_db, 'sensitivity_db', SENSITIVITY_DB)
            - 20 * math.log10(_number(distance_m, 'distance_m', (LISTENING_M[0], PROPERTY_M[1]))))


def niosh_hours(spl_dba):
    """The NIOSH time limit: 85 dBA for 8 h, halved for every 3 dB."""
    return NIOSH_HOURS / 2 ** ((_number(spl_dba, 'spl_dba', (-200.0, 200.0)) - NIOSH_DBA) / NIOSH_EXCHANGE_DB)


def exposure(spl_dba, play_minutes):
    """The time limit, the allowed minutes and the daily dose of a session."""
    minutes, hours = _minutes(play_minutes), niosh_hours(spl_dba)
    allowed = min(MAX_PLAYBACK_DURATION_MIN, hours * 60)
    return {'spl_dba': _tidy(spl_dba), 'niosh_hours': _tidy(hours, 4), 'play_cap_minutes': MAX_PLAYBACK_DURATION_MIN,
            'allowed_minutes': _floor(allowed), 'requested_minutes': minutes,
            'dose_pct': _tidy(100 * minutes / (hours * 60)), 'exceeded': minutes > allowed + 1e-6}


def property_line_spl(spl_dba, spl_dbc, listening_distance_m, property_line_m, door_state):
    """dBA and dBC at the property line, from the levels at the listener. Both distances are from the loudspeakers."""
    listening, line = _distances(listening_distance_m, property_line_m)
    loss = DOOR_STATES[_choice(door_state, 'door_state', DOOR_STATES)]
    spread = 20 * math.log10(line / listening)
    limits = (-200.0, 200.0)
    return {'dba': _tidy(_number(spl_dba, 'spl_dba', limits) - spread - loss['dba']),
            'dbc': _tidy(_number(spl_dbc, 'spl_dbc', limits) - spread - loss['dbc']),
            'spreading_loss_db': _tidy(spread), 'enclosure_loss_db': dict(loss)}


# ---- configuration -------------------------------------------------------------------------------
def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def build_dsp_config(trim_db, limiter_dbfs=-1.0, master_gain_db=0.0, eq=(), shelves=(), layout='stereo',
                     tweeter_hpf_hz=None):
    """A checked cut-only CamillaDSP configuration as a dict."""
    trim, master = _cut(trim_db, 'trim_db'), _cut(master_gain_db, 'master_gain_db')
    eq, shelves = _eq(eq), _shelves(shelves)
    limiter = _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'limiter_out_of_bounds')
    _choice(layout, 'layout', LAYOUTS)
    if tweeter_hpf_hz is not None and layout != 'biamp':
        raise LoudnessNormalizationError('tweeter_hpf_hz: only goes with the biamp layout', 'conflict')

    filters = {}
    for name, gain in (('loudness_trim', trim), ('master_gain', master)):
        filters[name] = {'type': 'Gain', 'parameters': {'gain': gain, 'scale': 'dB', 'inverted': False,
                                                        'mute': False}}
    for number, (freq, q, gain) in enumerate(eq, 1):
        filters[f'eq_{number}'] = _biquad('Peaking', freq, q, gain)
    for number, (kind, freq, gain, q) in enumerate(shelves, 1):
        filters[f'shelf_{number}'] = _biquad('Lowshelf' if kind == 'low' else 'Highshelf', freq, q, gain)
    common, outputs, mixers, pipeline = list(filters), 2, {}, []
    if layout == 'stereo':
        chains = [([0, 1], common)]
    else:
        outputs = 4                         # 0 and 1 the woofers, 2 and 3 the tweeters
        split = _number(2000.0 if tweeter_hpf_hz is None else tweeter_hpf_hz, 'tweeter_hpf_hz', TWEETER_HPF_HZ,
                        'tweeter_unprotected')
        mixers['route'] = {'channels': {'in': 2, 'out': 4}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)]}
        for name, kind in (('woofer_lowpass', 'LinkwitzRileyLowpass'), ('tweeter_highpass', 'LinkwitzRileyHighpass')):
            filters[name] = {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': split, 'order': 4}}
        chains = [([0, 1], [*common, 'woofer_lowpass']), ([2, 3], [*common, 'tweeter_highpass'])]
        pipeline.append({'type': 'Mixer', 'name': 'route'})
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': [*names, 'limiter']} for channels, names in chains]
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                          'capture': {**device, 'channels': 2, 'device': 'hw:CHANGE_ME_CAPTURE'},
                          'playback': {**device, 'channels': outputs, 'device': 'hw:CHANGE_ME_PLAYBACK'}},
              'filters': filters, **({'mixers': mixers} if mixers else {}), 'pipeline': pipeline}
    assert_safe_config(config)
    return config


_FILTER_SHAPES = {      # (filter type, subtype) and the parameters of each filter this module writes
    ('Gain', None): {'gain', 'scale', 'inverted', 'mute'},
    ('Limiter', None): {'clip_limit', 'soft_clip'},
    **{('Biquad', kind): {'type', 'freq', 'q', 'gain'} for kind in ('Peaking', 'Lowshelf', 'Highshelf')},
    **{('BiquadCombo', kind): {'type', 'freq', 'order'} for kind in ('LinkwitzRileyHighpass', 'LinkwitzRileyLowpass')}}


def assert_safe_config(config):
    """Refuse a configuration of this module that breaks a hard bound. True if it holds them all."""
    def refuse(message, code):
        raise LoudnessNormalizationError(f'config: {message}', code)

    if config.get('processors') or config['devices'].get('volume_limit') != 0:
        refuse('processors and volume faders above 0 dB are not allowed', 'positive_gain')
    for index, step in enumerate(config['pipeline']):
        if step.get('bypassed') or step['type'] != 'Filter' and (step['type'] != 'Mixer' or index):
            refuse('the pipeline has a step that this module does not write', 'positive_gain')
    filters = config['filters']
    for name, item in filters.items():
        parameters = item['parameters']
        # Only what this module writes: other filters, and a linear scale, can add gain without a positive 'gain'.
        if set(parameters) != _FILTER_SHAPES.get((item['type'], parameters.get('type'))) \
                or parameters.get('scale', 'dB') != 'dB':
            refuse(f'{name} is not a filter of this module', 'positive_gain')
        if 'gain' in parameters:
            _cut(parameters['gain'], f'config: {name} gain')
        if 'freq' in parameters:
            _number(parameters['freq'], f'config: {name} frequency', EQ_FREQ_HZ)
        if parameters.get('type') in ('Lowshelf', 'Highshelf'):
            _number(parameters['q'], f'config: {name} Q', (0.1, SHELF_MAX_Q), 'unsafe_q')
        elif 'q' in parameters:
            _number(parameters['q'], f'config: {name} Q', EQ_Q, 'unsafe_q')
        if parameters.get('order', 4) != 4:
            refuse(f'{name} is not a fourth order crossover', 'positive_gain')
        if item['type'] == 'Limiter':
            _number(parameters['clip_limit'], f'config: {name}', LIMITER_DBFS, 'limiter_out_of_bounds')
    for mixer in config.get('mixers', {}).values():
        for row in mixer['mapping']:
            if len(row['sources']) != 1:
                refuse(f"mixer output {row['dest']} adds sources", 'positive_gain')
            _cut(row['sources'][0]['gain'], 'config: mixer gain')
    outputs = config['devices']['playback']['channels']
    for channel in range(outputs):
        names = [name for step in config['pipeline'] if step['type'] == 'Filter' and channel in step['channels']
                 for name in step['names']]
        if not names or filters[names[-1]]['type'] != 'Limiter':
            refuse(f'output {channel} does not end in a limiter', 'limiter_out_of_bounds')
        if outputs == 4 and channel >= 2 and not any(
                filters[name]['parameters'].get('type') == 'LinkwitzRileyHighpass'
                and filters[name]['parameters']['freq'] >= TWEETER_HPF_HZ[0] for name in names):
            refuse('a tweeter has no high-pass at 800 Hz or above', 'tweeter_unprotected')
    return True


def lint_options(layout):
    """The options of ``dsp_linter.lint_dsp_config`` that fit a configuration of this module."""
    options = {'speaker_mode': _choice(layout, 'layout', LAYOUTS)}
    if layout == 'biamp':
        options['tweeter_channels'] = [2, 3]
    return options


# ---- report --------------------------------------------------------------------------------------
def analyze(sources, profile='workshop_background', target_lufs=None, matching='inventory', sensitivity_db=100.0,
            listening_distance_m=2.5, property_line_m=15.0, door_state='door_closed_insulated', period='auto',
            daytime_limit_dba=55.0, nighttime_limit_dba=45.0, play_minutes=None, limiter_dbfs=-1.0,
            master_gain_db=0.0, eq=(), shelves=(), layout='stereo', tweeter_hpf_hz=None, config_source=None):
    """The whole report, with the configuration in ``config`` and ``yaml``."""
    master = _cut(master_gain_db, 'master_gain_db')     # first, so that a boost is named as the reason
    _eq(eq), _shelves(shelves)
    limits = PROFILES[_choice(profile, 'profile', PROFILES)]
    minutes = _minutes(limits['max_minutes'] if play_minutes is None else play_minutes)
    listening, line = _distances(listening_distance_m, property_line_m)
    _choice(door_state, 'door_state', DOOR_STATES)
    if _choice(period, 'period', PERIODS) == 'auto':
        period = limits['period']
    ordinance = {'day': _number(daytime_limit_dba, 'daytime_limit_dba', LIMIT_DBA),
                 'night': _number(nighttime_limit_dba, 'nighttime_limit_dba', LIMIT_DBA)}
    levels = normalize(sources, limits['target_lufs'] if target_lufs is None else target_lufs, matching)
    rows = levels['sources']
    for row in rows:
        spl = listening_spl(row['lufs'], row['trim_db'], sensitivity_db, listening) + master
        loud = spl + c_offset_db(row['crest_db'])
        row.update(spl_dba=_tidy(spl), spl_dbc=_tidy(loud), loud_passage_dba=_tidy(spl + row['lra_lu'] / 2),
                   property_line=property_line_spl(spl, loud, listening, line, door_state))
    # The loudest source stands for the whole session.
    dba, dbc = max(row['spl_dba'] for row in rows), max(row['spl_dbc'] for row in rows)
    heard = exposure(dba, minutes)
    outside = {**property_line_spl(dba, dbc, listening, line, door_state), 'period': period,
               'limit_dba': ordinance[period]}
    outside['margin_db'] = _tidy(outside['limit_dba'] - outside['dba'])
    outside['exceeded'] = outside['dba'] > outside['limit_dba']

    # One stream plays at a time, so a configuration has one trim. The deepest one keeps the headroom of every source.
    if config_source is None:
        chosen = min(rows, key=lambda row: row['trim_db'])
    else:
        chosen = next(row for row in rows
                      if row['name'] == _choice(config_source, 'config_source', [item['name'] for item in rows]))
    config = build_dsp_config(chosen['trim_db'], limiter_dbfs, master, eq, shelves, layout, tweeter_hpf_hz)
    lint = dsp_linter.lint_dsp_config(config, **lint_options(layout))
    ceiling = config['filters']['limiter']['parameters']['clip_limit']

    findings, advice = [], []

    def add(warn, code, message, tip=None):
        findings.append({'severity': 'warn' if warn else 'pass', 'code': code, 'message': message})
        if warn and tip:
            advice.append(tip)

    short = [row['name'] for row in rows if not row['target_reachable']]
    if short:
        what = (f"every source is cut to {levels['matched_lufs']:g} LUFS instead" if matching == 'inventory'
                else 'these play quieter than the others')
        add(False, 'TARGET_NOT_REACHED', f"{', '.join(short)} cannot reach {levels['target_lufs']:g} LUFS without a "
            f'boost or with 1 dB of headroom; {what}.')
    add(False, 'TRUE_PEAK_OK', f"The highest true peak after the trims is "
        f"{max(row['result_true_peak_dbtp'] for row in rows):g} dBTP.")
    if any(row['result_true_peak_dbtp'] + master > ceiling for row in rows):
        add(False, 'LIMITER_WORKS', f'The limiter at {ceiling:g} dBFS can act on the peaks of some sources.')
    if any(row['trim_db'] != chosen['trim_db'] for row in rows):
        add(False, 'CONFIG_TRIM', f"The configuration has the trim of {chosen['name']} ({chosen['trim_db']:g} dB) and "
            'fits that source; write one for each other source with --config-source.')
    add(dba > limits['max_dba'], 'PROFILE_LEVEL',
        f"{dba:g} dBA at the listener, the profile allows {limits['max_dba']:g} dBA.", 'Turn the amplifier down.')
    add(minutes > limits['max_minutes'], 'PROFILE_DURATION',
        f"{minutes:g} min asked, the profile allows {limits['max_minutes']:g} min.", 'Plan a shorter session.')
    add(heard['exceeded'], 'HEARING_EXPOSURE',
        f"{minutes:g} min asked, {heard['allowed_minutes']:g} min allowed at {dba:g} dBA.",
        f"Turn down, or stop after {heard['allowed_minutes']:g} min.")
    add(outside['exceeded'], 'PROPERTY_LINE',
        f"{outside['dba']:g} dBA and {outside['dbc']:g} dBC at {line:g} m, the {period} limit is "
        f"{outside['limit_dba']:g} dBA.",
        'Close the door or turn down.' if door_state == 'door_open' else 'Turn down.')
    add(lint['verdict'] != 'pass', 'DSP_LINT', f"The DSP linter says {lint['verdict']}: {len(lint['violations'])} "
        f"violations, {len(lint['warnings'])} warnings.", 'Do not load this configuration.')
    advice.append('Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.')
    ok = all(item['severity'] == 'pass' for item in findings)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
            'ok': ok, 'status': 'pass' if ok else 'warn', 'profile': {'name': profile, **limits},
            'inputs': {'sensitivity_db': float(sensitivity_db), 'listening_distance_m': listening,
                       'property_line_m': line, 'door_state': door_state, 'master_gain_db': master,
                       'daytime_limit_dba': ordinance['day'], 'nighttime_limit_dba': ordinance['night']},
            'normalization': levels, 'listening': {'spl_dba': dba, 'spl_dbc': dbc}, 'exposure': heard,
            'property_line': outside, 'limiter_dbfs': ceiling, 'layout': layout, 'config_source': chosen['name'],
            'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'findings': findings,
            'recommendations': advice, 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE,
            'config': config, 'yaml': to_yaml(config)}


# ---- presets -------------------------------------------------------------------------------------
def _source(name, lufs, peak, lra, crest):
    return {'name': name, 'lufs': lufs, 'true_peak_dbtp': peak, 'lra_lu': lra, 'crest_db': crest}


_MIXED = [_source('modern_pop', -7.0, 0.8, 4.0, 7.0), _source('indie_rock', -10.0, -0.2, 6.0, 10.0),
          _source('jazz_trio', -18.0, -1.5, 12.0, 16.0), _source('podcast', -16.0, -1.0, 5.0, 14.0)]
PRESETS = {
    'mixed_spotify_workshop': {
        'description': 'a mixed streaming playlist while working, single steel door closed',
        'settings': {'sources': _MIXED, 'profile': 'workshop_background', 'sensitivity_db': 105.0,
                     'door_state': 'door_closed_single_steel'}},
    'late_night_door_closed_suburban': {
        'description': 'quiet late session, insulated door closed, bass shelved down for the neighbors',
        'settings': {'sources': _MIXED, 'profile': 'late_night_quiet', 'sensitivity_db': 95.0,
                     'property_line_m': 12.0, 'shelves': [['low', 80.0, -4.0, 0.707]]}},
    'weekend_party_door_open_check': {
        'description': 'a daytime party with the door open, to see what the neighbors get',
        'settings': {'sources': [_source('edm', -7.0, 0.5, 4.0, 7.0), _source('hip_hop', -8.5, 0.2, 5.0, 8.0),
                                 _source('classic_rock', -13.0, -1.0, 7.0, 12.0)],
                     'profile': 'weekend_party', 'sensitivity_db': 108.0, 'listening_distance_m': 3.0,
                     'property_line_m': 12.0, 'door_state': 'door_open'}},
    'dynamic_vinyl_and_edm_playlist': {
        'description': 'quiet vinyl transfers next to brickwalled EDM; everything follows the vinyl',
        'settings': {'sources': [_source('vinyl_jazz', -18.0, 0.0, 14.0, 18.0), _source('edm', -7.0, 1.0, 3.0, 7.0),
                                 _source('vinyl_soul', -16.0, -2.0, 10.0, 14.0)],
                     'profile': 'critical_listening'}},
    'unsafe_positive_gain_boost': {
        'description': 'a request for 3 dB of digital boost, which is refused',
        'settings': {'sources': _MIXED, 'master_gain_db': 3.0}},
    'unsafe_play_cap_exceeded': {
        'description': 'a request to play for 300 minutes, which is refused',
        'settings': {'sources': _MIXED, 'play_minutes': 300.0}}}
DEFAULT_PRESET = 'mixed_spotify_workshop'


def list_presets():
    """All presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_settings(name):
    """The arguments of ``analyze`` for a preset. Hyphens in the name are taken for underscores."""
    name = name.replace('-', '_') if type(name) is str else name
    return list_presets()[_choice(name, 'preset', PRESETS)]['settings']


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _float(text, name):
    try:
        return float(text)                  # nan and inf are refused by the range checks
    except ValueError:
        raise LoudnessNormalizationError(f'{name}: must be a number') from None


_NUMBERS = (('target-lufs', 'instead of the target of the profile'),
            ('sensitivity-db', 'dB SPL at 1 m for 0 dBFS at your volume setting (default 100)'),
            ('listening-distance-m', 'from the loudspeakers (default 2.5)'),
            ('property-line-m', 'from the loudspeakers (default 15)'),
            ('daytime-limit-dba', 'default 55'), ('nighttime-limit-dba', 'default 45'),
            ('play-minutes', '1 to 240 (default: the maximum of the profile)'),
            ('limiter-dbfs', '-12 to -0.1 (default -1)'), ('master-gain-db', '0 or less (default 0)'),
            ('tweeter-hpf-hz', 'biamp only, 800 to 10000 (default 2000)'))
_WORDS = (('profile', PROFILES), ('matching', MATCHING), ('door-state', DOOR_STATES), ('period', PERIODS),
          ('layout', LAYOUTS))


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.loudness_normalization_dynamics_engine', allow_abbrev=False,
                     description='Cut-only loudness normalization, hearing exposure and property-line level. '
                                 'Read-only.',
                     epilog='Exit status: 0 pass, 1 flagged (level, exposure or ordinance), 2 refused.')
    parser.add_argument('--preset', metavar='NAME',
                        help=f'the start values (default {DEFAULT_PRESET}, unless there is a --source); see '
                             '--list-presets')
    parser.add_argument('--list-presets', action='store_true', help='print the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true', help='print the CamillaDSP configuration')
    parser.add_argument('--source', metavar='NAME:LUFS:DBTP:LRA:CREST', action='append', default=[],
                        help='a source; repeatable; replaces those of the preset')
    for name, allowed in _WORDS:
        parser.add_argument('--' + name, metavar='NAME', help=', '.join(allowed))
    for name, text in _NUMBERS:
        parser.add_argument('--' + name, metavar='N', help=text)
    parser.add_argument('--eq', metavar='F:Q:G', action='append', default=[], help='a peaking cut; repeatable')
    parser.add_argument('--shelf', metavar='low|high:F:G[:Q]', action='append', default=[],
                        help='a shelf cut; repeatable')
    parser.add_argument('--config-source', metavar='NAME',
                        help='the source whose trim goes into the configuration (default: the deepest cut)')
    return parser


def _settings(options):
    name = options['preset']
    settings = {} if name is None and options['source'] else preset_settings(DEFAULT_PRESET if name is None else name)
    if options['source']:
        settings['sources'] = []
        for text in options['source']:
            label, *numbers = text.split(':')
            if len(numbers) != 4:
                raise LoudnessNormalizationError('source: must be NAME:LUFS:DBTP:LRA:CREST')
            settings['sources'].append(_source(label, *(_float(number, 'source') for number in numbers)))
    for key in [name.replace('-', '_') for name, _ in _WORDS] + ['config_source']:
        if options[key] is not None:
            settings[key] = options[key]
    for key in (name.replace('-', '_') for name, _ in _NUMBERS):
        if options[key] is not None:
            settings[key] = _float(options[key], key)
    if options['eq']:
        settings['eq'] = [[_float(part, 'eq') for part in text.split(':')] for text in options['eq']]
    if options['shelf']:
        settings['shelves'] = []
        for text in options['shelf']:
            kind, *numbers = text.split(':')
            settings['shelves'].append([kind, *(_float(number, 'shelf') for number in numbers)])
    return settings


def _findings(report):
    return ['Findings:', *(f"  [{item['severity'].upper()}] {item['code']}: {item['message']}"
                           for item in report['findings']),
            'Recommendations:', *(f'  - {text}' for text in report['recommendations'])]


def _text(report):
    levels, heard, outside = report['normalization'], report['exposure'], report['property_line']
    width = max(6, *(len(row['name']) for row in levels['sources']))
    lines = [f"Loudness normalization: {report['status'].upper()} ({report['profile']['name']})",
             f"  Target         {levels['target_lufs']:g} LUFS, matched at {levels['matched_lufs']:g} LUFS "
             f"({levels['matching']})" if levels['matching'] == 'inventory' else
             f"  Target         {levels['target_lufs']:g} LUFS (independent)",
             f"  Listener       {report['listening']['spl_dba']:g} dBA, {report['listening']['spl_dbc']:g} dBC at "
             f"{report['inputs']['listening_distance_m']:g} m",
             f"  Exposure       {heard['requested_minutes']:g} min asked, {heard['allowed_minutes']:g} min allowed "
             f"(NIOSH {heard['niosh_hours']:.4g} h, play cap {heard['play_cap_minutes']:g} min)",
             f"  Property line  {outside['dba']:g} dBA, {outside['dbc']:g} dBC at "
             f"{report['inputs']['property_line_m']:g} m, {report['inputs']['door_state']}; {outside['period']} limit "
             f"{outside['limit_dba']:g} dBA",
             f"  Limiter        {report['limiter_dbfs']:g} dBFS",
             f"  {'Source':<{width}}   LUFS   dBTP  trim dB  new LUFS  new dBTP"]
    lines += [f"  {row['name']:<{width}} {row['lufs']:>6g} {row['true_peak_dbtp']:>6g} {row['trim_db']:>8g} "
              f"{row['result_lufs']:>9g} {row['result_true_peak_dbtp']:>9g}" for row in levels['sources']]
    return '\n'.join([*lines, *_findings(report), report['safety_note']])


def _yaml_text(report):
    """The configuration, with the verdict as comments, so that the output can be saved as it is."""
    head = [f"Cut-only CamillaDSP, {report['layout']}, trimmed for {report['config_source']}: "
            f"{report['status'].upper()}", *_findings(report), report['safety_note']]
    return '\n'.join([*('# ' + line for line in head), report['yaml'].rstrip('\n')])


def main(argv=None):
    """Run the command. 0 is pass, 1 flagged, 2 refused."""
    options = vars(_parser().parse_args(argv))
    if options['list_presets']:
        _emit(json.dumps(list_presets(), indent=2) if options['json'] else '\n'.join(
            ['Presets:', *(f"  {name:<32} {item['description']}" for name, item in PRESETS.items())]))
        return 0
    try:
        report = analyze(**_settings(options))
    except LoudnessNormalizationError as error:
        print(f'error: {error.code}: {error.message}', file=sys.stderr)
        if options['json']:
            _emit(json.dumps(error_payload(error), indent=2))
        return 2
    if options['json']:
        _emit(json.dumps(report, indent=2, allow_nan=False))
    else:
        _emit(_yaml_text(report) if options['yaml'] else _text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
