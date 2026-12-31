"""Balanced and unbalanced interconnect, ground-loop hum and level-matching engine (stdlib only).

``analyze`` judges one line-level cable between a source and a load. It takes the fields of DEFAULTS as keyword
arguments, and an optional ``preset`` below them, and returns plain JSON types. The formulas are there on their own as
well. Every refused value raises ``InterconnectError``, a ``ValueError`` whose message starts with the name of the field.

Cable:

* C_total = length * capacitance per metre. R_eff = R_out * R_in / (R_out + R_in), the source and the load in parallel.
* f_c = 1 / (2 pi R_eff C_total). Loss at 20 kHz = 20 log10(1 / sqrt(1 + (20000 / f_c)^2)) dB, zero or negative, against
  the level at low frequencies. The input capacitance of the load and the inductance of the cable are left out.
* Bridging ratio = R_in / R_out. Divider loss = 20 log10(R_in / (R_out + R_in)) dB, zero or negative.

Level:

* Professional is +4 dBu = 1.228 V RMS and consumer is -10 dBV = 0.3162 V RMS. -10 dBV is taken as -7.788 dBu, so the two
  are 11.788 dB apart. With the exact reference of 0.7746 V it is 11.782 dB; the difference does not matter in practice.
* A +4 dBu source into a -10 dBV input gets a trim of -11.788 dB. A -10 dBV source into a +4 dBu input gets a trim of 0 dB
  and a warning, never a boost: that raises noise and hum too, and takes headroom. Real gain belongs in hardware.
* The divider loss is reported, but not taken off the trim.

Hum, a model and not a measurement:

* Two chassis on different outlets are not at the same potential. That mains-frequency difference, ``ground_diff_mv`` in mV
  RMS, stands across the shield of the cable, and is taken as a common-mode voltage at the input of the load. The worst
  case is assumed: all of it is there, and none is lost in the ground wiring.
* ground_diff_dbu = 20 log10(V / 0.775).
* An unbalanced input cannot tell it from the signal, so its rejection is 0 dB, whatever ``cmrr_db`` says. A balanced or an
  impedance-balanced connection rejects it by ``cmrr_db``. A transformer adds a galvanic break, counted as 20 dB more.
* hum_dbu = ground_diff_dbu - rejection, and hum_snr_db = level of the source in dBu - hum_dbu. Both are None without a
  ground difference, because there is no hum to compare with.
* ``mains_hz`` only sets the frequencies of the notches. ``cmrr_db`` has to be the value at that frequency.

``dsp`` in the report holds a CamillaDSP configuration that only ever cuts, already checked by ``dsp_linter``.

Read-only: nothing here opens a device or a network socket, writes a file, plays a sound or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
TOPOLOGIES = {'balanced_xlr_trs': 'Balanced XLR or TRS',
              'unbalanced_rca_ts': 'Unbalanced RCA or TS',
              'pseudo_balanced_impedance': 'Impedance-balanced (pseudo-balanced)',
              'transformer_isolated_di': 'Transformer-isolated or DI box'}
LEVELS_DBU = {'pro_plus4_dbu': 4.0, 'consumer_minus10_dbv': -7.788}
LEVELS_VRMS = {'pro_plus4_dbu': 1.228, 'consumer_minus10_dbv': 0.3162}
DBU_REFERENCE_V = 0.775
BALANCED_CMRR_DB = 70.0
TRANSFORMER_BREAK_DB = 20.0
HF_HZ = 20_000.0

# A flag is raised beyond these.
HUM_SNR_MIN_DB = 70.0
UNBALANCED_LENGTH_MAX_M = 5.0
HF_LOSS_MIN_DB = -0.5
BRIDGING_MIN = 10.0
GROUND_DIFF_STOP_MV = 1000.0                # beyond this the wiring needs an electrician, not an audio fix

# Hard limits.
MAX_LENGTH_M, MAX_CMRR_DB = 300.0, 120.0
MAINS_HZ = (50.0, 60.0)
LIMITER_DBFS = (-12.0, -0.1)
SAMPLE_RATE_HZ, CHANNELS = 48000, 2
NOTCH_GAIN_DB, NOTCH_Q = -12.0, 16.0

FLAGS = ('LEVEL_MISMATCH_HOT_TRIM_REQUIRED', 'UNDERDRIVEN_CONSUMER_TO_PRO_WARN', 'GROUND_LOOP_HUM_AUDIBLE',
         'LONG_UNBALANCED_RUN_WARN', 'CABLE_HF_ROLLOFF_WARN', 'LOW_BRIDGING_RATIO_WARN', 'INTERCONNECT_CLEAN_OPTIMAL')
ADVICE = {
    'LEVEL_MISMATCH_HOT_TRIM_REQUIRED':
        'Apply the cut-only trim, or use the -10 dBV output setting of the source if it has one.',
    'UNDERDRIVEN_CONSUMER_TO_PRO_WARN':
        'Use a hardware gain stage, such as a -10 dBV to +4 dBu line level converter or an active DI box. Do not boost in '
        'DSP.',
    'GROUND_LOOP_HUM_AUDIBLE':
        'Break the loop in hardware: a balanced connection or a line isolation transformer, and all audio equipment on one '
        'circuit. Never lift the safety earth.',
    'LONG_UNBALANCED_RUN_WARN':
        'Keep unbalanced cables at 5 m or less. For a longer run, convert to balanced at the source.',
    'CABLE_HF_ROLLOFF_WARN':
        'Use a shorter cable, one with less capacitance, or a source or line driver with a lower output impedance.',
    'LOW_BRIDGING_RATIO_WARN':
        'Use a source with a lower output impedance, or an input of at least 10 times the output impedance.',
    'INTERCONNECT_CLEAN_OPTIMAL': 'Nothing to change.'}
SAFETY_RULE = 'Read-only: calculated, not measured. Nothing was changed and no sound was played.'

DEFAULTS = {'topology': 'balanced_xlr_trs', 'cable_length_m': 3.0, 'cable_cap_pf_per_m': 100.0, 'source_z_ohm': 150.0,
            'load_z_ohm': 20_000.0, 'source_level': 'pro_plus4_dbu', 'load_level': 'pro_plus4_dbu',
            'cmrr_db': None,                # None: BALANCED_CMRR_DB, or 0 for unbalanced
            'mains_hz': 60.0, 'ground_diff_mv': 1.0, 'apply_emergency_hum_notch': False, 'limiter_db': -1.0,
            'allow_positive_level_boost': False}
DEFAULT_PRESET = 'balanced_xlr_pro_15m_clean'
PRESETS = {
    'balanced_xlr_pro_15m_clean': {
        'description': 'Balanced +4 dBu DAC to a pro amplifier over 15 m of XLR',
        'values': {'topology': 'balanced_xlr_trs', 'cable_length_m': 15.0}},
    'pro_dac_to_consumer_amp_rca_hot_hum': {
        'description': '+4 dBu DAC into a -10 dBV amplifier over RCA, on two circuits: too hot, and it hums',
        'values': {'topology': 'unbalanced_rca_ts', 'load_level': 'consumer_minus10_dbv', 'ground_diff_mv': 5.0}},
    'long_25m_rca_high_z_hf_rolloff': {
        'description': '25 m of RCA from a 2200 ohm consumer source: dull, and it hums',
        'values': {'topology': 'unbalanced_rca_ts', 'cable_length_m': 25.0, 'source_z_ohm': 2200.0,
                   'load_z_ohm': 47_000.0, 'source_level': 'consumer_minus10_dbv',
                   'load_level': 'consumer_minus10_dbv'}},
    'transformer_di_split_breaker_isolated': {
        'description': 'Source and amplifier on different breakers, 100 mV apart, with an isolation transformer',
        'values': {'topology': 'transformer_isolated_di', 'cable_length_m': 10.0, 'ground_diff_mv': 100.0}},
}
UNSAFE_PRESETS = {
    'unsafe_positive_level_boost': {
        'description': 'REFUSED: asks for a DSP boost from -10 dBV to +4 dBu',
        'values': {'source_level': 'consumer_minus10_dbv', 'allow_positive_level_boost': True}},
    'unsafe_limiter_0db': {
        'description': 'REFUSED: asks for a limiter at 0 dBFS',
        'values': {'limiter_db': 0.0}},
}
ALL_PRESETS = {**PRESETS, **UNSAFE_PRESETS}


class InterconnectError(ValueError):
    """A refusal; ``message`` starts with the name of the field."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int too large for a float
        pass
    raise InterconnectError(f'{field}: must be a finite number')


