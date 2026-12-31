"""Outdoor patio and driveway propagation, delay-fill and neighbor compliance engine (stdlib only).

``analyze(profile)`` predicts the level of a patio zone at the seats and at the property line, the cut that meets the
limit of the neighbor and the delay of the patio fill. ``dsp_config(profile)`` puts these in a linted, cut-only
CamillaDSP configuration. Both take a plain, flat dict, as ``--input`` does, and return plain JSON data. An invalid or
unsafe value raises ``PatioEngineError``, whose message starts with the name of the parameter.

Model, per octave band from 125 Hz to 8 kHz. An attenuation is positive when it makes the sound quieter:

    L(receiver) = L(1 m) + zone gain + shelf - A_div - A_atm - A_gr - A_bar

* A_div = 20 log10(d / 1 m), with d the straight distance from the speaker to the ear, heights included.
* A_atm = alpha d / 1000, with alpha in dB/km from the formulas of ISO 9613-1 at 101.325 kPa.
* A_gr = A_s + A_r + A_m of ISO 9613-2, table 3, with the same ground factor G in all three regions. It is NEGATIVE
  over hard ground, down to -3 dB close by, because the reflection adds to the direct sound. That makes it louder.
* A_bar = 10 log10(3 + 20 N), at most 20 dB, with N = 2 delta / wavelength and delta = a + b - d. delta counts as
  negative where the top of the barrier is below the line of sight, and A_bar is 0 dB for N <= -0.1. The barrier is a
  long, thin, tight screen across the path. It only acts on a receiver behind it.
* c = 331.3 + 0.606 T in m/s, for the wavelength and for the delay.

A_gr and A_bar are added. ISO 9613-2 instead lets a barrier replace the ground effect, so behind a fence on soft ground
this sum can promise too much; the report says so where it happens. Not modeled: the band at 63 Hz and below (dBC is
too low for a subwoofer), wind, temperature gradients, house walls, sound around the ends of a fence, directivity.

Verdict: PASS if the zone meets the limit as configured, WARN if it needs the trim or something else needs attention,
FAIL if no permitted trim is enough.

Read-only: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import copy
import json
import math
import os
import sys

from .acoustic_leakage_neighbor_engine import (
    A_WEIGHTING_DB as _A_ALL, C_WEIGHTING_DB as _C_ALL, SHAPES as _SHAPES_ALL, LeakageEngineError, energy_sum_db,
    eq_response_db, read_input, to_yaml)
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'

BANDS_HZ = (125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)
BAND_NAMES = tuple(f'{band:g}' for band in BANDS_HZ)
A_WEIGHTING_DB = {band: _A_ALL[band] for band in BANDS_HZ}
C_WEIGHTING_DB = {band: _C_ALL[band] for band in BANDS_HZ}
WEIGHTINGS = {'dBA': A_WEIGHTING_DB, 'dBC': C_WEIGHTING_DB}
SHAPES = {name: {band: shape[band] for band in BANDS_HZ} for name, shape in _SHAPES_ALL.items()}
NEIGHBOR_LIMITS_DBA = {'daytime': 55.0, 'nighttime': 45.0}
GROUND_FACTORS = {'asphalt_or_concrete': 0.0, 'packed_gravel': 0.5, 'grass_lawn': 1.0}

# Hard safety limits.
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
MAX_GAIN_DB, MIN_GAIN_DB = 0.0, -100.0
MAX_SHELF_Q = 0.7071                        # above 1 / sqrt(2) a cut-only shelf overshoots into a boost
MAX_DELAY_MS = 20.0
MAX_PLAY_MIN = 240.0
MAX_BARRIER_DB, MIN_FRESNEL = 20.0, -0.1

# The smallest and the largest value of each number, both allowed, and the unit.
_DISTANCE, _HEIGHT = (0.1, 1000.0, 'm'), (0.0, 20.0, 'm')
LIMITS = {
    'source_dba': (0.0, 140.0, 'dBA'), 'band_spl_db': (0.0, 140.0, 'dB'),
    'patio_m': _DISTANCE, 'property_line_m': _DISTANCE,
    'h_src_m': _HEIGHT, 'h_patio_m': _HEIGHT, 'h_neighbor_m': _HEIGHT,
    'temp_c': (-40.0, 60.0, 'degrees C'), 'rh_pct': (1.0, 100.0, '%'), 'ground_factor': (0.0, 1.0, ''),
    'h_bar_m': (0.1, 20.0, 'm'), 'd_src_bar_m': _DISTANCE,
    'neighbor_limit_dba': (20.0, 100.0, 'dBA'),
    'd_main_to_patio_m': _DISTANCE, 'haas_offset_ms': (0.0, MAX_DELAY_MS, 'ms'), 'delay_ms': (0.0, MAX_DELAY_MS, 'ms'),
    'gain_db': (MIN_GAIN_DB, MAX_GAIN_DB, 'dB'), 'shelf_gain_db': (-24.0, MAX_GAIN_DB, 'dB'),
    'shelf_freq_hz': (20.0, 1000.0, 'Hz'), 'shelf_q': (0.1, MAX_SHELF_Q, ''),
    'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS'), 'play_duration_min': (0.1, MAX_PLAY_MIN, 'min'),
}
DEFAULTS = {
    'h_src_m': 1.2, 'h_patio_m': 1.2, 'h_neighbor_m': 1.5, 'temp_c': 20.0, 'rh_pct': 50.0, 'ground_factor': 0.0,
    'haas_offset_ms': 0.0, 'gain_db': 0.0, 'shelf_gain_db': 0.0, 'shelf_freq_hz': 120.0, 'shelf_q': 0.7,
    'limiter_dbfs': DEFAULT_LIMITER_DBFS, 'play_duration_min': MAX_PLAY_MIN,
}
REQUIRED = ('patio_m', 'property_line_m')
OPTIONAL = ('h_bar_m', 'd_src_bar_m', 'd_main_to_patio_m', 'delay_ms')
NUMBERS = tuple(name for name in LIMITS if name != 'band_spl_db')
FIELDS = ('label', 'period', 'shape', 'spectrum', *NUMBERS)
SAMPLE_RATE_HZ, MAX_LABEL = 48000, 80
SAFETY_NOTE = ('Prediction only: nothing was played or applied. Measure at the property line, check the local '
               'ordinance and replace the device placeholders before use.')

PRESETS = {
    'driveway_car_wash_asphalt': {
        'label': 'Car wash on an asphalt driveway, hot and dry', 'source_dba': 78.0, 'patio_m': 4.0,
        'property_line_m': 15.0, 'temp_c': 32.0, 'rh_pct': 25.0, 'ground_factor': 0.0},
    'backyard_patio_with_6ft_fence': {
        'label': 'Backyard patio on grass behind a 6 ft fence', 'source_dba': 80.0, 'patio_m': 3.0,
        'property_line_m': 12.0, 'temp_c': 24.0, 'rh_pct': 55.0, 'ground_factor': 1.0, 'h_bar_m': 1.83,
        'd_src_bar_m': 9.0},
    'evening_cookout_delay_fill_4m': {
        'label': 'Evening cookout, patio fill 4 m from the garage speakers', 'source_dba': 74.0, 'patio_m': 2.5,
        'property_line_m': 18.0, 'temp_c': 20.0, 'rh_pct': 75.0, 'ground_factor': 0.5, 'd_main_to_patio_m': 4.0},
    'late_night_quiet_patio_limit': {
        'label': 'Late night, quiet patio with a bass cut', 'period': 'nighttime', 'source_dba': 72.0, 'patio_m': 2.0,
        'property_line_m': 12.0, 'temp_c': 15.0, 'rh_pct': 80.0, 'ground_factor': 1.0, 'shelf_gain_db': -6.0,
        'limiter_dbfs': -6.0, 'play_duration_min': 120.0},
}
_BASE = {'source_dba': 74.0, 'patio_m': 3.0, 'property_line_m': 15.0}
UNSAFE_PRESETS = {
    'unsafe_delay_above_20ms': {**_BASE, 'label': 'Refused: 25 ms of delay', 'delay_ms': 25.0},
    'unsafe_positive_patio_boost': {**_BASE, 'label': 'Refused: 3 dB of boost', 'gain_db': 3.0},
    'unsafe_shelf_q': {**_BASE, 'label': 'Refused: shelf with a Q of 1.2', 'shelf_gain_db': -6.0, 'shelf_q': 1.2},
    'unsafe_limiter_off': {**_BASE, 'label': 'Refused: limiter at 0 dBFS', 'limiter_dbfs': 0.0},
    'unsafe_all_day_playback': {**_BASE, 'label': 'Refused: 10 hours of playback', 'play_duration_min': 600.0},
}
ALL_PRESETS = {**PRESETS, **UNSAFE_PRESETS}


class PatioEngineError(ValueError):
    """A value that cannot be used. ``code`` is stable, ``message`` starts with the name of the parameter."""

    def __init__(self, message, code='invalid_parameter'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def check_number(name, value, label=None):
    """The value as a finite float inside ``LIMITS[name]``. Bools, texts, NaN and infinities are refused."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # false for NaN; exact for any int
        shown = f'{low:g} to {high:g} {unit}'.rstrip()
        raise PatioEngineError(f'{label or name}: must be a number from {shown}')
    return float(value) + 0.0               # no -0.0


