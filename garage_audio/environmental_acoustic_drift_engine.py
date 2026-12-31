"""Acoustic drift of a garage between its calibration and today's weather and door position (stdlib).

``analyze(profile)`` compares two states of the air: speed of sound, air absorption, room-mode notches, the alignment of
subwoofer and mains, and what cold or heat asks of the hardware. ``dsp_config(profile)`` gives a linted, cut-only
CamillaDSP configuration for the live state.

Model. Water vapour h (molar %) and the absorption are those of ISO 9613-1, shared with ``environment_advisor``:

    c = 331.3 sqrt(1 + T / 273.15) (1 + 0.0016 h)

* A room mode n c / (2 L) follows c, so f_new = f_cal c_live / c_cal. A notch has drifted off its peak when
  |f_new - f_cal| > BW / 2, with BW = f_cal / Q of the calibrated filter.
* The delay of the mains relative to the subwoofer changes by (sub path - main path) (1 / c_live - 1 / c_cal). A delay
  on the subwoofer changes by the opposite amount.
* An open door breaks the standing wave along the length of the garage, so narrow cuts for it are made shallower.

The relaxation for the door and the limiter trims are cautious rules of thumb, not measurements. The air is taken as
uniform, which it is not near an open door: measure again when it matters.

Every gain stays at 0 dB or below. Every refusal is an ``EnvironmentalDriftError``, a ``ValueError`` with a ``code``.
Read-only: no file, device or network is opened, nothing is played or applied.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .environment_advisor import _absorption, _vapour_percent
from .listening_fatigue_hearing_engine import to_yaml

SCHEMA_VERSION = 1
ENGINE = 'environmental_acoustic_drift_engine'
BANDS_HZ = (125, 250, 500, 1000, 2000, 4000, 8000, 16000, 20000)
TEMPERATURE_C = (-10.0, 45.0)
HUMIDITY_PCT = (15.0, 95.0)
PRESSURE_KPA = (60.0, 110.0)
DEFAULT_PRESSURE_KPA = 101.325
MAX_EQ_GAIN_DB = 0.0
MIN_EQ_GAIN_DB = -24.0
MAX_SHELF_Q = 0.7071
DELAY_MS = (0.0, 20.0)
LIMITER_DBFS = (-12.0, -0.1)
SUBSONIC_MIN_HZ = 18.0
SUBSONIC_SHARE = 0.7
COLD_SOAK_C = 5.0
COLD_TRIM_DB = 1.0
HOT_GARAGE_C = 35.0
HOT_TRIM_DB = (1.0, 3.0)        # just above HOT_GARAGE_C, and at the highest live temperature
NARROW_Q = 2.0                  # a broader cut shapes the tone and is not relaxed
DOOR_GAIN_SCALE = {'closed': 1.0, 'half_open': 0.75, 'open': 0.5}
AXES = ('length', 'width', 'height')
MODE_ORDERS = (1, 2)
LOWEST_MODE_HZ = 20.0
MAX_FILTERS = 16
SAFETY_NOTE = ('Cut-only: every gain is 0 dB or below and the limiter is last on every output. Nothing was applied; '
               'measure again before you rely on a retargeted notch.')

# name: (lowest, highest, default); None as default means optional.
_NUMBERS = {
    'cal_temp_c': (*TEMPERATURE_C, 20.0), 'cal_rh_pct': (*HUMIDITY_PCT, 50.0),
    'cal_pressure_kpa': (*PRESSURE_KPA, DEFAULT_PRESSURE_KPA),
    'live_temp_c': (*TEMPERATURE_C, 'required'), 'live_rh_pct': (*HUMIDITY_PCT, 'required'),
    'live_pressure_kpa': (*PRESSURE_KPA, DEFAULT_PRESSURE_KPA),
    'listening_distance_m': (0.3, 30.0, 3.0),
    'room_q': (0.3, 30.0, 8.0), 'room_gain_db': (MIN_EQ_GAIN_DB, MAX_EQ_GAIN_DB, -6.0),
    'sub_distance_m': (0.0, 30.0, None), 'main_distance_m': (0.0, 30.0, None), 'path_diff_m': (-30.0, 30.0, None),
    'calibrated_delay_ms': (*DELAY_MS, 0.0), 'crossover_hz': (40.0, 200.0, 80.0),
    'port_tuning_hz': (10.0, 100.0, None), 'subsonic_hz': (1.0, 100.0, None), 'limiter_dbfs': (*LIMITER_DBFS, -3.0),
}
_CHOICES = {'cal_door': (tuple(DOOR_GAIN_SCALE), 'closed'), 'live_door': (tuple(DOOR_GAIN_SCALE), 'closed'),
            'delay_channel': (('mains', 'sub'), None)}
_FIELDS = (*_NUMBERS, *_CHOICES, 'label', 'notches', 'room_m', 'shelves')

_SYSTEM = {
    'notches': [{'freq_hz': 28.6, 'q': 6.0, 'gain_db': -8.0, 'axis': 'length'},
                {'freq_hz': 57.3, 'q': 12.0, 'gain_db': -6.0, 'axis': 'length'},
                {'freq_hz': 62.5, 'q': 5.0, 'gain_db': -4.0, 'axis': 'width'}],
    'sub_distance_m': 4.2, 'main_distance_m': 2.8, 'calibrated_delay_ms': 4.072, 'port_tuning_hz': 32.0}

PRESETS = {
    'winter_cold_soak_closed': {
        'label': 'Unheated garage in winter, door closed', 'live_temp_c': -8.0, 'live_rh_pct': 70.0, **_SYSTEM},
    'mild_baseline_closed': {
        'label': 'Same air as at calibration, door closed', 'live_temp_c': 20.0, 'live_rh_pct': 50.0, **_SYSTEM},
    'summer_heatwave_closed': {
        'label': 'Heatwave, door closed', 'live_temp_c': 42.0, 'live_rh_pct': 30.0, **_SYSTEM},
    'summer_door_open_workshop': {
        'label': 'Summer workshop, door open', 'live_temp_c': 30.0, 'live_rh_pct': 60.0, 'live_door': 'open',
        **_SYSTEM, 'shelves': [{'type': 'Highshelf', 'freq_hz': 8000.0, 'q': 0.6, 'gain_db': -1.5}]},
    'unsafe_boost_eq': {
        'label': 'Refused: +4 dB of EQ', 'live_temp_c': 30.0, 'live_rh_pct': 50.0,
        'notches': [{'freq_hz': 45.0, 'q': 4.0, 'gain_db': 4.0}]},
    'unsafe_negative_delay': {
        'label': 'Refused: a delay below 0 ms', 'live_temp_c': 10.0, 'live_rh_pct': 50.0, 'calibrated_delay_ms': -2.0},
    'unsafe_limiter': {
        'label': 'Refused: limiter above -0.1 dBFS', 'live_temp_c': 40.0, 'live_rh_pct': 40.0, 'limiter_dbfs': 0.0},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


class EnvironmentalDriftError(ValueError):
    """An input that is invalid or unsafe."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value, low, high):
    if type(value) not in (int, float):
        raise EnvironmentalDriftError(f'{name}: must be a number')
    if not low <= value <= high:        # also true for NaN
        raise EnvironmentalDriftError(f'{name}: must be from {low:g} to {high:g}', 'out_of_range')
    return float(value)


