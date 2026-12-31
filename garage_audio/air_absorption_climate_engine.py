"""ISO 9613-1 air absorption, seasonal speed-of-sound drift and dew-point condensation engine (stdlib only).

``analyze(...)`` compares the climate of today with the climate of the calibration and returns a plain dict. It never
boosts: air that takes more treble than at the calibration is reported and left alone. Unsafe or invalid values raise
``ClimateEngineError``, a ``ValueError`` with a stable ``code``; the command line then exits with status 2.

Air absorption, ISO 9613-1:1993, with T0 = 293.15 K, T01 = 273.16 K, pr = 101.325 kPa, T = temp_c + 273.15, f in Hz:

* psat / pr = 10 ** (-6.8346 * (T01 / T) ** 1.261 + 4.6151)
* h = rh_pct * (psat / pr) / (p / pr), the molar concentration of water vapour in %
* frO = (p / pr) * (24 + 4.04e4 * h * (0.02 + h) / (0.391 + h)), the relaxation frequency of oxygen
* frN = (p / pr) * (T / T0) ** -0.5 * (9 + 280 * h * exp(-4.170 * ((T / T0) ** (-1 / 3) - 1))), that of nitrogen
* alpha = 8.686 * f ** 2 * (1.84e-11 * (pr / p) * (T / T0) ** 0.5
          + (T / T0) ** -2.5 * (0.01275 * exp(-2239.1 / T) / (frO + f ** 2 / frO)
                                + 0.1068 * exp(-3352.0 / T) / (frN + f ** 2 / frN))) in dB/m
* path absorption in dB = alpha * throw_distance_m
* hf_brightness_delta_8k_db = path absorption at 8 kHz of the calibration - that of today. Positive is brighter today.

Speed of sound:

* c = 331.3 * sqrt(1 + temp_c / 273.15) * (1 + 0.0016 * h) in m/s. The last factor is the small humidity adjustment, about
  0.16 % for each % of water vapour, the same as in ``environment_advisor``.
* delay_shift_ms = (sub_distance_delta_m / c_current - sub_distance_delta_m / c_cal) * 1000
* room_mode_shift_pct = 100 * (c_current - c_cal) / c_cal

Dew point, Magnus-Tetens over water:

* gamma = ln(rh_pct / 100) + 17.625 * temp_c / (243.04 + temp_c)
* dew_point_c = 243.04 * gamma / (17.625 - gamma)
* condensation_margin_c = surface_temp_c - dew_point_c

Treble trim: above +0.5 dB a Highshelf at 6 kHz with a gain of -hf_brightness_delta_8k_db, never deeper than -6 dB.
Otherwise there is no shelf and the gain is 0 dB.

Read-only: nothing here plays sound, reads a device, writes a file or applies a setting.
"""
import argparse
from decimal import Decimal
import json
import math
import re
import sys

from .dsp_linter import analyze_chain_response, lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'air_absorption_climate'

T_ZERO_C, T0, T01, PR_KPA = 273.15, 293.15, 273.16, 101.325
MAGNUS_A, MAGNUS_B = 17.625, 243.04
SOUND_0C_MPS, HUMIDITY_SPEED_FACTOR = 331.3, 0.0016
BANDS_HZ = (1000, 2000, 4000, 8000, 12000, 16000)
JUDGED_HZ = 8000

BRIGHTNESS_TOLERANCE_DB = 0.5
MAX_CUT_DB = -6.0
SHELF_CORNER_HZ, MAX_SHELF_Q, SHELF_Q_ABOVE = 6000.0, 0.7071, 0.1
DEW_MARGIN_C = 3.0
SPEED_DRIFT_WARN_PCT = 3.0
SUBSONIC_FLOOR_HZ, PORTED_FLOOR_SHARE = 18.0, 0.75
HIGHPASS_Q = 0.7071
SAMPLE_RATE_HZ = 48000
ENCLOSURE_TYPES = ('sealed', 'ported')