def _positive(value, field):
    value = _number(value, field)
    if value <= 0:
        raise InterconnectError(f'{field}: must be above 0')
    return value


def _between(value, field, low, high, unit):
    value = _number(value, field)
    if not low <= value <= high:
        raise InterconnectError(f'{field}: must be from {low:g} to {high:g} {unit}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise InterconnectError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise InterconnectError(f'{field}: must be true or false')
    return value


def _checked(values):
    """All inputs, validated, with the default of ``cmrr_db`` filled in."""
    for name in values:
        if name not in DEFAULTS:
            raise InterconnectError(f'{name}: is not a known field')
    given = {**DEFAULTS, **values}
    if _flag(given['allow_positive_level_boost'], 'allow_positive_level_boost'):
        raise InterconnectError('allow_positive_level_boost: refused, this engine only cuts. A boost raises noise and hum '
                                'and takes headroom; use a hardware gain stage or an active DI box')
    topology = _choice(given['topology'], 'topology', TOPOLOGIES)
    length = _positive(given['cable_length_m'], 'cable_length_m')
    if length > MAX_LENGTH_M:
        raise InterconnectError(f'cable_length_m: must be at most {MAX_LENGTH_M:g} m')
    cmrr = given['cmrr_db']
    if cmrr is None:
        cmrr = 0.0 if topology == 'unbalanced_rca_ts' else BALANCED_CMRR_DB
    ground = _number(given['ground_diff_mv'], 'ground_diff_mv')
    if ground < 0:
        raise InterconnectError('ground_diff_mv: must be 0 or above')
    mains = _number(given['mains_hz'], 'mains_hz')
    if mains not in MAINS_HZ:
        raise InterconnectError('mains_hz: must be 50 or 60')
    return {
        'topology': topology, 'cable_length_m': length,
        'cable_cap_pf_per_m': _positive(given['cable_cap_pf_per_m'], 'cable_cap_pf_per_m'),
        'source_z_ohm': _positive(given['source_z_ohm'], 'source_z_ohm'),
        'load_z_ohm': _positive(given['load_z_ohm'], 'load_z_ohm'),
        'source_level': _choice(given['source_level'], 'source_level', LEVELS_DBU),
        'load_level': _choice(given['load_level'], 'load_level', LEVELS_DBU),
        'cmrr_db': _between(cmrr, 'cmrr_db', 0.0, MAX_CMRR_DB, 'dB'), 'mains_hz': mains, 'ground_diff_mv': ground,
        'apply_emergency_hum_notch': _flag(given['apply_emergency_hum_notch'], 'apply_emergency_hum_notch'),
        'limiter_db': _between(given['limiter_db'], 'limiter_db', *LIMITER_DBFS, 'dBFS'),
        'allow_positive_level_boost': False}


# ---- formulas ------------------------------------------------------------------------------------
def total_capacitance_pf(length_m, pf_per_m):
    return length_m * pf_per_m


def effective_resistance_ohm(source_z_ohm, load_z_ohm):
    """The source and the load in parallel."""
    return source_z_ohm * load_z_ohm / (source_z_ohm + load_z_ohm)


def cutoff_hz(source_z_ohm, load_z_ohm, capacitance_pf):
    """The -3 dB frequency of the cable."""
    return 1 / (2 * math.pi * effective_resistance_ohm(source_z_ohm, load_z_ohm) * capacitance_pf * 1e-12)


def hf_loss_db(cutoff, freq_hz=HF_HZ):
    """The level of a first-order low-pass at ``freq_hz``, zero or negative."""
    return 20 * math.log10(1 / math.sqrt(1 + (freq_hz / cutoff) ** 2)) + 0.0


def divider_loss_db(source_z_ohm, load_z_ohm):
    return 20 * math.log10(load_z_ohm / (source_z_ohm + load_z_ohm)) + 0.0


def level_mismatch_db(source_level, load_level):
    """Positive if the source is too hot for the load."""
    return LEVELS_DBU[source_level] - LEVELS_DBU[load_level]


def cut_only_trim_db(mismatch_db):
    """The trim against a mismatch; never above 0 dB."""
    return -mismatch_db if mismatch_db > 0 else 0.0


def millivolts_to_dbu(millivolts):
    return 20 * math.log10(millivolts / 1000 / DBU_REFERENCE_V)


def rejection_db(topology, cmrr_db):
    """How far a connection lowers the common-mode voltage."""
    return {'unbalanced_rca_ts': 0.0, 'transformer_isolated_di': cmrr_db + TRANSFORMER_BREAK_DB}.get(topology, cmrr_db)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(trim_db=0.0, notch_hz=(), limiter_db=-1.0):
    """The configuration as a dict: trim, notches, limiter. It is refused unless it only cuts and passes the linter.

    A notch is a narrow Peaking cut: the Notch type of CamillaDSP has no gain and removes its frequency completely.
    """
    trim = _number(trim_db, 'trim_db')
    if trim > 0:
        raise InterconnectError('trim_db: must be 0 or below, this engine only cuts')
    limit = _between(limiter_db, 'limiter_db', *LIMITER_DBFS, 'dBFS')
    filters = {'level_match_trim': {'type': 'Gain', 'parameters': {'gain': trim, 'inverted': False, 'mute': False}}}
    for freq in notch_hz:
        filters[f'hum_notch_{freq:g}hz'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': _positive(freq, 'notch_hz'), 'q': NOTCH_Q, 'gain': NOTCH_GAIN_DB}}
    filters['safety_limiter'] = {'type': 'Limiter', 'parameters': {'soft_clip': False, 'clip_limit': limit}}
    config = {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': CHANNELS, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': CHANNELS, 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(CHANNELS)), 'names': list(filters)}]}
    lint = lint_dsp_config(config)
    if lint['violations'] or lint['warnings']:
        raise InterconnectError('dsp: the configuration did not pass the DSP linter: '
                                + ' '.join(lint['violations'] + lint['warnings']))
    return config