def _cut(name, value):
    if type(value) in (int, float) and value > MAX_EQ_GAIN_DB:
        raise EnvironmentalDriftError(f'{name}: a boost is refused; use 0 dB or less', 'boost_refused')
    return _number(name, value, MIN_EQ_GAIN_DB, MAX_EQ_GAIN_DB)


def _keys(name, value, allowed, needed=()):
    if type(value) is not dict:
        raise EnvironmentalDriftError(f'{name}: must be an object')
    for key in value:
        if key not in allowed:
            raise EnvironmentalDriftError(f'{name}: unknown field {str(key)[:40]!r}', 'unknown_field')
    for key in needed:
        if value.get(key) is None:
            raise EnvironmentalDriftError(f'{name}: {key} is required', 'missing_field')
    return value


def _choice(name, value, allowed):
    if type(value) is not str or value not in allowed:
        raise EnvironmentalDriftError(f"{name}: must be one of {', '.join(allowed)}", 'unknown_choice')
    return value


def _items(name, value):
    if type(value) not in (list, tuple) or len(value) > MAX_FILTERS:
        raise EnvironmentalDriftError(f'{name}: must be a list of up to {MAX_FILTERS} filters')
    return [(f'{name}[{index}]', item) for index, item in enumerate(value)]


def _notches(value):
    needed, result = ('freq_hz', 'q', 'gain_db'), []
    for name, item in _items('notches', value):
        _keys(name, item, (*needed, 'axis'), needed)
        result.append({'freq_hz': _number(f'{name}.freq_hz', item['freq_hz'], 15.0, 500.0),
                       'q': _number(f'{name}.q', item['q'], 0.3, 30.0),
                       'gain_db': _cut(f'{name}.gain_db', item['gain_db']),
                       'axis': _choice(f'{name}.axis', item.get('axis') or 'length', AXES)})
    return result


