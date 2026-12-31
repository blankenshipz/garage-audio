"""Garage transmission loss, door leakage and neighbor SPL compliance engine (stdlib only).

``analyze(profile)`` predicts the level at the neighbor and judges it, ``compare(before, after)`` compares two garages,
and ``dsp_config(profile)`` makes a cut-only CamillaDSP configuration that brings the prediction below the limits. All
take a plain dict, as ``--input`` does, and return plain JSON data. An invalid value raises ``LeakageEngineError``,
whose message starts with the name of the parameter. Bools, NaN, infinities and texts are no numbers.

Model, per octave band from 31.5 Hz to 8 kHz, with levels in dB SPL:

* Envelope: TL_comp = -10 log10(sum(S_i 10^(-TL_i / 10)) / S_total). The share of an element is its part of that sum.
* Facade: L_facade = L_in - TL_comp - 6. A diffuse field strikes a surface with a quarter of the intensity that a plane
  wave of the same level has, which are the 6 dB (EN 12354-4). This holds for an open door too, with TL = 0.
* Outdoors: the envelope is a point source above hard ground. Its power spreads over a hemisphere, so
  L = L_facade + 10 log10(S_total / (2 pi r^2)) = L_facade - 20 log10(r / r_ref), r_ref = sqrt(S_total / (2 pi)).
  Closer than r_ref nothing is subtracted. Air absorption is that of ISO 9613 at 10 degrees C and 70 % humidity.
* Shared wall: L = L_in - TL_comp + 10 log10(S_total / A) in the next room, with the absorption area A in m2.
* dBA and dBC are energy sums over the bands with the weightings of IEC 61672-1.

Not modeled: barriers, wind, ground effects, reflections of the facade and other houses (up to about 3 dB more),
flanking paths, room modes and tonal penalties. The warning margin of 3 dB is there for that. The prediction does not
replace a measurement at the property line, and the default limits do not replace the local ordinance.

Judgement for dBA and for dBC, of which the worst counts: FAIL above the limit, WARN from 3 dB below the limit up to the
limit itself, PASS below that. The dBC limit catches bass that dBA nearly ignores.

``interior`` is the level without the processing in ``dsp``; ``dsp.volume_db`` and ``dsp.eq`` are subtracted from it.

Read-only: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import copy
from decimal import Decimal
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'
_RANK = {PASS: 0, WARN: 1, FAIL: 2}
WARN_MARGIN_DB = 3.0
DIFFUSE_FIELD_DB = 6.0
BASS_BANDS_HZ = (31.5, 63.0, 125.0)

# Hard safety limits.
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071                        # above 1 / sqrt(2) a cut-only shelf overshoots into a boost
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
MIN_TWEETER_HPF_HZ = 800.0
MAX_SUB_DELAY_MS = 20.0
MAX_PLAYBACK_MIN = 240.0
OVERSHOOT_TOLERANCE_DB = 1e-6               # rounding errors of the response, not a permitted boost

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'area_m2': (1e-6, 10_000.0, 'm2'), 'distance_m': (0.01, 10_000.0, 'm'),
    'receiver_absorption_m2': (1.0, 1000.0, 'm2'), 'band_spl_db': (0.0, 140.0, 'dB'),
    'level_db': (0.0, 140.0, 'dB'), 'dba': (20.0, 120.0, 'dBA'), 'dbc': (20.0, 130.0, 'dBC'),
    'playback_min': (0.0, MAX_PLAYBACK_MIN, 'min'), 'volume_db': (-100.0, MAX_EQ_GAIN_DB, 'dB'),
    'gain_db': (-24.0, MAX_EQ_GAIN_DB, 'dB'), 'freq_hz': (10.0, 20_000.0, 'Hz'), 'q': (0.1, 10.0, ''),
    'shelf_q': (0.1, MAX_SHELF_Q, ''), 'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS'),
    'sweep_dbfs': (-60.0, MAX_SWEEP_DBFS, 'dBFS'), 'identify_dbfs': (-60.0, MAX_IDENTIFY_DBFS, 'dBFS'),
    'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, 10_000.0, 'Hz'), 'sub_lpf_hz': (40.0, 200.0, 'Hz'),
    'subsonic_hz': (10.0, 35.0, 'Hz'), 'sub_delay_ms': (0.0, MAX_SUB_DELAY_MS, 'ms'),
}
LAYOUTS = ('stereo', '2.1', 'biamp')
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
SHELF_TYPES = ('Lowshelf', 'Highshelf')
EQ_TYPES = (*SHELF_TYPES, 'Peaking')
DEFAULT_SHELF_HZ, DEFAULT_SHELF_Q, MAX_AUTO_SHELF_DB = 150.0, 0.7, 12
MAX_SURFACES, MAX_EQ, MAX_LABEL = 50, 8, 80
MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 256 * 1024, 16

BANDS_HZ = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)
BAND_NAMES = tuple(f'{band:g}' for band in BANDS_HZ)
# Octave weightings of IEC 61672-1, table 3.
A_WEIGHTING_DB = dict(zip(BANDS_HZ, (-39.4, -26.2, -16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)))
C_WEIGHTING_DB = dict(zip(BANDS_HZ, (-3.0, -0.8, -0.2, 0.0, 0.0, 0.0, -0.2, -0.8, -3.0)))
Z_WEIGHTING_DB = dict.fromkeys(BANDS_HZ, 0.0)
WEIGHTINGS = {'dBA': A_WEIGHTING_DB, 'dBC': C_WEIGHTING_DB, 'dBZ': Z_WEIGHTING_DB}
# dB per km at 10 degrees C and 70 % relative humidity: ISO 9613-2, table 2, from 63 Hz up. The value for 31.5 Hz is
# extrapolated with the square of the frequency, as ISO 9613-1 behaves there.
AIR_ABSORPTION_DB_PER_KM = dict(zip(BANDS_HZ, (0.03, 0.1, 0.4, 1.0, 1.9, 3.7, 9.7, 32.8, 117.0)))

# Transmission loss in dB per octave band. These are rounded typical values in the style of the tables in building
# acoustics handbooks and laboratory reports (ASTM E90 / ISO 10140), not the data of a product. Laboratories rarely test
# below 100 Hz, so 31.5 and 63 Hz continue the mass law and the stiffness of light panels with caution. The doors are
# the panels only: the leak around them is an element of its own, 'air_gap'.
_OPEN = (0.0,) * len(BANDS_HZ)
SURFACES = {
    # About 5 kg/m2 of ribbed sheet steel: mass law, and little of it.
    'uninsulated_steel_door': ('Uninsulated steel sectional door', (8, 10, 13, 16, 19, 23, 26, 28, 29)),
    # Two thin skins with foam: a little more mass, the gain is at the mids and highs.
    'insulated_steel_door_r9': ('Insulated polyurethane steel door, R-9', (9, 12, 15, 18, 21, 25, 32, 37, 39)),
    'insulated_steel_door_r16': ('Insulated polyurethane steel door, R-16', (11, 14, 17, 20, 23, 28, 36, 41, 43)),
    'solid_core_door': ('Solid-core exterior man-door', (14, 17, 21, 25, 28, 30, 32, 35, 37)),
    'air_gap': ('Unsealed weatherstrip gap or air leak', _OPEN),
    # 3 mm glass, with the coincidence dip near 4 kHz.
    'single_pane_window': ('Single-pane window', (12, 15, 18, 22, 26, 30, 31, 27, 33)),
    # 3-12-3 mm, with the mass-air-mass resonance near 250 Hz.
    'double_pane_window': ('Double-pane window', (13, 17, 20, 20, 29, 36, 38, 32, 40)),
    # 2x4 studs, gypsum board on both sides, glass wool: resonance near 100 Hz, about STC 38.
    'insulated_drywall_wall': ('2x4 insulated drywall wall', (10, 13, 17, 29, 38, 45, 43, 42, 47)),
    # 200 mm hollow block, sealed, about STC 48.
    'cmu_wall': ('Concrete block (CMU) wall', (28, 31, 35, 39, 44, 50, 55, 59, 61)),
    'open_garage_door': ('Open garage door', _OPEN),
}
SURFACES = {name: {'label': label, 'tl_db': dict(zip(BANDS_HZ, map(float, curve)))}
            for name, (label, curve) in SURFACES.items()}
OPENINGS = ('air_gap', 'open_garage_door')

# Relative octave levels in dB; only the differences count.
SHAPES = {
    'flat': (0, 0, 0, 0, 0, 0, 0, 0, 0),
    'music': (4, 8, 6, 3, 1, 0, -3, -6, -11),
    'bass_heavy_music': (15, 19, 13, 5, 1, 0, -3, -6, -11),
    'acoustic_music': (-14, -4, 1, 2, 2, 0, -4, -9, -16),
    'speech': (-25, -18, -5, 1, 3, 0, -5, -10, -16),
    'power_tools': (-15, -10, -6, -4, -1, 0, 2, 2, -2),
}
SHAPES = {name: dict(zip(BANDS_HZ, map(float, shape))) for name, shape in SHAPES.items()}

# Default limits. The outdoor dBA values are those many residential ordinances use, and 45 dBA at night is the WHO
# guideline outside a bedroom; indoors it is 30 dBA. Fewer ordinances have a dBC limit: 15 dB above the dBA limit is
# a common choice where they do. Override them with ``limits``.
PERIODS = ('daytime', 'evening', 'quiet_hours')
ORDINANCE = {
    'outdoor': {'daytime': {'dba': 55.0, 'dbc': 70.0}, 'evening': {'dba': 50.0, 'dbc': 65.0},
                'quiet_hours': {'dba': 45.0, 'dbc': 60.0}},
    'shared_wall': {'daytime': {'dba': 40.0, 'dbc': 55.0}, 'evening': {'dba': 35.0, 'dbc': 50.0},
                    'quiet_hours': {'dba': 30.0, 'dbc': 45.0}},
}
PATHS = tuple(ORDINANCE)
DEFAULT_ABSORPTION_M2 = 10.0                # a furnished bedroom

SAFETY_NOTE = ('Prediction only: nothing was played or applied. Measure at the property line, check the local '
               'ordinance and replace the device placeholders before use.')


def _surface(kind, area, label=None):
    return {'type': kind, 'area_m2': area, **({'label': label} if label else {})}


def _music(level, shape='music', weighting='dBA'):
    return {'level_db': level, 'weighting': weighting, 'shape': shape}


# A door of 4.9 x 2.1 m, and a worn seal that leaves 20 mm open along its bottom edge and sides.
_DOOR_M2, _GAP_M2 = 10.3, 0.18
_FRONT = [_surface('insulated_drywall_wall', 6.0, 'front wall'), _surface('double_pane_window', 1.0, 'window')]
_THIN = [_surface('uninsulated_steel_door', _DOOR_M2, 'garage door'), *_FRONT]
_INSULATED = [_surface('insulated_steel_door_r9', _DOOR_M2, 'garage door'), *_FRONT]
_SUBWOOFER = {'label': 'Subwoofer behind a thin steel door in the evening', 'period': 'evening', 'distance_m': 12.0,
              'interior': _music(87.0, 'bass_heavy_music'), 'surfaces': _THIN,
              'dsp': {'layout': '2.1', 'sub_delay_ms': 4.0}}
PRESETS = {
    'closed-insulated-daytime': {
        'label': 'Closed insulated door, music in the daytime', 'period': 'daytime', 'distance_m': 15.0,
        'interior': _music(82.0), 'surfaces': _INSULATED},
    'closed-insulated-quiet-hours': {
        'label': 'Closed insulated door, quiet music at night', 'period': 'quiet_hours', 'distance_m': 15.0,
        'interior': _music(68.0), 'surfaces': [_surface('insulated_steel_door_r16', _DOOR_M2, 'garage door'), *_FRONT]},
    'uninsulated-steel-door-subwoofer': _SUBWOOFER,
    'night-mode-dsp-subwoofer': {
        **_SUBWOOFER, 'label': 'The same subwoofer with a bass cut and less volume',
        'dsp': {'layout': '2.1', 'sub_delay_ms': 4.0, 'volume_db': -3.0,
                'eq': [{'type': 'Lowshelf', 'freq_hz': 150.0, 'q': 0.7, 'gain_db': -9.0}]}},
    'open-garage-driveway-hangout': {
        'label': 'Open garage, hangout in the driveway', 'period': 'daytime', 'distance_m': 20.0,
        'interior': _music(76.0), 'surfaces': [_surface('open_garage_door', _DOOR_M2, 'open door'), *_FRONT],
        'dsp': {'layout': 'biamp', 'tweeter_hpf_hz': 2000.0}},
    'weatherstrip-gap-leakage': {
        'label': 'Insulated door with a worn weatherstrip', 'period': 'evening', 'distance_m': 10.0,
        'interior': _music(88.0), 'surfaces': [*_INSULATED, _surface('air_gap', _GAP_M2, 'weatherstrip gap')]},
    'weatherstrip-sealed': {
        'label': 'The same door with a new weatherstrip', 'period': 'evening', 'distance_m': 10.0,
        'interior': _music(88.0), 'surfaces': _INSULATED},
    'shared-wall-sleeping-bedroom': {
        'label': 'Bedroom behind the garage wall at night', 'period': 'quiet_hours', 'path': 'shared_wall',
        'receiver_absorption_m2': 12.0, 'interior': _music(56.0),
        'surfaces': [_surface('insulated_drywall_wall', 12.0, 'shared wall')]},
    'cmu-detached-workshop': {
        'label': 'Detached block workshop with power tools', 'period': 'daytime', 'distance_m': 12.0,
        'interior': _music(95.0, 'power_tools'),
        'surfaces': [_surface('cmu_wall', 30.0, 'block walls'), _surface('solid_core_door', 1.9, 'man-door'),
                     _surface('double_pane_window', 1.0, 'window')], 'dsp': {'layout': 'biamp'}},
    'unsafe-night-ordinance-violation': {
        'label': 'Party with an open door in quiet hours', 'period': 'quiet_hours', 'distance_m': 10.0,
        'interior': _music(98.0, 'bass_heavy_music'),
        'surfaces': [_surface('open_garage_door', _DOOR_M2, 'open door'), *_FRONT], 'dsp': {'layout': '2.1'}},
}


class LeakageEngineError(ValueError):
    """A value that cannot be used. ``code`` is stable, ``message`` starts with the name of the parameter."""

    def __init__(self, message, code='invalid_parameter'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def check_number(name, value, label=None):
    """The value as a finite float inside ``LIMITS[name]``. Bools and texts are refused."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # false for NaN; exact for any int
        shown = f'{low:g} to {high:g} {unit}'.rstrip()
        raise LeakageEngineError(f'{label or name}: must be a number from {shown}')
    return float(value) + 0.0               # no -0.0