# Limits, both ends included unless validation says otherwise.
LIMITS = {
    'current_temp_c': (-20.0, 50.0, 'C'), 'current_rh_pct': (5.0, 100.0, '%'),
    'calibration_temp_c': (-20.0, 50.0, 'C'), 'calibration_rh_pct': (5.0, 100.0, '%'),
    'pressure_kpa': (70.0, 110.0, 'kPa'), 'throw_distance_m': (0.0, 50.0, 'm'),
    'sub_distance_delta_m': (0.0, 6.0, 'm'), 'surface_temp_c': (-20.0, 50.0, 'C'),
    'limiter_db': (-12.0, -0.1, 'dBFS'), 'fb_hz': (5.0, 200.0, 'Hz'), 'sub_hpf_hz': (SUBSONIC_FLOOR_HZ, 200.0, 'Hz'),
    'shelf_q': (SHELF_Q_ABOVE, MAX_SHELF_Q, '')}
ABOVE_LOW = ('throw_distance_m', 'shelf_q')     # here the lower limit itself is refused
DEFAULTS = {
    'calibration_temp_c': 20.0, 'calibration_rh_pct': 50.0, 'pressure_kpa': PR_KPA, 'throw_distance_m': 5.0,
    'sub_distance_delta_m': 0.0, 'surface_temp_c': None, 'limiter_db': -1.0, 'enclosure_type': 'sealed', 'fb_hz': None,
    'sub_hpf_hz': None, 'boost_dry_air_treble': False, 'shelf_q': MAX_SHELF_Q}
REQUIRED = ('current_temp_c', 'current_rh_pct')
INPUTS = (*REQUIRED, *DEFAULTS)

PRESETS = {
    'temperate_workshop_20c_50rh_baseline': {
        'description': 'A heated workshop in the climate of its calibration.',
        'current_temp_c': 20.0, 'current_rh_pct': 50.0, 'throw_distance_m': 5.0, 'sub_distance_delta_m': 1.5},
    'summer_driveway_cal_in_dry_winter_trimmed': {
        'description': 'A driveway party on a humid summer day, calibrated on a cold and dry winter day.',
        'current_temp_c': 30.0, 'current_rh_pct': 75.0, 'calibration_temp_c': 5.0, 'calibration_rh_pct': 20.0,
        'throw_distance_m': 15.0, 'sub_distance_delta_m': 2.0},
    'dry_winter_driveway_cal_in_summer_unboosted': {
        'description': 'The same driveway on a cold and dry winter day, calibrated in humid summer.',
        'current_temp_c': 5.0, 'current_rh_pct': 20.0, 'calibration_temp_c': 30.0, 'calibration_rh_pct': 75.0,
        'throw_distance_m': 15.0, 'sub_distance_delta_m': 2.0},
    'cold_chassis_warm_humid_front_condensation_risk': {
        'description': 'Warm and humid air meets an amplifier that is still as cold as the concrete floor.',
        'current_temp_c': 22.0, 'current_rh_pct': 80.0, 'surface_temp_c': 8.0, 'throw_distance_m': 5.0,
        'sub_distance_delta_m': 1.5},
    'unsafe_boost_dry_air_treble': {
        'description': 'REFUSED: asks for a treble boost against dry air.',
        'current_temp_c': 5.0, 'current_rh_pct': 20.0, 'calibration_temp_c': 30.0, 'calibration_rh_pct': 75.0,
        'throw_distance_m': 15.0, 'boost_dry_air_treble': True},
    'unsafe_shelf_q_1_0': {
        'description': 'REFUSED: a shelf with a Q of 1.0 overshoots above 0 dB.',
        'current_temp_c': 30.0, 'current_rh_pct': 75.0, 'calibration_temp_c': 5.0, 'calibration_rh_pct': 20.0,
        'throw_distance_m': 15.0, 'shelf_q': 1.0}}
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter and thermal '
               'protection active.')


class ClimateEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- physics -------------------------------------------------------------------------------------
def _number(value, name):
    """``value`` as a float within LIMITS. Bools, texts, NaN and infinities are refused."""
    low, high, unit = LIMITS[name]
    above = name in ABOVE_LOW
    # NaN fails every comparison, and an int too large for a float is compared exactly.
    if type(value) not in (int, float) or not low <= value <= high or above and value == low:
        raise ClimateEngineError(f"{name}: must be a finite number {'above' if above else 'from'} {low:g} "
                                 f"{'and up ' if above else ''}to {high:g} {unit}".rstrip())
    return float(value) + 0.0       # no -0.0


