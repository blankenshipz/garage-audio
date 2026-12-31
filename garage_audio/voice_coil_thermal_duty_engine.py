"""Voice-coil temperature, summer derating and a cut-only continuous-power ceiling for garage speakers (stdlib only).

``analyze`` takes the fields in FIELDS as keyword arguments, and an optional ``preset``, and returns plain JSON types
with a checked CamillaDSP configuration. The model, with temperatures in C, powers in W and times in s:

    p_avg_w                   amp_peak_power_w * 10^(-program_crest_factor_db / 10)
    r_th_total                (max_coil_temp_c - 20) / rated_rms_w        the rating is the one at 20 C ambient
    r_th_fast, r_th_slow      0.45 * r_th_total (coil to gap), 0.55 * r_th_total (magnet to ambient)
    tau1, tau2                15 s and 600 s for woofers and subwoofers, 5 s and 180 s for tweeters
    r_transient               r_th_fast * (1 - exp(-t / tau1)) + r_th_slow * (1 - exp(-t / tau2))
    delta_t_c                 p_avg_w * r_transient
    uncontrolled_coil_temp_c  ambient_temp_c + delta_t_c
    derated_max_rms_w         max(1, (max_coil_temp_c - ambient_temp_c) / r_th_total)
    ambient_derating_db       min(0, 10 log10(derated_max_rms_w / rated_rms_w))
    thermal_ceiling_cut_db    min(0, 10 log10(derated_max_rms_w / p_avg_w)) if the uncontrolled coil is too hot, else 0
    controlled_avg_power_w    p_avg_w * 10^(thermal_ceiling_cut_db / 10)
    controlled_coil_temp_c    ambient_temp_c + controlled_avg_power_w * r_transient
    re_hot_ohm                re_cold_ohm * (1 + alpha * (controlled_coil_temp_c - 20))
    thermal_compression_db    min(0, -20 log10(re_hot_ohm / re_cold_ohm))

alpha is 0.00393 /C for copper and 0.00403 /C for aluminum. The cut comes from the steady state, and r_transient never
exceeds r_th_total, so the controlled coil stays at or below its limit for any play time. If the floor of 1 W breaks
that, the request is refused.

``amp_peak_power_w`` is the power at 0 dBFS. The average ignores what the limiter and the high-pass remove, and the
power that a hot coil no longer draws, so it errs on the hot side. The compression is reported and never made up: a
boost would heat the coil further. Nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1
KIND = 'voice_coil_thermal_duty'
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

# ---- model
REFERENCE_TEMP_C = 20.0
FAST_SHARE, SLOW_SHARE = 0.45, 0.55
WOOFERS, TWEETERS = ('woofer', 'subwoofer'), ('compression_tweeter', 'dome_tweeter')
WOOFER_TAU_S, TWEETER_TAU_S = (15.0, 600.0), (5.0, 180.0)
ALPHA_PER_C = {'copper': 0.00393, 'aluminum': 0.00403}
MIN_DERATED_W = 1.0

# ---- hard limits; no option relaxes them, and both ends are allowed
MAX_PLAY_MIN = 240
TWEETER_HPF_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ, SUBSONIC_FLOOR_SHARE = 18.0, 0.75
LIMITS = {                                  # field: (low, high, unit)
    'program_crest_factor_db': (3.0, 30.0, 'dB'),
    'ambient_temp_c': (-20.0, 60.0, 'C'),
    'max_coil_temp_c': (100.0, 220.0, 'C'),
    're_cold_ohm': (2.0, 16.0, 'ohm'),
    'limiter_db': (*LIMITER_DBFS, 'dBFS'),
    'fb_hz': (10.0, 120.0, 'Hz'),
    'subsonic_hpf_hz': (10.0, 200.0, 'Hz'),
    'tweeter_hpf_hz': (TWEETER_HPF_FLOOR_HZ, 20000.0, 'Hz'),
}
# Usual values. Outside of them there is a warning, but no refusal.
NOMINAL = {
    'rated_rms_w': (10.0, 2500.0, 'W'),
    'amp_peak_power_w': (10.0, 5000.0, 'W'),
    'program_crest_factor_db': (6.0, 24.0, 'dB'),
    'ambient_temp_c': (-10.0, 55.0, 'C'),
}
CHOICES = {'driver_type': WOOFERS + TWEETERS, 'coil_material': tuple(ALPHA_PER_C),
           'enclosure_type': ('sealed', 'ported')}
UNSAFE_FLAGS = {
    'allow_thermal_overtemp': 'a coil above its temperature limit chars the adhesive and fails',
    'allow_positive_compression_makeup': 'a boost against thermal compression heats the coil further',
    'allow_exceed_play_cap': f'the play cap of {MAX_PLAY_MIN} minutes is fixed',
}
REQUIRED = ('driver_type', 'rated_rms_w', 'amp_peak_power_w', 'program_crest_factor_db', 'ambient_temp_c',
            'play_duration_min')
DEFAULTS = {'max_coil_temp_c': 160.0, 're_cold_ohm': 6.0, 'coil_material': 'copper', 'limiter_db': -1.0,
            'enclosure_type': None, 'fb_hz': None, 'subsonic_hpf_hz': None, 'tweeter_hpf_hz': None,
            **dict.fromkeys(UNSAFE_FLAGS, False)}
FIELDS = (*REQUIRED, *DEFAULTS)

# ---- flags
SUMMER_AMBIENT_C, LOW_CREST_DB = 32.0, 8.5
THERMAL_MARGIN_SAFE = 'THERMAL_MARGIN_SAFE'
THERMAL_CEILING_CUT_APPLIED = 'THERMAL_CEILING_CUT_APPLIED'
SUMMER_AMBIENT_DERATING_ACTIVE = 'SUMMER_AMBIENT_DERATING_ACTIVE'
LOW_CREST_FACTOR_HEAVY_DUTY_WARN = 'LOW_CREST_FACTOR_HEAVY_DUTY_WARN'
FOUR_HOUR_PLAY_CAP_VERIFIED = 'FOUR_HOUR_PLAY_CAP_VERIFIED'
NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED = 'NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED'

TOLERANCE = 1e-9
GAIN_STEPS_PER_DB = 10_000                  # the emitted cut is rounded down to these steps, never up
MIN_GAIN_DB = -150.0                        # the lowest gain that CamillaDSP takes


class VoiceCoilThermalError(ValueError):
    """Refused input. ``code`` is stable, ``message`` is for people."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