def _fields(value, label, allowed):
    if type(value) is not dict:
        raise LeakageEngineError(f'{label}: must be an object')
    unknown = [key for key in value if key not in allowed]
    if unknown:
        raise LeakageEngineError(f"{label}: unknown field {ascii(unknown[0])[:60]}; allowed: {', '.join(allowed)}",
                                 'unknown_field')
    return value


def _need(value, label, *names):
    for name in names:
        if name not in value:
            raise LeakageEngineError(f'{label}{name}: is missing', 'missing_field')


def _items(value, label, low, high):
    if type(value) is not list or not low <= len(value) <= high:
        raise LeakageEngineError(f'{label}: must be a list of {low} to {high} items')
    return value


def _choice(value, label, allowed):
    if type(value) is not str or value not in allowed:
        raise LeakageEngineError(f"{label}: must be one of {', '.join(allowed)}", 'unknown_name')
    return value


def _label(value, name):
    if type(value) is not str or not 1 <= len(value) <= MAX_LABEL or not value.isprintable():
        raise LeakageEngineError(f'{name}: must be a printable text of 1 to {MAX_LABEL} characters')
    return value


def validate_surfaces(surfaces, label='surfaces'):
    """Checked copies of the elements of an envelope. Areas must be positive, so the total cannot be zero."""
    result = []
    for index, item in enumerate(_items(surfaces, label, 1, MAX_SURFACES)):
        where = f'{label}[{index}]'
        _fields(item, where, ('type', 'area_m2', 'label'))
        _need(item, f'{where}.', 'type', 'area_m2')
        kind = _choice(item['type'], f'{where}.type', tuple(SURFACES))
        result.append({'type': kind, 'label': _label(item.get('label', kind), f'{where}.label'),
                       'area_m2': check_number('area_m2', item['area_m2'], f'{where}.area_m2')})
    return result