_YAML_HEAD = ('# Interconnect level matching: cut-only trim and limiter. Calculated, not measured, and not applied.',
              '# The devices are neutral pipes: put your own capture and playback devices in their place.',
              '# Keep the limiter as the last filter, and start with the volume down.')


def _scalar(value):
    return value if isinstance(value, str) else json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        elif isinstance(item, list):
            yield f"{pad}{key}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{pad}{key}: {_scalar(item)}'


def render_yaml(config):
    """The text of a configuration as ``camilladsp_config`` makes it."""
    return '\n'.join([*_YAML_HEAD, *_yaml_lines(config)]) + '\n'


# ---- analysis ------------------------------------------------------------------------------------
def _tidy(value):
    return None if value is None else round(value, 6) + 0.0


def _calculate(given):
    """Every number of the report, not rounded."""
    source, load = given['source_z_ohm'], given['load_z_ohm']
    mismatch = level_mismatch_db(given['source_level'], given['load_level'])
    capacitance = total_capacitance_pf(given['cable_length_m'], given['cable_cap_pf_per_m'])
    cutoff = cutoff_hz(source, load, capacitance)
    level = LEVELS_DBU[given['source_level']]
    rejection = rejection_db(given['topology'], given['cmrr_db'])
    ground = millivolts_to_dbu(given['ground_diff_mv']) if given['ground_diff_mv'] else None
    hum = None if ground is None else ground - rejection
    return {'c_total_pf': capacitance, 'r_eff_ohm': effective_resistance_ohm(source, load), 'f_c_hz': cutoff,
            'hf_loss_20khz_db': hf_loss_db(cutoff), 'bridging_ratio': load / source,
            'divider_loss_db': divider_loss_db(source, load),
            'source_level_dbu': level, 'source_level_vrms': LEVELS_VRMS[given['source_level']],
            'load_level_dbu': LEVELS_DBU[given['load_level']], 'load_level_vrms': LEVELS_VRMS[given['load_level']],
            'level_mismatch_db': mismatch, 'recommended_trim_db': cut_only_trim_db(mismatch),
            'ground_diff_dbu': ground, 'rejection_db': rejection, 'hum_dbu': hum,
            'hum_snr_db': None if hum is None else level - hum}


