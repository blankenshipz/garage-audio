"""Seasonal drift of a calibrated garage: speed of sound, modal notches, sub timing, dew point and cold surrounds.

``analyze(values)`` gives the report, ``dsp_config(values)`` a checked cut-only CamillaDSP configuration and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in DEFAULTS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``SeasonalDriftError``.

* Saturation vapor pressure (Magnus): e_s = 6.112 exp(17.62 T / (243.12 + T)) hPa. Molar share x_v = RH / 100 e_s / p.
* Moist air: c = 331.3 sqrt(1 + T / 273.15) (1 + 0.16 x_v), rho = (p_d M_d + p_v M_v) / (R T_K).
* A room mode is c / (2 L) times an integer, so every mode moves with c: f_drifted = f_cal c_curr / c_cal.
* Notch miss ratio = |f_drifted - f_cal| / (f_cal / (2 Q)): 1 means that the mode sits on the edge of the notch.
* Sub delay = 1000 path difference / c, for a sub that is CLOSER to the listener than the mains. Never negative.
* Dew point (Magnus), with the margin of the AIR temperature. Colder equipment is wet at a larger margin.

Standard library and this package only. Read-only: nothing is played, written or applied.
"""
import argparse
import json
import math
import sys

from .biamp_crossover_alignment_engine import render_yaml
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
MAIN_CHANNELS, SUB_CHANNELS = (0, 1), (2,)

PRESSURE_HPA = 1013.25
MAGNUS_HPA, MAGNUS_B, MAGNUS_C = 6.112, 17.62, 243.12
KELVIN = 273.15
GAS_CONSTANT = 8.314462618                  # J / (mol K)
DRY_AIR_KG_MOL, WATER_KG_MOL = 0.0289652, 0.01801528

ACCURATE_TEMP_C, ACCURATE_RH_PCT = (-10.0, 50.0), (5.0, 95.0)
MISS_RATIO_LIMIT = 0.5
MAX_NOTCH_Q = 8.0
NEGLIGIBLE_DRIFT_PCT = 0.5
MIN_DEW_MARGIN_C = 2.0
COLD_SURROUND_C = 5.0
MAX_DELAY_MS = 20.0
MIN_SUBSONIC_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
BUTTERWORTH_Q = 0.7071                      # sqrt(0.5) rounded down, so that the high-pass never peaks
MONO_SUM_DB = -6.03                         # left + right into one sub, never above 0 dB
MAX_NOTCHES = 16