def _choice(value, label, allowed):
    if type(value) is not str or value not in allowed:
        raise PatioEngineError(f"{label}: must be one of {', '.join(allowed)}", 'unknown_name')
    return value


def _band(value):
    if type(value) not in (int, float) or value not in BANDS_HZ:
        raise PatioEngineError(f"band_hz: must be one of {', '.join(BAND_NAMES)}")
    return float(value)


def _source(profile):
    """{band: dB SPL at 1 m} from a spectrum, or from a level in dBA and a shape."""
    if 'spectrum' in profile:
        if 'source_dba' in profile or 'shape' in profile:
            raise PatioEngineError('spectrum: cannot be combined with source_dba or shape', 'conflict')
        given = profile['spectrum']
        if type(given) is not dict or set(given) != set(BAND_NAMES):
            raise PatioEngineError(f"spectrum: must be an object with exactly the bands {', '.join(BAND_NAMES)}")
        return {band: check_number('band_spl_db', given[name], f'spectrum.{name}')
                for band, name in zip(BANDS_HZ, BAND_NAMES)}
    if 'source_dba' not in profile:
        raise PatioEngineError('source_dba: is missing', 'missing_field')
    level = check_number('source_dba', profile['source_dba'])
    shape = SHAPES[_choice(profile.get('shape', 'music'), 'shape', tuple(SHAPES))]
    offset = level - overall_db(shape)
    return {band: shape[band] + offset for band in BANDS_HZ}