def _flags(given, numbers):
    snr = numbers['hum_snr_db']
    raised = {
        'LEVEL_MISMATCH_HOT_TRIM_REQUIRED': numbers['level_mismatch_db'] > 0,
        'UNDERDRIVEN_CONSUMER_TO_PRO_WARN': numbers['level_mismatch_db'] < 0,
        'GROUND_LOOP_HUM_AUDIBLE': snr is not None and snr < HUM_SNR_MIN_DB,
        'LONG_UNBALANCED_RUN_WARN': (given['topology'] == 'unbalanced_rca_ts'
                                     and given['cable_length_m'] > UNBALANCED_LENGTH_MAX_M),
        'CABLE_HF_ROLLOFF_WARN': numbers['hf_loss_20khz_db'] < HF_LOSS_MIN_DB,
        'LOW_BRIDGING_RATIO_WARN': numbers['bridging_ratio'] < BRIDGING_MIN}
    return [name for name in FLAGS if raised.get(name)] or ['INTERCONNECT_CLEAN_OPTIMAL']


def _advice(given, flags):
    advice = [ADVICE[name] for name in flags]
    if given['ground_diff_mv'] > GROUND_DIFF_STOP_MV:
        advice.append('More than 1 V between two grounds can be a wiring fault. Stop, and have an electrician check it before '
                      'you connect anything.')
    if given['apply_emergency_hum_notch']:
        advice.append('The notches also cut the music at these frequencies and leave the higher harmonics of the hum. Remove '
                      'them once the loop is broken.')
    return advice