def _climate(temp_c, rh_pct, pressure_kpa=PR_KPA):
    return (_number(temp_c, 'current_temp_c'), _number(rh_pct, 'current_rh_pct'),
            _number(pressure_kpa, 'pressure_kpa'))


def water_vapour_pct(temp_c, rh_pct, pressure_kpa=PR_KPA):
    """The molar concentration of water vapour h in %."""
    temp_c, rh_pct, pressure_kpa = _climate(temp_c, rh_pct, pressure_kpa)
    saturation = 10 ** (-6.8346 * (T01 / (temp_c + T_ZERO_C)) ** 1.261 + 4.6151)
    return rh_pct * saturation / (pressure_kpa / PR_KPA)


def absorption_db_per_m(freq_hz, temp_c, rh_pct, pressure_kpa=PR_KPA):
    """The pure-tone attenuation coefficient alpha of ISO 9613-1 in dB/m."""
    if type(freq_hz) not in (int, float) or not 0 < freq_hz <= 1e6:
        raise ClimateEngineError('freq_hz: must be a finite number above 0 and up to 1000000 Hz')
    h = water_vapour_pct(temp_c, rh_pct, pressure_kpa)
    kelvin, ratio = temp_c + T_ZERO_C, pressure_kpa / PR_KPA
    warm, square = kelvin / T0, float(freq_hz) ** 2
    oxygen = ratio * (24 + 4.04e4 * h * (0.02 + h) / (0.391 + h))
    nitrogen = ratio * warm ** -0.5 * (9 + 280 * h * math.exp(-4.170 * (warm ** (-1 / 3) - 1)))
    return 8.686 * square * (
        1.84e-11 / ratio * warm ** 0.5
        + warm ** -2.5 * (0.01275 * math.exp(-2239.1 / kelvin) / (oxygen + square / oxygen)
                          + 0.1068 * math.exp(-3352.0 / kelvin) / (nitrogen + square / nitrogen)))


def speed_of_sound_mps(temp_c, rh_pct, pressure_kpa=PR_KPA):
    """The speed of sound in m/s, with the small humidity adjustment."""
    h = water_vapour_pct(temp_c, rh_pct, pressure_kpa)
    return SOUND_0C_MPS * math.sqrt(1 + temp_c / T_ZERO_C) * (1 + HUMIDITY_SPEED_FACTOR * h)


def dew_point_c(temp_c, rh_pct):
    """The dew point over water in degrees C, after Magnus-Tetens."""
    temp_c, rh_pct, _ = _climate(temp_c, rh_pct)
    gamma = math.log(rh_pct / 100) + MAGNUS_A * temp_c / (MAGNUS_B + temp_c)
    return MAGNUS_B * gamma / (MAGNUS_A - gamma)


def ported_subsonic_floor_hz(fb_hz):
    """The lowest high-pass that is accepted for a port tuned to ``fb_hz``."""
    return max(SUBSONIC_FLOOR_HZ, PORTED_FLOOR_SHARE * _number(fb_hz, 'fb_hz'))