def validate_profile(profile):
    """A checked, complete copy of a profile, with the source as a spectrum."""
    if type(profile) is not dict:
        raise PatioEngineError('profile: must be an object')
    unknown = [key for key in profile if key not in FIELDS]
    if unknown:
        raise PatioEngineError(f"profile: unknown field {ascii(unknown[0])[:60]}; allowed: {', '.join(FIELDS)}",
                               'unknown_field')
    label = profile.get('label', 'patio')
    if type(label) is not str or not 1 <= len(label) <= MAX_LABEL or not label.isprintable():
        raise PatioEngineError(f'label: must be a printable text of 1 to {MAX_LABEL} characters')
    result = {'label': label,
              'period': _choice(profile.get('period', 'daytime'), 'period', tuple(NEIGHBOR_LIMITS_DBA))}
    for name in REQUIRED:
        if name not in profile:
            raise PatioEngineError(f'{name}: is missing', 'missing_field')
        result[name] = check_number(name, profile[name])
    for name, default in DEFAULTS.items():
        result[name] = check_number(name, profile.get(name, default))
    for name in OPTIONAL:
        result[name] = check_number(name, profile[name]) if name in profile else None
    result['neighbor_limit_dba'] = check_number(
        'neighbor_limit_dba', profile.get('neighbor_limit_dba', NEIGHBOR_LIMITS_DBA[result['period']]))
    result['source'] = _source(profile)
    if (result['h_bar_m'] is None) != (result['d_src_bar_m'] is None):
        raise PatioEngineError('h_bar_m: must be given together with d_src_bar_m', 'missing_field')
    if result['d_src_bar_m'] is not None and result['d_src_bar_m'] >= result['property_line_m']:
        raise PatioEngineError('d_src_bar_m: must be smaller than property_line_m', 'conflict')
    if result['haas_offset_ms'] > 0 and result['d_main_to_patio_m'] is None:
        raise PatioEngineError('haas_offset_ms: needs d_main_to_patio_m', 'missing_field')
    return result


# ---- acoustics -----------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0


def overall_db(spectrum, weighting='dBA'):
    """The overall level of {band: dB} with a weighting, as an energy sum."""
    table = WEIGHTINGS[weighting]
    return energy_sum_db(spectrum[band] + table[band] for band in BANDS_HZ)


