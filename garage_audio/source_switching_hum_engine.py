"""Multi-source input gain matching and ground loop hum diagnosis for a garage (stdlib only).

``analyze`` takes an inventory of analog and digital sources and, if measured, the hum peaks at the capture input. It
gives the level of every source at the ADC, a cut-only trim that makes them equally loud, a hum diagnosis and a checked
CamillaDSP configuration for one of them. ``analyze_preset`` does the same with the values of a preset.

Levels:

* 0 dBu is sqrt(0.6) = 0.7746 V RMS and 0 dBV is 1 V RMS, so +4 dBu (1.228 V) is 11.78 dB above -10 dBV (0.3162 V).
* An analog source reaches 20 * log10(Vrms / Vrms of ``adc_max_dbu``) dBFS. A digital source is stated in dBFS and does
  not pass the ADC; it is judged by the same numbers, so that all sources can be compared.
* Peak = nominal + ``crest_db``. Clipping headroom = 0 - peak: WARN below 6 dB, CRITICAL below 1 dB.
* SNR = nominal - ``adc_noise_dbfs``. For a digital source it only says how it compares with the analog ones.
* Trim = lowest nominal - own nominal, so it is never above 0 dB and every aligned nominal level is the same. A
  ``requested_gain_db`` is a cut the source has to get at least: it can lower the common level, never raise a source.
  The levels are nominal ones: programme material still differs from record to record.

Hum, from the peaks at 1, 2, 3 and 5 times the mains frequency in dB above the noise floor. A peak counts from 10 dB on:

* ``ground_loop_hum``: f1 counts and f1 >= f2.
* ``power_supply_rectifier_ripple``: f2 counts and f2 > f1 + 3 dB.
* ``dimmer_or_motor_buzz``: f3 or f5 counts and is above f1.
* If more than one of them fits, the one with the highest peak of its own (f1, f2, or the higher of f3 and f5) is the
  diagnosis and the others are listed; a tie goes to the first in the order above.
* None fits: ``unclassified_hum`` if any peak counts, else ``no_significant_hum``.

Read-only: nothing here opens a device or a network connection, plays or applies anything.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys

from . import dsp_linter

SCHEMA_VERSION = 1
KIND = 'source_switching_hum'

DBU_REF_VRMS = math.sqrt(0.6)               # 1 mW into 600 ohm
DBV_REF_VRMS = 1.0
DEFAULT_ADC_MAX_DBU, DEFAULT_ADC_NOISE_DBFS = 18.0, -108.0
HEADROOM_WARN_DB, HEADROOM_CRITICAL_DB = 6.0, 1.0       # below, not on, them

# The defaults of each kind. Analog levels are in the usual unit of the kind; the crest is peak above nominal.
SOURCE_KINDS = {
    'digital_stream': {'path': 'digital', 'unit': 'dbfs', 'level': -14.0, 'crest_db': 13.0,
                       'description': 'streaming at about -14 dBFS with peaks near -1 dBFS'},
    'consumer_rca_minus10dbv': {'path': 'analog', 'unit': 'dbv', 'level': -10.0, 'crest_db': 14.0,
                                'description': 'unbalanced consumer line level, -10 dBV'},
    'pro_balanced_plus4dbu': {'path': 'analog', 'unit': 'dbu', 'level': 4.0, 'crest_db': 20.0,
                              'description': 'balanced professional line level, +4 dBu'},
    'turntable_phono_preamp': {'path': 'analog', 'unit': 'dbv', 'level': -10.0, 'crest_db': 16.0,
                               'description': 'phono preamp output near consumer level, with room for clicks'},
    'tv_optical_dac': {'path': 'digital', 'unit': 'dbfs', 'level': -24.0, 'crest_db': 20.0,
                       'description': 'TV over optical: broadcast loudness of about -24 dBFS, peaks near -4 dBFS'},
    'bluetooth_receiver': {'path': 'digital', 'unit': 'dbfs', 'level': -16.0, 'crest_db': 14.0,
                           'description': 'digital output of a Bluetooth receiver, peaks near -2 dBFS'}}
ANALOG_UNITS = ('dbu', 'dbv', 'vrms')
UNITS = (*ANALOG_UNITS, 'dbfs')
SOURCE_FIELDS = ('kind', 'name', *UNITS, 'crest_db', 'requested_gain_db')

# Hum.
MAINS_HZ = (50.0, 60.0)
HARMONICS = (('f1', 1), ('f2', 2), ('f3', 3), ('f5', 5))
HUM_SIGNIFICANT_DB, RIPPLE_MARGIN_DB = 10.0, 3.0
HUM_ADVICE = {
    'ground_loop_hum': (
        'Connect the source with a balanced TRS or XLR cable where both ends have it.',
        'Otherwise put an isolation transformer or a signal ground lift into the audio line. Never lift or remove the '
        'protective earth of a mains plug.',
        'Feed the source, the interface and the amplifier from one shared outlet strip.'),
    'power_supply_rectifier_ripple': (
        'Run the source from a battery or another supply for a moment: if the hum goes, the supply is the cause.',
        'Replace the noisy wall-wart or switching supply by a linear or clean, regulated one.'),
    'dimmer_or_motor_buzz': (
        'Move the audio gear off the circuit that LED dimmers, fluorescent lights, motors or chargers share.',
        'Switch the dimmers, lights and chargers off one by one to find the one that buzzes.',
        'Keep the audio cables away from mains cables, and cross them at a right angle.'),
    'unclassified_hum': (
        'Unplug the sources one by one and measure again: the pattern fits no single cause.',),
    'no_significant_hum': ()}
HUM_TEXT = {
    'ground_loop_hum': 'the mains frequency itself dominates, which points to a ground loop',
    'power_supply_rectifier_ripple': 'twice the mains frequency dominates, which points to ripple of a power supply',
    'dimmer_or_motor_buzz': 'odd harmonics dominate, which points to a dimmer, a light, a motor or a charger',
    'unclassified_hum': 'there is hum, but the pattern fits no single cause',
    'no_significant_hum': f'no peak is {HUM_SIGNIFICANT_DB:g} dB or more above the noise floor'}

# The hard bounds, all inclusive.
LIMITER_DBFS = (-12.0, -0.1)
NOTCH_Q = (12.0, 100.0)
NOTCH_GAIN_DB = (-24.0, 0.0)
DEFAULT_LIMITER_DBFS, DEFAULT_NOTCH_Q, AUTO_NOTCH_MAX_DB = -1.0, 30.0, 18.0
LIMITS = {'adc_max_dbu': (-10.0, 40.0), 'adc_noise_dbfs': (-160.0, -40.0), 'dbu': (-60.0, 40.0),
          'dbv': (-60.0, 40.0), 'vrms': (0.001, 100.0), 'dbfs': (-80.0, 0.0), 'crest_db': (0.0, 40.0),
          'requested_gain_db': (-60.0, 0.0), 'hum': (-60.0, 120.0)}
MAX_SOURCES, MAX_NAME = 16, 64
SAMPLE_RATE_HZ = 48000
LINT_OPTIONS = {'speaker_mode': 'stereo'}

STATUSES = ('pass', 'warn', 'critical')
ASSUMPTIONS = (
    'Levels and hum peaks are the ones typed in, or the defaults of the kind. Nothing is measured here.',
    'The hum peaks belong to the active source, measured at the capture input with the source connected and silent.',
    'The hum diagnosis is a pattern match and says where to look first. It is no proof of the cause.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Never remove the protective earth of a mains '
               'plug to stop hum.')


class SourceSwitchingHumError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SourceSwitchingHumError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float):
        raise SourceSwitchingHumError(f'{name}: must be a number')
    if not abs(value) <= sys.float_info.max:                # NaN fails every comparison
        raise SourceSwitchingHumError(f'{name}: must be finite', 'non_finite_number')
    return float(value) + 0.0               # no -0.0


def _number(value, name, limits, code='invalid_argument'):
    number, (low, high) = _finite(value, name), limits
    if not low <= number <= high:
        raise SourceSwitchingHumError(f'{name}: must be from {low:.10g} to {high:.10g}', code)
    return number


def _cut(value, name, limits):
    if _finite(value, name) > 0:
        raise SourceSwitchingHumError(f'{name}: only cuts are allowed, 0 dB or less', 'positive_gain')
    return _number(value, name, limits)


def _mains(value):
    mains = _finite(value, 'mains_hz')
    if mains not in MAINS_HZ:
        raise SourceSwitchingHumError('mains_hz: must be exactly 50 or 60', 'invalid_mains_hz')
    return mains


def _name(value, label):
    if type(value) is not str or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise SourceSwitchingHumError(f'{label}: must be 1 to {MAX_NAME} printable characters')
    return value.strip()


def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


# ---- levels --------------------------------------------------------------------------------------
def _to_vrms(level_db, reference, name):
    try:
        volts = reference * 10 ** (_finite(level_db, name) / 20)
    except OverflowError:
        volts = math.inf
    if not 0 < volts < math.inf:
        raise SourceSwitchingHumError(f'{name}: is out of range')
    return volts


def _from_vrms(vrms, reference):
    if _finite(vrms, 'vrms') <= 0:
        raise SourceSwitchingHumError('vrms: must be above 0', 'non_positive_vrms')
    return 20 * (math.log10(vrms) - math.log10(reference))


def dbu_to_vrms(dbu):
    """Volts RMS of a level in dBu."""
    return _to_vrms(dbu, DBU_REF_VRMS, 'dbu')


def dbv_to_vrms(dbv):
    """Volts RMS of a level in dBV."""
    return _to_vrms(dbv, DBV_REF_VRMS, 'dbv')


def vrms_to_dbu(vrms):
    """dBu of a level in volts RMS, which has to be above 0."""
    return _from_vrms(vrms, DBU_REF_VRMS)


def vrms_to_dbv(vrms):
    """dBV of a level in volts RMS, which has to be above 0."""
    return _from_vrms(vrms, DBV_REF_VRMS)


def vrms_to_dbfs(vrms, adc_max_dbu=DEFAULT_ADC_MAX_DBU):
    """dBFS of an analog level at an ADC that clips at ``adc_max_dbu``."""
    return _from_vrms(vrms, dbu_to_vrms(_number(adc_max_dbu, 'adc_max_dbu', LIMITS['adc_max_dbu'])))


def headroom_status(headroom_db):
    """pass, warn (below 6 dB) or critical (below 1 dB)."""
    headroom = _finite(headroom_db, 'headroom_db')
    return 'critical' if headroom < HEADROOM_CRITICAL_DB else 'warn' if headroom < HEADROOM_WARN_DB else 'pass'


def _source(item, index):
    """The checked fields of one source, with the defaults of its kind."""
    label = f'source {index + 1}'
    if not isinstance(item, dict):
        raise SourceSwitchingHumError(f'{label}: must be a mapping with a kind')
    unknown = [str(key) for key in item if key not in SOURCE_FIELDS]
    if unknown:
        raise SourceSwitchingHumError(f"{label}: unknown field {', '.join(unknown)}")
    kind = item.get('kind')
    if type(kind) is not str or kind not in SOURCE_KINDS:
        raise SourceSwitchingHumError(f"{label}: kind must be one of {', '.join(SOURCE_KINDS)}", 'unknown_source_kind')
    spec = SOURCE_KINDS[kind]
    name = _name(item.get('name', kind), f'{label} name')
    allowed = ANALOG_UNITS if spec['path'] == 'analog' else ('dbfs',)
    stated = [unit for unit in UNITS if unit in item]
    if len(stated) > 1 or any(unit not in allowed for unit in stated):
        raise SourceSwitchingHumError(f"{label}: the level of a {spec['path']} source is one of {', '.join(allowed)}")
    unit = stated[0] if stated else spec['unit']
    level = _finite(item.get(unit, spec['level']), f'{label} {unit}')
    if unit == 'vrms' and level <= 0:
        raise SourceSwitchingHumError(f'{label} vrms: must be above 0', 'non_positive_vrms')
    level = _number(level, f'{label} {unit}', LIMITS[unit])
    crest = _number(item.get('crest_db', spec['crest_db']), f'{label} crest_db', LIMITS['crest_db'])
    if spec['path'] == 'digital' and level + crest > 1e-9:
        raise SourceSwitchingHumError(f'{label}: dbfs plus crest_db is above 0 dBFS, which no digital source can reach')
    gain = _cut(item.get('requested_gain_db', 0.0), f'{label} requested_gain_db', LIMITS['requested_gain_db'])
    return {'name': name, 'kind': kind, 'path': spec['path'], 'unit': unit, 'level': level, 'crest_db': crest,
            'requested_gain_db': gain}


def _vrms(source):
    if source['path'] == 'digital':
        return None
    return {'dbu': dbu_to_vrms, 'dbv': dbv_to_vrms, 'vrms': float}[source['unit']](source['level'])


def align_sources(sources, adc_max_dbu=DEFAULT_ADC_MAX_DBU, adc_noise_dbfs=DEFAULT_ADC_NOISE_DBFS):
    """One row per source: levels at the ADC, headroom, SNR and the cut-only trim to the quietest source."""
    adc_max = _number(adc_max_dbu, 'adc_max_dbu', LIMITS['adc_max_dbu'])
    noise = _number(adc_noise_dbfs, 'adc_noise_dbfs', LIMITS['adc_noise_dbfs'])
    if not isinstance(sources, (list, tuple)):
        raise SourceSwitchingHumError('sources: must be a list')
    if not sources:
        raise SourceSwitchingHumError('sources: at least one source is needed', 'empty_sources')
    if len(sources) > MAX_SOURCES:
        raise SourceSwitchingHumError(f'sources: at most {MAX_SOURCES} are allowed')
    checked = [_source(item, index) for index, item in enumerate(sources)]
    names = [source['name'] for source in checked]
    twice = sorted({name for name in names if names.count(name) > 1})
    if twice:
        raise SourceSwitchingHumError(f"sources: every source needs its own name, but {', '.join(twice)} is repeated")
    rows = []
    for source in checked:
        volts = _vrms(source)
        # Rounded once, here, so that the reported numbers add up exactly.
        nominal = _tidy(source['level'] if volts is None else vrms_to_dbfs(volts, adc_max))
        peak = _tidy(nominal + source['crest_db'])
        rows.append({**source, 'vrms': None if volts is None else _tidy(volts, 6), 'nominal_dbfs': nominal,
                     'peak_dbfs': peak, 'headroom_db': _tidy(-peak), 'headroom_status': headroom_status(_tidy(-peak)),
                     'snr_db': _tidy(nominal - noise)})
    target = min(_tidy(row['nominal_dbfs'] + row['requested_gain_db']) for row in rows)
    for row in rows:
        row['trim_db'] = _tidy(target - row['nominal_dbfs'])
        row['aligned_nominal_dbfs'] = _tidy(row['nominal_dbfs'] + row['trim_db'])
        row['aligned_peak_dbfs'] = _tidy(row['peak_dbfs'] + row['trim_db'])
    return rows


# ---- hum -----------------------------------------------------------------------------------------
def classify_hum(f1, f2, f3, f5, mains_hz=60.0):
    """The diagnosis of four peaks in dB above the noise floor. The rules are at the top of this module."""
    mains = _mains(mains_hz)
    peaks = {name: _number(value, name, LIMITS['hum']) for (name, _), value in zip(HARMONICS, (f1, f2, f3, f5))}
    odd = max(peaks['f3'], peaks['f5'])
    fits = []
    if peaks['f1'] >= HUM_SIGNIFICANT_DB and peaks['f1'] >= peaks['f2']:
        fits.append(('ground_loop_hum', peaks['f1']))
    if peaks['f2'] >= HUM_SIGNIFICANT_DB and peaks['f2'] > peaks['f1'] + RIPPLE_MARGIN_DB:
        fits.append(('power_supply_rectifier_ripple', peaks['f2']))
    if odd >= HUM_SIGNIFICANT_DB and odd > peaks['f1']:
        fits.append(('dimmer_or_motor_buzz', odd))
    if fits:
        diagnosis = max(fits, key=lambda item: item[1])[0]          # the first one of a tie
    else:
        diagnosis = ('unclassified_hum' if max(peaks.values()) >= HUM_SIGNIFICANT_DB else 'no_significant_hum')
    return {'mains_hz': mains, 'classification': diagnosis, 'significant': diagnosis != 'no_significant_hum',
            'also_fits': [name for name, _ in fits if name != diagnosis],
            'harmonics': [{'name': name, 'freq_hz': mains * times, 'above_floor_db': peaks[name],
                           'significant': peaks[name] >= HUM_SIGNIFICANT_DB} for name, times in HARMONICS],
            'description': HUM_TEXT[diagnosis], 'recommendations': list(HUM_ADVICE[diagnosis])}


def hum_notches(hum, q=DEFAULT_NOTCH_Q, gain_db=None):
    """Temporary cuts at f1 and f2 where the peak counts. Without ``gain_db`` a cut is as deep as the peak, to 18 dB."""
    width = _number(q, 'notch_q', NOTCH_Q, 'unsafe_q')
    gain = None if gain_db is None else _cut(gain_db, 'notch_gain_db', NOTCH_GAIN_DB)
    return [{'freq_hz': item['freq_hz'], 'q': width, 'temporary': True,
             'gain_db': -min(item['above_floor_db'], AUTO_NOTCH_MAX_DB) if gain is None else gain}
            for item in hum['harmonics'][:2] if item['significant']]


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(trim_db, notches=(), limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """A checked stereo configuration: the trim, the temporary notches and the limiter as the last filter."""
    limiter = _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'limiter_out_of_bounds')
    trim = _cut(trim_db, 'trim_db', (-150.0, 0.0))
    filters = {'source_trim': {'type': 'Gain', 'parameters': {'gain': trim}}}
    for notch in notches:
        filters[f"TEMPORARY_hum_notch_{notch['freq_hz']:g}hz"] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': notch['freq_hz'], 'q': notch['q'], 'gain': notch['gain_db']}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 2, 'format': 'S32_LE'}
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                          'capture': {**device, 'device': 'hw:CHANGE_ME_CAPTURE'},
                          'playback': {**device, 'device': 'hw:CHANGE_ME_PLAYBACK'}},
              'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}
    assert_safe_config(config)
    return config


def assert_safe_config(config):
    """Refuse a configuration that is not one of this module or breaks a hard bound. True if it holds them all."""
    def refuse(message, code='invalid_argument'):
        raise SourceSwitchingHumError(f'config: {message}', code)

    try:
        devices, filters, pipeline = config['devices'], config['filters'], config['pipeline']
        if set(config) != {'devices', 'filters', 'pipeline'} or devices['volume_limit'] != 0:
            refuse('only devices with a volume limit of 0 dB, filters and a pipeline are allowed')
        for name, item in filters.items():
            values = item['parameters']
            shape = item['type'], values.get('type'), frozenset(values)
            if shape == ('Gain', None, {'gain'}):
                _cut(values['gain'], name, (-150.0, 0.0))
            elif shape == ('Biquad', 'Peaking', {'type', 'freq', 'q', 'gain'}):
                if _finite(values['freq'], name) not in [mains * times for mains in MAINS_HZ for times in (1, 2)]:
                    refuse(f'{name} is not at a mains hum frequency')
                _number(values['q'], f'{name} q', NOTCH_Q, 'unsafe_q')
                _cut(values['gain'], name, NOTCH_GAIN_DB)
            elif shape == ('Limiter', None, {'clip_limit', 'soft_clip'}):
                _number(values['clip_limit'], name, LIMITER_DBFS, 'limiter_out_of_bounds')
            else:
                refuse(f'{name} is not a filter of this module')
        if len(pipeline) != 1 or set(pipeline[0]) != {'type', 'channels', 'names'} \
                or pipeline[0]['type'] != 'Filter' \
                or pipeline[0]['channels'] != list(range(devices['playback']['channels'])):
            refuse('the pipeline must be one filter step on every output')
        if filters[pipeline[0]['names'][-1]]['type'] != 'Limiter':
            refuse('the last filter must be a limiter', 'limiter_out_of_bounds')
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        raise SourceSwitchingHumError(f'config: is incomplete ({type(error).__name__})') from None
    return True


def _scalar(item):
    """A value as JSON that YAML 1.1 reads the same: it takes 1e-05 for a string, not 1.0e-05."""
    text = json.dumps(item, allow_nan=False)
    if type(item) is float and 'e' in text and '.' not in text:
        text = text.replace('e', '.0e')
    return text


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if key.startswith('TEMPORARY_'):
            yield f'{pad}# TEMPORARY: remove this notch once the cause of the hum is fixed.'
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            yield from (f'{pad}  - {json.dumps(entry, allow_nan=False)}' for entry in item)
        else:
            yield f'{pad}{key}: {_scalar(item)}'


def to_yaml(config, source_name=None):
    """YAML of a configuration, written by hand: nested mappings as blocks, values and list entries as JSON."""
    head = [] if source_name is None else [f"# Cut-only trim for the source: {_name(source_name, 'source_name')}"]
    return '\n'.join([*head, *_yaml_lines(config)]) + '\n'


# ---- report --------------------------------------------------------------------------------------
def _finding(severity, code, message):
    return {'severity': severity, 'code': code, 'message': message}


def _headroom_finding(row):
    status, room, name = row['headroom_status'], row['headroom_db'], row['name']
    if status == 'pass':
        return _finding(status, 'HEADROOM_OK', f'{name}: {room:.2f} dB of headroom.'), None
    if row['path'] == 'digital':
        return (_finding(status, 'HEADROOM_LOW', f'{name}: digital peaks are {room:.2f} dB below full scale. They do '
                         'not pass the ADC, so it cannot clip on them.'),
                f'{name}: never add digital gain to this source.')
    if room < 0:
        text = f'{name}: peaks are {-room:.2f} dB above the clip point of the ADC.'
    else:
        text = f'{name}: only {room:.2f} dB of headroom at the ADC.'
    return (_finding(status, 'ADC_CLIPPING' if room < 0 else 'HEADROOM_LOW', text),
            f'{name}: lower the output of the source, or use a pad, by at least {HEADROOM_WARN_DB - room:.2f} dB. A '
            'digital trim comes after the ADC and cannot undo clipping.')


def safety_bounds():
    """Every threshold and hard bound."""
    return {'mains_hz': list(MAINS_HZ), 'digital_gain_max_db': 0.0, 'limiter_dbfs': list(LIMITER_DBFS),
            'notch_q': list(NOTCH_Q), 'notch_gain_db': list(NOTCH_GAIN_DB), 'shelves': 'not accepted',
            'headroom_warn_below_db': HEADROOM_WARN_DB, 'headroom_critical_below_db': HEADROOM_CRITICAL_DB,
            'hum_significant_from_db': HUM_SIGNIFICANT_DB}


def analyze(sources, *, adc_max_dbu=DEFAULT_ADC_MAX_DBU, adc_noise_dbfs=DEFAULT_ADC_NOISE_DBFS, mains_hz=60.0,
            hum=None, notches=False, notch_q=DEFAULT_NOTCH_Q, notch_gain_db=None, limiter_dbfs=DEFAULT_LIMITER_DBFS,
            active_source=None):
    """The whole report, with a configuration for ``active_source`` in ``config`` and ``yaml``.

    ``hum`` is (f1, f2, f3, f5) in dB above the noise floor, or None. Without ``active_source`` it is the first source,
    or the first analog one if ``hum`` is given. ``notches`` adds the temporary hum notches.
    """
    mains = _mains(mains_hz)
    _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, 'limiter_out_of_bounds')
    _number(notch_q, 'notch_q', NOTCH_Q, 'unsafe_q')
    if notch_gain_db is not None:
        _cut(notch_gain_db, 'notch_gain_db', NOTCH_GAIN_DB)
    if type(notches) is not bool:
        raise SourceSwitchingHumError('notches: must be true or false')
    rows = align_sources(sources, adc_max_dbu, adc_noise_dbfs)
    if hum is not None and (not isinstance(hum, (list, tuple)) or len(hum) != len(HARMONICS)):
        raise SourceSwitchingHumError('hum: must be four peaks in dB: f1, f2, f3 and f5')
    if notches and hum is None:
        raise SourceSwitchingHumError('notches: need the measured hum peaks', 'missing_field')
    diagnosis = None if hum is None else classify_hum(*hum, mains_hz=mains)
    if active_source is None:
        active = next((row for row in rows if hum is not None and row['path'] == 'analog'), rows[0])
    else:
        active = next((row for row in rows if row['name'] == active_source), None)
        if active is None:
            raise SourceSwitchingHumError(f"active_source: must be one of {', '.join(row['name'] for row in rows)}")

    findings, advice = [], []
    for row in rows:
        finding, text = _headroom_finding(row)
        findings.append(finding)
        advice += [text] if text else []
    findings.append(_finding('pass', 'ALIGNED', f"Every source is at {rows[0]['aligned_nominal_dbfs']:.2f} dBFS "
                             'nominal after its trim: 0.0 dB of level jump.'))
    applied = []
    if diagnosis:
        significant = diagnosis['significant']
        findings.append(_finding('warn' if significant else 'pass', diagnosis['classification'].upper(),
                                 f"Hum: {diagnosis['description']}."))
        advice += diagnosis['recommendations']
        if significant and active['path'] == 'digital':
            findings.append(_finding('warn', 'HUM_AFTER_DAC', f"{active['name']} is digital, so its hum enters after "
                                     'the DAC. No digital notch can remove it.'))
        elif notches:
            applied = hum_notches(diagnosis, notch_q, notch_gain_db)
            if applied:
                advice.append('The hum notches are a TEMPORARY mitigation and also cut music there. Fix the cause and '
                              'remove them.')
            else:
                findings.append(_finding('pass', 'NO_NOTCH', 'No notch was added: neither f1 nor f2 is '
                                         f'{HUM_SIGNIFICANT_DB:g} dB or more above the floor.'))
    config = build_config(active['trim_db'], applied, limiter_dbfs)
    lint = dsp_linter.lint_dsp_config(config, **LINT_OPTIONS)
    findings.append(_finding({'fail': 'critical'}.get(lint['verdict'], lint['verdict']), 'DSP_LINT',
                             f"The DSP linter says {lint['verdict']}: {len(lint['violations'])} violations, "
                             f"{len(lint['warnings'])} warnings."))
    status = max((item['severity'] for item in findings), key=STATUSES.index)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'critical', 'status': status,
            'adc': {'max_dbu': float(adc_max_dbu), 'max_vrms': _tidy(dbu_to_vrms(adc_max_dbu), 6),
                    'noise_dbfs': float(adc_noise_dbfs)},
            'mains_hz': mains, 'sources': rows, 'active_source': active['name'],
            'aligned_nominal_dbfs': rows[0]['aligned_nominal_dbfs'], 'hum': diagnosis, 'notches': applied,
            'findings': findings, 'recommendations': list(dict.fromkeys(advice)), 'safety_bounds': safety_bounds(),
            'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'config': config,
            'yaml': to_yaml(config, active['name']), 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, sources, **options):
    return {'description': description, 'sources': [dict(kind=kind, name=name, **values)
                                                    for kind, name, values in sources], **options}


PRESETS = {
    'mixed_spotify_turntable_tv': _preset(
        'streaming, a turntable and the TV on one system',
        [('digital_stream', 'spotify', {}), ('turntable_phono_preamp', 'turntable', {}),
         ('tv_optical_dac', 'tv', {})]),
    'pro_balanced_and_consumer_rca_rig': _preset(
        'a balanced mixer with a limited output and a consumer CD player, on a +24 dBu interface',
        [('pro_balanced_plus4dbu', 'mixer', {'crest_db': 14.0}), ('consumer_rca_minus10dbv', 'cd player', {})],
        adc_max_dbu=24.0),
    'ground_loop_60hz_shop_charger': _preset(
        'a workbench PC on the outlet of the shop charger, 60 Hz ground loop',
        [('consumer_rca_minus10dbv', 'workbench pc', {}), ('digital_stream', 'spotify', {})],
        hum=[24.0, 12.0, 9.0, 5.0], notches=True),
    'noisy_wallwart_120hz_ripple': _preset(
        'a phono preamp on a cheap wall-wart, 120 Hz ripple',
        [('turntable_phono_preamp', 'turntable', {})], hum=[8.0, 26.0, 6.0, 4.0], notches=True),
    'ground_loop_50hz_eu_garage': _preset(
        'a CD player and a mixer on two circuits, 50 Hz ground loop',
        [('consumer_rca_minus10dbv', 'cd player', {}),
         ('pro_balanced_plus4dbu', 'mixer', {'dbu': 0.0, 'crest_db': 12.0})],
        mains_hz=50.0, hum=[22.0, 11.0, 8.0, 4.0], notches=True),
    'led_dimmer_buzz_180hz': _preset(
        'a phone dock next to an LED dimmer, 180 and 300 Hz buzz',
        [('consumer_rca_minus10dbv', 'phone dock', {'vrms': 0.25})], hum=[9.0, 6.0, 22.0, 17.0]),
    'unsafe_positive_source_boost': _preset(
        'a request to boost the turntable by 6 dB, which is refused',
        [('digital_stream', 'spotify', {}), ('turntable_phono_preamp', 'turntable', {'requested_gain_db': 6.0})]),
    'unsafe_invalid_mains_hz': _preset(
        'a mains frequency of 55 Hz, which is refused',
        [('consumer_rca_minus10dbv', 'cd player', {})], mains_hz=55.0, hum=[20.0, 10.0, 5.0, 3.0])}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_options(name):
    """The arguments of ``analyze`` for a preset, as a copy."""
    if type(name) is not str or name not in PRESETS:
        raise SourceSwitchingHumError(f"preset: must be one of {', '.join(PRESETS)}")
    values = copy.deepcopy(PRESETS[name])
    del values['description']
    return values


def analyze_preset(name, **changes):
    """``analyze`` with the values of a preset; ``changes`` replace them."""
    return analyze(**{**preset_options(name), **changes})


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

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _float(text, name):
    try:
        return float(text)                  # nan and inf are refused by the checks
    except ValueError:
        raise SourceSwitchingHumError(f'{name}: must be a number') from None


_SOURCE_KEYS = {'name': 'name', 'crest': 'crest_db', 'gain': 'requested_gain_db', **{unit: unit for unit in UNITS}}


def parse_source(text):
    """A source from KIND[,KEY=VALUE...]."""
    kind, *parts = text.split(',')
    source = {'kind': kind.strip()}
    for part in parts:
        key, equals, value = part.partition('=')
        field = _SOURCE_KEYS.get(key.strip())
        if not equals or field is None or field in source:
            raise SourceSwitchingHumError(f"source: after the kind come, once each, {', '.join(_SOURCE_KEYS)} as "
                                          'KEY=VALUE')
        source[field] = value if field == 'name' else _float(value, f'source {key.strip()}')
    return source


_NUMBERS = {'adc_max_dbu': 'input level at which the ADC clips (default 18)',
            'adc_noise_dbfs': 'noise floor of the ADC (default -108)',
            'mains_hz': '50 or 60 (default 60)',
            'notch_q': f'{NOTCH_Q[0]:g} to {NOTCH_Q[1]:g} (default {DEFAULT_NOTCH_Q:g})',
            'notch_gain_db': '-24 to 0 (default: as deep as the peak, at most 18 dB)',
            'limiter_dbfs': '-12 to -0.1 (default -1)'}


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.source_switching_hum_engine', allow_abbrev=False,
                     description='Match the levels of sources with cuts only and diagnose mains hum. Read-only.',
                     epilog='Exit status: 0 pass, 1 warn or critical, 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    parser.add_argument('--source', metavar='KIND[,KEY=VALUE...]', action='append',
                        help=f"repeatable. KIND: {', '.join(SOURCE_KINDS)}. KEY: {', '.join(_SOURCE_KEYS)}")
    parser.add_argument('--active-source', metavar='NAME',
                        help='source the configuration is for (default: the first, with --hum the first analog one)')
    parser.add_argument('--hum', metavar='F1,F2,F3,F5',
                        help='peaks at 1, 2, 3 and 5 times the mains frequency, in dB above the noise floor')
    parser.add_argument('--hum-notches', action='store_true', help='add TEMPORARY notches at f1 and f2')
    for name, text in _NUMBERS.items():
        parser.add_argument('--' + name.replace('_', '-'), metavar='N', help=text)
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _build(options):
    values = {} if options['preset'] is None else preset_options(options['preset'])
    if options['source'] is not None:
        values['sources'] = [parse_source(text) for text in options['source']]
    if options['hum'] is not None:
        values['hum'] = [_float(part, 'hum') for part in options['hum'].split(',')]
    if options['hum_notches']:
        values['notches'] = True
    if options['active_source'] is not None:
        values['active_source'] = options['active_source']
    values.update({name: _float(options[name], name) for name in _NUMBERS if options[name] is not None})
    return analyze(values.pop('sources', []), **values)


def _text(report):
    width = max(6, *(len(row['name']) for row in report['sources']))
    lines = [f"Source switching and hum: {report['status'].upper()}",
             f"  ADC clips at {report['adc']['max_dbu']:g} dBu ({report['adc']['max_vrms']:.3f} V RMS), noise floor "
             f"{report['adc']['noise_dbfs']:g} dBFS",
             f"  {'source':<{width}}  nominal    peak  headroom    SNR    trim  aligned"]
    lines += [f"  {row['name']:<{width}}  {row['nominal_dbfs']:>7.2f} {row['peak_dbfs']:>7.2f} "
              f"{row['headroom_db']:>9.2f} {row['snr_db']:>6.1f} {row['trim_db']:>7.2f} "
              f"{row['aligned_nominal_dbfs']:>8.2f}"
              for row in report['sources']]
    if report['hum']:
        lines.append(f"Hum: {report['hum']['classification']}")
        lines.append('  ' + ', '.join(f"{item['freq_hz']:g} Hz {item['above_floor_db']:+g} dB"
                                      for item in report['hum']['harmonics']))
    lines.append(f"Configuration for {report['active_source']} (print it with --yaml)")
    lines += [f"  TEMPORARY notch at {item['freq_hz']:g} Hz: {item['gain_db']:g} dB, Q {item['q']:g}"
              for item in report['notches']]
    lines += ['Findings:', *(f"  [{item['severity']}] {item['message']}" for item in report['findings'])]
    if report['recommendations']:
        lines += ['What to do:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def main(argv=None):
    """Run the command. 0 is pass, 1 warn or critical, 2 refused or invalid."""
    options = vars(_parser().parse_args(argv))
    if options['list_presets']:
        _emit(json.dumps(list_presets(), indent=2) if options['json'] else '\n'.join(
            ['Presets:', *(f"  {name:<34} {values['description']}" for name, values in PRESETS.items())]))
        return 0
    try:
        report = _build(options)
    except SourceSwitchingHumError as error:
        if options['json']:
            _emit(json.dumps(error_payload(error), indent=2))
        print(f'error: {error.code}: {error.message}', file=sys.stderr)
        return 2
    if options['yaml']:
        _emit(report['yaml'].rstrip('\n'))
    else:
        _emit(json.dumps(report, indent=2, allow_nan=False) if options['json'] else _text(report))
    return 0 if report['status'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
