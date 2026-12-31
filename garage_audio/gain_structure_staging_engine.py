"""Analog gain structure from DAC to speaker: amplifier input clipping, tweeter hiss and a cut-only fix (stdlib only).

``analyze(preset, **values)`` takes the name of a preset, single values that win over it, or both, and returns a plain
JSON dict with the figures, the flags, the staging action and a linted CamillaDSP configuration. ``evaluate`` gives the
figures only, ``build_camilladsp_config`` the configuration as a dict, and ``emit_camilladsp_yaml`` its text.

The model:

* The amplifier reaches its rated power at ``v_amp_max = sqrt(P * Z)`` on the speaker, with ``amp_input_sensitivity_vrms``
  at its input. The ratio of the two is its voltage gain.
* ``excess_dac_gain_db = 20 log10(DAC maximum / amplifier sensitivity)``. Above 0 dB the DAC clips the amplifier at
  ``-excess`` dBFS. Below 0 dB the amplifier only reaches ``P * 10^(excess / 10)`` W. That is never made up digitally.
* The noise of the DAC, times the gain, and that of the amplifier add as powers. With the sensitivity of the speaker and
  the inverse square law beyond 1 m this is the hiss at the seat.

An excess is taken out at the knob of the amplifier if it has one, otherwise with a cut-only digital ceiling of at most
-18 dB. A real digital cut lowers the music, not the noise that the DAC adds after it. So next to
``hiss_spl_after_action_db``, which scales the noise of the DAC with either trim, the report has
``hiss_spl_after_action_fixed_dac_floor_db``, which does so only for the knob. Plan with the second.

Unsafe or unusable values raise ``GainStructureError``. Read-only: nothing here plays sound or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1

# ---- flags
GAIN_STRUCTURE_OPTIMAL = 'GAIN_STRUCTURE_OPTIMAL'
ANALOG_ATTENUATOR_TRIM_RECOMMENDED = 'ANALOG_ATTENUATOR_TRIM_RECOMMENDED'
DIGITAL_CEILING_TRIM_APPLIED = 'DIGITAL_CEILING_TRIM_APPLIED'
DAC_UNDERDRIVES_AMP_HEADROOM_INFO = 'DAC_UNDERDRIVES_AMP_HEADROOM_INFO'
AUDIBLE_TWEETER_HISS_WARN = 'AUDIBLE_TWEETER_HISS_WARN'
NO_POSITIVE_DIGITAL_BOOST_VERIFIED = 'NO_POSITIVE_DIGITAL_BOOST_VERIFIED'

# ---- thresholds
EXCESS_TRIM_DB = 0.5                        # more than this is trimmed
UNDERDRIVE_DB = -1.0                        # less than this is reported
HISS_LIMIT_DB_SPL = 25.0
MAX_DIGITAL_CUT_DB = -18.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE, DEFAULT_HPF_HZ = 18.0, 0.75, 20.0

# ---- hard limits: outside of them a value is refused. The low 1e-6 stands for "above zero".
HARD_LIMITS = {
    'dac_max_output_vrms': (1e-6, 20.0), 'dac_dynamic_range_db': (60.0, 150.0),
    'amp_input_sensitivity_vrms': (1e-6, 10.0), 'amp_rated_power_w': (1e-6, 20_000.0), 'amp_snr_db': (50.0, 140.0),
    'speaker_z_ohm': (1.5, 32.0), 'speaker_sensitivity_db_1w1m': (70.0, 125.0), 'listening_distance_m': (1e-6, 30.0),
    'limiter_db': LIMITER_DBFS}
# Outside of these a value is unusual: accepted, with a note.
NOMINAL_RANGES = {
    'dac_max_output_vrms': (0.5, 15.0), 'dac_dynamic_range_db': (80.0, 135.0),
    'amp_input_sensitivity_vrms': (0.2, 5.0), 'amp_rated_power_w': (10.0, 5000.0), 'amp_snr_db': (70.0, 130.0),
    'speaker_z_ohm': (2.0, 16.0), 'speaker_sensitivity_db_1w1m': (75.0, 115.0), 'listening_distance_m': (0.5, 15.0),
    'limiter_db': LIMITER_DBFS}
UNITS = {'dac_max_output_vrms': 'Vrms', 'dac_dynamic_range_db': 'dB', 'amp_input_sensitivity_vrms': 'Vrms',
         'amp_rated_power_w': 'W', 'amp_snr_db': 'dB', 'speaker_z_ohm': 'ohm',
         'speaker_sensitivity_db_1w1m': 'dB at 1 W and 1 m', 'listening_distance_m': 'm', 'limiter_db': 'dBFS'}
ENCLOSURE_TYPES = ('sealed', 'ported')
FB_HZ, HPF_HZ = (10.0, 200.0), (SUBSONIC_FLOOR_HZ, 200.0)

DEFAULTS = {'dac_dynamic_range_db': 115.0, 'amp_snr_db': 105.0, 'amp_has_input_attenuator': True, 'speaker_z_ohm': 8.0,
            'listening_distance_m': 2.5, 'limiter_db': -1.0, 'enclosure_type': None, 'fb_hz': None, 'sub_hpf_hz': None,
            'allow_amp_input_clipping': False, 'positive_digital_gain_boost': False}
REQUIRED = ('dac_max_output_vrms', 'amp_input_sensitivity_vrms', 'amp_rated_power_w', 'speaker_sensitivity_db_1w1m')
FIELDS = (*HARD_LIMITS, 'amp_has_input_attenuator', 'enclosure_type', 'fb_hz', 'sub_hpf_hz',
          'allow_amp_input_clipping', 'positive_digital_gain_boost')

DEFAULT_PRESET = 'balanced_4v_dac_pro_amp_knob_trim'
_BALANCED = {'dac_max_output_vrms': 4.0, 'dac_dynamic_range_db': 118.0, 'amp_input_sensitivity_vrms': 1.4,
             'amp_rated_power_w': 300.0, 'speaker_sensitivity_db_1w1m': 90.0}
PRESETS = {
    'balanced_4v_dac_pro_amp_knob_trim': {
        'description': 'Balanced 4 V DAC into a pro amplifier with level knobs: turn the knob down', **_BALANCED},
    'hot_4v_dac_fixed_gain_consumer_amp_digital_trimmed': {
        'description': 'The same DAC into a 0.775 V amplifier without knobs: cut-only digital ceiling',
        'dac_max_output_vrms': 4.0, 'amp_input_sensitivity_vrms': 0.775, 'amp_rated_power_w': 100.0,
        'amp_has_input_attenuator': False, 'speaker_sensitivity_db_1w1m': 87.0, 'enclosure_type': 'sealed'},
    'high_eff_horn_noisy_pa_amp_hiss_warn': {
        'description': 'Ported 104 dB horn speaker on a noisy PA amplifier: audible hiss',
        'dac_max_output_vrms': 4.0, 'dac_dynamic_range_db': 110.0, 'amp_input_sensitivity_vrms': 1.4,
        'amp_rated_power_w': 500.0, 'amp_snr_db': 90.0, 'speaker_sensitivity_db_1w1m': 104.0,
        'enclosure_type': 'ported', 'fb_hz': 45.0},
    'weak_1v_consumer_dac_pro_amp_underdriven': {
        'description': '1 V DAC into a 1.4 V pro amplifier: full power is out of reach, and stays so',
        'dac_max_output_vrms': 1.0, 'dac_dynamic_range_db': 108.0, 'amp_input_sensitivity_vrms': 1.4,
        'amp_rated_power_w': 300.0, 'speaker_sensitivity_db_1w1m': 90.0},
    'unsafe_allow_amp_input_clipping': {
        'description': 'Refused: asks to let the DAC clip the amplifier', **_BALANCED, 'allow_amp_input_clipping': True},
    'unsafe_positive_digital_gain_boost': {
        'description': 'Refused: asks for digital gain above 0 dB', **_BALANCED, 'positive_digital_gain_boost': True}}
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class GainStructureError(ValueError):
    """An input that cannot be used, or one that breaks a hard safety limit, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeGainStructureError(GainStructureError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits, unit):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise GainStructureError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        low = 'above 0' if limits[0] == 1e-6 else f'from {limits[0]:g}'
        raise UnsafeGainStructureError(f'{field}: must be {low} to {limits[1]:g} {unit}, not {value:g}')
    return float(value)