def speed_of_sound_mps(temp_c):
    return 331.3 + 0.606 * check_number('temp_c', temp_c)


def _positive(name, value):
    if type(value) not in (int, float) or not 0 < value <= 1e6:
        raise PatioEngineError(f'{name}: must be a number above 0')
    return float(value)


def divergence_db(d_m):
    """20 log10(d / 1 m). Negative closer than 1 m."""
    return 20 * math.log10(_positive('d_m', d_m))


def air_absorption_db_per_km(freq_hz, temp_c, rh_pct):
    """The pure-tone coefficient of ISO 9613-1 at 101.325 kPa."""
    freq = _positive('freq_hz', freq_hz)
    kelvin, humidity = check_number('temp_c', temp_c) + 273.15, check_number('rh_pct', rh_pct)
    ratio = kelvin / 293.15
    # Molar concentration of water vapor in percent, then the relaxation frequencies of oxygen and nitrogen.
    vapor = humidity * 10 ** (4.6151 - 6.8346 * (273.16 / kelvin) ** 1.261)
    oxygen = 24 + 4.04e4 * vapor * (0.02 + vapor) / (0.391 + vapor)
    nitrogen = ratio ** -0.5 * (9 + 280 * vapor * math.exp(-4.170 * (ratio ** (-1 / 3) - 1)))
    classical = 1.84e-11 * ratio ** 0.5
    relaxation = ratio ** -2.5 * (0.01275 * math.exp(-2239.1 / kelvin) / (oxygen + freq ** 2 / oxygen)
                                  + 0.1068 * math.exp(-3352.0 / kelvin) / (nitrogen + freq ** 2 / nitrogen))
    return 1000 * 8.686 * freq ** 2 * (classical + relaxation)


def air_absorption_db(freq_hz, temp_c, rh_pct, d_m):
    return air_absorption_db_per_km(freq_hz, temp_c, rh_pct) * _positive('d_m', d_m) / 1000


def _region_db(band, factor, height, distance):
    """A_s or A_r of ISO 9613-2, table 3, for one end of the path."""
    if band >= 2000:
        return -1.5 * (1 - factor)
    near = 1 - math.exp(-distance / 50)
    if band == 125:
        shape = (1.5 + 3.0 * math.exp(-0.12 * (height - 5) ** 2) * near
                 + 5.7 * math.exp(-0.09 * height ** 2) * (1 - math.exp(-2.8e-6 * distance ** 2)))
    else:
        size, slope = {250.0: (8.6, 0.09), 500.0: (14.0, 0.46), 1000.0: (5.0, 0.90)}[band]
        shape = 1.5 + size * math.exp(-slope * height ** 2) * near
    return -1.5 + factor * shape


def ground_attenuation_db(band_hz, ground_factor, h_src_m, h_rec_m, d_m):
    """A_gr of ISO 9613-2, table 3, over the horizontal distance d. Negative means louder."""
    band, factor = _band(band_hz), check_number('ground_factor', ground_factor)
    source, receiver = check_number('h_src_m', h_src_m), check_number('h_patio_m', h_rec_m, 'h_rec_m')
    distance = _positive('d_m', d_m)
    reach = 30 * (source + receiver)
    middle = 0.0 if distance <= reach else -3 * (1 - reach / distance) * (1 - factor)
    return _region_db(band, factor, source, distance) + _region_db(band, factor, receiver, distance) + middle


def path_difference_m(h_bar_m, d_src_bar_m, d_m, h_src_m, h_rec_m):
    """delta = a + b - d over the top, negative if the top is below the line of sight. d_m is horizontal."""
    top, near = check_number('h_bar_m', h_bar_m), check_number('d_src_bar_m', d_src_bar_m)
    source, receiver = check_number('h_src_m', h_src_m), check_number('h_patio_m', h_rec_m, 'h_rec_m')
    far = _positive('d_m', d_m) - near
    if far <= 0:
        raise PatioEngineError('d_src_bar_m: the barrier must stand between the source and the receiver', 'conflict')
    detour = (math.hypot(near, top - source) + math.hypot(far, top - receiver)
              - math.hypot(near + far, source - receiver))
    sight = source + (receiver - source) * near / (near + far)
    return max(0.0, detour) * (1 if top >= sight else -1) + 0.0


def fresnel_number(freq_hz, delta_m, temp_c=20.0):
    return 2 * delta_m * _positive('freq_hz', freq_hz) / speed_of_sound_mps(temp_c)