def analyze(preset=None, **values):
    """The report on one interconnect. ``values`` replace those of ``preset``, which replace DEFAULTS."""
    base = {}
    if preset is not None:
        base = ALL_PRESETS[_choice(preset, 'preset', ALL_PRESETS)]['values']
        if preset in UNSAFE_PRESETS:
            _checked(base)                  # always raises: other values do not make an unsafe preset safe
    given = _checked({**base, **values})
    try:
        numbers = _calculate(given)
        if not all(math.isfinite(value) for value in numbers.values() if value is not None):
            raise OverflowError
    except (ArithmeticError, ValueError):
        raise InterconnectError('inputs: too large or too small to calculate with') from None
    flags = _flags(given, numbers)
    numbers = {name: _tidy(value) for name, value in numbers.items()}
    notches = [given['mains_hz'], 2 * given['mains_hz']] if given['apply_emergency_hum_notch'] else []
    config = camilladsp_config(numbers['recommended_trim_db'], notches, given['limiter_db'])
    lint = lint_dsp_config(config)
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'applied': False, 'live_sound_changed': False,
            'inputs': given, **numbers, 'flags': flags, 'recommendations': _advice(given, flags),
            'dsp': {'notch_hz': notches, 'config': config, 'yaml': render_yaml(config),
                    'lint': {name: lint[name] for name in ('verdict', 'violations', 'warnings')}},
            'safety': SAFETY_RULE}


def emit_camilladsp_yaml(preset=None, **values):
    """Only the checked CamillaDSP configuration, as YAML."""
    return analyze(preset, **values)['dsp']['yaml']