class UnsafeRequestError(VoiceCoilThermalError):
    """A request beyond a hard safety limit."""

    def __init__(self, message, code='unsafe_request'):
        super().__init__(message, code)


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VoiceCoilThermalError(f'{label}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise VoiceCoilThermalError(f'{label}: must be finite')
    return value


def _limited(value, label):
    value = _finite(value, label)
    low, high, unit = LIMITS[label]
    if not low <= value <= high:
        raise UnsafeRequestError(f'{label}: must be {low:g} to {high:g} {unit}')
    return value


def _choice(value, label):
    if not isinstance(value, str) or value not in CHOICES[label]:
        raise VoiceCoilThermalError(f"{label}: must be one of {', '.join(CHOICES[label])}")
    return value


def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass allowed for a ported box."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FLOOR_SHARE * _limited(fb_hz, 'fb_hz'))


def _check_protection(setup):
    """Fill in and check the high-pass of the driver."""
    if setup['driver_type'] in TWEETERS:
        if setup['enclosure_type'] == 'ported' or setup['fb_hz'] is not None or setup['subsonic_hpf_hz'] is not None:
            raise VoiceCoilThermalError('enclosure_type, fb_hz, subsonic_hpf_hz: a tweeter takes tweeter_hpf_hz only')
        asked = setup['tweeter_hpf_hz']
        setup['tweeter_hpf_hz'] = TWEETER_HPF_FLOOR_HZ if asked is None else _limited(asked, 'tweeter_hpf_hz')
        return
    if setup['tweeter_hpf_hz'] is not None:
        raise VoiceCoilThermalError('tweeter_hpf_hz: only for a tweeter')
    setup['enclosure_type'] = setup['enclosure_type'] or 'sealed'
    floor = SUBSONIC_FLOOR_HZ
    if setup['enclosure_type'] == 'ported':
        if setup['fb_hz'] is None:
            raise UnsafeRequestError('fb_hz: required for a ported box')
        setup['fb_hz'] = _limited(setup['fb_hz'], 'fb_hz')
        floor = subsonic_floor_hz(setup['fb_hz'])
    elif setup['fb_hz'] is not None:
        raise VoiceCoilThermalError('fb_hz: only for a ported box')
    if setup['subsonic_hpf_hz'] is None:
        setup['subsonic_hpf_hz'] = floor
    setup['subsonic_hpf_hz'] = _limited(setup['subsonic_hpf_hz'], 'subsonic_hpf_hz')
    if setup['enclosure_type'] == 'ported' and setup['subsonic_hpf_hz'] < floor:
        raise UnsafeRequestError(f'subsonic_hpf_hz: must be at least {floor:g} Hz for this ported box')


def validate(values):
    """A dict of every field, checked and with defaults. Raises VoiceCoilThermalError."""
    if not isinstance(values, dict):
        raise VoiceCoilThermalError('input: must be an object')
    unknown = sorted(str(name) for name in values if name not in FIELDS)
    if unknown:
        raise VoiceCoilThermalError(f"input: unknown field {', '.join(unknown)}")
    missing = [name for name in REQUIRED if values.get(name) is None]
    if missing:
        raise VoiceCoilThermalError(f"input: {', '.join(missing)} required")
    setup = {**DEFAULTS, **values}

    for name, reason in UNSAFE_FLAGS.items():
        if not isinstance(setup[name], bool):
            raise VoiceCoilThermalError(f'{name}: must be true or false')
        if setup[name]:
            raise UnsafeRequestError(f'{name}: refused, {reason}')
    for name in CHOICES:
        if name != 'enclosure_type' or setup[name] is not None:
            _choice(setup[name], name)
    for name in ('rated_rms_w', 'amp_peak_power_w'):
        setup[name] = _finite(setup[name], name)
        if setup[name] <= 0:
            raise UnsafeRequestError(f'{name}: must be above 0 W')
    for name in ('program_crest_factor_db', 'ambient_temp_c', 'max_coil_temp_c', 're_cold_ohm', 'limiter_db'):
        setup[name] = _limited(setup[name], name)
    if setup['ambient_temp_c'] >= setup['max_coil_temp_c']:     # the limits above exclude it; kept in case they move
        raise UnsafeRequestError('ambient_temp_c: must be below max_coil_temp_c')
    minutes = setup['play_duration_min']
    if isinstance(minutes, bool) or not isinstance(minutes, int):
        raise VoiceCoilThermalError('play_duration_min: must be a whole number')
    if not 1 <= minutes <= MAX_PLAY_MIN:
        raise UnsafeRequestError(f'play_duration_min: must be 1 to {MAX_PLAY_MIN} minutes')
    _check_protection(setup)
    return setup


# ---- model ---------------------------------------------------------------------------------------
def thermal_model(setup):
    """Every number of the model in the module docstring, unrounded, for the result of ``validate``."""
    ambient, limit, rated = setup['ambient_temp_c'], setup['max_coil_temp_c'], setup['rated_rms_w']
    average = setup['amp_peak_power_w'] * 10 ** (-setup['program_crest_factor_db'] / 10)
    total = (limit - REFERENCE_TEMP_C) / rated
    fast, slow = FAST_SHARE * total, SLOW_SHARE * total
    tau1, tau2 = TWEETER_TAU_S if setup['driver_type'] in TWEETERS else WOOFER_TAU_S
    seconds = setup['play_duration_min'] * 60.0
    transient = fast * (1 - math.exp(-seconds / tau1)) + slow * (1 - math.exp(-seconds / tau2))
    rise = average * transient
    if not (total > 0 and math.isfinite(total) and math.isfinite(rise)):
        raise VoiceCoilThermalError('rated_rms_w, amp_peak_power_w: out of the range of the model')
    hot = ambient + rise
    derated = max(MIN_DERATED_W, (limit - ambient) / total)
    cut = min(0.0, 10 * math.log10(derated / average)) if hot > limit else 0.0
    controlled_power = average * 10 ** (cut / 10)
    controlled = ambient + controlled_power * transient
    if controlled > limit + TOLERANCE or cut < MIN_GAIN_DB:
        raise UnsafeRequestError('no cut keeps the coil at or below max_coil_temp_c: use a driver with a higher '
                                 'rating or a smaller amplifier', 'no_safe_ceiling')
    controlled = min(controlled, limit)     # only float noise is left

    def resistance(temp):
        return setup['re_cold_ohm'] * (1 + ALPHA_PER_C[setup['coil_material']] * (temp - REFERENCE_TEMP_C))

    def compression(temp):
        return min(0.0, -20 * math.log10(resistance(temp) / setup['re_cold_ohm']))

    return {
        'p_avg_w': average, 'r_th_total': total, 'r_th_fast': fast, 'r_th_slow': slow, 'tau1_s': tau1, 'tau2_s': tau2,
        't_sec': seconds, 'delta_t_c': rise, 'uncontrolled_coil_temp_c': hot, 'derated_max_rms_w': derated,
        'ambient_derating_db': min(0.0, 10 * math.log10(derated / rated)), 'thermal_ceiling_cut_db': cut,
        'controlled_avg_power_w': controlled_power, 'controlled_coil_temp_c': controlled,
        're_hot_ohm': resistance(controlled), 'thermal_compression_db': compression(controlled),
        'uncontrolled_re_hot_ohm': resistance(hot), 'uncontrolled_thermal_compression_db': compression(hot)}


def active_flags(setup, thermal):
    """The flags that hold, in a fixed order."""
    states = (
        (THERMAL_MARGIN_SAFE, thermal['uncontrolled_coil_temp_c'] <= setup['max_coil_temp_c']),
        (THERMAL_CEILING_CUT_APPLIED, thermal['thermal_ceiling_cut_db'] < 0),
        (SUMMER_AMBIENT_DERATING_ACTIVE, setup['ambient_temp_c'] >= SUMMER_AMBIENT_C),
        (LOW_CREST_FACTOR_HEAVY_DUTY_WARN, setup['program_crest_factor_db'] <= LOW_CREST_DB),
        (FOUR_HOUR_PLAY_CAP_VERIFIED, 1 <= setup['play_duration_min'] <= MAX_PLAY_MIN),
        (NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED, True))
    return [name for name, holds in states if holds]


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(setup, cut_db):
    """A CamillaDSP configuration for a pair of the driver: high-pass, cut, and the limiter last on both outputs."""
    if not MIN_GAIN_DB <= _finite(cut_db, 'cut_db') <= 0:
        raise UnsafeRequestError(f'cut_db: must be {MIN_GAIN_DB:g} to 0 dB')
    _limited(setup['limiter_db'], 'limiter_db')
    tweeter = setup['driver_type'] in TWEETERS
    name, freq = (('tweeter_highpass', setup['tweeter_hpf_hz']) if tweeter else
                  ('subsonic_highpass', setup['subsonic_hpf_hz']))
    gain = max(MIN_GAIN_DB, math.floor(cut_db * GAIN_STEPS_PER_DB) / GAIN_STEPS_PER_DB)
    table = {
        name: {'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': freq, 'order': 4}},
        'thermal_ceiling_cut': {'type': 'Gain', 'parameters': {'gain': gain, 'inverted': False, 'mute': False}},
        'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'], 'soft_clip': False}}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def lint_options(setup):
    """What the DSP linter has to know about the driver behind both outputs."""
    if setup['driver_type'] in TWEETERS:
        return {'tweeter_channels': [0, 1], 'tweeter_hpf_floor_hz': TWEETER_HPF_FLOOR_HZ}
    if setup['enclosure_type'] == 'ported':
        return {'ported_sub_channels': [0, 1], 'port_tuning_hz': setup['fb_hz']}
    return {'speaker_mode': 'stereo'}