def _flag(value, field):
    if type(value) is not bool:
        raise GainStructureError(f'{field}: must be true or false')
    return value


def subsonic_floor_hz(enclosure_type=None, fb_hz=None):
    """The lowest high-pass that is allowed: 18 Hz, and for a ported box also 0.75 of its tuning."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * fb_hz) if enclosure_type == 'ported' else SUBSONIC_FLOOR_HZ


def validate_inputs(preset=None, **values):
    """All checked inputs as a dict. Without a preset, the ``REQUIRED`` values must be given."""
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise GainStructureError(f"unknown field: {', '.join(unknown)}", 'unknown_field')
    base = {}
    if preset is not None:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise GainStructureError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
        base = {key: value for key, value in PRESETS[preset].items() if key != 'description'}
        if values.get('enclosure_type', 'ported') != 'ported':
            base.pop('fb_hz', None)         # the tuning belongs to the box that was replaced
    merged = {**DEFAULTS, **base, **values}
    for field in REQUIRED:
        if field not in merged:
            raise GainStructureError(f'{field}: is missing', 'missing_field')

    if _flag(merged['allow_amp_input_clipping'], 'allow_amp_input_clipping'):
        raise UnsafeGainStructureError('allow_amp_input_clipping: never allowed. A clipped amplifier sends its '
                                       'harmonics to the tweeter, at more power than the rated one.')
    if _flag(merged['positive_digital_gain_boost'], 'positive_digital_gain_boost'):
        raise UnsafeGainStructureError('positive_digital_gain_boost: never allowed. Gain above 0 dB clips in the DAC '
                                       'and adds no voltage. Use a DAC with more output or a more sensitive amplifier.')
    result = {field: _number(merged[field], field, limits, UNITS[field]) for field, limits in HARD_LIMITS.items()}
    result['amp_has_input_attenuator'] = _flag(merged['amp_has_input_attenuator'], 'amp_has_input_attenuator')

    kind, tuning, corner = merged['enclosure_type'], merged['fb_hz'], merged['sub_hpf_hz']
    if kind is not None and (not isinstance(kind, str) or kind not in ENCLOSURE_TYPES):
        raise GainStructureError(f"enclosure_type: must be one of {', '.join(ENCLOSURE_TYPES)}")
    if kind == 'ported' and tuning is None:
        raise UnsafeGainStructureError('fb_hz: a ported box needs its tuning frequency, for the subsonic high-pass')
    if tuning is not None:
        tuning = _number(tuning, 'fb_hz', FB_HZ, 'Hz')
        if kind != 'ported':
            raise GainStructureError("fb_hz: only with enclosure_type 'ported'")
    floor = subsonic_floor_hz(kind, tuning)
    if corner is None:
        corner = max(DEFAULT_HPF_HZ, floor)
    else:
        corner = _number(corner, 'sub_hpf_hz', HPF_HZ, 'Hz')
        if corner < floor:
            raise UnsafeGainStructureError(f'sub_hpf_hz: {corner:g} Hz is below the subsonic floor of {floor:g} Hz '
                                           f'for a port tuned to {tuning:g} Hz')
    return {**result, 'enclosure_type': kind, 'fb_hz': tuning, 'sub_hpf_hz': corner}


# ---- physics -------------------------------------------------------------------------------------
def amp_full_power_vrms(power_w, z_ohm):
    """The voltage on the speaker at the rated power."""
    return math.sqrt(power_w * z_ohm)


def excess_dac_gain_db(dac_vrms, sensitivity_vrms):
    """How far the DAC can go above the input voltage for full power; negative if it does not reach it."""
    return 20 * math.log10(dac_vrms / sensitivity_vrms)


def hiss_spl_db(noise_vrms, z_ohm, sensitivity_db, distance_m):
    """(at 1 m, at the distance) in dB SPL. Closer than 1 m counts as 1 m."""
    at_1m = sensitivity_db + 10 * math.log10(max(1e-20, noise_vrms ** 2 / z_ohm))
    return at_1m, at_1m - 20 * math.log10(max(1.0, distance_m))


def _figures(given):
    v_max = amp_full_power_vrms(given['amp_rated_power_w'], given['speaker_z_ohm'])
    gain = v_max / given['amp_input_sensitivity_vrms']
    excess = excess_dac_gain_db(given['dac_max_output_vrms'], given['amp_input_sensitivity_vrms'])
    v_dac = given['dac_max_output_vrms'] * 10 ** (-given['dac_dynamic_range_db'] / 20)
    v_amp = v_max * 10 ** (-given['amp_snr_db'] / 20)

    knob = digital = 0.0
    if excess > EXCESS_TRIM_DB:
        if given['amp_has_input_attenuator']:
            knob = -excess
        else:
            digital = max(MAX_DIGITAL_CUT_DB, -excess)

    def noise(dac_trim_db):
        volts = math.hypot(v_dac * 10 ** (dac_trim_db / 20) * gain, v_amp)
        return (volts, *hiss_spl_db(volts, given['speaker_z_ohm'], given['speaker_sensitivity_db_1w1m'],
                                    given['listening_distance_m']))

    total, at_1m, at_seat = noise(0.0)
    return {
        'v_amp_max_vrms': v_max, 'amp_voltage_gain_linear': gain, 'amp_voltage_gain_db': 20 * math.log10(gain),
        'excess_dac_gain_db': excess,
        'amp_clip_point_dbfs': -excess if excess > 0 else None,
        'max_reachable_power_w': given['amp_rated_power_w'] * 10 ** (min(0.0, excess) / 10),
        'unreached_headroom_db': max(0.0, -excess),
        'v_noise_dac_vrms': v_dac, 'v_noise_amp_vrms': v_amp, 'v_noise_total_vrms': total,
        'hiss_spl_1m_db': at_1m, 'hiss_spl_db': at_seat,
        'analog_attenuator_trim_db': knob, 'digital_ceiling_trim_db': digital,
        'hiss_spl_after_action_db': noise(knob + digital)[2],
        'hiss_spl_after_action_fixed_dac_floor_db': noise(knob)[2],
        # A sine leaves the DSP at the digital ceiling or at the limiter, whichever is lower.
        'residual_amp_overdrive_db': max(0.0, excess + knob + min(digital, given['limiter_db'])) if excess > 0 else 0.0}


def evaluate(preset=None, **values):
    """The figures of the model, unrounded, without flags and configuration."""
    return _figures(validate_inputs(preset, **values))


def _flags(given, found):
    excess, noisy = found['excess_dac_gain_db'], found['hiss_spl_db'] > HISS_LIMIT_DB_SPL
    flags = []
    if UNDERDRIVE_DB <= excess <= EXCESS_TRIM_DB and not noisy:
        flags.append(GAIN_STRUCTURE_OPTIMAL)
    if excess > EXCESS_TRIM_DB:
        flags.append(ANALOG_ATTENUATOR_TRIM_RECOMMENDED if given['amp_has_input_attenuator']
                     else DIGITAL_CEILING_TRIM_APPLIED)
    if excess < UNDERDRIVE_DB:
        flags.append(DAC_UNDERDRIVES_AMP_HEADROOM_INFO)
    if noisy:
        flags.append(AUDIBLE_TWEETER_HISS_WARN)
    return flags


def _advice(given, found, flags):
    """(recommendations, warnings, notes)."""
    todo, warnings, notes = [], [], []
    excess = found['excess_dac_gain_db']
    if ANALOG_ATTENUATOR_TRIM_RECOMMENDED in flags:
        todo.append(f'Turn the input attenuator of the amplifier down by {excess:.1f} dB ({-excess:.1f} dB), and keep '
                    'the digital volume near 0 dBFS. This also cuts the hiss of the DAC.')
    if DIGITAL_CEILING_TRIM_APPLIED in flags:
        todo.append(f"The amplifier has no input attenuator: use the digital ceiling of "
                    f"{found['digital_ceiling_trim_db']:.1f} dB. An inline attenuator before the amplifier is better, as "
                    'it cuts the hiss of the DAC too.')
        notes.append('hiss_spl_after_action_db scales the noise of the DAC with the digital cut. A real DAC keeps its '
                     'analog noise floor: plan with hiss_spl_after_action_fixed_dac_floor_db.')
    if DAC_UNDERDRIVES_AMP_HEADROOM_INFO in flags:
        todo.append(f"The DAC only reaches {found['max_reachable_power_w']:.0f} W of {given['amp_rated_power_w']:g} W. If "
                    'that is too little, use a balanced DAC with more output or a more sensitive amplifier. Never boost '
                    'digitally.')
    if AUDIBLE_TWEETER_HISS_WARN in flags:
        warnings.append(f"Hiss of {found['hiss_spl_db']:.1f} dB SPL at {given['listening_distance_m']:g} m is above "
                        f'{HISS_LIMIT_DB_SPL:g} dB SPL, and audible in a quiet garage.')
        if found['hiss_spl_after_action_fixed_dac_floor_db'] > HISS_LIMIT_DB_SPL:
            todo.append('The staging action alone does not make the hiss inaudible: use a quieter amplifier, or a '
                        'passive L-pad on the tweeter.')
    if found['residual_amp_overdrive_db'] > 0:
        warnings.append(f"A full-scale signal still overdrives the amplifier by {found['residual_amp_overdrive_db']:.1f} "
                        'dB with the digital cut and the limiter. Add an inline attenuator before you use it.')
    for field, (low, high) in NOMINAL_RANGES.items():
        if not low <= given[field] <= high:
            notes.append(f'{field}: {given[field]:g} is outside the nominal range of {low:g} to {high:g} {UNITS[field]}; '
                         'check the data sheet.')
    return todo, warnings, notes


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config(given, found):
    filters = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': given['sub_hpf_hz'], 'order': 4}}}
    if found['digital_ceiling_trim_db'] < 0:
        filters['digital_ceiling'] = {'type': 'Gain', 'parameters': {
            'gain': found['digital_ceiling_trim_db'], 'inverted': False, 'mute': False}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': given['limiter_db'], 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(filters)} for index in (0, 1)]}


def emitted_gains_db(config):
    """Every gain in a configuration, by filter name, with the volume limit."""
    gains = {name: item['parameters']['gain'] for name, item in config['filters'].items()
             if 'gain' in item['parameters']}
    return {**gains, 'volume_limit': config['devices']['volume_limit']}


def assert_config_safe(config, enclosure_type=None, fb_hz=None):
    """The linter result of a configuration of this module. One that is not safe raises."""
    ported = enclosure_type == 'ported'
    report = lint_dsp_config(config, speaker_mode='stereo', ported_sub_channels=[0, 1] if ported else None,
                             port_tuning_hz=fb_hz if ported else None)
    lint = {key: report[key] for key in ('verdict', 'safe', 'violations', 'warnings')}
    broken = [*lint['violations'], *lint['warnings']]
    if not broken:                          # the linter has checked the structure
        broken += [f'{name}: boosts.' for name, gain in emitted_gains_db(config).items() if not gain <= 0]
        filters, floor = config['filters'], subsonic_floor_hz(enclosure_type, fb_hz)
        for step in config['pipeline']:
            chain = [filters[name] for name in step['names']]
            if chain[-1]['type'] != 'Limiter' or not (
                    LIMITER_DBFS[0] <= chain[-1]['parameters']['clip_limit'] <= LIMITER_DBFS[1]):
                broken.append('pipeline: a limiter from -12 to -0.1 dBFS must be last.')
            if not any(item['parameters'].get('type') == 'ButterworthHighpass' and item['parameters']['freq'] >= floor
                       for item in chain):
                broken.append(f'pipeline: a high-pass of at least {floor:g} Hz is missing.')
    if broken or lint['verdict'] != 'pass':
        raise UnsafeGainStructureError('emitted configuration refused: '
                                       + (' '.join(map(str, broken)) or 'dsp_linter does not pass it.'))
    return lint


def build_camilladsp_config(preset=None, **values):
    """A checked stereo configuration: high-pass, digital ceiling if one is needed, and the limiter last."""
    given = validate_inputs(preset, **values)
    config = _config(given, _figures(given))
    assert_config_safe(config, given['enclosure_type'], given['fb_hz'])
    return config


# ---- report --------------------------------------------------------------------------------------
def analyze(preset=None, **values):
    """The whole report as a JSON dict, with the linted configuration in ``config`` and ``yaml``."""
    given = validate_inputs(preset, **values)
    found = _figures(given)
    config = _config(given, found)
    lint = assert_config_safe(config, given['enclosure_type'], given['fb_hz'])
    flags = _flags(given, found)
    todo, warnings, notes = _advice(given, found, flags)
    flags.append(NO_POSITIVE_DIGITAL_BOOST_VERIFIED)        # assert_config_safe has raised otherwise
    comments = ['Gain structure staging. Replace both device names, and set the format of your interface.',
                'Never boost, and never remove the limiter.', *todo, *(f'WARN: {text}' for text in warnings)]
    text = '\n'.join([*(f'# {line}' for line in comments), '---', to_yaml(config), ''])
    return {'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'verdict': 'warn' if warnings else 'pass',
            'preset': preset, 'inputs': given, **found, 'flags': flags, 'recommendations': todo, 'warnings': warnings,
            'notes': notes, 'lint': lint, 'safety_note': SAFETY_NOTE, 'config': config, 'yaml': text}


def emit_camilladsp_yaml(preset=None, **values):
    """The YAML text of ``analyze``."""
    return analyze(preset, **values)['yaml']


def list_presets():
    """Name, description and whether it is refused, for every preset."""
    return [{'name': name, 'description': item['description'],
             'refused': bool(item.get('allow_amp_input_clipping') or item.get('positive_digital_gain_boost'))}
            for name, item in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    clip = report['amp_clip_point_dbfs']
    lines = [
        f"{report['preset'] or 'custom'}: {report['verdict']}",
        f"  Amplifier full power    {report['v_amp_max_vrms']:.2f} Vrms, gain {report['amp_voltage_gain_db']:.2f} dB",
        f"  DAC over amp input      {report['excess_dac_gain_db']:+.2f} dB",
        '  Amplifier clips at      ' + ('never, the DAC does not reach it' if clip is None else f'{clip:.2f} dBFS'),
        f"  Highest power           {report['max_reachable_power_w']:.1f} of {report['inputs']['amp_rated_power_w']:g} W",
        f"  Hiss at the seat        {report['hiss_spl_db']:.1f} dB SPL ({report['hiss_spl_1m_db']:.1f} at 1 m)",
        f"  Hiss after the action   {report['hiss_spl_after_action_db']:.1f} dB SPL "
        f"({report['hiss_spl_after_action_fixed_dac_floor_db']:.1f} with a fixed DAC noise floor)",
        f"  Amplifier knob          {report['analog_attenuator_trim_db']:.2f} dB",
        f"  Digital ceiling         {report['digital_ceiling_trim_db']:.2f} dB",
        f"  High-pass, limiter      {report['inputs']['sub_hpf_hz']:g} Hz, {report['inputs']['limiter_db']:g} dBFS",
        f"  Flags                   {', '.join(report['flags'])}",
        *(f'  DO: {text}' for text in report['recommendations']),
        *(f'  WARN: {text}' for text in report['warnings']),
        *(f'  NOTE: {text}' for text in report['notes']),
        f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings",
        report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.gain_structure_staging_engine', allow_abbrev=False,
        argument_default=argparse.SUPPRESS,
        description='Gain structure from DAC to amplifier and speaker: input clipping, hiss and a cut-only fix. '
                    'Read-only.',
        epilog='Single values win over those of the preset. Exit status: 0 analysed, 2 unsafe or unusable input.')
    parser.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET,
                        help=f"{', '.join(PRESETS)} (default: {DEFAULT_PRESET})")
    for field, (low, high) in NOMINAL_RANGES.items():
        parser.add_argument(f"--{field.replace('_', '-')}", type=float, metavar='N',
                            help=f'{UNITS[field]}, nominally {low:g} to {high:g}')
    parser.add_argument('--amp-has-input-attenuator', action=argparse.BooleanOptionalAction,
                        help='whether the amplifier has a level knob')
    parser.add_argument('--enclosure-type', metavar='TYPE', help=' or '.join(ENCLOSURE_TYPES))
    parser.add_argument('--fb-hz', type=float, metavar='HZ', help='port tuning; required for a ported box')
    parser.add_argument('--sub-hpf-hz', type=float, metavar='HZ', help='subsonic high-pass')
    parser.add_argument('--allow-amp-input-clipping', action='store_true', help='always refused')
    parser.add_argument('--positive-digital-gain-boost', action='store_true', help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', default=False, help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', default=False,
                        help='print only the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true', default=False, help='list the presets')
    return parser


def _run(argv):
    options = vars(_parser().parse_args(argv))
    if options['list_presets']:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options['json'] else
              '\n'.join(f"{item['name']:<51} {item['description']}" for item in found))
        return 0
    try:
        report = analyze(options['preset'], **{key: options[key] for key in FIELDS if key in options})
    except GainStructureError as error:
        if options['json']:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options['emit_yaml']:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options['json'] else format_report(report))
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