def maekawa_db(fresnel):
    """10 log10(3 + 20 N), from 0 dB at N = -0.1 to at most 20 dB."""
    if type(fresnel) not in (int, float) or not math.isfinite(fresnel):
        raise PatioEngineError('fresnel: must be a finite number')
    if fresnel <= MIN_FRESNEL:
        return 0.0
    return min(MAX_BARRIER_DB, max(0.0, 10 * math.log10(3 + 20 * fresnel)))


def barrier_attenuation_db(freq_hz, h_bar_m, d_src_bar_m, d_m, h_src_m, h_rec_m, temp_c=20.0):
    delta = path_difference_m(h_bar_m, d_src_bar_m, d_m, h_src_m, h_rec_m)
    return maekawa_db(fresnel_number(freq_hz, delta, temp_c))


def _receiver(day, distance, height):
    """(report, {band: exact level}) at a horizontal distance and a height."""
    slant = max(math.hypot(distance, height - day['h_src_m']), 1e-9)
    screened = day['d_src_bar_m'] is not None and day['d_src_bar_m'] < distance
    delta = (path_difference_m(day['h_bar_m'], day['d_src_bar_m'], distance, day['h_src_m'], height)
             if screened else None)
    shelf = {'type': 'Lowshelf', 'freq_hz': day['shelf_freq_hz'], 'q': day['shelf_q'], 'gain_db': day['shelf_gain_db']}
    rows, levels = [], {}
    for band in BANDS_HZ:
        dsp = day['gain_db'] + (eq_response_db(shelf, band, SAMPLE_RATE_HZ) if day['shelf_gain_db'] < 0 else 0.0)
        number = fresnel_number(band, delta, day['temp_c']) if screened else None
        losses = {'a_div_db': divergence_db(slant),
                  'a_atm_db': air_absorption_db(band, day['temp_c'], day['rh_pct'], slant),
                  'a_gr_db': ground_attenuation_db(band, day['ground_factor'], day['h_src_m'], height, distance),
                  'a_bar_db': maekawa_db(number) if screened else 0.0}
        levels[band] = day['source'][band] + dsp - math.fsum(losses.values())
        rows.append({'freq_hz': band, 'source_db': _tidy(day['source'][band]), 'dsp_db': _tidy(dsp),
                     **{name: _tidy(value) for name, value in losses.items()},
                     'fresnel_number': None if number is None else _tidy(number), 'level_db': _tidy(levels[band])})
    return {'distance_m': distance, 'height_m': height, 'behind_barrier': screened,
            'path_difference_m': None if delta is None else _tidy(delta), 'dba': _tidy(overall_db(levels)),
            'dbc': _tidy(overall_db(levels, 'dBC')), 'bands': rows}, levels


# ---- alignment and trim --------------------------------------------------------------------------
def align_delay(d_main_to_patio_m, temp_c=20.0, haas_offset_ms=0.0):
    """The delay of the patio fill, or the advice to run an independent zone if the way alone takes over 20 ms."""
    distance, speed = check_number('d_main_to_patio_m', d_main_to_patio_m), speed_of_sound_mps(temp_c)
    offset = check_number('haas_offset_ms', haas_offset_ms)
    flight = 1000 * distance / speed
    result = {'mode': 'delay_fill', 'speed_of_sound_mps': _tidy(speed), 'd_main_to_patio_m': distance,
              'flight_ms': _tidy(flight), 'haas_offset_ms': offset, 'delay_ms': _tidy(flight + offset),
              'max_distance_m': _tidy(MAX_DELAY_MS * speed / 1000)}
    if flight > MAX_DELAY_MS:
        return {**result, 'mode': 'independent_zone', 'delay_ms': 0.0}
    if flight + offset > MAX_DELAY_MS:
        raise PatioEngineError(f'haas_offset_ms: the delay would be {flight + offset:.2f} ms, above the limit of '
                               f'{MAX_DELAY_MS:g} ms; at most {math.floor((MAX_DELAY_MS - flight) * 100) / 100:g} ms '
                               'of offset fits', 'unsafe_delay')
    return result


def _alignment(day):
    result = (align_delay(day['d_main_to_patio_m'], day['temp_c'], day['haas_offset_ms'])
              if day['d_main_to_patio_m'] is not None else
              {'mode': 'none', 'speed_of_sound_mps': _tidy(speed_of_sound_mps(day['temp_c'])), 'delay_ms': 0.0})
    if day['delay_ms'] is not None:
        result.update(mode='explicit', delay_ms=day['delay_ms'])
    return result