def validate_spectrum(spectrum, label='spectrum'):
    """{band in Hz: level} of an object that has a level for each of the nine octave bands."""
    _fields(spectrum, label, BAND_NAMES)
    _need(spectrum, f'{label}.', *BAND_NAMES)
    return {band: check_number('band_spl_db', spectrum[name], f'{label}.{name}')
            for band, name in zip(BANDS_HZ, BAND_NAMES)}


def _interior(value):
    """{band: dB SPL} from a spectrum, or from a level and a shape."""
    _fields(value, 'interior', ('spectrum', 'level_db', 'weighting', 'shape'))
    if 'spectrum' in value:
        if len(value) > 1:
            raise LeakageEngineError('interior.spectrum: cannot be combined with a level or a shape', 'conflict')
        return validate_spectrum(value['spectrum'], 'interior.spectrum')
    _need(value, 'interior.', 'level_db')
    level = check_number('level_db', value['level_db'], 'interior.level_db')
    weighting = _choice(value.get('weighting', 'dBA'), 'interior.weighting', tuple(WEIGHTINGS))
    shape = SHAPES[_choice(value.get('shape', 'music'), 'interior.shape', tuple(SHAPES))]
    offset = level - overall_db(shape, weighting)
    return {band: shape[band] + offset for band in BANDS_HZ}


def validate_eq(items, label='dsp.eq'):
    """Checked copies of cut-only filters. The Q of a shelf is at most 0.7071."""
    result = []
    for index, item in enumerate(_items(items, label, 0, MAX_EQ)):
        where = f'{label}[{index}]'
        _fields(item, where, ('type', 'freq_hz', 'q', 'gain_db'))
        _need(item, f'{where}.', 'freq_hz', 'gain_db')
        kind = _choice(item.get('type', 'Lowshelf'), f'{where}.type', EQ_TYPES)
        shelf = kind in SHELF_TYPES
        result.append({'type': kind, 'freq_hz': check_number('freq_hz', item['freq_hz'], f'{where}.freq_hz'),
                       'q': check_number('shelf_q' if shelf else 'q', item.get('q', DEFAULT_SHELF_Q), f'{where}.q'),
                       'gain_db': check_number('gain_db', item['gain_db'], f'{where}.gain_db')})
    return result


_LAYOUT_DEFAULTS = {'stereo': {}, '2.1': {'sub_lpf_hz': 80.0, 'subsonic_hz': 25.0, 'sub_delay_ms': 0.0},
                    'biamp': {'tweeter_hpf_hz': 2500.0}}
_DSP_DEFAULTS = {'volume_db': 0.0, 'limiter_dbfs': DEFAULT_LIMITER_DBFS, 'sweep_dbfs': -20.0, 'identify_dbfs': -30.0}
_DSP_FIELDS = ('layout', 'sample_rate_hz', 'eq', *_DSP_DEFAULTS, 'sub_lpf_hz', 'subsonic_hz', 'sub_delay_ms',
               'tweeter_hpf_hz')


