"""Garage climate acoustics: seasonal PEQ detuning, delay drift, dew point and cold-surround safety (stdlib only).

``analyze_climate(payload)`` compares the climate in which a PEQ was calibrated with the present one and returns a plain
JSON dict. ``analyze_preset(name)`` does it for a preset and ``emit_camilladsp_yaml(payload)`` returns only the YAML.
Everything invalid or unsafe raises ``GarageClimateAcousticsError``, a ``ValueError``; the command then exits with 2.

Speed of sound, T in C and RH in percent, at 1013.25 hPa:

* p_sat = 6.112 * exp(17.62 * T / (243.12 + T)) hPa, over water also below 0 C; h = RH / 100 * p_sat / 1013.25.
* c(T, RH) = 331.3 * sqrt(1 + T / 273.15) * (1 + 0.16 * h) m/s. The 0.16 is the first-order effect of vapour on an ideal
  gas: c^2 = gamma * R * T / M, with M falling by 0.378 * h and gamma by (1/5 - 1/7) * h, so (0.378 - 0.057) / 2.

Room modes and PEQ. The size of the room stays, so every mode follows c:

* ratio = c_cur / c_cal, shifted_hz = freq_hz * ratio, shift_hz = shifted_hz - freq_hz.
* A filter with q >= 5 is detuned if abs(shift_hz) > 0.5 * freq_hz / q, half its bandwidth. For an RBJ peaking cut that
  is the band in which at least half of the cut in dB is left, which is the -3 dB band of a 6 dB cut.
* A detuned filter moves to shifted_hz, and its Q falls to 0.9 * min(q, shifted_hz / (2 * abs(shift_hz)),
  1 / abs(ratio - 1 / ratio)). The second term covers the old frequency with a band that is symmetric in Hz, the third
  with the exact edges, which are symmetric in octaves; 0.9 is a margin. The gain stays and the Q never rises.
* Every other filter keeps its values.

Delay: delta_delay_ms = (throw / c_cur - throw / c_cal) * 1000. Negative means that the sound now arrives earlier.

Dew point (Magnus, a = 17.62, b = 243.12 C): gamma = ln(RH / 100) + a * T / (b + T), dew_point_c = b * gamma / (a - gamma),
condensation_margin_c = surface_temp_c - dew_point_c. RH counts as at least 0.01 % here, since ln(0) does not exist.

Flags and protection:

* NARROW_PEQ_DETUNED_BY_TEMP: at least one filter is detuned.
* TOF_DELAY_DRIFT_SIGNIFICANT: abs(delta_delay_ms) >= 0.5.
* CONDENSATION_DEW_POINT_RISK: condensation_margin_c <= 2.0. Keep the amplifier off until the gear has equilibrated.
* COLD_SURROUND_WARMUP_REQUIRED: cur_temp_c < 5.0, trim -6.0 dB.
* HIGH_TEMP_AMP_DERATING_WARN: cur_temp_c >= 38.0, trim -3.0 dB and the limiter 3 dB lower, but not below -12.0 dBFS.

Read-only: nothing here plays sound, opens an audio device or the network, or applies a setting. These are calculations from
stated values, not measurements.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys

from .dsp_linter import lint_dsp_config
from .subwoofer_excursion_protection_engine import SubwooferProtectionError, _yaml_lines, parse_yaml
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
KIND = 'garage_climate_acoustics'

C0_M_S, KELVIN_OFFSET, HUMIDITY_FACTOR = 331.3, 273.15, 0.16
MAGNUS_A, MAGNUS_B, MAGNUS_P0_HPA, PRESSURE_HPA = 17.62, 243.12, 6.112, 1013.25
MIN_LOG_RH_PCT = 0.01

NARROW_Q, COVER_MARGIN = 5.0, 0.9
TOF_LIMIT_MS = 0.5
CONDENSATION_MARGIN_C = 2.0
COLD_C, COLD_TRIM_DB = 5.0, -6.0
HOT_C, HOT_TRIM_DB, HOT_LIMITER_DB = 38.0, -3.0, -3.0
DEFAULT_LIMITER_DBFS, LIMITER_FLOOR_DBFS = -1.0, -12.0
SHELF_Q_MAX = 0.7071
SAMPLE_RATE_HZ = 48000
MAX_FILTERS, MAX_NAME, MAX_INPUT_BYTES = 32, 64, 262_144
EPSILON = 1e-9                              # so that rounding of floats does not decide at a threshold

DETUNED = 'NARROW_PEQ_DETUNED_BY_TEMP'
TOF = 'TOF_DELAY_DRIFT_SIGNIFICANT'
CONDENSATION = 'CONDENSATION_DEW_POINT_RISK'
COLD = 'COLD_SURROUND_WARMUP_REQUIRED'
HOT = 'HIGH_TEMP_AMP_DERATING_WARN'
FLAGS = (DETUNED, TOF, CONDENSATION, COLD, HOT)

# The smallest and the largest value, both allowed, and the unit.
LIMITS = {
    'cal_temp_c': (-40.0, 70.0, 'C'), 'cur_temp_c': (-40.0, 70.0, 'C'), 'surface_temp_c': (-40.0, 70.0, 'C'),
    'cal_rh_pct': (0.0, 100.0, '%'), 'cur_rh_pct': (0.0, 100.0, '%'), 'throw_distance_m': (0.0, 1000.0, 'm'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS')}
FREQ_HZ, GAIN_DB, PEQ_Q, SHELF_Q = (10.0, 19000.0, 'Hz'), (-40.0, 0.0, 'dB'), (0.1, 50.0, ''), (0.1, SHELF_Q_MAX, '')
REQUIRED = ('cal_temp_c', 'cal_rh_pct', 'cur_temp_c', 'cur_rh_pct', 'peq_filters')
FIELDS = (*REQUIRED, 'surface_temp_c', 'throw_distance_m', 'shelf_filters', 'limiter_dbfs',
          'allow_condensation_operation')
SHELF_TYPES = {'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}


def _peq(name, freq_hz, gain_db, q):
    return {'name': name, 'freq_hz': freq_hz, 'gain_db': gain_db, 'q': q}


PRESETS = {
    'winter_to_summer_35c_peq_detuned': ('Narrow notches from a freezing day, used on a 35 C summer day.', {
        'cal_temp_c': 0.0, 'cal_rh_pct': 70.0, 'cur_temp_c': 35.0, 'cur_rh_pct': 50.0, 'limiter_dbfs': -1.0,
        'peq_filters': [_peq('length mode', 28.0, -6.0, 10.0), _peq('width mode', 47.0, -5.0, 12.0),
                        _peq('broad boom', 80.0, -3.0, 2.0)]}),
    'freezing_garage_cold_surround_warmup': ('Unheated garage at -8 C; the cones and surrounds are stiff.', {
        'cal_temp_c': 18.0, 'cal_rh_pct': 50.0, 'cur_temp_c': -8.0, 'cur_rh_pct': 60.0, 'limiter_dbfs': -1.0,
        'peq_filters': [_peq('length mode', 29.0, -5.0, 6.0), _peq('height mode', 70.0, -4.0, 4.0)]}),
    'humid_summer_cold_slab_condensation_risk': ('Humid 29 C air over a slab and gear at 19 C.', {
        'cal_temp_c': 22.0, 'cal_rh_pct': 50.0, 'cur_temp_c': 29.0, 'cur_rh_pct': 80.0, 'surface_temp_c': 19.0,
        'limiter_dbfs': -1.0,
        'peq_filters': [_peq('length mode', 29.5, -5.0, 8.0), _peq('height mode', 71.0, -4.0, 5.0)]}),
    'mild_spring_nominal_baseline': ('Spring day close to the climate of the calibration.', {
        'cal_temp_c': 18.0, 'cal_rh_pct': 50.0, 'cur_temp_c': 20.0, 'cur_rh_pct': 50.0, 'throw_distance_m': 4.0,
        'limiter_dbfs': -1.0,
        'peq_filters': [_peq('length mode', 29.0, -5.0, 8.0), _peq('height mode', 70.0, -4.0, 5.0)],
        'shelf_filters': [{'name': 'bass relief', 'type': 'lowshelf', 'freq_hz': 90.0, 'gain_db': -2.0,
                           'q': 0.7071}]}),
    'hot_42c_garage_amp_derating': ('Closed garage at 42 C; the amplifier has little cooling left.', {
        'cal_temp_c': 25.0, 'cal_rh_pct': 45.0, 'cur_temp_c': 42.0, 'cur_rh_pct': 25.0, 'limiter_dbfs': -1.0,
        'peq_filters': [_peq('length mode', 29.5, -5.0, 8.0), _peq('height mode', 71.0, -4.0, 5.0)]}),
    'long_patio_throw_delay_drift': ('Patio fill 14 m away, aligned on a cool day and used on a warm evening.', {
        'cal_temp_c': 10.0, 'cal_rh_pct': 60.0, 'cur_temp_c': 32.0, 'cur_rh_pct': 50.0, 'throw_distance_m': 14.0,
        'limiter_dbfs': -1.0, 'peq_filters': [_peq('patio boom', 95.0, -4.0, 3.0)]}),
    'unsafe_rh_120pct': ('Humidity of 120 %, which does not exist. It is refused.', {
        'cal_temp_c': 20.0, 'cal_rh_pct': 50.0, 'cur_temp_c': 25.0, 'cur_rh_pct': 120.0, 'limiter_dbfs': -1.0,
        'peq_filters': [_peq('length mode', 29.0, -5.0, 8.0)]}),
    'unsafe_positive_peq_filter': ('PEQ that boosts a null by 4 dB. It is refused.', {
        'cal_temp_c': 20.0, 'cal_rh_pct': 50.0, 'cur_temp_c': 25.0, 'cur_rh_pct': 50.0, 'limiter_dbfs': -1.0,
        'peq_filters': [_peq('null boost', 42.0, 4.0, 4.0)]}),
}
DEFAULT_PRESET = 'mild_spring_nominal_baseline'

ADVICE = {
    DETUNED: 'Use the adjusted PEQ bank, or measure again in the present climate; that is better than any calculation.',
    TOF: 'Add delta_delay_ms to the delay of the fill, then check the alignment with a measurement.',
    CONDENSATION: 'Do not power on amplifiers or drive damp cones. Let the gear warm up and dry until the margin is above '
                  '2 C; a dehumidifier helps, and moving humid outdoor air over cold gear makes it worse.',
    COLD: 'Keep the warm-up trim and play quietly until the speakers themselves, not only the air, are above 5 C.',
    HOT: 'Keep the relief trim and the lower limiter, move air over the amplifier and take breaks.'}
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Set the '
               'device names and check the configuration before you load it.')


class GarageClimateAcousticsError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a GarageClimateAcousticsError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, label, limits):
    """A finite float in the limits. Bools, texts, NaN and infinities are no numbers."""
    low, high, unit = limits
    try:
        good = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:                   # an int that is too large for a float
        good = False
    if not good:
        raise GarageClimateAcousticsError(
            f'{label}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _field(value, name):
    return _number(value, name, LIMITS[name])


def _keys(value, label, required, allowed):
    if not isinstance(value, dict):
        raise GarageClimateAcousticsError(f'{label}: must be an object')
    unknown = [str(key)[:40] for key in value if key not in allowed]
    if unknown:
        raise GarageClimateAcousticsError(f"{label}: unknown field {unknown[0]!r}; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    missing = [key for key in required if value.get(key) is None]
    if missing:
        raise GarageClimateAcousticsError(f"{label}: missing {', '.join(missing)}", 'missing_field')


def _filters(values, label, shelf=False):
    if not isinstance(values, (list, tuple)) or len(values) > MAX_FILTERS:
        raise GarageClimateAcousticsError(f'{label}: must be a list of at most {MAX_FILTERS} filters')
    required = ('name', *(('type',) if shelf else ()), 'freq_hz', 'gain_db', 'q')
    found = []
    for index, value in enumerate(values):
        where = f'{label}[{index}]'
        _keys(value, where, required, required)
        name = value['name']
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or not name.isprintable():
            raise GarageClimateAcousticsError(f'{where}.name: must be a printable text of 1 to {MAX_NAME} characters')
        item = {'name': name}
        if shelf:
            if not isinstance(value['type'], str) or value['type'] not in SHELF_TYPES:
                raise GarageClimateAcousticsError(f"{where}.type: must be one of {', '.join(SHELF_TYPES)}")
            item['type'] = value['type']
        item.update(freq_hz=_number(value['freq_hz'], f'{where}.freq_hz', FREQ_HZ),
                    gain_db=_number(value['gain_db'], f'{where}.gain_db (cut-only)', GAIN_DB),
                    q=_number(value['q'], f'{where}.q', SHELF_Q if shelf else PEQ_Q))
        found.append(item)
    return found


def validate_inputs(payload):
    """The checked inputs with all defaults filled in. The payload itself is not changed."""
    _keys(payload, 'payload', REQUIRED, FIELDS)
    allowed = payload.get('allow_condensation_operation', False)
    if allowed is not False:
        raise GarageClimateAcousticsError(
            'allow_condensation_operation: must be false; operation of wet gear is never allowed', 'unsafe_request')

    def optional(name, default):
        value = payload.get(name)
        return default if value is None else _field(value, name)
    inputs = {name: _field(payload[name], name) for name in REQUIRED[:4]}
    shelves = payload.get('shelf_filters')
    return {**inputs, 'surface_temp_c': optional('surface_temp_c', inputs['cur_temp_c']),
            'throw_distance_m': optional('throw_distance_m', None),
            'peq_filters': _filters(payload['peq_filters'], 'peq_filters'),
            'shelf_filters': _filters([] if shelves is None else shelves, 'shelf_filters', True),
            'limiter_dbfs': optional('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'allow_condensation_operation': False}


# ---- physics -------------------------------------------------------------------------------------
def _climate(temp_c, rh_pct):
    return _number(temp_c, 'temp_c', LIMITS['cur_temp_c']), _number(rh_pct, 'rh_pct', LIMITS['cur_rh_pct'])


def vapour_fraction(temp_c, rh_pct):
    """The mole fraction of water vapour in the air, from 0 to 1."""
    temp, humidity = _climate(temp_c, rh_pct)
    saturation = MAGNUS_P0_HPA * math.exp(MAGNUS_A * temp / (MAGNUS_B + temp))
    return humidity / 100 * saturation / PRESSURE_HPA


def speed_of_sound(temp_c, rh_pct=0.0):
    """c(T, RH) in m/s."""
    vapour = vapour_fraction(temp_c, rh_pct)
    return C0_M_S * math.sqrt(1 + temp_c / KELVIN_OFFSET) * (1 + HUMIDITY_FACTOR * vapour)


def shift_ratio(cal_temp_c, cal_rh_pct, cur_temp_c, cur_rh_pct):
    """c_cur / c_cal, the factor by which every room mode moves."""
    return speed_of_sound(cur_temp_c, cur_rh_pct) / speed_of_sound(cal_temp_c, cal_rh_pct)


def dew_point_c(temp_c, rh_pct):
    """The Magnus dew point in C. RH counts as at least 0.01 %."""
    temp, humidity = _climate(temp_c, rh_pct)
    gamma = math.log(max(humidity, MIN_LOG_RH_PCT) / 100) + MAGNUS_A * temp / (MAGNUS_B + temp)
    return MAGNUS_B * gamma / (MAGNUS_A - gamma)


def delay_drift_ms(throw_distance_m, c_cal, c_cur):
    """The change of the time of flight in ms; negative if the sound arrives earlier now."""
    throw = _field(throw_distance_m, 'throw_distance_m')
    speeds = [_number(value, label, (200.0, 600.0, 'm/s')) for value, label in ((c_cal, 'c_cal'), (c_cur, 'c_cur'))]
    return (throw / speeds[1] - throw / speeds[0]) * 1000


def _down(value, digits=4):
    return math.floor(value * 10 ** digits + EPSILON) / 10 ** digits


def adjust_filter(item, ratio):
    """One PEQ filter after a shift of all modes by ``ratio``: what happens to it, and the values to use now."""
    freq, q = item['freq_hz'], item['q']
    shifted, half = freq * ratio, 0.5 * freq / q
    shift = shifted - freq
    detuned = q >= NARROW_Q and abs(shift) > half * (1 + EPSILON)
    new_freq, new_q = freq, q
    if detuned:
        new_freq = round(shifted, 4)
        new_q = _down(COVER_MARGIN * min(q, shifted / (2 * abs(shift)), 1 / abs(ratio - 1 / ratio)))
    return {'name': item['name'], 'original_freq_hz': freq, 'original_q': q, 'gain_db': item['gain_db'],
            'shifted_freq_hz': round(shifted, 4), 'shift_hz': round(shift, 4), 'half_bandwidth_hz': round(half, 4),
            'narrow': q >= NARROW_Q, 'detuned': detuned, 'adjusted_freq_hz': new_freq, 'adjusted_q': new_q}


def peaking_gain_db(freq_hz, center_hz, gain_db, q):
    """The gain at ``freq_hz`` of an analog RBJ peaking filter; to check what is left of a cut at a mode."""
    x, root = freq_hz / center_hz, 10 ** (gain_db / 40)
    real, top, low = (1 - x * x) ** 2, (x * root / q) ** 2, (x / (root * q)) ** 2
    return 10 * math.log10((real + top) / (real + low))


# ---- configuration -------------------------------------------------------------------------------
def _key(prefix, index, name):
    slug = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')[:40]
    return f'{prefix}_{index + 1:02d}' + (f'_{slug}' if slug else '')


def _build_config(peq, shelves, trim_db, limiter_dbfs):
    def biquad(kind, freq, gain, q):
        # Four decimals are what the YAML shows. The Q goes down, so that a shelf stays at or below 0.7071.
        return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': round(freq, 4), 'gain': round(gain, 4) + 0.0,
                                                 'q': _down(q)}}
    filters = {_key('peq', index, item['name']): biquad('Peaking', item['adjusted_freq_hz'], item['gain_db'],
                                                        item['adjusted_q']) for index, item in enumerate(peq)}
    for index, item in enumerate(shelves):
        filters[_key('shelf', index, item['name'])] = biquad(SHELF_TYPES[item['type']], item['freq_hz'],
                                                             item['gain_db'], item['q'])
    if trim_db < 0:
        filters['climate_protection_trim'] = {'type': 'Gain', 'parameters': {'gain': trim_db, 'scale': 'dB'}}
    filters['climate_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': round(limiter_dbfs, 4),
                                                                    'soft_clip': False}}

    def device(name):
        return {'type': 'Alsa', 'channels': 2, 'device': name, 'format': 'S32_LE'}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': device('hw:CAPTURE_PLACEHOLDER'), 'playback': device('hw:PLAYBACK_PLACEHOLDER')},
            'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def assert_safe_config(config):
    """Check the rules of this engine on a finished configuration: cuts only, and a limiter in range at the end."""
    try:
        filters, steps = config['filters'], config['pipeline']
        for name, item in filters.items():
            values = item['parameters']
            if item['type'] == 'Limiter':
                _number(values['clip_limit'], f'{name}.clip_limit', LIMITS['limiter_dbfs'])
                continue
            _number(values['gain'], f'{name}.gain (cut-only)', GAIN_DB)
            if item['type'] == 'Biquad' and values['type'] in ('Peaking', *SHELF_TYPES.values()):
                _number(values['q'], f'{name}.q', PEQ_Q if values['type'] == 'Peaking' else SHELF_Q)
            elif item['type'] != 'Gain' or values['scale'] != 'dB':
                raise GarageClimateAcousticsError(f'{name}: this type of filter is not allowed', 'unsafe_config')
        if len(steps) != 1 or filters[steps[0]['names'][-1]]['type'] != 'Limiter':
            raise GarageClimateAcousticsError('pipeline: a Limiter must be the last filter', 'unsafe_config')
    except (AttributeError, IndexError, KeyError, TypeError):
        raise GarageClimateAcousticsError('config: is not complete', 'unsafe_config') from None
    return True


def _render(config, comments):
    """(YAML, lint report). The text is read back, so that what was checked is what is printed."""
    text = '\n'.join([*(f'# {line}' for line in comments), *_yaml_lines(config)]) + '\n'
    try:
        again = parse_yaml(text)
    except SubwooferProtectionError as error:
        raise GarageClimateAcousticsError(f'YAML: {error}', 'unsafe_config') from None
    if again != config:
        raise GarageClimateAcousticsError('YAML: does not say the same as the configuration', 'unsafe_config')
    assert_safe_config(again)
    lint = lint_dsp_config(again, max_gain_db=0.0)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        trouble = (lint['violations'] + lint['warnings'] or [lint['verdict']])[0]
        raise GarageClimateAcousticsError(f'YAML: the DSP linter does not pass it: {trouble}', 'unsafe_config')
    return text, {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']}


# ---- analysis ------------------------------------------------------------------------------------
def analyze_climate(payload, preset=None):
    """The whole report as plain JSON types. Flagged risks are a result; only unsafe or invalid input raises."""
    inputs = validate_inputs(payload)
    cur_temp, cur_rh = inputs['cur_temp_c'], inputs['cur_rh_pct']
    c_cal, c_cur = speed_of_sound(inputs['cal_temp_c'], inputs['cal_rh_pct']), speed_of_sound(cur_temp, cur_rh)
    ratio = c_cur / c_cal
    peq = [adjust_filter(item, ratio) for item in inputs['peq_filters']]
    throw = inputs['throw_distance_m']
    drift = None if throw is None else delay_drift_ms(throw, c_cal, c_cur)
    dew = dew_point_c(cur_temp, cur_rh)
    margin = inputs['surface_temp_c'] - dew

    raised = {DETUNED: any(item['detuned'] for item in peq),
              TOF: drift is not None and abs(drift) >= TOF_LIMIT_MS - EPSILON,
              CONDENSATION: margin <= CONDENSATION_MARGIN_C + EPSILON,
              COLD: cur_temp < COLD_C, HOT: cur_temp >= HOT_C}
    flags = [name for name in FLAGS if raised[name]]
    cold_trim = COLD_TRIM_DB if raised[COLD] else 0.0
    hot_trim = HOT_TRIM_DB if raised[HOT] else 0.0
    trim = cold_trim + hot_trim
    limiter = inputs['limiter_dbfs']
    if raised[HOT]:
        limiter = max(LIMITER_FLOOR_DBFS, limiter + HOT_LIMITER_DB)

    comments = ['Generated by garage_climate_acoustics_engine. Nothing was applied.',
                'Replace the placeholder device names before use.']
    if raised[CONDENSATION]:
        comments.append('CONDENSATION RISK: do not power on until the gear is dry and at the temperature of the room.')
    if raised[COLD]:
        comments.append('Cold surrounds: the trim is for the warm-up.')
    text, lint = _render(_build_config(peq, inputs['shelf_filters'], trim, limiter), comments)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'status': 'WARN' if flags else 'PASS', 'preset': preset, 'inputs': inputs, 'flags': flags,
        'speed_of_sound': {'c_cal_m_s': round(c_cal, 4), 'c_cur_m_s': round(c_cur, 4), 'shift_ratio': round(ratio, 6),
                           'shift_pct': round((ratio - 1) * 100, 4) + 0.0},
        'peq': {'detuned_count': sum(item['detuned'] for item in peq), 'filters': peq},
        'time_of_flight': {'throw_distance_m': throw, 'delta_delay_ms': None if drift is None else round(drift, 4) + 0.0},
        'condensation': {'dew_point_c': round(dew, 4) + 0.0, 'surface_temp_c': inputs['surface_temp_c'],
                         'condensation_margin_c': round(margin, 4) + 0.0, 'safe_to_power_on': not raised[CONDENSATION]},
        'protection': {'cold_surround_trim_db': cold_trim, 'high_temp_trim_db': hot_trim, 'protection_trim_db': trim,
                       'input_limiter_dbfs': inputs['limiter_dbfs'], 'limiter_dbfs': round(limiter, 4)},
        'recommendations': [ADVICE[name] for name in flags], 'camilladsp_yaml': text, 'lint': lint,
        'safety_note': SAFETY_NOTE}


def _preset(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise GarageClimateAcousticsError(f"preset: unknown; use one of {', '.join(PRESETS)}", 'unknown_preset')
    return PRESETS[name]


def preset_payload(name):
    """A copy of the inputs of a preset, to change and analyze."""
    return copy.deepcopy(_preset(name)[1])


def analyze_preset(name):
    """``analyze_climate`` of a preset. The two unsafe presets are refused."""
    return analyze_climate(preset_payload(name), name)


def emit_camilladsp_yaml(payload):
    """Only the checked YAML of ``analyze_climate``."""
    return analyze_climate(payload)['camilladsp_yaml']


def list_presets():
    """[{'name', 'description', 'refused'}] of all presets."""
    return [{'name': name, 'description': text, 'refused': name.startswith('unsafe_')}
            for name, (text, _) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """The report as text."""
    sound, wet, guard = report['speed_of_sound'], report['condensation'], report['protection']
    lines = [f"Garage climate acoustics: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"Speed of sound: {sound['c_cal_m_s']:.2f} m/s at calibration, {sound['c_cur_m_s']:.2f} m/s now",
             f"Mode shift: ratio {sound['shift_ratio']:.4f} ({sound['shift_pct']:+.2f} %)", 'PEQ:']
    for item in report['peq']['filters']:
        lines.append(f"  {item['name']}: {item['original_freq_hz']:.2f} Hz Q {item['original_q']:.2f} -> "
                     f"{item['adjusted_freq_hz']:.2f} Hz Q {item['adjusted_q']:.2f}, {item['gain_db']:.1f} dB, "
                     f"{'DETUNED, adjusted' if item['detuned'] else 'kept'} (mode now at {item['shifted_freq_hz']:.2f} Hz)")
    drift = report['time_of_flight']['delta_delay_ms']
    lines += ['Delay drift: ' + ('not calculated, no throw distance' if drift is None else f'{drift:+.3f} ms'),
              f"Dew point: {wet['dew_point_c']:.1f} C, surface {wet['surface_temp_c']:.1f} C, "
              f"margin {wet['condensation_margin_c']:.1f} C",
              f"Protection: trim {guard['protection_trim_db']:.1f} dB, limiter {guard['limiter_dbfs']:.1f} dBFS",
              f"Flags: {', '.join(report['flags']) or 'none'}",
              *(f'  - {text}' for text in report['recommendations']),
              f"DSP linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.garage_climate_acoustics_engine', description=(
        'Seasonal PEQ detuning, delay drift, condensation and cold or hot garage protection. Read-only.'))
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=f'a preset (default {DEFAULT_PRESET})')
    source.add_argument('--input', metavar='PATH', help='a JSON file with the inputs')
    source.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    return parser


def main(argv=None):
    """0 for every safe analysis, also with flags; 2 for input that is invalid or refused."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        presets = list_presets()
        print(json.dumps(presets, indent=2) if options.json else
              '\n'.join(f"{item['name']:<42}{item['description']}" for item in presets))
        return 0
    try:
        if options.input is not None:
            try:
                payload = read_json_file(options.input, '--input', MAX_INPUT_BYTES)
            except TargetCurveError as error:
                raise GarageClimateAcousticsError(str(error), 'invalid_file') from None
            report = analyze_climate(payload)
        else:
            report = analyze_preset(DEFAULT_PRESET if options.preset is None else options.preset)
    except GarageClimateAcousticsError as error:
        if options.json:
            print(json.dumps(error_payload(error), indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