def neighbor_trim_db(level_dba, limit_dba):
    """The cut that brings a level to the limit, rounded down to 1e-6 dB; 0 if it is compliant. Never positive."""
    for name, value in (('level_dba', level_dba), ('limit_dba', limit_dba)):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise PatioEngineError(f'{name}: must be a finite number')
    return 0.0 if level_dba <= limit_dba else math.floor((limit_dba - level_dba) * 1e6) / 1e6


def _advice(day, report):
    found, compliance, alignment = [], report['compliance'], report['alignment']
    trim = compliance['trim_db']
    if not compliance['trim_available']:
        found.append(f'No permitted trim meets the limit: the zone gain would be below {MIN_GAIN_DB:g} dB. '
                     'Turn the source down or move it away from the property line.')
    elif trim < 0:
        found.append(f'Turn the patio zone down by {math.ceil(round(-trim * 10, 5)) / 10:.1f} dB; '
                     'dsp-config writes the exact trim.')
    if alignment.get('flight_ms', 0.0) > MAX_DELAY_MS:     # with an explicit delay too
        found.append(f"The patio is too far for a delay fill: the sound takes {alignment['flight_ms']:.1f} ms, above "
                     f"{MAX_DELAY_MS:g} ms ({alignment['max_distance_m']:.2f} m). Run it as an independent zone with "
                     'its own volume and no delay.')
    if any(row['a_bar_db'] > 0 and row['a_gr_db'] > 0 for row in report['property_line']['bands']):
        found.append('The barrier and the soft ground are both counted, which can promise too much: measure behind '
                     'the fence.')
    return found


def _analyze(day):
    patio, _ = _receiver(day, day['patio_m'], day['h_patio_m'])
    line, levels = _receiver(day, day['property_line_m'], day['h_neighbor_m'])
    level, limit = overall_db(levels), day['neighbor_limit_dba']
    trim = neighbor_trim_db(level, limit)
    possible = day['gain_db'] + trim >= MIN_GAIN_DB
    # Every band gets the same trim, so the overall levels move by exactly that.
    after = {place: {name: _tidy(row[name] + trim) for name in ('dba', 'dbc')}
             for place, row in (('patio', patio), ('property_line', line))} if possible else None
    report = {
        'schema_version': SCHEMA_VERSION, 'action': 'analyze', 'label': day['label'], 'verdict': PASS,
        'period': day['period'],
        'conditions': {name: day[name] for name in ('temp_c', 'rh_pct', 'ground_factor', 'h_src_m')},
        'barrier': None if day['h_bar_m'] is None else {name: day[name] for name in ('h_bar_m', 'd_src_bar_m')},
        'source': {'dba': _tidy(overall_db(day['source'])), 'dbc': _tidy(overall_db(day['source'], 'dBC'))},
        'patio': patio, 'property_line': line,
        'compliance': {'neighbor_limit_dba': limit, 'compliant': trim == 0, 'margin_db': _tidy(limit - level),
                       'trim_db': trim, 'trim_available': possible, 'after_trim': after},
        'alignment': _alignment(day),
        'dsp': {name: day[name] for name in ('gain_db', 'shelf_gain_db', 'shelf_freq_hz', 'shelf_q', 'limiter_dbfs')},
        'play_duration_min': day['play_duration_min']}
    report['recommendations'] = _advice(day, report)
    report['verdict'] = FAIL if not possible else WARN if report['recommendations'] else PASS
    report['note'] = SAFETY_NOTE
    return report