# ---- inputs --------------------------------------------------------------------------------------
def _inputs(given, preset):
    """The checked inputs: what is given, else what the preset has, else the default."""
    unknown = sorted(set(given) - set(INPUTS))
    if unknown:
        raise ClimateEngineError(f"unknown input: {', '.join(unknown)}")
    values = dict(DEFAULTS)
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise ClimateEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
        values.update({name: value for name, value in PRESETS[preset].items() if name != 'description'})
    values.update({name: value for name, value in given.items() if value is not None})
    for name in REQUIRED:
        if name not in values:
            raise ClimateEngineError(f'{name}: is required without a preset', 'missing_field')
    if values['boost_dry_air_treble'] is not False:
        raise ClimateEngineError('boost_dry_air_treble: must be false. Treble that dry air takes is never boosted, as that '
                                 'overloads tweeters', 'unsafe_request')
    if values['enclosure_type'] not in ENCLOSURE_TYPES:
        raise ClimateEngineError(f"enclosure_type: must be one of {', '.join(ENCLOSURE_TYPES)}")

    checked = {}
    for name in INPUTS:
        value = values[name]
        checked[name] = value if value is None or name in ('enclosure_type', 'boost_dry_air_treble') else _number(value, name)
    if checked['surface_temp_c'] is None:
        checked['surface_temp_c'] = checked['current_temp_c']

    floor = SUBSONIC_FLOOR_HZ
    if checked['enclosure_type'] == 'ported':
        if checked['fb_hz'] is None:
            raise ClimateEngineError('fb_hz: is required for a ported enclosure', 'missing_field')
        floor = ported_subsonic_floor_hz(checked['fb_hz'])
    elif checked['fb_hz'] is not None:
        raise ClimateEngineError('fb_hz: is only for a ported enclosure, so set enclosure_type to ported')
    if checked['sub_hpf_hz'] is None:
        checked['sub_hpf_hz'] = floor
    elif checked['sub_hpf_hz'] < floor:
        raise ClimateEngineError(f"sub_hpf_hz: must be at least {floor:g} Hz for a port tuned to {checked['fb_hz']:g} Hz",
                                 'unsafe_request')
    return checked


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config(values, gain_db):
    filters = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {
        'type': 'Highpass', 'freq': values['sub_hpf_hz'], 'q': HIGHPASS_Q}}}
    if gain_db < 0:
        filters['climate_hf_trim'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highshelf', 'freq': SHELF_CORNER_HZ, 'q': values['shelf_q'], 'gain': gain_db}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': values['limiter_db'], 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def verify_config(config, fb_hz=None):
    """Refuse a configuration with a positive gain, or with any violation or warning of ``dsp_linter``."""
    for name, entry in config['filters'].items():
        if not entry['parameters'].get('gain', 0.0) <= 0.0:
            raise ClimateEngineError(f'{name}: the gain is above 0 dB', 'unsafe_config')
    ported = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    found = lint_dsp_config(config, speaker_mode='stereo', **ported)
    if found['verdict'] != 'pass' or found['violations'] or found['warnings']:
        raise ClimateEngineError('config: the DSP linter does not accept it, so nothing is emitted', 'unsafe_config')
    return {'verdict': found['verdict'], 'violations': len(found['violations']), 'warnings': len(found['warnings'])}


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:        # exact, and never with an exponent, which YAML 1.1 can read as a text
        return format(Decimal(repr(value)), 'f')
    if type(value) is list:
        return f"[{', '.join(map(_scalar, value))}]"
    if type(value) is str and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if type(item) is dict:
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        else:
            lines.append(f'{pad}{key}: {_scalar(item)}')
    return lines


def _yaml(config, flags):
    lines = ['# Air-absorption climate trim, cut-only. Set your device names and run camilladsp --check before use.',
             f"# Flags: {', '.join(flags)}"]
    if 'DEW_POINT_CONDENSATION_RISK' in flags:
        lines.append('# CONDENSATION RISK: keep the equipment off and unplugged until it is warm and dry.')
    lines += [*_yaml_lines({'devices': config['devices'], 'filters': config['filters']}), 'pipeline:']
    for step in config['pipeline']:
        first, *rest = _yaml_lines(step, 4)
        lines += [f'  - {first.lstrip()}', *rest]
    return '\n'.join(lines) + '\n'


# ---- analysis ------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0


def analyze(*, preset=None, **given):
    """Compare today's climate with the calibration, and design the cut-only trim. See INPUTS for the arguments.

    An input that is not given, or None, comes from the preset and then from DEFAULTS.
    """
    values = _inputs(given, preset)
    pressure, throw = values['pressure_kpa'], values['throw_distance_m']
    climates, paths, speeds = {}, {}, {}
    for name in ('calibration', 'current'):
        climate = values[f'{name}_temp_c'], values[f'{name}_rh_pct'], pressure
        alphas = [absorption_db_per_m(freq, *climate) for freq in BANDS_HZ]
        paths[name] = [alpha * throw for alpha in alphas]
        speeds[name] = speed_of_sound_mps(*climate)
        climates[name] = {
            'temp_c': climate[0], 'rh_pct': climate[1], 'water_vapour_pct': _tidy(water_vapour_pct(*climate)),
            'speed_of_sound_mps': _tidy(speeds[name]),
            'absorption': [{'freq_hz': freq, 'alpha_db_per_m': _tidy(alpha), 'path_absorption_db': _tidy(path)}
                           for freq, alpha, path in zip(BANDS_HZ, alphas, paths[name])]}
    deltas = [before - now for before, now in zip(paths['calibration'], paths['current'])]
    delta = deltas[BANDS_HZ.index(JUDGED_HZ)]
    gain = _tidy(max(MAX_CUT_DB, -delta), 4) if delta > BRIGHTNESS_TOLERANCE_DB else 0.0
    capped = -delta < MAX_CUT_DB

    distance = values['sub_distance_delta_m']
    delay_shift = (distance / speeds['current'] - distance / speeds['calibration']) * 1000.0
    mode_shift = 100.0 * (speeds['current'] - speeds['calibration']) / speeds['calibration']
    dew = dew_point_c(values['current_temp_c'], values['current_rh_pct'])
    margin = values['surface_temp_c'] - dew

    config = _config(values, gain)
    lint = verify_config(config, values['fb_hz'])
    realized = 0.0 if gain == 0 else analyze_chain_response(
        config, frequencies_hz=[JUDGED_HZ])['channels'][0]['magnitude_db'][0]

    flags, notes = [], []
    if abs(delta) <= BRIGHTNESS_TOLERANCE_DB and margin >= DEW_MARGIN_C:
        flags.append('CLIMATE_MATCHES_CALIBRATION')
    if gain < 0:
        flags.append('HUMID_AIR_BRIGHTNESS_TRIMMED')
        notes.append(f'The air takes {delta:.2f} dB less at 8 kHz than at the calibration, so the treble is cut.')
        if capped:
            notes.append(f'The cut is limited to {MAX_CUT_DB:g} dB.')
        if min(deltas[BANDS_HZ.index(JUDGED_HZ):]) < 0:
            notes.append('Above 8 kHz the air takes more than at the calibration at some frequencies, and the shelf cuts '
                         'there too. Leave the trim out if the top octave sounds dull.')
    if delta < -BRIGHTNESS_TOLERANCE_DB:
        flags.append('DRY_AIR_HF_LOSS_UNBOOSTED_INFO')
        notes.append(f'The air takes {-delta:.2f} dB more at 8 kHz than at the calibration. This is not boosted: move '
                     'closer or aim the speakers instead.')
    if margin < DEW_MARGIN_C:
        flags.append('DEW_POINT_CONDENSATION_RISK')
        notes.append(f'The surface is less than {DEW_MARGIN_C:g} C above the dew point (margin {margin:.1f} C). Keep the equipment '
                     'off and unplugged until it is warm and dry.')
    if abs(mode_shift) >= SPEED_DRIFT_WARN_PCT:
        flags.append('SEASONAL_SPEED_OF_SOUND_DRIFT_WARN')
        notes.append(f'Room modes moved by {mode_shift:+.1f} %. Measure again before you rely on narrow bass filters.')
    flags.append('NO_POSITIVE_HF_BOOST_VERIFIED')       # verify_config has passed
    if values['enclosure_type'] == 'ported':
        flags.append('PORTED_SUBSONIC_GUARD_ACTIVE')

    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': True, 'applied': False, 'live_sound_changed': False,
        'preset': preset, 'inputs': values, 'calibration': climates['calibration'], 'current': climates['current'],
        'path_delta_db': [{'freq_hz': freq, 'delta_db': _tidy(value)} for freq, value in zip(BANDS_HZ, deltas)],
        'hf_brightness_delta_8k_db': _tidy(delta), 'delay_shift_ms': _tidy(delay_shift),
        'room_mode_shift_pct': _tidy(mode_shift), 'dew_point_c': _tidy(dew), 'condensation_margin_c': _tidy(margin),
        'shelf': {'type': 'Highshelf', 'applied': gain < 0, 'freq_hz': SHELF_CORNER_HZ, 'q': values['shelf_q'],
                  'gain_db': gain, 'capped': capped, 'realized_at_8k_db': realized},
        'flags': flags, 'notes': notes, 'lint': lint, 'camilladsp_config': config,
        'camilladsp_yaml': _yaml(config, flags), 'safety_note': SAFETY_NOTE}