def _dsp(value):
    _fields(value, 'dsp', _DSP_FIELDS)
    layout = _choice(value.get('layout', 'stereo'), 'dsp.layout', LAYOUTS)
    rate = value.get('sample_rate_hz', 48000)
    if type(rate) is not int or rate not in SAMPLE_RATES:
        raise LeakageEngineError(f"dsp.sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    result = {'layout': layout, 'sample_rate_hz': rate, 'eq': validate_eq(value.get('eq', []))}
    numbers = {**_DSP_DEFAULTS, **_LAYOUT_DEFAULTS[layout]}
    for name in _DSP_FIELDS[3:]:
        if name in numbers:
            result[name] = check_number(name, value.get(name, numbers[name]), f'dsp.{name}')
        elif name in value:
            raise LeakageEngineError(f'dsp.{name}: is not used by the layout {layout}', 'conflict')
    return result


def validate_profile(profile):
    """A checked, complete copy of a profile, with the interior as a spectrum."""
    _fields(profile, 'profile', ('label', 'period', 'path', 'interior', 'surfaces', 'distance_m',
                                 'receiver_absorption_m2', 'limits', 'playback_min', 'dsp'))
    _need(profile, '', 'interior', 'surfaces')
    path = _choice(profile.get('path', 'outdoor'), 'path', PATHS)
    period = _choice(profile.get('period', 'daytime'), 'period', PERIODS)
    result = {'label': _label(profile.get('label', 'garage'), 'label'), 'period': period, 'path': path,
              'interior': _interior(profile['interior']), 'surfaces': validate_surfaces(profile['surfaces'])}
    used, unused = ('distance_m', 'receiver_absorption_m2')[::1 if path == 'outdoor' else -1]
    if unused in profile:
        raise LeakageEngineError(f'{unused}: is not used by the path {path}', 'conflict')
    if path == 'outdoor':
        _need(profile, '', used)
    result[used] = check_number(used, profile.get(used, DEFAULT_ABSORPTION_M2))
    limits = _fields(profile.get('limits', {}), 'limits', ('dba', 'dbc'))
    result['limits'] = {name: check_number(name, limits.get(name, default), f'limits.{name}')
                        for name, default in ORDINANCE[path][period].items()}
    result['playback_min'] = check_number('playback_min', profile.get('playback_min', MAX_PLAYBACK_MIN))
    result['dsp'] = _dsp(profile.get('dsp', {}))
    return result


# ---- acoustics -----------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0


def _up(value):
    """Rounded up to a tenth, for levels at the neighbor and cuts in texts, so that a text never promises too much."""
    return math.ceil(round(value * 10, 5)) / 10 + 0.0       # the inner round removes noise as in 1.1 * 10


def _down(value):
    """Rounded down to a tenth, for margins and permitted levels in texts."""
    return -_up(-value) + 0.0


def energy_sum_db(levels):
    """Levels added as energy."""
    return 10 * math.log10(math.fsum(10 ** (level / 10) for level in levels))


def overall_db(spectrum, weighting='dBA'):
    """The overall level of {band: dB} with a weighting."""
    table = WEIGHTINGS[weighting]
    return energy_sum_db(spectrum[band] + table[band] for band in BANDS_HZ)


def composite_tl(surfaces):
    """{band: {'tl_db', 'shares'}} of an envelope; the shares of the transmitted energy add up to 1."""
    checked = validate_surfaces(surfaces)
    total = math.fsum(item['area_m2'] for item in checked)
    result = {}
    for band in BANDS_HZ:
        parts = [item['area_m2'] * 10 ** (-SURFACES[item['type']]['tl_db'][band] / 10) for item in checked]
        passed = math.fsum(parts)
        result[band] = {'tl_db': -10 * math.log10(passed / total) + 0.0, 'shares': [part / passed for part in parts]}
    return result


def spreading_loss_db(area_m2, distance_m):
    """20 log10(r / r_ref) of a hemisphere, with r_ref where the hemisphere is as large as the envelope."""
    area, distance = check_number('area_m2', area_m2), check_number('distance_m', distance_m)
    return max(0.0, 20 * math.log10(distance / math.sqrt(area / (2 * math.pi))))


def air_absorption_db(band_hz, distance_m):
    """Loss in the air of an octave band."""
    if type(band_hz) not in (int, float) or band_hz not in AIR_ABSORPTION_DB_PER_KM:
        raise LeakageEngineError(f"band_hz: must be one of {', '.join(BAND_NAMES)}")
    return AIR_ABSORPTION_DB_PER_KM[band_hz] * check_number('distance_m', distance_m) / 1000


def eq_response_db(item, freq_hz, sample_rate_hz=48000):
    """The gain of one Biquad at a frequency, with the RBJ coefficients that CamillaDSP uses."""
    amp = 10 ** (item['gain_db'] / 40)
    corner = 2 * math.pi * item['freq_hz'] / sample_rate_hz
    cos, alpha = math.cos(corner), math.sin(corner) / (2 * item['q'])
    if item['type'] == 'Peaking':
        above, below = (1 + alpha * amp, -2 * cos, 1 - alpha * amp), (1 + alpha / amp, -2 * cos, 1 - alpha / amp)
    else:
        sign = 1 if item['type'] == 'Lowshelf' else -1
        plus, minus, root = amp + 1, amp - 1, 2 * math.sqrt(amp) * alpha
        above = (amp * (plus - sign * minus * cos + root), sign * 2 * amp * (minus - sign * plus * cos),
                 amp * (plus - sign * minus * cos - root))
        below = (plus + sign * minus * cos + root, -sign * 2 * (minus + sign * plus * cos),
                 plus + sign * minus * cos - root)
    angle = 2 * math.pi * freq_hz / sample_rate_hz
    unit = complex(math.cos(angle), -math.sin(angle))

    def size(parts):
        return abs(parts[0] + unit * (parts[1] + unit * parts[2]))
    return 20 * math.log10(size(above) / size(below))


def eq_peak_db(items, sample_rate_hz=48000, points=600):
    """The highest gain of a chain of filters from 5 Hz to almost half the sample rate."""
    step = math.log(0.499 * sample_rate_hz / 5) / (points - 1)
    return max(math.fsum(eq_response_db(item, 5 * math.exp(step * index), sample_rate_hz) for item in items)
               for index in range(points))


def assert_cut_only(items, sample_rate_hz=48000):
    """The checked filters, or an error if one can boost, by its gain or by an overshoot."""
    checked = validate_eq(items, 'eq')
    if checked and eq_peak_db(checked, sample_rate_hz) > OVERSHOOT_TOLERANCE_DB:
        raise LeakageEngineError('eq: the response rises above 0 dB', 'unsafe_boost')
    return checked


# ---- judgement -----------------------------------------------------------------------------------
def judge(level_db, limit_db):
    """FAIL above the limit, WARN from 3 dB below it, PASS otherwise."""
    margin = _tidy(limit_db - level_db)
    return FAIL if margin < 0 else WARN if margin <= WARN_MARGIN_DB else PASS


def worst(verdicts):
    return max(verdicts, key=_RANK.__getitem__, default=PASS)


def _head(action, label):
    return {'schema_version': SCHEMA_VERSION, 'action': action, 'label': label}


def _bass_cut(levels, limits):
    """The cut of the bands up to 125 Hz alone that is enough, or None if the other bands are too loud already."""
    cut = 0.0
    for weighting, limit in (('dBA', limits['dba']), ('dBC', limits['dbc'])):
        power = {band: 10 ** ((levels[band] + WEIGHTINGS[weighting][band]) / 10) for band in BANDS_HZ}
        bass = math.fsum(power[band] for band in BASS_BANDS_HZ)
        left = 10 ** (limit / 10) - math.fsum(power[band] for band in BANDS_HZ if band not in BASS_BANDS_HZ)
        if left <= 0:
            return None
        cut = max(cut, 10 * math.log10(bass / left))
    return cut


def _receiver(day):
    """What the neighbor gets: (rows of the bands, {band: level})."""
    dsp, area = day['dsp'], math.fsum(item['area_m2'] for item in day['surfaces'])
    outdoor, rows, levels = day['path'] == 'outdoor', [], {}
    for band, envelope in composite_tl(day['surfaces']).items():
        change = dsp['volume_db'] + math.fsum(eq_response_db(item, band, dsp['sample_rate_hz']) for item in dsp['eq'])
        inside = day['interior'][band] + change
        if outdoor:
            facade = inside - envelope['tl_db'] - DIFFUSE_FIELD_DB
            spreading, air = spreading_loss_db(area, day['distance_m']), air_absorption_db(band, day['distance_m'])
            levels[band] = facade - spreading - air
            way = {'facade_db': facade, 'spreading_loss_db': spreading, 'air_absorption_db': air}
        else:
            room = 10 * math.log10(area / day['receiver_absorption_m2'])
            levels[band] = inside - envelope['tl_db'] + room
            way = {'room_gain_db': room}
        shares = envelope['shares']
        rows.append({'freq_hz': band, 'dsp_db': _tidy(change), 'interior_db': _tidy(inside),
                     'composite_tl_db': _tidy(envelope['tl_db']), **{name: _tidy(value) for name, value in way.items()},
                     'receiver_db': _tidy(levels[band]), 'shares': [_tidy(share, 9) for share in shares],
                     'dominant': shares.index(max(shares))})
    return rows, levels


def _leakage(day, rows, levels):
    """The part of every element in what the neighbor gets, and the weakest element."""
    area = math.fsum(item['area_m2'] for item in day['surfaces'])
    parts = {}
    for weighting in ('dBA', 'dBC'):
        power = [10 ** ((levels[band] + WEIGHTINGS[weighting][band]) / 10) for band in BANDS_HZ]
        parts[weighting] = [math.fsum(value * row['shares'][index] for value, row in zip(power, rows))
                            / math.fsum(power) for index in range(len(day['surfaces']))]
    elements = [{**item, 'area_share': _tidy(item['area_m2'] / area, 9), 'dba_share': _tidy(dba, 9),
                 'dbc_share': _tidy(dbc, 9)}
                for item, dba, dbc in zip(day['surfaces'], parts['dBA'], parts['dBC'])]

    def weakest(shares):
        index = shares.index(max(shares))
        return {'index': index, 'label': elements[index]['label'], 'type': elements[index]['type'],
                'share': _tidy(shares[index], 9)}
    return {'elements': elements, 'dominant': {
        '63': weakest(rows[BANDS_HZ.index(63.0)]['shares']), 'dba': weakest(parts['dBA']),
        'dbc': weakest(parts['dBC'])}}


def _advice(day, report):
    compliance, found = report['compliance'], []
    if report['verdict'] == PASS:
        return found
    if compliance['required_reduction_db'] > 0:
        found.append(f"Turn the music down by {_up(compliance['required_reduction_db']):.1f} dB, or "
                     'use dsp-config for a night mode.')
        cut = compliance['bass_cut_only_db']
        if cut is not None:
            found.append(f'Or cut only the bass up to 125 Hz by {_up(cut):.1f} dB.')
    else:
        found.append(f"Only {_down(compliance['headroom_db']):.1f} dB below the limit: measure at the neighbor.")
    kinds = {item['type']: item['label'] for item in report['leakage']['dominant'].values()}
    if 'open_garage_door' in kinds:
        found.append('Close the garage door: the open door lets most of the sound out.')
    if 'air_gap' in kinds:
        found.append(f"Seal {kinds['air_gap']}: a leak passes sound without any loss.")
    if 'uninsulated_steel_door' in kinds:
        found.append(f"{kinds['uninsulated_steel_door']}: a thin steel door hardly stops bass. An insulated door helps "
                     'mostly at mids and highs, so move or turn down the subwoofer too.')
    return found


def _analyze(day):
    rows, levels = _receiver(day)
    inside = {row['freq_hz']: row['interior_db'] for row in rows}
    limits = day['limits']
    interior = {name.lower(): overall_db(inside, name) for name in ('dBA', 'dBC')}
    receiver = {name.lower(): overall_db(levels, name) for name in ('dBA', 'dBC')}
    checks = {name: {'verdict': judge(receiver[name], limits[name]), 'level': _tidy(receiver[name]),
                     'limit': limits[name], 'margin_db': _tidy(limits[name] - receiver[name])} for name in limits}
    # Everything is linear, so the interior may change by exactly what is left at the neighbor.
    headroom = min(limits[name] - receiver[name] for name in limits)
    cut = _bass_cut(levels, limits)
    report = {**_head('analyze', day['label']), 'verdict': worst(item['verdict'] for item in checks.values()),
              'period': day['period'], 'path': day['path'],
              **{name: day[name] for name in ('distance_m', 'receiver_absorption_m2') if name in day},
              'interior': {name: _tidy(value) for name, value in interior.items()},
              'receiver': {**{name: _tidy(value) for name, value in receiver.items()},
                           'dbc_minus_dba': _tidy(receiver['dbc'] - receiver['dba'])},
              'checks': checks, 'compliance': {
                  'headroom_db': _tidy(headroom), 'required_reduction_db': _tidy(max(0.0, -headroom)),
                  'max_interior_dba': _tidy(interior['dba'] + headroom),
                  'max_interior_dbc': _tidy(interior['dbc'] + headroom),
                  'limited_by': min(limits, key=lambda name: limits[name] - receiver[name]),
                  'bass_cut_only_db': None if cut is None else _tidy(cut)},
              'leakage': _leakage(day, rows, levels), 'bands': rows, 'playback_min': day['playback_min'],
              'dsp': copy.deepcopy(day['dsp'])}
    report['recommendations'] = _advice(day, report)
    report['note'] = SAFETY_NOTE
    return report


def analyze(profile):
    """The predicted level at the neighbor, the verdict, the weak elements and the highest compliant level."""
    return _analyze(validate_profile(profile))


def compare(before, after):
    """Two garages, such as an open and a closed door. The verdict is that of the second one."""
    first, second = analyze(before), analyze(after)

    def values(report):
        rows = {row['freq_hz']: row for row in report['bands']}
        return {'interior_dba': report['interior']['dba'], 'tl_63_hz_db': rows[63.0]['composite_tl_db'],
                'tl_1000_hz_db': rows[1000.0]['composite_tl_db'], 'neighbor_dba': report['receiver']['dba'],
                'neighbor_dbc': report['receiver']['dbc'], 'headroom_db': report['compliance']['headroom_db'],
                'max_interior_dba': report['compliance']['max_interior_dba']}
    old, new = values(first), values(second)
    metrics = {name: {'before': old[name], 'after': new[name], 'change': _tidy(new[name] - old[name])} for name in old}
    change = metrics['headroom_db']['change']
    result = 'better' if change > 0.05 else 'worse' if change < -0.05 else 'same'
    return {**_head('compare', f"{first['label']} -> {second['label']}"), 'verdict': second['verdict'],
            'result': result, 'metrics': metrics, 'before': first, 'after': second, 'note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _with(day, volume, eq):
    return {**day, 'dsp': {**day['dsp'], 'volume_db': volume, 'eq': eq}}


def _night_mode(day):
    """The profile with the volume and the EQ that bring it to PASS.

    Without a low shelf in the profile one of 1 to 12 dB is added. It is chosen with the volume so that little of the
    music is lost: a dB of the shelf, which only takes bass, counts half as much as a dB of the volume.
    """
    dsp, plans = day['dsp'], []
    stated = any(item['type'] == 'Lowshelf' for item in dsp['eq'])
    for cut in (0,) if stated or len(dsp['eq']) == MAX_EQ else range(1, MAX_AUTO_SHELF_DB + 1):
        eq = dsp['eq'] + ([{'type': 'Lowshelf', 'freq_hz': DEFAULT_SHELF_HZ, 'q': DEFAULT_SHELF_Q,
                            'gain_db': -float(cut)}] if cut else [])
        levels = _receiver(_with(day, dsp['volume_db'], eq))[1]
        excess = max(overall_db(levels, name) - day['limits'][name.lower()] for name in ('dBA', 'dBC'))
        more = max(0, math.ceil((excess + WARN_MARGIN_DB + 0.001) * 10)) / 10
        plans.append((more + cut / 2, more, eq))
    _, more, eq = min(plans, key=lambda plan: plan[:2])
    volume = round(dsp['volume_db'] - more, 6)
    if volume < LIMITS['volume_db'][0]:
        raise LeakageEngineError('interior: no volume makes this garage compliant', 'no_safe_level')
    return _with(day, volume, assert_cut_only(eq, dsp['sample_rate_hz']))


def _limiter(dsp):
    """The stated ceiling, lowered with the volume as far as the limits allow."""
    ceiling = dsp['limiter_dbfs']
    if dsp['volume_db'] < 0:
        ceiling = max(LIMITER_MIN_DBFS, math.floor((ceiling + dsp['volume_db']) * 100) / 100)
    return check_number('limiter_dbfs', ceiling)


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _build(dsp, limiter_dbfs):
    """(configuration, options for the linter)."""
    layout = dsp['layout']
    outputs = {'stereo': ['left', 'right'], '2.1': ['main_left', 'main_right', 'sub'],
               'biamp': ['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right']}[layout]
    filters = {}
    if dsp['volume_db'] < 0:
        filters['night_volume'] = {'type': 'Gain', 'parameters': {'gain': dsp['volume_db'], 'scale': 'dB'}}
    for index, item in enumerate(dsp['eq'], 1):
        filters[f'neighbor_eq_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}] if filters else []
    config = {'devices': {
        'samplerate': dsp['sample_rate_hz'], 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                     'format': 'S32_LE'}}, 'filters': filters}
    options, chains = {'speaker_mode': layout}, [([0, 1], [])]
    if layout != 'stereo':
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
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': check_number('limiter_dbfs', limiter_dbfs), 'soft_clip': True}}
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']}
                 for channels, names in chains]
    config['pipeline'] = pipeline
    return config, options


def _scalar(value):
    # A JSON string is a YAML string as well. Some YAML readers take 1e-05 for a text, so no exponent is written.
    if isinstance(value, (str, bool)):
        return json.dumps(value)
    if not math.isfinite(value):
        raise LeakageEngineError('yaml: a number must be finite')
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
        lines += [f'{pad}- {to_yaml(item, indent + 2).lstrip()}' for item in value]
    return '\n'.join(lines)


def dsp_config(profile):
    """A linted night-mode configuration, as a dict and as YAML, with the prediction before and with it."""
    day = validate_profile(profile)
    quiet = _night_mode(day)
    dsp = quiet['dsp']
    before, after = _analyze(day), _analyze(quiet)
    if after['verdict'] != PASS:
        raise LeakageEngineError('interior: no compliant configuration was found', 'no_safe_level')
    limiter = _limiter(dsp)
    config, options = _build(dsp, limiter)
    lint = lint_dsp_config(config, **options)
    if lint['verdict'] != 'pass' or lint['warnings']:
        reason = [*lint['violations'], *lint['warnings']][:1]
        raise LeakageEngineError(f'dsp: the configuration is not safe: {ascii(reason)[:300]}', 'unsafe_config')
    text = '\n'.join(['# Neighbor-safe night mode, cut-only, by garage_audio.acoustic_leakage_neighbor_engine.',
                      '# Replace the device placeholders. Start with the volume down.',
                      f"# Limits of this session: playback {day['playback_min']:g} min, sweeps {dsp['sweep_dbfs']:g} "
                      f"dBFS, direct identify {dsp['identify_dbfs']:g} dBFS.", '---', to_yaml(config), ''])

    def level(report):
        return {'verdict': report['verdict'], **{name: report['receiver'][name] for name in ('dba', 'dbc')}}
    return {**_head('dsp-config', day['label']), 'verdict': after['verdict'], 'layout': dsp['layout'],
            'before': level(before), 'after': level(after),
            'night_mode': {'volume_db': dsp['volume_db'], 'eq': dsp['eq'], 'limiter_dbfs': limiter,
                           'eq_peak_db': _tidy(eq_peak_db(dsp['eq'], dsp['sample_rate_hz']))},
            'safety': {name: dsp[name] for name in ('sweep_dbfs', 'identify_dbfs')} | {
                'playback_min': day['playback_min']},
            'lint': {'verdict': lint['verdict'], 'warnings': len(lint['warnings']), 'options': options},
            'config': config, 'yaml': text, 'note': SAFETY_NOTE}


# ---- listings ------------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset."""
    return copy.deepcopy(PRESETS[_choice(name, 'preset', tuple(PRESETS))])


def _curve(values):
    return dict(zip(BAND_NAMES, values.values()))


def list_presets(names=None, full=False):
    """The presets, in full with the profile, and the names for surfaces and shapes."""
    rows = []
    for name in PRESETS if names is None else names:
        profile = get_preset(name)
        rows.append({'name': name, 'label': profile['label'], 'verdict': analyze(profile)['verdict'],
                     **({'profile': profile} if full else {})})
    return {**_head('presets', 'presets'), 'presets': rows,
            'surfaces': {name: {'label': item['label'], 'tl_db': _curve(item['tl_db'])}
                         for name, item in SURFACES.items()},
            'shapes': {name: _curve(shape) for name, shape in SHAPES.items()}}


def thresholds():
    """Every limit and threshold of the engine."""
    return {**_head('thresholds', 'thresholds'), 'ordinance': copy.deepcopy(ORDINANCE),
            'warn_margin_db': WARN_MARGIN_DB,
            'safety': {'limiter_min_dbfs': LIMITER_MIN_DBFS, 'limiter_max_dbfs': LIMITER_MAX_DBFS,
                       'eq_gain_max_db': MAX_EQ_GAIN_DB, 'shelf_q_max': MAX_SHELF_Q,
                       'sweep_max_dbfs': MAX_SWEEP_DBFS, 'identify_max_dbfs': MAX_IDENTIFY_DBFS,
                       'tweeter_hpf_min_hz': MIN_TWEETER_HPF_HZ, 'sub_delay_min_ms': 0.0,
                       'sub_delay_max_ms': MAX_SUB_DELAY_MS, 'playback_max_min': MAX_PLAYBACK_MIN},
            'bands': {'a_weighting_db': _curve(A_WEIGHTING_DB), 'c_weighting_db': _curve(C_WEIGHTING_DB),
                      'air_absorption_db_per_km': _curve(AIR_ABSORPTION_DB_PER_KM)},
            'input': {'max_bytes': MAX_INPUT_BYTES, 'max_depth': MAX_INPUT_DEPTH, 'max_surfaces': MAX_SURFACES,
                      'max_eq': MAX_EQ}}


# ---- input ---------------------------------------------------------------------------------------
def parse_json(data):
    """JSON from bytes, with limits on size and depth, and without duplicate names, NaN or infinities."""
    def refuse(text):
        raise LeakageEngineError(f'input: {text}', 'invalid_input')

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
    except LeakageEngineError:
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
        raise LeakageEngineError(f'input: cannot be read ({reason})', 'input_unreadable') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def _presets_text(report):
    lines = []
    for item in report['presets']:
        lines.append(f"{item['name']:<34}{item['verdict']:<6}{item['label']}")
        if 'profile' in item:
            lines.append(json.dumps(item['profile'], indent=2))
    lines += ['', 'Transmission loss in dB:', f"{'':<26}{''.join(f'{name:>6}' for name in BAND_NAMES)}"]
    lines += [f"{name:<26}{''.join(f'{value:>6g}' for value in item['tl_db'].values())}"
              for name, item in report['surfaces'].items()]
    return '\n'.join([*lines, '', f"Shapes: {', '.join(report['shapes'])}"])


def _thresholds_text(report):
    lines = ['Default limits at the neighbor:']
    for path, periods in report['ordinance'].items():
        lines += [f"  {path:<13}{period:<13}{item['dba']:g} dBA  {item['dbc']:g} dBC"
                  for period, item in periods.items()]
    lines.append(f"  WARN from {report['warn_margin_db']:g} dB below a limit, FAIL above it")
    for section in ('safety', 'input'):
        lines += [f'{section}:', *(f'  {name}: {value:g}' for name, value in report[section].items())]
    return '\n'.join(lines)


def _analyze_text(report):
    where = (f"at {report['distance_m']:g} m" if report['path'] == 'outdoor' else 'in the next room')
    lines = [f"{report['verdict']}: {report['label']}",
             f"Inside {report['interior']['dba']:.1f} dBA, {report['interior']['dbc']:.1f} dBC; {where}, "
             f"{report['period']}:"]
    lines += [f"  {item['verdict']:<5}{_up(item['level']):6.1f} dB{name[2:].upper()}, limit {item['limit']:g}, "
              f"margin {_down(item['margin_db']):+.1f} dB" for name, item in report['checks'].items()]
    rows = report['bands']
    lines += [f"{'Hz':>8}{'inside':>9}{'TL':>7}{'neighbor':>10}  weakest element"]
    for row in rows:
        element = report['leakage']['elements'][row['dominant']]
        lines.append(f"{row['freq_hz']:>8g}{row['interior_db']:>9.1f}{row['composite_tl_db']:>7.1f}"
                     f"{row['receiver_db']:>10.1f}  {element['label']} ({100 * row['shares'][row['dominant']]:.0f} %)")
    plan = report['compliance']
    lines.append(f"Highest compliant level inside: {_down(plan['max_interior_dba']):.1f} dBA, "
                 f"{_down(plan['max_interior_dbc']):.1f} dBC; reduction needed: "
                 f"{_up(plan['required_reduction_db']):.1f} dB")
    return '\n'.join([*lines, *(f'Advice: {text}' for text in report['recommendations']), report['note']])


def _compare_text(report):
    lines = [f"{report['verdict']}: {report['label']}",
             f"Result: {report['result']} ({report['before']['verdict']} -> {report['after']['verdict']})"]
    for name, item in report['metrics'].items():
        # As in the text of analyze; the change is that of the numbers shown.
        shown = {'neighbor_dba': _up, 'neighbor_dbc': _up, 'headroom_db': _down,
                 'max_interior_dba': _down}.get(name, lambda value: _tidy(value, 1))
        old, new = shown(item['before']), shown(item['after'])
        lines.append(f"  {name:<18}{old:>8.1f} -> {new:>6.1f}  ({_tidy(new - old, 1):+.1f})")
    return '\n'.join([*lines, report['note']])


def _table_text(report):
    return '\n'.join([f"{'preset':<34}{'verdict':<9}{'dBA':>7}{'dBC':>7}{'headroom':>10}", *(
        f"{row['name']:<34}{row['verdict']:<9}{_up(row['neighbor_dba']):>7.1f}{_up(row['neighbor_dbc']):>7.1f}"
        f"{_down(row['headroom_db']):>10.1f}" for row in report['rows'])])


_TEXTS = {'presets': _presets_text, 'thresholds': _thresholds_text, 'analyze': _analyze_text, 'compare': _compare_text,
          'compare-all': _table_text, 'dsp-config': lambda report: report['yaml'].rstrip('\n')}


def _render(report):
    if 'reports' in report:
        return '\n\n'.join(f"# {item['preset']}\n{_render(item)}" for item in report['reports'])
    return _TEXTS[report['action']](report)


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
            raise LeakageEngineError('output: cannot be written', 'output_failed') from None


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


_TOP_NUMBERS = ('distance_m', 'receiver_absorption_m2', 'playback_min')
_DSP_NUMBERS = _DSP_FIELDS[3:]


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.acoustic_leakage_neighbor_engine', allow_abbrev=False,
                     description='Sound leakage of a garage and the level at the neighbor. Read-only.',
                     epilog='Exit codes: 0 PASS or WARN, 1 FAIL, 2 invalid input.')
    commands = parser.add_subparsers(dest='action', metavar='COMMAND', required=True)

    def add(name, text):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        return command

    def number(command, name):
        limits = LIMITS[name]
        command.add_argument('--' + name.replace('_', '-'), type=float,
                             help=f'{limits[0]:g} to {limits[1]:g} {limits[2]}')

    for name, text in (('analyze', 'Predict and judge the level at the neighbor.'),
                       ('dsp-config', 'Print a cut-only CamillaDSP night mode. Nothing is applied.')):
        command = add(name, text)
        base = command.add_mutually_exclusive_group(required=True)
        base.add_argument('--preset', metavar='NAME', help='a built-in garage; see presets')
        base.add_argument('--input', metavar='FILE', help='a garage as JSON, or - for stdin')
        base.add_argument('--all', action='store_true', help='every preset')
        command.add_argument('--period', help=', '.join(PERIODS))
        command.add_argument('--limit-dba', type=float, help='instead of the default limit')
        command.add_argument('--limit-dbc', type=float, help='instead of the default limit')
        command.add_argument('--layout', help=', '.join(LAYOUTS))
        command.add_argument('--sample-rate-hz', type=int, help='default 48000')
        for option in (*_TOP_NUMBERS, *_DSP_NUMBERS):
            number(command, option)
    command = add('compare', 'Compare two garages. The exit code is that of the second one.')
    base = command.add_mutually_exclusive_group(required=True)
    base.add_argument('--preset', action='append', metavar='NAME', help='give it twice: before and after')
    base.add_argument('--input', metavar='FILE', help='JSON with before and after, or - for stdin')
    base.add_argument('--all', action='store_true', help='every preset, the loudest last')
    command = add('presets', 'List the built-in garages, surfaces and shapes.')
    base = command.add_mutually_exclusive_group()
    base.add_argument('--preset', metavar='NAME', help='one of them in full')
    base.add_argument('--all', action='store_true', help='all of them in full')
    add('thresholds', 'List every limit and threshold.')
    return parser