def analyze(profile):
    """The predicted levels, the trim for the neighbor and the delay of the patio fill."""
    return _analyze(validate_profile(profile))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _build(day, gain_db, delay_ms):
    filters = {'patio_trim': {'type': 'Gain', 'parameters': {
        'gain': check_number('gain_db', gain_db), 'scale': 'dB'}}}
    if day['shelf_gain_db'] < 0:
        filters['patio_bass_shelf'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': day['shelf_freq_hz'], 'q': day['shelf_q'], 'gain': day['shelf_gain_db']}}
    filters['patio_delay'] = {'type': 'Delay', 'parameters': {'delay': check_number('delay_ms', delay_ms),
                                                              'unit': 'ms'}}
    filters['patio_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': day['limiter_dbfs'],
                                                                  'soft_clip': True}}
    return {'devices': {
        'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def dsp_config(profile):
    """A linted configuration of the patio zone, as a dict and as YAML, with the analysis it comes from."""
    day = validate_profile(profile)
    report = _analyze(day)
    compliance, alignment = report['compliance'], report['alignment']
    if not compliance['trim_available']:
        raise PatioEngineError(f'neighbor_limit_dba: no zone gain down to {MIN_GAIN_DB:g} dB meets the limit',
                               'no_safe_level')
    gain = math.floor(round((day['gain_db'] + compliance['trim_db']) * 1e6, 3)) / 1e6 + 0.0
    config = _build(day, gain, alignment['delay_ms'])
    lint = lint_dsp_config(config, speaker_mode='stereo')
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        reason = [*lint['violations'], *lint['warnings']][:1]
        raise PatioEngineError(f'dsp: the configuration is not safe: {ascii(reason)[:300]}', 'unsafe_config')
    text = '\n'.join(['# Patio zone, cut-only, by garage_audio.outdoor_patio_propagation_engine.',
                      '# Replace the device placeholders. Start with the volume down.',
                      f"# Neighbor limit {day['neighbor_limit_dba']:g} dBA; playback at most "
                      f"{day['play_duration_min']:g} min.", '---', to_yaml(config), ''])
    return {'schema_version': SCHEMA_VERSION, 'action': 'dsp-config', 'label': day['label'],
            'verdict': report['verdict'], 'zone_gain_db': gain, 'delay_ms': alignment['delay_ms'],
            'limiter_dbfs': day['limiter_dbfs'],
            'lint': {'verdict': lint['verdict'], 'violations': len(lint['violations']),
                     'warnings': len(lint['warnings'])},
            'analysis': report, 'config': config, 'yaml': text, 'note': SAFETY_NOTE}


# ---- listings ------------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset. An unsafe one is refused only when it is used."""
    return copy.deepcopy(ALL_PRESETS[_choice(name, 'preset', tuple(ALL_PRESETS))])


def list_presets():
    return {'schema_version': SCHEMA_VERSION, 'action': 'presets',
            'presets': [{'name': name, 'safe': name in PRESETS, 'label': profile['label'],
                         'profile': copy.deepcopy(profile)} for name, profile in ALL_PRESETS.items()]}


def thresholds():
    """Every limit, default and weighting of the engine."""
    return {'schema_version': SCHEMA_VERSION, 'action': 'thresholds',
            'neighbor_limits_dba': dict(NEIGHBOR_LIMITS_DBA), 'ground_factors': dict(GROUND_FACTORS),
            'barrier': {'max_attenuation_db': MAX_BARRIER_DB, 'no_effect_at_fresnel': MIN_FRESNEL},
            'limits': {name: {'min': low, 'max': high, 'unit': unit, 'default': DEFAULTS.get(name)}
                       for name, (low, high, unit) in LIMITS.items()},
            'weightings': {name: dict(zip(BAND_NAMES, table.values())) for name, table in WEIGHTINGS.items()},
            'shapes': list(SHAPES)}


# ---- command line --------------------------------------------------------------------------------
def _analyze_text(report):
    patio, line, plan = report['patio'], report['property_line'], report['compliance']
    lines = [f"{report['verdict']}: {report['label']}",
             f"Source at 1 m:  {report['source']['dba']:5.1f} dBA {report['source']['dbc']:5.1f} dBC",
             f"Patio:          {patio['dba']:5.1f} dBA {patio['dbc']:5.1f} dBC at {patio['distance_m']:g} m",
             f"Property line:  {line['dba']:5.1f} dBA {line['dbc']:5.1f} dBC at {line['distance_m']:g} m, "
             f"limit {plan['neighbor_limit_dba']:g} dBA ({report['period']})",
             'Losses to the property line in dB (negative is louder):',
             f"{'Hz':>8}{'spread':>8}{'air':>7}{'ground':>8}{'barrier':>9}{'level':>8}"]
    lines += [f"{row['freq_hz']:>8g}{row['a_div_db']:>8.1f}{row['a_atm_db']:>7.2f}{row['a_gr_db']:>8.1f}"
              f"{row['a_bar_db']:>9.1f}{row['level_db']:>8.1f}" for row in line['bands']]
    if plan['after_trim']:
        after = plan['after_trim']
        trim = math.floor(round(plan['trim_db'] * 100, 6)) / 100     # rounded to the quiet side
        lines.append(f"Neighbor trim: {trim:.2f} dB -> patio {after['patio']['dba']:.1f} dBA, "
                     f"property line {after['property_line']['dba']:.1f} dBA")
    alignment = report['alignment']
    lines.append(f"Patio delay: {alignment['delay_ms']:.2f} ms ({alignment['mode']}), "
                 f"c = {alignment['speed_of_sound_mps']:.2f} m/s")
    return '\n'.join([*lines, *(f'Advice: {text}' for text in report['recommendations']), report['note']])


def _dsp_text(report):
    lint = report['lint']
    # A comment, so that the whole output stays valid YAML.
    return (f"{report['yaml']}# Lint: {lint['verdict']}, {lint['violations']} violations, "
            f"{lint['warnings']} warnings.")


def _presets_text(report):
    return '\n'.join(f"{row['name']:<32}{'safe' if row['safe'] else 'refused':<9}{row['label']}"
                     for row in report['presets'])


def _thresholds_text(report):
    lines = ['Neighbor limits: ' + ', '.join(f'{name} {value:g} dBA'
                                             for name, value in report['neighbor_limits_dba'].items()),
             'Ground factors: ' + ', '.join(f'{name} {value:g}' for name, value in report['ground_factors'].items()),
             'Permitted values:']
    for name, item in report['limits'].items():
        default = '' if item['default'] is None else f", default {item['default']:g}"
        lines.append(f"  {name:<20}{item['min']:g} to {item['max']:g} {item['unit']}".rstrip() + default)
    return '\n'.join(lines)


_TEXTS = {'analyze': _analyze_text, 'dsp-config': _dsp_text, 'presets': _presets_text, 'thresholds': _thresholds_text}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _value(text):
    """A number, or the text itself, which the validation then refuses with the name of the parameter."""
    try:
        return float(text)
    except ValueError:
        return text


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.outdoor_patio_propagation_engine', allow_abbrev=False,
                     description='Outdoor propagation, patio delay fill and neighbor compliance. Read-only.',
                     epilog='Exit codes: 0 PASS or WARN, 1 FAIL, 2 invalid or unsafe input.')
    commands = parser.add_subparsers(dest='action', metavar='COMMAND', required=True)
    for name, text in (('analyze', 'Predict the levels, the neighbor trim and the delay.'),
                       ('dsp-config', 'Print a cut-only CamillaDSP configuration. Nothing is applied.'),
                       ('presets', 'List the built-in patios.'), ('thresholds', 'List every limit and default.')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        if name in ('presets', 'thresholds'):
            continue
        base = command.add_mutually_exclusive_group()
        base.add_argument('--preset', metavar='NAME', help='a built-in patio; see presets')
        base.add_argument('--input', metavar='FILE', help='a patio as JSON, or - for stdin')
        command.add_argument('--period', help=', '.join(NEIGHBOR_LIMITS_DBA))
        command.add_argument('--shape', help=', '.join(SHAPES))
        for option in NUMBERS:
            low, high, unit = LIMITS[option]
            command.add_argument('--' + option.replace('_', '-'), type=_value, metavar='N',
                                 help=f'{low:g} to {high:g} {unit}'.rstrip().replace('%', '%%'))
    return parser


def _run(options):
    action = options.pop('action')
    if action == 'presets':
        return list_presets()
    if action == 'thresholds':
        return thresholds()
    given = {name: value for name, value in options.items() if value is not None}
    profile = {}
    if 'preset' in given:
        profile = get_preset(given.pop('preset'))
    elif 'input' in given:
        try:
            profile = read_input(given.pop('input'))
        except LeakageEngineError as error:
            raise PatioEngineError(error.message, error.code) from None
        if type(profile) is not dict:
            raise PatioEngineError('input: must be an object', 'invalid_input')
    return {'analyze': analyze, 'dsp-config': dsp_config}[action]({**profile, **given})


def main(argv=None):
    """Run a command and print its report. 0 is PASS or WARN, 1 FAIL, 2 invalid or unsafe input."""
    options = vars(_parser().parse_args(argv))
    as_json = options.pop('json')
    try:
        report = _run(options)
    except PatioEngineError as error:
        if as_json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'error': error_payload(error)}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    try:
        print(json.dumps(report, indent=2, allow_nan=False) if as_json else _TEXTS[report['action']](report),
              flush=True)
    except BrokenPipeError:                 # a reader like head has stopped
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 1 if report.get('verdict') == FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