def list_presets():
    """Every preset with its name, description and values, and whether it is refused."""
    return [{'name': name, 'refused': name.startswith('unsafe_'), **values} for name, values in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ClimateEngineError(f'arguments: {message}', 'invalid_arguments')


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.air_absorption_climate_engine', allow_abbrev=False,
                     description='Air absorption after ISO 9613-1, seasonal delay drift and condensation. Read-only.',
                     epilog='Exit status: 0 for a safe result, 2 for refused or invalid values.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    for name, (low, high, unit) in LIMITS.items():
        text = f"{'above ' if name in ABOVE_LOW else ''}{low:g} to {high:g} {unit}".rstrip().replace('%', '%%')
        default = DEFAULTS.get(name)
        parser.add_argument(f"--{name.replace('_', '-')}", type=float, metavar='NUMBER',
                            help=text if default is None else f'{text} (default {default:g})')
    parser.add_argument('--enclosure-type', metavar='TYPE', help=f"{' or '.join(ENCLOSURE_TYPES)} (default sealed)")
    parser.add_argument('--boost-dry-air-treble', action='store_true', default=None, help='always refused')
    parser.add_argument('--list-presets', action='store_true', help='the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='only the CamillaDSP configuration')
    return parser


def format_report(report):
    values, shelf = report['inputs'], report['shelf']
    lines = ['Air absorption and climate: ' + (report['preset'] or 'own values')]
    for label, name in (('Calibration', 'calibration'), ('Current', 'current')):
        climate = report[name]
        lines.append(f"  {label:<12} {climate['temp_c']:g} C, {climate['rh_pct']:g} % RH, "
                     f"{climate['speed_of_sound_mps']:.1f} m/s")
    lines += [f"  Throw        {values['throw_distance_m']:g} m", '',
              '      Hz  cal dB/m  now dB/m  cal path  now path  delta dB']
    for before, now, change in zip(report['calibration']['absorption'], report['current']['absorption'],
                                   report['path_delta_db']):
        lines.append(f"{before['freq_hz']:8d}{before['alpha_db_per_m']:10.4f}{now['alpha_db_per_m']:10.4f}"
                     f"{before['path_absorption_db']:10.2f}{now['path_absorption_db']:10.2f}"
                     f"{_tidy(change['delta_db'], 2):+10.2f}")
    trim = (f"Highshelf {shelf['freq_hz']:g} Hz, Q {shelf['q']:g}, {shelf['gain_db']:.2f} dB" if shelf['applied']
            else 'none, 0.00 dB')
    lines += ['', f'  Treble trim  {trim}',
              f"  Sub delay    {_tidy(report['delay_shift_ms'], 3):+.3f} ms over {values['sub_distance_delta_m']:g} m",
              f"  Room modes   {_tidy(report['room_mode_shift_pct'], 2):+.2f} %",
              f"  Dew point    {report['dew_point_c']:.1f} C, surface {values['surface_temp_c']:g} C, "
              f"margin {report['condensation_margin_c']:.1f} C",
              f"  High-pass    {values['sub_hpf_hz']:g} Hz, {values['enclosure_type']}",
              f"  Flags        {report['flags'][0]}", *(f"{'':15}{flag}" for flag in report['flags'][1:])]
    return '\n'.join([*lines, *(f'Note: {note}' for note in report['notes']), report['safety_note']])


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
        if args.list_presets:
            presets = list_presets()
            print(json.dumps(presets, indent=2) if args.json else
                  '\n'.join(f"{item['name']}\n    {item['description']}" for item in presets))
            return 0
        report = analyze(preset=args.preset, **{name: getattr(args, name) for name in INPUTS})
    except ClimateEngineError as error:
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else
          report['camilladsp_yaml'].rstrip('\n') if args.emit_yaml else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