# name: (lowest, highest, unit)
LIMITS = {
    'calibration_temp_c': (-20.0, 60.0, 'C'),
    'calibration_rh_pct': (0.0, 100.0, '%'),
    'current_temp_c': (-20.0, 60.0, 'C'),
    'current_rh_pct': (0.0, 100.0, '%'),
    'sub_path_delta_m': (0.0, 100.0, 'm'),  # the delay limit is far lower
    'crossover_hz': (30.0, 300.0, 'Hz'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (10.0, 100.0, 'Hz'),
    'subsonic_hz': (MIN_SUBSONIC_HZ, 100.0, 'Hz'),
}
NOTCH_LIMITS = {'freq_hz': (15.0, 500.0, 'Hz'), 'gain_db': (-24.0, 0.0, 'dB'), 'q': (0.3, 30.0, '')}
OPTIONAL = ('fb_hz', 'subsonic_hz')
UNSAFE_CODES = {'sub_path_delta_m': 'unsafe_delay', 'limiter_dbfs': 'unsafe_limiter',
                'subsonic_hz': 'unsafe_subsonic_hpf', 'gain_db': 'unsafe_boost'}
UNSAFE_REASONS = {'sub_path_delta_m': '; a negative path would need a negative delay, so delay the closer speaker',
                  'gain_db': '; notches are cut-only, never a boost'}
# Each of these asks for something that can destroy equipment. True is always refused.
UNSAFE_FLAGS = {
    'allow_positive_eq': 'room correction is cut-only: a boosted null only heats the voice coil',
    'allow_condensation_bypass': 'the condensation guard cannot be bypassed: a wet power amplifier can short out',
    'bypass_limiter': 'the limiter is mandatory and stays last in the pipeline',
}
FLAG_OPTIONS = {'allow_positive_eq': '--allow-positive-eq',
                'allow_condensation_bypass': '--bypass-condensation-guard', 'bypass_limiter': '--bypass-limiter'}
DEFAULTS = {
    'calibration_temp_c': 20.0, 'calibration_rh_pct': 50.0, 'current_temp_c': 22.0, 'current_rh_pct': 52.0,
    'notches': ((56.0, -6.5, 10.0), (112.0, -4.5, 6.0)),
    'sub_path_delta_m': 1.5, 'crossover_hz': 80.0, 'limiter_dbfs': -1.0, 'fb_hz': None, 'subsonic_hz': None,
    **dict.fromkeys(UNSAFE_FLAGS, False),
}
DEFAULT_PRESET = 'spring_calibrated_mild_day_clean'
PRESETS = {
    'spring_calibrated_mild_day_clean': ('Mild spring day close to the calibration', {}),
    'summer_heatwave_38c_notch_retuned': ('38 C heatwave after a cool calibration, ported sub', {
        'calibration_temp_c': 18.0, 'calibration_rh_pct': 45.0, 'current_temp_c': 38.0, 'current_rh_pct': 65.0,
        'fb_hz': 32.0}),
    'winter_freeze_2c_cold_surround_advisory': ('2 C garage after a warm calibration', {
        'calibration_temp_c': 22.0, 'calibration_rh_pct': 50.0, 'current_temp_c': 2.0, 'current_rh_pct': 35.0}),
    'humid_coastal_dewpoint_warning': ('Humid coastal air close to its dew point', {
        'current_temp_c': 16.0, 'current_rh_pct': 92.0}),
    'unsafe_positive_cold_bass_boost': ('Refused: boost to make up for stiff cold surrounds', {
        'current_temp_c': 2.0, 'current_rh_pct': 35.0, 'notches': ((45.0, 6.0, 2.0),)}),
    'unsafe_negative_seasonal_delay': ('Refused: negative sub delay', {'sub_path_delta_m': -1.5}),
    'unsafe_condensation_bypass_high_power': ('Refused: power on in condensing air', {
        'current_temp_c': 16.0, 'current_rh_pct': 97.0, 'allow_condensation_bypass': True}),
}
SAFETY_NOTE = ('Calculated from entered values: measure at low level before playing loud. '
               'Nothing was played or changed.')


class SeasonalDriftError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def _number(name, value, limits, label=None):
    low, high, unit = limits[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        real = type(value) in (int, float) and not math.isnan(value)
        code = UNSAFE_CODES.get(name, 'invalid_input') if real else 'invalid_input'
        raise SeasonalDriftError(f'{label or name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip()
                                 + UNSAFE_REASONS.get(name, ''), code)
    return float(value) + 0.0               # no -0.0


def _notches(value):
    if not isinstance(value, (list, tuple)) or len(value) > MAX_NOTCHES:
        raise SeasonalDriftError(f'notches: must be a list of at most {MAX_NOTCHES} (freq_hz, gain_db, q)')
    result = []
    for index, notch in enumerate(value):
        if not isinstance(notch, (list, tuple)) or len(notch) != len(NOTCH_LIMITS):
            raise SeasonalDriftError(f'notches[{index}]: must be (freq_hz, gain_db, q)')
        result.append(tuple(_number(name, item, NOTCH_LIMITS, f'notches[{index}].{name}')
                            for name, item in zip(NOTCH_LIMITS, notch)))
    return tuple(result)


def subsonic_floor_hz(fb_hz=None):
    return MIN_SUBSONIC_HZ if fb_hz is None else max(MIN_SUBSONIC_HZ, SUBSONIC_FB_RATIO * fb_hz)


def validate(values=None):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise SeasonalDriftError('values: must be a dict')
    unknown = [name for name in values if name not in DEFAULTS]
    if unknown:
        raise SeasonalDriftError(f'unknown input: {unknown[0]!r}')
    result = {**DEFAULTS, **values}
    for name, reason in UNSAFE_FLAGS.items():
        if type(result[name]) is not bool:
            raise SeasonalDriftError(f'{name}: must be true or false')
        if result[name]:
            raise SeasonalDriftError(f'{name}: {reason}', 'unsafe_override')
    for name in LIMITS:
        if result[name] is not None or name not in OPTIONAL:
            result[name] = _number(name, result[name], LIMITS)
    result['notches'] = _notches(result['notches'])
    if result['fb_hz'] is not None:
        result['fb_hz'] = round(result['fb_hz'], 3)     # so that 0.75 x Fb is exact in the configuration
        floor = subsonic_floor_hz(result['fb_hz'])
        if result['subsonic_hz'] is None:
            result['subsonic_hz'] = floor
        elif result['subsonic_hz'] < floor:
            raise SeasonalDriftError(f"subsonic_hz: {result['subsonic_hz']:g} Hz is below {floor:g} Hz, "
                                     'max(18, 0.75 x Fb) for this port', 'unsafe_subsonic_hpf')
    return result


def preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise SeasonalDriftError(f"preset: must be one of {', '.join(PRESETS)}")
    return {**DEFAULTS, **PRESETS[name][1]}


# ---- physics -------------------------------------------------------------------------------------
def _air(temp_c, rh_pct):
    return (_number('current_temp_c', temp_c, LIMITS, 'temp_c'), _number('current_rh_pct', rh_pct, LIMITS, 'rh_pct'))


def saturation_vapor_pressure_hpa(temp_c):
    temp_c, _ = _air(temp_c, 0.0)
    return MAGNUS_HPA * math.exp(MAGNUS_B * temp_c / (MAGNUS_C + temp_c))


def water_vapor_fraction(temp_c, rh_pct):
    """The molar share of water vapor."""
    temp_c, rh_pct = _air(temp_c, rh_pct)
    return rh_pct / 100 * saturation_vapor_pressure_hpa(temp_c) / PRESSURE_HPA


def speed_of_sound(temp_c, rh_pct=0.0):
    share = water_vapor_fraction(temp_c, rh_pct)
    return 331.3 * math.sqrt(1 + temp_c / KELVIN) * (1 + 0.16 * share)


def air_density(temp_c, rh_pct=0.0):
    """kg/m3 at sea level. Humid air is lighter than dry air."""
    share = water_vapor_fraction(temp_c, rh_pct)
    return (PRESSURE_HPA * 100 * ((1 - share) * DRY_AIR_KG_MOL + share * WATER_KG_MOL)
            / (GAS_CONSTANT * (temp_c + KELVIN)))


def dew_point_c(temp_c, rh_pct):
    """None for perfectly dry air, which has no dew point."""
    temp_c, rh_pct = _air(temp_c, rh_pct)
    if rh_pct == 0:
        return None
    gamma = math.log(rh_pct / 100) + MAGNUS_B * temp_c / (MAGNUS_C + temp_c)
    return MAGNUS_C * gamma / (MAGNUS_B - gamma)


def modal_drift(freq_hz, gain_db, q, ratio):
    """What a change of the speed of sound by ``ratio`` does to one notch, and the notch that fits again."""
    freq_hz, gain_db, q = _notches([(freq_hz, gain_db, q)])[0]
    drifted, half = freq_hz * ratio, freq_hz / (2 * q)
    miss = abs(drifted - freq_hz) / half
    return {'calibrated_freq_hz': freq_hz, 'gain_db': gain_db, 'calibrated_q': q, 'drifted_freq_hz': drifted,
            'df_hz': drifted - freq_hz, 'half_bandwidth_hz': half, 'miss_ratio': miss,
            'miss_risk': miss > MISS_RATIO_LIMIT, 'retuned_freq_hz': drifted, 'recommended_q': min(q, MAX_NOTCH_Q),
            'widened': q > MAX_NOTCH_Q}


def path_delay_ms(path_m, speed_mps):
    delay = 1000 * path_m / speed_mps
    if not 0.0 <= delay <= MAX_DELAY_MS:
        raise SeasonalDriftError(f'sub_path_delta_m: a delay of {delay:.3f} ms is outside 0 to {MAX_DELAY_MS:g} ms',
                                 'unsafe_delay')
    return delay


def sub_phase_drift(sub_path_delta_m, crossover_hz, c_cal, c_curr):
    """The sub delay then and now, and the phase error at the crossover if it is not updated."""
    before, now = path_delay_ms(sub_path_delta_m, c_cal), path_delay_ms(sub_path_delta_m, c_curr)
    return {'delay_cal_ms': before, 'delay_curr_ms': now, 'delta_delay_ms': now - before,
            'delta_phase_deg': 360 * crossover_hz * (now - before) / 1000}


# ---- configuration -------------------------------------------------------------------------------
def _tidy(value, digits=6):
    if type(value) is float:
        return round(value, digits) + 0.0
    if type(value) is dict:
        return {key: _tidy(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item, digits) for item in value]
    return value


def _build(inputs, notches, delay_ms):
    corner, filters, chains = inputs['crossover_hz'], {}, {'mains': [], 'sub': []}

    def add(name, kind, *buses, **parameters):
        filters[name] = {'type': kind, 'parameters': parameters}
        for bus in buses:
            chains[bus].append(name)
    if inputs['subsonic_hz'] is not None:
        add('sub_subsonic_highpass', 'Biquad', 'sub', type='Highpass', freq=inputs['subsonic_hz'], q=BUTTERWORTH_Q)
    add('mains_highpass', 'BiquadCombo', 'mains', type='LinkwitzRileyHighpass', freq=corner, order=4)
    add('sub_lowpass', 'BiquadCombo', 'sub', type='LinkwitzRileyLowpass', freq=corner, order=4)
    for index, notch in enumerate(notches, 1):
        add(f'modal_notch_{index}', 'Biquad', 'mains', 'sub', type='Peaking', freq=notch['retuned_freq_hz'],
            gain=notch['gain_db'], q=notch['recommended_q'])
    if delay_ms > 0:
        add('sub_delay', 'Delay', 'sub', delay=delay_ms, unit='ms', subsample=True)
    add('final_limiter', 'Limiter', clip_limit=inputs['limiter_dbfs'])
    mapping = [{'dest': dest, 'sources': [{'channel': dest, 'gain': 0.0}]} for dest in MAIN_CHANNELS]
    mapping.append({'dest': 2, 'sources': [{'channel': channel, 'gain': MONO_SUM_DB} for channel in (0, 1)]})
    return _tidy({
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 3, 'format': 'F32_LE'}},
        'mixers': {'mains_and_sub': {'channels': {'in': 2, 'out': 3}, 'mapping': mapping}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'mains_and_sub'},
                     {'type': 'Filter', 'channels': list(MAIN_CHANNELS), 'names': chains['mains']},
                     {'type': 'Filter', 'channels': list(SUB_CHANNELS), 'names': chains['sub']},
                     {'type': 'Filter', 'channels': [*MAIN_CHANNELS, *SUB_CHANNELS], 'names': ['final_limiter']}]})