def list_presets():
    return {name: {'description': item['description'], 'safe': name in PRESETS} for name, item in ALL_PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    given, lint = report['inputs'], report['dsp']['lint']
    if report['hum_dbu'] is None:
        hum = 'none, no ground difference'
    else:
        hum = f"{report['hum_dbu']:.1f} dBu, {report['hum_snr_db']:.1f} dB below the signal"
    lines = [
        f"Preset        {report['preset'] or 'none'}",
        f"Connection    {TOPOLOGIES[given['topology']]}, {given['cable_length_m']:g} m, {report['c_total_pf']:g} pF",
        f"Impedance     {given['source_z_ohm']:g} ohm into {given['load_z_ohm']:g} ohm, "
        f"ratio {report['bridging_ratio']:.1f}, loss {round(report['divider_loss_db'], 2) + 0.0:.2f} dB",
        f"Treble        {round(report['hf_loss_20khz_db'], 2) + 0.0:.2f} dB at 20 kHz, "
        f"cutoff {report['f_c_hz'] / 1000:.1f} kHz",
        f"Level         {report['source_level_dbu']:+.3f} dBu into {report['load_level_dbu']:+.3f} dBu, "
        f"mismatch {report['level_mismatch_db']:+.3f} dB",
        f"Trim          {report['recommended_trim_db']:.3f} dB, cut only",
        f"Hum           {hum}",
        f"Rejection     {report['rejection_db']:.1f} dB of {given['ground_diff_mv']:g} mV at {given['mains_hz']:g} Hz",
        f"DSP linter    {lint['verdict']}, {len(lint['violations'])} violations, {len(lint['warnings'])} warnings",
        f"Flags         {', '.join(report['flags'])}"]
    return '\n'.join([*lines, *(f'- {text}' for text in report['recommendations']), report['safety']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.balanced_interconnect_cmrr_engine', allow_abbrev=False,
        description='Balanced or unbalanced interconnect: treble loss, level matching and ground-loop hum. ' + SAFETY_RULE,
        epilog='Exit status: 0 for a report, whatever its flags; 2 for a refusal.')
    parser.add_argument('--preset', metavar='NAME', help=f'start from a preset (default: {DEFAULT_PRESET})')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--json', action='store_true', help='print JSON; it includes the YAML')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    group = parser.add_argument_group('values that replace those of the preset')
    for name, allowed in (('topology', TOPOLOGIES), ('source_level', LEVELS_DBU), ('load_level', LEVELS_DBU)):
        group.add_argument('--' + name.replace('_', '-'), metavar='NAME', help=', '.join(allowed))
    for name, text in (('cable_length_m', 'above 0, to 300 m'), ('cable_cap_pf_per_m', 'above 0, in pF per metre'),
                       ('source_z_ohm', 'output impedance, above 0'), ('load_z_ohm', 'input impedance, above 0'),
                       ('cmrr_db', '0 to 120 dB at the mains frequency; not used for unbalanced'),
                       ('mains_hz', '50 or 60'), ('ground_diff_mv', 'mV RMS between the grounds, 0 or above'),
                       ('limiter_db', '-12 to -0.1 dBFS')):
        group.add_argument('--' + name.replace('_', '-'), type=float, metavar='N', help=text)
    group.add_argument('--apply-emergency-hum-notch', action='store_true', default=None,
                       help='add -12 dB notches at the mains frequency and twice that')
    group.add_argument('--allow-positive-level-boost', action='store_true', default=None, help='always refused')
    return parser


def _run(options):
    if options['list_presets']:
        presets = list_presets()
        if options['json']:
            return json.dumps(presets, indent=2)
        return '\n'.join(f"{name:<38} {item['description']}" for name, item in presets.items())
    values = {name: options[name] for name in DEFAULTS if options[name] is not None}
    preset = DEFAULT_PRESET if options['preset'] is None else options['preset']
    report = analyze(preset, **values)
    if options['json']:
        return json.dumps(report, indent=2, allow_nan=False)
    return report['dsp']['yaml'].rstrip('\n') if options['emit_yaml'] else format_report(report)


def main(argv=None):
    """0 with a report, 2 for a refusal."""
    options = vars(_parser().parse_args(argv))
    try:
        text = _run(options)
    except InterconnectError as error:
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader stopped early; keep the flush at exit silent too
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, sys.stdout.fileno())
        os.close(null)
    return 0


if __name__ == '__main__':
    sys.exit(main())