def _profile(given):
    """The profile of --preset or --input, with the other options on top."""
    if 'preset' in given:
        profile = get_preset(given['preset'])
    else:
        profile = read_input(given['input'])
        if type(profile) is not dict:
            raise LeakageEngineError('input: must be an object', 'invalid_input')
    profile.update({name: given[name] for name in ('period', *_TOP_NUMBERS) if name in given})
    for section, values in (
            ('limits', {name: given[f'limit_{name}'] for name in ('dba', 'dbc') if f'limit_{name}' in given}),
            ('dsp', {name: given[name] for name in ('layout', 'sample_rate_hz', *_DSP_NUMBERS) if name in given})):
        if values:
            base = profile.get(section, {})
            if type(base) is not dict:
                raise LeakageEngineError(f'{section}: must be an object')
            if values.get('layout', base.get('layout')) != base.get('layout'):
                # The numbers of the old layout have no meaning in the new one.
                base = {name: value for name, value in base.items()
                        if not any(name in numbers for numbers in _LAYOUT_DEFAULTS.values())}
            profile[section] = {**base, **values}
    return profile


def _run(options):
    """The report of a command."""
    action, every = options.pop('action'), options.pop('all', False)
    given = {name: value for name, value in options.items() if value is not None}
    if action == 'thresholds':
        return thresholds()
    if action == 'presets':
        return list_presets([given['preset']] if 'preset' in given else None, every or 'preset' in given)
    if action == 'compare':
        if every:
            rows = [{'name': name, 'verdict': item['verdict'], 'neighbor_dba': item['receiver']['dba'],
                     'neighbor_dbc': item['receiver']['dbc'], 'headroom_db': item['compliance']['headroom_db']}
                    for name, item in ((name, analyze(profile)) for name, profile in PRESETS.items())]
            rows.sort(key=lambda row: (-row['headroom_db'], row['name']))
            return {**_head('compare-all', 'all presets'), 'verdict': worst(row['verdict'] for row in rows),
                    'rows': rows}
        if 'preset' in given:
            if len(given['preset']) != 2:
                raise LeakageEngineError('preset: must be given twice, before and after')
            return compare(*map(get_preset, given['preset']))
        both = _fields(read_input(given['input']), 'input', ('before', 'after'))
        _need(both, 'input.', 'before', 'after')
        return compare(both['before'], both['after'])
    work = {'analyze': analyze, 'dsp-config': dsp_config}[action]
    if not every:
        return work(_profile(given))
    if given:
        raise LeakageEngineError(f'{next(iter(given))}: cannot be combined with all', 'conflict')
    reports = [{'preset': name, **work(get_preset(name))} for name in PRESETS]
    return {**_head(f'{action}-all', 'all presets'), 'verdict': worst(item['verdict'] for item in reports),
            'reports': reports}


def main(argv=None):
    """Run a command and print its report. 0 is PASS or WARN, 1 FAIL, 2 invalid input."""
    as_json = False
    try:
        options = vars(_parser().parse_args(argv))
        as_json = options.pop('json')
        report = _run(options)
        _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _render(report))
        return 1 if report.get('verdict') == FAIL else 0
    except LeakageEngineError as error:
        try:
            if as_json and error.code != 'output_failed':
                _emit(json.dumps({'error': error_payload(error)}, indent=2, allow_nan=False))
                return 2
        except LeakageEngineError as second:
            error = second
        _complain(error.message)
        return 2
    except KeyboardInterrupt:               # such as at --input - without a pipe
        return 130


if __name__ == '__main__':
    sys.exit(main())