def lint_config(config, inputs):
    """The report of the DSP linter, with the port of this sub."""
    ported = inputs['fb_hz'] is not None
    return lint_dsp_config(config, ported_sub_channels=list(SUB_CHANNELS) if ported else None,
                           port_tuning_hz=inputs['fb_hz'] if ported else None)


def _advice(inputs, notches, sub, dew, flags):
    advice = []
    if 'CONDENSATION_HAZARD_DO_NOT_POWER_ON' in flags:
        advice.append('Do not power on the amplifiers. Run a dehumidifier and warm the equipment up until the margin '
                      f'is at least {MIN_DEW_MARGIN_C:g} C and every surface is dry, before any high-power playback.')
    if dew is not None and dew > 0:
        advice.append(f'Any surface at or below {dew:.1f} C is wet in this air: check the equipment and the slab, '
                      'not only the air.')
    if 'COLD_SURROUND_WARM_UP' in flags:
        advice.append('Cold rubber surrounds are stiff: warm the garage up, then play at low level for 20 to 30 '
                      'minutes before high excursion. Never make up for thin cold bass with a boost.')
    for notch in notches:
        if notch['miss_risk'] or notch['widened']:
            advice.append(f"Move the {notch['calibrated_freq_hz']:g} Hz notch to {notch['retuned_freq_hz']:.2f} Hz"
                          + (f", and widen it from Q {notch['calibrated_q']:g} to Q {notch['recommended_q']:g}"
                             if notch['widened'] else '') + '.')
    if sub['delay_curr_ms'] > 0:
        advice.append(f"Set the sub delay to {sub['delay_curr_ms']:.3f} ms.")
    return advice