def _shelves(value):
    needed, result = ('type', 'freq_hz', 'q', 'gain_db'), []
    for name, item in _items('shelves', value):
        _keys(name, item, needed, needed)
        result.append({'type': _choice(f'{name}.type', item['type'], ('Lowshelf', 'Highshelf')),
                       'freq_hz': _number(f'{name}.freq_hz', item['freq_hz'], 20.0, 20000.0),
                       'q': _number(f'{name}.q', item['q'], 0.1, MAX_SHELF_Q),
                       'gain_db': _cut(f'{name}.gain_db', item['gain_db'])})
    return result


def subsonic_floor_hz(port_tuning_hz=None):
    """The lowest allowed corner of the subsonic high-pass: max(18, 0.7 Fb)."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * (port_tuning_hz or 0.0))


def validate_profile(profile):
    """The profile with every default filled in, or EnvironmentalDriftError."""
    _keys('profile', profile, _FIELDS)
    label = profile.get('label', 'custom')
    if type(label) is not str:
        raise EnvironmentalDriftError('label: must be a text')
    setup = {'label': label[:120]}
    for name, (low, high, default) in _NUMBERS.items():
        value = profile.get(name)
        if value is None:
            if default == 'required':
                raise EnvironmentalDriftError(f'{name}: is required', 'missing_field')
            setup[name] = default
        else:
            setup[name] = _cut(name, value) if name.endswith('gain_db') else _number(name, value, low, high)
    for name, (allowed, default) in _CHOICES.items():
        value = profile.get(name)
        setup[name] = default if value is None else _choice(name, value, allowed)

    notches, room, shelves = (profile.get(name) for name in ('notches', 'room_m', 'shelves'))
    if notches is not None and room is not None:
        raise EnvironmentalDriftError('notches: give the calibrated notches or room_m, not both', 'conflict')
    setup['notches'] = _notches([] if notches is None else notches)
    setup['shelves'] = _shelves([] if shelves is None else shelves)
    if room is not None:
        if type(room) not in (list, tuple) or len(room) != 3:
            raise EnvironmentalDriftError('room_m: must be length, width and height')
        room = [_number(f'room_m.{axis}', size, 1.8, 30.0) for axis, size in zip(AXES, room)]
    setup['room_m'] = room

    sub, main = setup['sub_distance_m'], setup['main_distance_m']
    if (sub is None) != (main is None):
        raise EnvironmentalDriftError('sub_distance_m and main_distance_m: give both or neither', 'missing_field')
    if sub is not None:
        if setup['path_diff_m'] is not None:
            raise EnvironmentalDriftError('path_diff_m: give it or the two distances, not both', 'conflict')
        setup['path_diff_m'] = sub - main
    setup['path_diff_m'] = setup['path_diff_m'] or 0.0
    setup['delay_channel'] = setup['delay_channel'] or ('sub' if setup['path_diff_m'] < 0 else 'mains')

    limit = subsonic_floor_hz(setup['port_tuning_hz'])
    if setup['subsonic_hz'] is not None and setup['subsonic_hz'] < limit:
        raise EnvironmentalDriftError(f"subsonic_hz: {setup['subsonic_hz']:g} Hz is below the floor of {limit:g} Hz",
                                      'unsafe_subsonic')
    return setup


# ---- physics -------------------------------------------------------------------------------------
def _air(temp_c, rh_pct, pressure_kpa):
    vapour = _vapour_percent(_number('temp_c', temp_c, *TEMPERATURE_C), _number('rh_pct', rh_pct, *HUMIDITY_PCT),
                             _number('pressure_kpa', pressure_kpa, *PRESSURE_KPA))
    return vapour, 331.3 * math.sqrt(1 + temp_c / 273.15) * (1 + 0.0016 * vapour)


def speed_of_sound(temp_c, rh_pct=50.0, pressure_kpa=DEFAULT_PRESSURE_KPA):
    """The speed of sound in humid air in m/s."""
    return _air(temp_c, rh_pct, pressure_kpa)[1]


def air_absorption_db_per_m(freq_hz, temp_c, rh_pct=50.0, pressure_kpa=DEFAULT_PRESSURE_KPA):
    """The pure-tone absorption of ISO 9613-1 in dB/m."""
    return _absorption(_number('freq_hz', freq_hz, 20.0, 20000.0), temp_c, _air(temp_c, rh_pct, pressure_kpa)[0],
                       pressure_kpa)


def axial_modes(room_m, c):
    """[(axis, order, Hz)] of the first axial modes n c / (2 L) from 20 Hz."""
    return [(axis, order, order * c / (2 * size)) for axis, size in zip(AXES, room_m) for order in MODE_ORDERS
            if order * c / (2 * size) >= LOWEST_MODE_HZ]


def retarget_notch(notch, ratio, door='closed', cal_door='closed'):
    """One calibrated cut, moved with the speed of sound (ratio = c_live / c_cal) and relaxed for the door.

    Only a door that is further open than at calibration relaxes a cut, and no door position makes one deeper.
    """
    scale = min(DOOR_GAIN_SCALE[door] / DOOR_GAIN_SCALE[cal_door], 1.0)
    freq, q, gain = notch['freq_hz'], notch['q'], notch['gain_db']
    shift, bandwidth = freq * (ratio - 1), freq / q
    relaxed = scale < 1 and notch['axis'] == 'length' and q >= NARROW_Q and gain < 0
    live_gain = min(gain * scale, MAX_EQ_GAIN_DB) if relaxed else gain
    return {'axis': notch['axis'], 'freq_cal_hz': round(freq, 2), 'freq_live_hz': round(freq * ratio, 2),
            'shift_hz': round(shift, 3) + 0.0, 'q': q, 'bandwidth_hz': round(bandwidth, 3),
            'off_peak': abs(shift) > bandwidth / 2, 'gain_cal_db': round(gain, 2) + 0.0,
            'gain_live_db': round(live_gain, 2) + 0.0, 'relaxed_for_door': relaxed}


def delay_drift(path_diff_m, c_cal, c_live, calibrated_delay_ms=0.0, delay_channel='mains'):
    """The alignment delay for the live air, kept within 0 to 20 ms.

    ``delta_delay_ms`` is the change of the delay of the mains relative to the subwoofer. ``change_ms`` is the change on
    the channel that carries the delay: the same for the mains, the opposite for the subwoofer.
    """
    calibrated = _number('calibrated_delay_ms', calibrated_delay_ms, *DELAY_MS)
    delta = path_diff_m * (1 / c_live - 1 / c_cal) * 1000
    change = -delta if delay_channel == 'sub' else delta
    wanted = calibrated + change
    delay = min(max(wanted, DELAY_MS[0]), DELAY_MS[1])
    return {'path_diff_m': round(path_diff_m, 4) + 0.0, 'delay_channel': delay_channel,
            'calibrated_delay_ms': calibrated, 'delta_delay_ms': round(delta, 4) + 0.0,
            'change_ms': round(change, 4) + 0.0, 'unclamped_ms': round(wanted, 4) + 0.0,
            'delay_ms': round(delay, 4) + 0.0, 'clamped': delay != wanted}


def limiter_trim_db(temp_c):
    """How far cold or heat lowers the limiter: 1 dB below 5 C, 1 to 3 dB above 35 C, otherwise 0."""
    if temp_c < COLD_SOAK_C:
        return COLD_TRIM_DB
    if temp_c > HOT_GARAGE_C:
        low, high = HOT_TRIM_DB
        return min(low + (high - low) * (temp_c - HOT_GARAGE_C) / (TEMPERATURE_C[1] - HOT_GARAGE_C), high)
    return 0.0


# ---- report --------------------------------------------------------------------------------------
def analyze(profile):
    """What changed between calibration and now, and the settings for now."""
    return _analyze(validate_profile(profile))


def _state(setup, prefix):
    temp, rh, pressure = (setup[f'{prefix}_{name}'] for name in ('temp_c', 'rh_pct', 'pressure_kpa'))
    vapour, speed = _air(temp, rh, pressure)
    return speed, [_absorption(band, temp, vapour, pressure) for band in BANDS_HZ], {
        'temp_c': temp, 'rh_pct': rh, 'pressure_kpa': pressure, 'door': setup[f'{prefix}_door'],
        'water_vapour_molar_pct': round(vapour, 4), 'speed_of_sound_mps': round(speed, 3)}


def _protection(setup, ratio):
    temp, warnings, advice = setup['live_temp_c'], [], []
    trim = limiter_trim_db(temp)
    ceiling = round(min(max(setup['limiter_dbfs'] - trim, LIMITER_DBFS[0]), LIMITER_DBFS[1]), 2)
    if temp < COLD_SOAK_C:
        warnings.append({'code': 'cold_soak', 'message': f'{temp:g} C is below {COLD_SOAK_C:g} C: cold surrounds and '
                         'spiders are stiff, so bass is weaker and the suspension is stressed.'})
        advice.append('Warm up gently: play at a low level for 15 to 30 minutes before any loud bass, and do not turn '
                      'the bass up to make up for the cold.')
    if temp > HOT_GARAGE_C:
        warnings.append({'code': 'hot_garage', 'message': f'{temp:g} C is above {HOT_GARAGE_C:g} C: the amplifier and '
                         'the voice coils have less thermal reserve.'})
        advice.append('Give the amplifier free air and pauses, and keep the lowered limiter while it is hot.')
    if trim and setup['limiter_dbfs'] - trim < LIMITER_DBFS[0]:
        warnings.append({'code': 'limiter_at_minimum', 'message': f'The limiter is already at its lowest setting of '
                         f'{LIMITER_DBFS[0]:g} dBFS; turn the volume down as well.'})
    subsonic, tuning = setup['subsonic_hz'], setup['port_tuning_hz']
    live_tuning = tuning and tuning * ratio
    if subsonic or tuning:
        # The tuning follows c too. Protect the higher of the two, rounded up.
        floor = math.ceil(subsonic_floor_hz(max(tuning, live_tuning) if tuning else None) * 100 - 1e-6) / 100
        subsonic = max(subsonic or 0.0, floor)
        if subsonic >= setup['crossover_hz']:
            raise EnvironmentalDriftError('subsonic_hz: must be below crossover_hz', 'unsafe_subsonic')
    return {'cold_soak': temp < COLD_SOAK_C, 'hot_garage': temp > HOT_GARAGE_C,
            'limiter_requested_dbfs': setup['limiter_dbfs'], 'limiter_trim_db': round(trim, 2),
            'limiter_dbfs': ceiling, 'port_tuning_live_hz': live_tuning and round(live_tuning, 2),
            'subsonic_hz': subsonic}, warnings, advice


def _analyze(setup):
    c_cal, absorption_cal, calibration = _state(setup, 'cal')
    c_live, absorption_live, live = _state(setup, 'live')
    ratio, distance = c_live / c_cal, setup['listening_distance_m']
    notches = setup['notches']
    if setup['room_m']:
        notches = [{'freq_hz': freq, 'q': setup['room_q'], 'gain_db': setup['room_gain_db'], 'axis': axis}
                   for axis, _, freq in axial_modes(setup['room_m'], c_cal)]
    rows = [retarget_notch(notch, ratio, setup['live_door'], setup['cal_door']) for notch in notches]
    alignment = delay_drift(setup['path_diff_m'], c_cal, c_live, setup['calibrated_delay_ms'], setup['delay_channel'])
    protection, warnings, advice = _protection(setup, ratio)
    drifted = [row for row in rows if row['off_peak']]
    if drifted:
        warnings.append({'code': 'notch_off_peak', 'message': 'The calibrated notch no longer covers its mode: '
                         + ', '.join(f"{row['freq_cal_hz']:g} -> {row['freq_live_hz']:g} Hz" for row in drifted) + '.'})
        advice.append('Use the retargeted notches, then confirm them with a measurement.')
    if alignment['clamped']:
        warnings.append({'code': 'delay_clamped', 'message': f"The alignment asks for {alignment['unclamped_ms']:g} ms; "
                         f"it was kept at {alignment['delay_ms']:g} ms."})
    if setup['live_door'] != setup['cal_door']:
        warnings.append({'code': 'door_changed', 'message': f"The door is {setup['live_door']} and was "
                         f"{setup['cal_door']} at calibration: the modes along the length differ."})
        advice.append('Keep a separate measurement for each door position that you use often.')
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'label': setup['label'], 'inputs': setup,
            'calibration': calibration, 'live': live, 'speed_of_sound_shift_pct': round((ratio - 1) * 100, 3) + 0.0,
            'air_absorption': {'distance_m': distance, 'bands': [
                {'freq_hz': band, 'cal_db_per_m': round(a, 6), 'live_db_per_m': round(b, 6),
                 'delta_db': round((b - a) * distance, 4) + 0.0}
                for band, a, b in zip(BANDS_HZ, absorption_cal, absorption_live)]},
            'notches': rows, 'shelves': setup['shelves'], 'alignment': alignment, 'protection': protection,
            'warnings': warnings, 'recommendations': advice, 'note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def assert_safe_filters(filters, port_tuning_hz=None):
    """Give back CamillaDSP filters, or refuse a boost, a steep shelf, or an unsafe delay, limiter or subsonic filter.

    A kind of filter that this engine does not make is refused as well.
    """
    for name, item in filters.items():
        name, values = f'filters.{name}', item['parameters']
        kind = item['type'], values.get('type')
        if kind[0] == 'Biquad' and kind[1] in ('Peaking', 'Lowshelf', 'Highshelf'):
            _cut(f'{name}.gain', values.get('gain'))
            _number(f'{name}.q', values.get('q'), 0.1, 30.0 if kind[1] == 'Peaking' else MAX_SHELF_Q)
        elif kind == ('BiquadCombo', 'ButterworthHighpass'):
            _number(f'{name}.freq', values.get('freq'), subsonic_floor_hz(port_tuning_hz), 200.0)
        elif kind[0] == 'Delay' and values.get('unit') == 'ms':
            _number(f'{name}.delay', values.get('delay'), *DELAY_MS)
        elif kind[0] == 'Limiter':
            _number(f'{name}.clip_limit', values.get('clip_limit'), *LIMITER_DBFS)
        elif kind not in (('BiquadCombo', 'LinkwitzRileyHighpass'), ('BiquadCombo', 'LinkwitzRileyLowpass')):
            raise EnvironmentalDriftError(f'{name}: this kind of filter is not allowed', 'unsafe_filter')
    return filters


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _cut_filter(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def _build(report):
    """(configuration, options for the linter) for two mains and a subwoofer. The limiter is last on every output."""
    setup, protection, alignment = report['inputs'], report['protection'], report['alignment']
    filters = {f'mode_{index}': _cut_filter('Peaking', row['freq_live_hz'], row['q'], row['gain_live_db'])
               for index, row in enumerate(report['notches'], 1)}
    filters.update({f'shelf_{index}': _cut_filter(item['type'], item['freq_hz'], item['q'], item['gain_db'])
                    for index, item in enumerate(report['shelves'], 1)})
    # The same cuts everywhere, so that they do not change the phase between the mains and the subwoofer.
    shared, options = list(filters), {'speaker_mode': '2.1'}
    chains = {'mains': ['main_highpass', *shared], 'sub': ['sub_lowpass', *shared]}
    filters['main_highpass'] = _combo('LinkwitzRileyHighpass', setup['crossover_hz'])
    filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', setup['crossover_hz'])
    if protection['subsonic_hz']:
        filters['subsonic'] = _combo('ButterworthHighpass', protection['subsonic_hz'])
        chains['sub'].insert(0, 'subsonic')
    filters['alignment_delay'] = {'type': 'Delay', 'parameters': {
        'delay': alignment['delay_ms'], 'unit': 'ms', 'subsample': True}}
    chains[alignment['delay_channel']].append('alignment_delay')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': protection['limiter_dbfs'], 'soft_clip': True}}
    if setup['port_tuning_hz']:
        options.update(ported_sub_channels=[2], port_tuning_hz=setup['port_tuning_hz'])
    sources = [[(0, 0.0)], [(1, 0.0)], [(0, -6.03), (1, -6.03)]]    # L + R stays below 0 dB
    config = {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PROGRAM_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': assert_safe_filters(filters, setup['port_tuning_hz']),
        'mixers': {'outputs': {
            'channels': {'in': 2, 'out': 3}, 'labels': ['main_left', 'main_right', 'sub'],
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in source]}
                        for dest, source in enumerate(sources)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'outputs'},
                     *({'type': 'Filter', 'channels': channels, 'names': [*chains[name], 'output_limiter']}
                       for name, channels in (('mains', [0, 1]), ('sub', [2])))]}
    return config, options


def dsp_config(profile):
    """A linted, cut-only CamillaDSP configuration as a dict and as YAML. Nothing is applied."""
    return _dsp_config(analyze(profile))


def _dsp_config(report):
    config, options = _build(report)
    lint = lint_dsp_config(config, **options)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise EnvironmentalDriftError('dsp: the linter refuses this configuration: '
                                      + ' '.join([*lint['violations'], *lint['warnings']])[:400], 'lint_failed')
    live = report['live']
    text = (f'# Made by garage_audio.{ENGINE}. It was not applied.\n'
            f"# For {live['temp_c']:g} C, {live['rh_pct']:g}% RH, door {live['door']}. Replace both device names.\n"
            '# Keep every gain at 0 dB or below and the limiter last. Start with the amplifiers turned down.\n---\n'
            + to_yaml(config) + '\n')
    return {'config': config, 'yaml': text,
            'lint': {'verdict': lint['verdict'], 'violations': 0, 'warnings': 0, 'options': options}}


def full_report(profile):
    """The analysis together with its configuration."""
    report = analyze(profile)
    return {**report, 'dsp': _dsp_config(report)}


# ---- command line --------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise EnvironmentalDriftError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def list_presets():
    """Names and labels of the presets, and which of them are refused on purpose."""
    return [{'name': name, 'label': item['label'], 'refused': name not in SAFE_PRESETS}
            for name, item in PRESETS.items()]


def _text(report):
    alignment, protection, air = report['alignment'], report['protection'], report['air_absorption']
    lines = [report['label']]
    for title, state in (('Calibration', report['calibration']), ('Live', report['live'])):
        lines.append(f"{title + ':':<13}{state['temp_c']:g} C, {state['rh_pct']:g}% RH, door {state['door']}, "
                     f"c = {state['speed_of_sound_mps']:.2f} m/s")
    lines += [f"Speed of sound shift: {report['speed_of_sound_shift_pct']:+.2f}%",
              f"Air absorption at {air['distance_m']:g} m (+ is more loss):"]
    lines += [f"  {row['freq_hz']:>5} Hz  {row['cal_db_per_m']:.5f} -> {row['live_db_per_m']:.5f} dB/m  "
              f"change {row['delta_db']:+.3f} dB" for row in air['bands']]
    if report['notches']:
        lines.append('Room-mode notches:')
    for row in report['notches']:
        marks = (', OFF PEAK' if row['off_peak'] else '') + (', relaxed for the door' if row['relaxed_for_door'] else '')
        lines.append(f"  {row['axis']:<6} {row['freq_cal_hz']:6.2f} -> {row['freq_live_hz']:6.2f} Hz "
                     f"({row['shift_hz']:+.2f}, BW/2 {row['bandwidth_hz'] / 2:.2f})  Q {row['q']:g}  "
                     f"{row['gain_cal_db']:g} -> {row['gain_live_db']:g} dB{marks}")
    lines += [f"Shelf: {item['type']} {item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB"
              for item in report['shelves']]
    lines.append(f"Alignment delay on the {alignment['delay_channel']}: {alignment['calibrated_delay_ms']:.3f} -> "
                 f"{alignment['delay_ms']:.3f} ms ({alignment['change_ms']:+.3f} ms"
                 + (', clamped)' if alignment['clamped'] else ')'))
    if protection['subsonic_hz']:
        lines.append(f"Subsonic high-pass: {protection['subsonic_hz']:g} Hz")
    lines.append(f"Limiter: {protection['limiter_dbfs']:g} dBFS, last on every output "
                 f"(trim {protection['limiter_trim_db']:g} dB)")
    lines += [f"Warning: {item['message']}" for item in report['warnings']]
    lines += [f'Advice: {item}' for item in report['recommendations']]
    return '\n'.join([*lines, report['note']])


def _room_option(text):
    return [float(part) for part in text.split(':')]


def _notch_option(text):
    freq, q, gain, *axis = text.split(':')
    if len(axis) > 1:
        raise ValueError
    return {'freq_hz': float(freq), 'q': float(q), 'gain_db': float(gain), **({'axis': axis[0]} if axis else {})}


def _shelf_option(text):
    kind, freq, q, gain = text.split(':')
    return {'type': kind, 'freq_hz': float(freq), 'q': float(q), 'gain_db': float(gain)}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise EnvironmentalDriftError(message, 'usage')


def _parser():
    parser = _Parser(prog=f'python3 -m garage_audio.{ENGINE}', allow_abbrev=False,
                     description='Acoustic drift of a garage with weather and door position, with cut-only protection. '
                                 'Read-only. Exit 0 is success, 2 is refused or invalid.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help='start from a preset; other options go on top')
    source.add_argument('--list-presets', action='store_true')
    source.add_argument('--all', action='store_true', help='every preset; the unsafe ones must be refused')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true')
    form.add_argument('--emit-yaml', action='store_true', help='only the CamillaDSP configuration')
    for name, (low, high, default) in _NUMBERS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='X',
                            help=f'{low:g} to {high:g}' + (f', default {default:g}' if type(default) is float else ''))
    for name, (allowed, _) in _CHOICES.items():
        parser.add_argument('--' + name.replace('_', '-'), metavar='NAME', help=', '.join(allowed))
    parser.add_argument('--notch', type=_notch_option, action='append', metavar='HZ:Q:DB[:AXIS]', dest='notches',
                        help='a calibrated notch; may be repeated and replaces those of the preset')
    parser.add_argument('--room-m', type=_room_option, metavar='L:W:H', help='notches for the axial modes instead')
    parser.add_argument('--shelf', type=_shelf_option, action='append', metavar='TYPE:HZ:Q:DB', dest='shelves',
                        help='a Lowshelf or Highshelf cut; may be repeated')
    return parser


def _run_all(options):
    reports, refused = {}, {}
    for name in PRESETS:
        try:
            reports[name] = full_report(get_preset(name))
        except EnvironmentalDriftError as error:
            refused[name] = {'code': error.code, 'message': error.message}
    if set(reports) != set(SAFE_PRESETS):
        raise EnvironmentalDriftError('all: a preset did not behave as declared', 'preset_mismatch')
    if options['json']:
        return json.dumps({'reports': reports, 'refused': refused}, indent=2, allow_nan=False)
    if options['emit_yaml']:
        return '\n'.join(f"# Preset {name}\n{item['dsp']['yaml']}" for name, item in reports.items()).rstrip()
    return '\n\n'.join([f'[{name}] {_text(item)}' for name, item in reports.items()]
                       + [f"[{name}] refused: {item['message']}" for name, item in refused.items()])


def _merge(profile, given):
    """Options on top of a preset. One way to state the notches or the paths replaces the other."""
    for new, old in (('notches', ('room_m',)), ('room_m', ('notches',)),
                     ('path_diff_m', ('sub_distance_m', 'main_distance_m')),
                     ('sub_distance_m', ('path_diff_m',)), ('main_distance_m', ('path_diff_m',))):
        if new in given:
            for name in old:
                profile.pop(name, None)
    return {**profile, **given}


def _run(options):
    given = {name: value for name, value in options.items()
             if value is not None and name not in ('preset', 'list_presets', 'all', 'json', 'emit_yaml')}
    if (options['list_presets'] or options['all']) and given:
        raise EnvironmentalDriftError('options: --list-presets and --all take no values of a set-up')
    if options['list_presets']:
        rows = list_presets()
        if options['json']:
            return json.dumps({'presets': rows}, indent=2)
        return '\n'.join(f"{row['name']:<27}{row['label']}" for row in rows)
    if options['all']:
        return _run_all(options)
    if options['preset'] is None and not given:
        raise EnvironmentalDriftError('profile: give --preset or at least --live-temp-c and --live-rh-pct',
                                      'missing_field')
    report = full_report(_merge({} if options['preset'] is None else get_preset(options['preset']), given))
    if options['emit_yaml']:
        return report['dsp']['yaml'].rstrip('\n')
    return json.dumps(report, indent=2, allow_nan=False) if options['json'] else _text(report)


def main(argv=None):
    """Run the command line. 0 is success, 2 is refused or invalid input."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        print(_run(vars(_parser().parse_args(argv))))
        return 0
    except EnvironmentalDriftError as error:
        print(json.dumps({'error': {'code': error.code, 'message': error.message}}) if '--json' in argv
              else f'error: {error.message}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