def _yaml_text(setup, config):
    notes = [f"Cut-only thermal ceiling for a pair of: {setup['driver_type']}",
             f"Holds up to {setup['ambient_temp_c']:g} C ambient, {setup['amp_peak_power_w']:g} W per driver at 0 dBFS "
             f"and a crest factor of at least {setup['program_crest_factor_db']:g} dB, for "
             f"{setup['play_duration_min']} min of play from a cold start.",
             'There is no crossover low-pass in it.',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never add gain to make up for thermal compression, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text, setup):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config, **lint_options(setup))
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    table = config['filters']
    for name, item in table.items():
        if item['parameters'].get('gain', 0) > 0:
            found.append(f'{name}: boosts.')
    for step in config['pipeline']:
        if step['names'] != list(table) or table[step['names'][-1]]['type'] != 'Limiter':
            found.append('pipeline: every filter must be used, with the limiter last.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- presets -------------------------------------------------------------------------------------
_TWEETER = {'driver_type': 'compression_tweeter', 'rated_rms_w': 40.0, 'amp_peak_power_w': 250.0,
            'program_crest_factor_db': 8.0, 'ambient_temp_c': 35.0, 're_cold_ohm': 5.6, 'coil_material': 'aluminum',
            'play_duration_min': 180, 'tweeter_hpf_hz': 1200.0}
_JULY_SUB = {'driver_type': 'subwoofer', 'rated_rms_w': 500.0, 'amp_peak_power_w': 4000.0,
             'program_crest_factor_db': 7.0, 'ambient_temp_c': 39.0, 're_cold_ohm': 3.2, 'play_duration_min': 240,
             'enclosure_type': 'ported', 'fb_hz': 32.0, 'subsonic_hpf_hz': 25.0}
# name: (description, values)
PRESETS = {
    'mild_shop_rock_12in_woofer_safe': (
        'A 12 inch woofer with rock in a 20 C shop: no cut is needed', {
            'driver_type': 'woofer', 'rated_rms_w': 300.0, 'amp_peak_power_w': 600.0, 'program_crest_factor_db': 12.0,
            'ambient_temp_c': 20.0, 'play_duration_min': 120, 'enclosure_type': 'sealed'}),
    'hot_july_garage_edm_ported_sub_derated': (
        'A ported subwoofer with limited EDM for 4 hours at 39 C: derated and cut', _JULY_SUB),
    'compression_tweeter_high_duty_protected': (
        'A compression tweeter at high duty: 1200 Hz high-pass and a cut', _TWEETER),
    'winter_garage_jazz_low_compression': (
        'A woofer with jazz in a 5 C garage: the coil stays near 20 C', {
            'driver_type': 'woofer', 'rated_rms_w': 200.0, 'amp_peak_power_w': 1000.0, 'program_crest_factor_db': 16.0,
            'ambient_temp_c': 5.0, 'play_duration_min': 180, 'enclosure_type': 'sealed'}),
    'unsafe_thermal_overtemp_override': (
        'REFUSED: asks for a coil above its temperature limit', {**_JULY_SUB, 'allow_thermal_overtemp': True}),
    'unsafe_positive_compression_makeup': (
        'REFUSED: asks for a boost against thermal compression',
        {**_JULY_SUB, 'allow_positive_compression_makeup': True}),
    'unsafe_tweeter_below_800hz': (
        'REFUSED: asks for a 500 Hz high-pass on a tweeter', {**_TWEETER, 'tweeter_hpf_hz': 500.0}),
}


def preset_values(name):
    """A new dict of the values of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise VoiceCoilThermalError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def list_presets():
    """Every preset with its description and whether it is refused."""
    found = []
    for name, (description, values) in PRESETS.items():
        try:
            thermal_model(validate(values))
            refused = False
        except VoiceCoilThermalError:
            refused = True
        found.append({'name': name, 'refused': refused, 'description': description})
    return found


# ---- report --------------------------------------------------------------------------------------
def _warnings(setup, thermal, flags):
    found = [f'{name}: outside the usual {low:g} to {high:g} {unit}. Check the value.'
             for name, (low, high, unit) in NOMINAL.items() if not low <= setup[name] <= high]
    if THERMAL_CEILING_CUT_APPLIED in flags:
        found.append(f"Without the cut the coil would reach {thermal['uncontrolled_coil_temp_c']:.1f} C, above its "
                     f"limit of {setup['max_coil_temp_c']:g} C.")
    if LOW_CREST_FACTOR_HEAVY_DUTY_WARN in flags:
        found.append('Heavily limited program: the average power is high for the peak power.')
    return found


def analyze(preset=None, **values):
    """The whole analysis: thermal numbers, flags and the checked YAML. Values override those of the preset."""
    setup = validate({**(preset_values(preset) if preset is not None else {}), **values})
    thermal = thermal_model(setup)
    flags = active_flags(setup, thermal)
    config = build_camilladsp_config(setup, thermal['thermal_ceiling_cut_db'])
    text = _yaml_text(setup, config)
    lint, broken = audit_yaml(text, setup)
    if broken:
        raise VoiceCoilThermalError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    warnings = _warnings(setup, thermal, flags)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'refused': False, 'verdict': 'warn' if warnings else 'pass', 'preset': preset,
            'inputs': {name: setup[name] for name in FIELDS},
            **{name: round(value, 6) + 0.0 for name, value in thermal.items()},
            'flags': flags, 'warnings': warnings, 'lint': lint, 'safety_note': SAFETY_NOTE, 'yaml': text}


def emit_camilladsp_yaml(preset=None, **values):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(preset, **values)['yaml']


def refusal(error, preset=None):
    """The report of a refused request."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': False,
            'refused': True, 'verdict': 'fail', 'preset': preset if preset in PRESETS else None,
            'error': {'code': error.code, 'message': error.message}, 'safety_note': SAFETY_NOTE}


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    setup = report['inputs']
    freq = setup['tweeter_hpf_hz'] or setup['subsonic_hpf_hz']
    return '\n'.join([
        f"{report['preset'] or 'custom'}: {report['verdict']}, {setup['driver_type']}, "
        f"{setup['play_duration_min']} min at {setup['ambient_temp_c']:g} C ambient",
        f"  Average power        {report['p_avg_w']:.1f} W from {setup['amp_peak_power_w']:g} W peak, "
        f"crest factor {setup['program_crest_factor_db']:g} dB",
        f"  Safe continuous      {report['derated_max_rms_w']:.1f} W of {setup['rated_rms_w']:g} W rated "
        f"({report['ambient_derating_db']:.2f} dB for the ambient)",
        f"  Coil without cut     {report['uncontrolled_coil_temp_c']:.1f} C, limit {setup['max_coil_temp_c']:g} C",
        f"  Thermal ceiling cut  {report['thermal_ceiling_cut_db']:.2f} dB, to {report['controlled_avg_power_w']:.1f} W",
        f"  Coil with cut        {report['controlled_coil_temp_c']:.1f} C",
        f"  Coil resistance      {setup['re_cold_ohm']:g} -> {report['re_hot_ohm']:.2f} ohm ({setup['coil_material']})",
        f"  Thermal compression  {report['thermal_compression_db']:.2f} dB, never made up with gain",
        f"  Protection           high-pass {freq:g} Hz, limiter {setup['limiter_db']:g} dBFS",
        *(f'  FLAG: {name}' for name in report['flags']),
        *(f'  WARN: {text}' for text in report['warnings']),
        f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings",
        report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.voice_coil_thermal_duty_engine', allow_abbrev=False,
        description='Voice-coil temperature and a cut-only continuous-power ceiling. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or unusable input.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    fields = parser.add_argument_group('values', 'instead of a preset, or to change one')
    for name in FIELDS:
        option = '--' + name.replace('_', '-')
        if name in UNSAFE_FLAGS:
            fields.add_argument(option, action='store_true', default=None, help='always refused')
        elif name in CHOICES:
            fields.add_argument(option, metavar='NAME', help=', '.join(CHOICES[name]))
        else:
            fields.add_argument(option, metavar='N', type=int if name == 'play_duration_min' else float,
                                help='required without a preset' if name in REQUIRED else None)
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<41} {item['description']}" for item in found))
        return 0
    values = {name: getattr(options, name) for name in FIELDS if getattr(options, name) is not None}
    try:
        report = analyze(options.preset, **values)
    except VoiceCoilThermalError as error:
        if options.json:
            print(json.dumps(refusal(error, options.preset), indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