def _evaluate(values):
    inputs = validate(values)
    before = inputs['calibration_temp_c'], inputs['calibration_rh_pct']
    now = inputs['current_temp_c'], inputs['current_rh_pct']
    c_cal, c_curr = speed_of_sound(*before), speed_of_sound(*now)
    ratio = c_curr / c_cal
    drift_pct = (ratio - 1) * 100
    notches = [modal_drift(*notch, ratio) for notch in inputs['notches']]
    sub = sub_phase_drift(inputs['sub_path_delta_m'], inputs['crossover_hz'], c_cal, c_curr)
    dew = dew_point_c(*now)
    margin = None if dew is None else now[0] - dew
    condensing = margin is not None and margin < MIN_DEW_MARGIN_C
    config = _build(inputs, notches, sub['delay_curr_ms'])
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise SeasonalDriftError('configuration: refused by the DSP linter: '
                                 + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    warnings = [name for name, found in (
        ('CONDENSATION_HAZARD_DO_NOT_POWER_ON', condensing),
        ('NOTCH_MISS_RISK', any(notch['miss_risk'] for notch in notches)),
        ('COLD_SURROUND_WARM_UP', now[0] <= COLD_SURROUND_C),
        ('OUTSIDE_ACCURATE_RANGE', not all(ACCURATE_TEMP_C[0] <= temp <= ACCURATE_TEMP_C[1]
                                           and ACCURATE_RH_PCT[0] <= rh <= ACCURATE_RH_PCT[1]
                                           for temp, rh in (before, now))),
    ) if found]
    flags = warnings + [name for name, found in (
        ('NARROW_NOTCH_WIDENED', any(notch['widened'] for notch in notches)),
        ('SEASONAL_DRIFT_NEGLIGIBLE', abs(drift_pct) < NEGLIGIBLE_DRIFT_PCT),
    ) if found]
    report = {
        'schema_version': SCHEMA_VERSION, 'verdict': 'warn' if warnings else 'pass',
        'refused': False, 'applied': False, 'live_sound_changed': False, 'power_on_allowed': not condensing,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        'c_cal_mps': c_cal, 'c_curr_mps': c_curr, 'c_ratio': ratio, 'drift_pct': drift_pct,
        'rho_cal_kg_m3': air_density(*before), 'rho_curr_kg_m3': air_density(*now),
        'notches': notches, **sub, 'dew_point_c': dew, 'dew_point_margin_c': margin,
        'subsonic_hz': inputs['subsonic_hz'], 'limiter_dbfs': inputs['limiter_dbfs'], 'flags': flags,
        'recommendations': _advice(inputs, notches, sub, dew, flags),
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'safety_note': SAFETY_NOTE}
    return _tidy(report), config


def analyze(values=None):
    """The report. The verdict is warn for a missed notch, condensation, cold surrounds or a less exact range."""
    return _evaluate(values)[0]


def dsp_config(values=None):
    """The CamillaDSP configuration as a dict: outputs 0 and 1 are the mains, 2 is the sub."""
    return _evaluate(values)[1]


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    inputs = report['inputs']
    dew, subsonic = report['dew_point_c'], report['subsonic_hz']
    lines = [
        f"{title}: {report['verdict']}, speed of sound {report['drift_pct']:+.2f} %",
        f"  Calibrated {inputs['calibration_temp_c']:g} C / {inputs['calibration_rh_pct']:g} %: "
        f"c {report['c_cal_mps']:.2f} m/s, density {report['rho_cal_kg_m3']:.4f} kg/m3",
        f"  Current    {inputs['current_temp_c']:g} C / {inputs['current_rh_pct']:g} %: "
        f"c {report['c_curr_mps']:.2f} m/s, density {report['rho_curr_kg_m3']:.4f} kg/m3"]
    for notch in report['notches']:
        lines.append(f"  Notch      {notch['calibrated_freq_hz']:g} Hz -> {notch['retuned_freq_hz']:.2f} Hz "
                     f"({notch['df_hz']:+.2f} Hz), {notch['gain_db']:g} dB, Q {notch['calibrated_q']:g} -> "
                     f"{notch['recommended_q']:g}, miss ratio {notch['miss_ratio']:.2f}"
                     + (' MISS RISK' if notch['miss_risk'] else ''))
    lines += [
        f"  Sub delay  {report['delay_cal_ms']:.3f} -> {report['delay_curr_ms']:.3f} ms, "
        f"{report['delta_phase_deg']:+.2f} deg at {inputs['crossover_hz']:g} Hz if not updated",
        '  Dew point  ' + ('none, dry air' if dew is None else
                           f"{dew:.1f} C, margin {report['dew_point_margin_c']:.1f} C"),
        f"  Protection subsonic {'none' if subsonic is None else f'{subsonic:g} Hz'}, "
        f"limiter {report['limiter_dbfs']:g} dBFS",
        f"  DSP linter {report['lint']['verdict']}",
        '  Flags      ' + (', '.join(report['flags']) or 'none'),
        *('  * ' + text for text in report['recommendations']), report['safety_note']]
    return '\n'.join(lines)


def _notch_argument(text):
    try:
        freq, gain, q = map(float, text.split(':'))
    except ValueError:
        raise argparse.ArgumentTypeError('must be FREQ:GAIN:Q, for example 56:-6.5:10') from None
    return freq, gain, q


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.seasonal_drift_engine',
                                     description='Seasonal drift of a calibrated room. Read-only.', allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--preset', help=f'start from this preset (default {DEFAULT_PRESET})')
    choice.add_argument('--list-presets', action='store_true')
    choice.add_argument('--all-presets', action='store_true', help='evaluate every preset, without other inputs')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for name, (low, high, unit) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=unit.upper().replace('%', 'PCT'),
                            help=f'{low:g} to {high:g}')
    parser.add_argument('--notch', dest='notches', action='append', type=_notch_argument, metavar='FREQ:GAIN:Q',
                        help='calibrated notch, repeatable; replaces those of the preset')
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument(FLAG_OPTIONS[name], dest=name, action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def evaluate_presets():
    """The report, or the refusal, of every preset."""
    results = {}
    for name in PRESETS:
        try:
            results[name] = analyze(preset_values(name))
        except SeasonalDriftError as error:
            results[name] = error_payload(error)
    return results


def _print_all(as_json):
    results = evaluate_presets()
    if as_json:
        print(json.dumps(results, indent=2, allow_nan=False))
    else:
        for name, report in results.items():
            detail = report['error']['message'] if report['refused'] else \
                f"{report['drift_pct']:+.2f} %, {', '.join(report['flags']) or 'no flags'}"
            print(f"{name:<41}{report['verdict']:<9}{detail}")
    expected = all(report['refused'] == name.startswith('unsafe_') for name, report in results.items())
    return 0 if expected else 2


def main(argv=None):
    """0 is a report (pass or warn), 2 refused or invalid."""
    args = _parser().parse_args(argv)
    given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    try:
        for name, reason in UNSAFE_FLAGS.items():
            if name in given:
                raise SeasonalDriftError(f'{FLAG_OPTIONS[name]}: {reason}', 'unsafe_override')
        if (args.list_presets or args.all_presets) and (given or args.emit_yaml):
            raise SeasonalDriftError('--list-presets and --all-presets take no other option than --json')
        if args.list_presets:
            if args.json:
                print(json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2))
            else:
                print('\n'.join(f'{name:<41}{item[0]}' for name, item in PRESETS.items()))
            return 0
        if args.all_presets:
            return _print_all(args.json)
        preset = DEFAULT_PRESET if args.preset is None else args.preset
        values = preset_values(preset)
        if 'fb_hz' in given:                # the high-pass of the preset was for the other tuning
            values['subsonic_hz'] = None
        report, config = _evaluate({**values, **given})
    except SeasonalDriftError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    if args.emit_yaml:
        sys.stdout.write(render_yaml(config))
        if not report['power_on_allowed']:
            print('CONDENSATION_HAZARD_DO_NOT_POWER_ON: ' + report['recommendations'][0], file=sys.stderr)
    elif args.json:
        print(json.dumps({'preset': preset, 'overrides': given, **report}, indent=2, allow_nan=False))
    else:
        print(format_report(report, preset + (' (changed)' if given else '')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
