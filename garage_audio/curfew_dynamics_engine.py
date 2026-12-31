"""Late-night curfew SPL budget, zero-makeup compressor settings and night sub-bass roll-off (stdlib only).

``analyze`` takes the fields in FIELDS as keyword arguments, and an optional ``preset``, and returns plain JSON types with
a CamillaDSP configuration. It raises CurfewDynamicsError for anything that is refused.

Envelope, the transmission loss (TL) in dB of wall and door, as broadband / sub-bass:

    insulated_stud_drywall 28 / 12    cmu_concrete_block 38 / 22    uninsulated_stud 20 / 8    metal_pole_barn 14 / 5

    door closed     envelope_tl = broadband_tl                 sub_bass_effective_tl = sub_bass_tl
    door cracked    envelope_tl = min(broadband_tl, 12)        sub_bass_effective_tl = min(sub_bass_tl, 12)
    door open       envelope_tl = min(broadband_tl, 3)         sub_bass_effective_tl = min(sub_bass_tl, 3)

Budget:

    distance_loss         = 20 log10(max(1, d / 1 m))          20 log10(d) from a reference 1 m outside the facade
    predicted_outdoor     = indoor_peak - envelope_tl - distance_loss
    max_safe_indoor       = curfew_limit + envelope_tl + distance_loss
    required_ceiling_cut  = min(0, max_safe_indoor - indoor_peak)              never above 0 dB

The cut is applied as a Gain, rounded down to 0.01 dB. It alone meets the budget: the compressor and the high-pass lower
the level further, but are not credited.

Night sub-bass high-pass, second-order Butterworth:

    deficit = broadband_tl - sub_bass_tl (of the wall)
    corner  = 35 + (deficit - 9) * 30 / 14 Hz, + 5 Hz with the door cracked, + 15 Hz open, clamped to 35 to 65 Hz

A ported box is not loaded by its port below the tuning fb, so its corner is raised to max(18, 0.75 fb) if that is
higher. Only then can it exceed 65 Hz; fb is at most 120 Hz, so it is at most 90 Hz. A stated corner below the floor is
refused.

Compressor, only if the crest factor is above 10 dB and a cut is required:

    threshold = clamp(limiter - crest_factor, -28, -10) dBFS      about the average level of a program that peaks there
    ratio     = 2 + (crest_factor - 10) / 7, clamped to 2 to 4
    attack 20 ms, release 250 ms, makeup gain 0 dB, always

It belongs before the ceiling cut, as its threshold refers to the level of the program before that cut. The DSP linter of
this repository does not evaluate processors and fails a configuration with one, so the settings are only in the report
and in the comments of the YAML, not in its pipeline.

This is an estimate from typical TL values, not a measurement and not proof of compliance with any ordinance.
Read-only: nothing here opens a device or a network connection, plays or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
KIND = 'curfew_dynamics'

WALL_TL_DB = {                              # broadband, sub-bass
    'insulated_stud_drywall': (28.0, 12.0), 'uninsulated_stud': (20.0, 8.0),
    'cmu_concrete_block': (38.0, 22.0), 'metal_pole_barn': (14.0, 5.0)}
DOOR_TL_CAP_DB = {'closed': None, 'cracked': 12.0, 'open': 3.0}
DOOR_HPF_SHIFT_HZ = {'closed': 0.0, 'cracked': 5.0, 'open': 15.0}
HPF_LOW_HZ, HPF_HIGH_HZ = 35.0, 65.0
DEFICIT_LOW_DB, DEFICIT_HIGH_DB = 9.0, 23.0
PORT_FLOOR_HZ, PORT_SHARE = 18.0, 0.75
THRESHOLD_DBFS, RATIO = (-28.0, -10.0), (2.0, 4.0)
ATTACK_MS, RELEASE_MS, MAKEUP_GAIN_DB = 20.0, 250.0, 0.0
COMPRESSOR_CREST_DB = 10.0

CHOICES = {'garage_door_state': tuple(DOOR_TL_CAP_DB), 'wall_construction': tuple(WALL_TL_DB),
           'enclosure_type': ('sealed', 'ported')}
# Outside of these a value is refused; both ends are allowed.
LIMITS = {
    'distance_to_property_line_m': (1.0, 500.0, 'm'), 'curfew_outdoor_limit_dba': (20.0, 85.0, 'dBA'),
    'uncontrolled_indoor_peak_spl_db': (40.0, 130.0, 'dB'), 'program_crest_factor_db': (6.0, 24.0, 'dB'),
    'play_duration_min': (1.0, 240.0, 'min'), 'limiter_db': (-12.0, -0.1, 'dBFS'), 'fb_hz': (10.0, 120.0, 'Hz'),
    'night_sub_hpf_hz': (HPF_LOW_HZ, 90.0, 'Hz')}
# Outside of these a value gets a note.
NORMAL = {'distance_to_property_line_m': (2.0, 100.0), 'curfew_outdoor_limit_dba': (30.0, 70.0),
          'uncontrolled_indoor_peak_spl_db': (65.0, 115.0)}
UNSAFE_REQUESTS = {
    'allow_positive_makeup_gain': 'makeup gain is always 0 dB. Raising the quiet parts would put more sound over the '
                                  'property line.',
    'allow_curfew_override': 'the curfew limit cannot be overridden. State the limit that applies to you instead.',
    'allow_exceed_play_cap': 'playback is limited to 240 minutes (4 hours).'}
OPTIONAL = ('enclosure_type', 'fb_hz', 'night_sub_hpf_hz')
FIELDS = (*CHOICES, *LIMITS, *UNSAFE_REQUESTS)
DEFAULTS = {
    'distance_to_property_line_m': 12.0, 'curfew_outdoor_limit_dba': 45.0, 'program_crest_factor_db': 14.0,
    'play_duration_min': 120, 'limiter_db': -1.0, **dict.fromkeys(OPTIONAL), **dict.fromkeys(UNSAFE_REQUESTS, False)}

CURFEW_COMPLIANT_WITHOUT_CUT = 'CURFEW_COMPLIANT_WITHOUT_CUT'
CURFEW_CEILING_CUT_APPLIED = 'CURFEW_CEILING_CUT_APPLIED'
NIGHT_SUB_BASS_HPF_APPLIED = 'NIGHT_SUB_BASS_HPF_APPLIED'
DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED = 'DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED'
GARAGE_DOOR_OPEN_CURFEW_RISK_WARN = 'GARAGE_DOOR_OPEN_CURFEW_RISK_WARN'
FOUR_HOUR_PLAY_CAP_VERIFIED = 'FOUR_HOUR_PLAY_CAP_VERIFIED'

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

_CLOSED = {'garage_door_state': 'closed', 'wall_construction': 'insulated_stud_drywall',
           'distance_to_property_line_m': 12.0, 'curfew_outdoor_limit_dba': 40.0,
           'uncontrolled_indoor_peak_spl_db': 92.0, 'program_crest_factor_db': 14.0, 'play_duration_min': 120,
           'limiter_db': -3.0, 'enclosure_type': 'sealed'}
PRESETS = {
    'late_night_closed_insulated_garage': ('Closed door and insulated walls, 40 dBA at the property line', _CLOSED),
    'evening_cracked_door_suburban_lot': ('Door cracked for fresh air, 50 dBA at the property line', {
        **_CLOSED, 'garage_door_state': 'cracked', 'distance_to_property_line_m': 15.0,
        'curfew_outdoor_limit_dba': 50.0, 'uncontrolled_indoor_peak_spl_db': 90.0, 'program_crest_factor_db': 12.0,
        'play_duration_min': 180, 'limiter_db': -1.0}),
    'open_door_night_strict_curfew_warn': ('WARN: open door at night, which leaves almost no isolation', {
        **_CLOSED, 'garage_door_state': 'open', 'program_crest_factor_db': 16.0, 'play_duration_min': 60}),
    'ported_sub_cmu_block_curfew_safe': ('Ported sub tuned to 30 Hz behind concrete block, door closed', {
        **_CLOSED, 'wall_construction': 'cmu_concrete_block', 'distance_to_property_line_m': 10.0,
        'uncontrolled_indoor_peak_spl_db': 100.0, 'play_duration_min': 240, 'enclosure_type': 'ported',
        'fb_hz': 30.0}),
    'unsafe_positive_makeup_gain': ('REFUSED: asks for makeup gain', {**_CLOSED, 'allow_positive_makeup_gain': True}),
    'unsafe_exceed_4hr_play_cap': ('REFUSED: asks for more than 4 hours', {
        **_CLOSED, 'play_duration_min': 300, 'allow_exceed_play_cap': True}),
    'unsafe_curfew_override': ('REFUSED: asks to ignore the curfew', {**_CLOSED, 'allow_curfew_override': True}),
}


class CurfewDynamicsError(ValueError):
    """Unsafe or unusable input, with a stable ``code`` and a ``message``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.code, self.message = code, message


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    low, high, unit = LIMITS[field]
    if type(value) not in (int, float):
        raise CurfewDynamicsError(f'{field}: must be a number')
    if type(value) is float and not math.isfinite(value):
        raise CurfewDynamicsError(f'{field}: must be finite')
    if not low <= value <= high:
        raise CurfewDynamicsError(f'{field}: must be {low:g} to {high:g} {unit}', 'out_of_bounds')
    return float(value)


def _choice(value, field, allowed):
    if type(value) is not str or value not in allowed:
        raise CurfewDynamicsError(f"{field}: must be one of {', '.join(allowed)}", 'unknown_value')
    return value


def preset_values(name):
    """A new dict of the values of a preset."""
    return dict(PRESETS[_choice(name, 'preset', PRESETS)][1])


def _setup(preset, values):
    """The checked value of every field."""
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise CurfewDynamicsError(f"unknown field: {', '.join(unknown)}")
    base = {} if preset is None else preset_values(preset)
    if values.get('enclosure_type') == 'sealed':
        base.pop('fb_hz', None)             # the tuning belongs to the box that is replaced
    setup = {**DEFAULTS, **base, **values}
    for field, reason in UNSAFE_REQUESTS.items():
        if type(setup[field]) is not bool:
            raise CurfewDynamicsError(f'{field}: must be true or false')
        if setup[field]:
            raise CurfewDynamicsError(f'{field}: {reason}', 'unsafe_request')
    missing = [field for field in (*CHOICES, *LIMITS) if field not in setup]
    if missing:
        raise CurfewDynamicsError(f"missing: {', '.join(missing)}")
    for field, allowed in CHOICES.items():
        if field not in OPTIONAL or setup[field] is not None:
            _choice(setup[field], field, allowed)
    for field in LIMITS:
        if field not in OPTIONAL or setup[field] is not None:
            setup[field] = _number(setup[field], field)
    if setup['enclosure_type'] == 'ported' and setup['fb_hz'] is None:
        raise CurfewDynamicsError('fb_hz: the port tuning is required for a ported enclosure')
    if setup['enclosure_type'] != 'ported' and setup['fb_hz'] is not None:
        raise CurfewDynamicsError('fb_hz: only a ported enclosure has a port tuning')
    return setup


# ---- physics -------------------------------------------------------------------------------------
def envelope_tl(wall_construction, garage_door_state):
    """(broadband, sub-bass) transmission loss in dB of the wall with the door."""
    broadband, sub = WALL_TL_DB[_choice(wall_construction, 'wall_construction', WALL_TL_DB)]
    cap = DOOR_TL_CAP_DB[_choice(garage_door_state, 'garage_door_state', DOOR_TL_CAP_DB)]
    return (broadband, sub) if cap is None else (min(broadband, cap), min(sub, cap))


def distance_loss(distance_m):
    """20 log10(d) in dB, from the reference 1 m outside the facade."""
    return 20 * math.log10(max(1.0, _number(distance_m, 'distance_to_property_line_m') / 1.0))


def port_floor_hz(fb_hz):
    """The lowest high-pass corner that protects a ported box tuned to fb_hz."""
    return max(PORT_FLOOR_HZ, PORT_SHARE * fb_hz)


def _highpass(setup):
    """(corner, port floor or None, deficit)"""
    broadband, sub = WALL_TL_DB[setup['wall_construction']]
    deficit = broadband - sub
    floor = port_floor_hz(setup['fb_hz']) if setup['enclosure_type'] == 'ported' else None
    stated = setup['night_sub_hpf_hz']
    if stated is not None:
        if floor is not None and stated < floor:
            raise CurfewDynamicsError(f"night_sub_hpf_hz: {stated:g} Hz is below {floor:g} Hz, the floor of a port "
                                      f"tuned to {setup['fb_hz']:g} Hz", 'unsafe_port_highpass')
        highest = max(HPF_HIGH_HZ, floor or 0.0)
        if stated > highest:
            raise CurfewDynamicsError(f'night_sub_hpf_hz: must be at most {highest:g} Hz here', 'out_of_bounds')
        return stated, floor, deficit
    slope = (HPF_HIGH_HZ - HPF_LOW_HZ) / (DEFICIT_HIGH_DB - DEFICIT_LOW_DB)
    corner = HPF_LOW_HZ + (deficit - DEFICIT_LOW_DB) * slope + DOOR_HPF_SHIFT_HZ[setup['garage_door_state']]
    corner = round(min(HPF_HIGH_HZ, max(HPF_LOW_HZ, corner)), 1)
    return max(corner, floor or 0.0), floor, deficit


def _compressor(setup, cut):
    crest = setup['program_crest_factor_db']
    report = {'engaged': crest > COMPRESSOR_CREST_DB and cut < 0.0, 'threshold_db': None, 'ratio': None,
              'attack_ms': None, 'release_ms': None, 'makeup_gain_db': MAKEUP_GAIN_DB, 'in_emitted_yaml': False}
    if report['engaged']:
        report.update(threshold_db=min(THRESHOLD_DBFS[1], max(THRESHOLD_DBFS[0], setup['limiter_db'] - crest)),
                      ratio=round(min(RATIO[1], max(RATIO[0], 2.0 + (crest - COMPRESSOR_CREST_DB) / 7.0)), 2),
                      attack_ms=ATTACK_MS, release_ms=RELEASE_MS)
    return report


# ---- CamillaDSP ----------------------------------------------------------------------------------
def emitted_gain_db(cut):
    """The cut rounded down to 0.01 dB, so that rounding never makes it smaller."""
    return 0.0 if cut >= 0.0 else min(-0.01, math.floor(round(cut * 100, 6)) / 100)


def build_config(cut, hpf_hz, limiter_db):
    """The CamillaDSP configuration, without processors."""
    filters = {'night_sub_hpf': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': hpf_hz, 'order': 2}}}
    if cut < 0.0:
        filters['curfew_ceiling_cut'] = {'type': 'Gain', 'parameters': {
            'gain': emitted_gain_db(cut), 'inverted': False, 'mute': False}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': list(filters)} for channel in (0, 1)]}


def _render(config, compressor, name):
    lines = [f"# Curfew dynamics: {name or 'custom'}",
             '# Set the device names, formats and channel counts of your interface. Never remove the limiter.']
    if compressor['engaged']:
        lines += ['# Downward compressor, NOT in this pipeline because the DSP linter cannot evaluate processors:',
                  f"#   threshold {compressor['threshold_db']:g} dBFS, factor {compressor['ratio']:g}, "
                  f"attack {compressor['attack_ms']:g} ms, release {compressor['release_ms']:g} ms, "
                  f"makeup_gain {compressor['makeup_gain_db']:.1f} dB",
                  '#   Its place is before curfew_ceiling_cut.']
    else:
        lines.append('# Downward compressor: not engaged, makeup_gain 0.0 dB')
    return '\n'.join([*lines, '---', to_yaml(config)]) + '\n'


# ---- report --------------------------------------------------------------------------------------
def analyze(preset=None, **values):
    """The curfew budget, the settings and the checked configuration. Raises CurfewDynamicsError for a refusal."""
    setup = _setup(preset, values)
    door, indoor = setup['garage_door_state'], setup['uncontrolled_indoor_peak_spl_db']
    limit = setup['curfew_outdoor_limit_dba']
    broadband, sub = WALL_TL_DB[setup['wall_construction']]
    tl, sub_tl = envelope_tl(setup['wall_construction'], door)
    loss = distance_loss(setup['distance_to_property_line_m'])
    safe_indoor = limit + tl + loss
    cut = min(0.0, safe_indoor - indoor)
    predicted = indoor - tl - loss
    corner, floor, deficit = _highpass(setup)
    compressor = _compressor(setup, cut)

    config = build_config(cut, corner, setup['limiter_db'])
    text = _render(config, compressor, preset)
    ported = {'ported_sub_channels': [0, 1], 'port_tuning_hz': setup['fb_hz']} if floor is not None else {}
    lint = lint_dsp_config(parse_emitted_yaml(text), max_gain_db=0.0, **ported)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise CurfewDynamicsError('the configuration does not pass the DSP linter', 'lint_failed')

    flags = [CURFEW_CEILING_CUT_APPLIED if cut < 0.0 else CURFEW_COMPLIANT_WITHOUT_CUT]
    if corner >= HPF_LOW_HZ:
        flags.append(NIGHT_SUB_BASS_HPF_APPLIED)
    if compressor['engaged'] and compressor['makeup_gain_db'] == 0.0:
        flags.append(DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED)
    if door == 'open':
        flags.append(GARAGE_DOOR_OPEN_CURFEW_RISK_WARN)
    if 1 <= setup['play_duration_min'] <= 240:
        flags.append(FOUR_HOUR_PLAY_CAP_VERIFIED)

    warnings = [] if door != 'open' else [
        f'The open door leaves {tl:g} dB of isolation instead of {broadband:g} dB. Close it before you rely on the cut.']
    notes = [f'{field}: {setup[field]:g} is outside the usual {low:g} to {high:g}.'
             for field, (low, high) in NORMAL.items() if not low <= setup[field] <= high]
    if setup['enclosure_type'] is None:
        notes.append('enclosure_type is not stated: the high-pass is not checked against a port tuning.')
    if floor is not None and corner > HPF_HIGH_HZ:
        notes.append(f'The port floor of {floor:g} Hz puts the high-pass above the usual {HPF_HIGH_HZ:g} Hz.')
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'ok': True, 'refused': False,
        'verdict': 'warn' if warnings else 'pass',
        'inputs': {field: setup[field] for field in (*CHOICES, *LIMITS)},
        'broadband_tl_db': broadband, 'sub_bass_tl_db': sub, 'envelope_tl_db': tl,
        'sub_bass_effective_tl_db': sub_tl, 'distance_loss_db': loss,
        'predicted_property_line_spl_dba': predicted, 'max_safe_indoor_spl_db': safe_indoor,
        'required_ceiling_cut_db': cut, 'emitted_gain_db': emitted_gain_db(cut),
        'property_line_spl_after_cut_dba': predicted + cut,
        'sub_bass_property_line_worst_case_db': indoor + cut - sub_tl - loss,
        'sub_bass_tl_deficit_db': deficit, 'night_sub_hpf_hz': corner, 'port_hpf_floor_hz': floor,
        'night_sub_hpf_type': 'ButterworthHighpass', 'night_sub_hpf_order': 2,
        'compressor': compressor, 'limiter_db': setup['limiter_db'],
        'flags': flags, 'warnings': warnings, 'notes': notes,
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'config': config, 'yaml': text, 'safety_note': SAFETY_NOTE}


def refusal(error, preset=None):
    """The report of a refused request."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset if preset in PRESETS else None,
            'ok': False, 'refused': True, 'verdict': 'fail',
            'error': {'code': error.code, 'message': error.message}, 'safety_note': SAFETY_NOTE}


def list_presets():
    """Every preset with its description and whether it is refused."""
    found = []
    for name, (description, values) in PRESETS.items():
        try:
            _setup(None, values)
            refused = False
        except CurfewDynamicsError:
            refused = True
        found.append({'name': name, 'refused': refused, 'description': description})
    return found


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    inputs, comp = report['inputs'], report['compressor']
    floor = report['port_hpf_floor_hz']
    lines = [
        f"{report['preset'] or 'custom'}: {report['verdict']}",
        f"  Envelope               {inputs['wall_construction']}, door {inputs['garage_door_state']}: "
        f"{report['envelope_tl_db']:g} dB, sub-bass {report['sub_bass_effective_tl_db']:g} dB",
        f"  Distance loss          {report['distance_loss_db']:.1f} dB at "
        f"{inputs['distance_to_property_line_m']:g} m",
        f"  Property line          {report['predicted_property_line_spl_dba']:.1f} dBA, limit "
        f"{inputs['curfew_outdoor_limit_dba']:g} dBA",
        f"  Indoor peak            {inputs['uncontrolled_indoor_peak_spl_db']:.1f} dB, highest safe "
        f"{report['max_safe_indoor_spl_db']:.1f} dB",
        f"  Ceiling cut            {report['emitted_gain_db']:.2f} dB",
        f"  Sub-bass worst case    {report['sub_bass_property_line_worst_case_db']:.1f} dB unweighted at the property "
        'line, after the cut, before the high-pass',
        f"  Night sub high-pass    {report['night_sub_hpf_hz']:g} Hz, Butterworth order 2"
        + ('' if floor is None else f', port floor {floor:g} Hz'),
        '  Compressor             ' + (
            f"threshold {comp['threshold_db']:g} dBFS, ratio {comp['ratio']:g}, attack {comp['attack_ms']:g} ms, "
            f"release {comp['release_ms']:g} ms, makeup {comp['makeup_gain_db']:.1f} dB (not in the YAML)"
            if comp['engaged'] else 'not engaged'),
        f"  Limiter                {report['limiter_db']:g} dBFS",
        f"  Playback               {inputs['play_duration_min']:g} of at most 240 min",
        *(f'  FLAG: {flag}' for flag in report['flags']),
        *(f'  WARN: {text}' for text in report['warnings']),
        *(f'  Note: {text}' for text in report['notes']),
        f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings",
        report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.curfew_dynamics_engine', allow_abbrev=False,
        description='Curfew SPL budget, cut-only ceiling, night sub-bass high-pass and zero-makeup compressor settings. '
                    'Read-only.', epilog='Exit status: 0 analysed, 2 refused or unusable input.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    values = parser.add_argument_group('values, which replace those of the preset')
    for field, allowed in CHOICES.items():
        values.add_argument('--' + field.replace('_', '-'), metavar='NAME', help=', '.join(allowed))
    for field, (low, high, unit) in LIMITS.items():
        values.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=f'{low:g} to {high:g} {unit}')
    for field in UNSAFE_REQUESTS:
        values.add_argument('--' + field.replace('_', '-'), action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    options = vars(_parser().parse_args(argv))
    listing, as_json, emit, preset = (options.pop(name) for name in ('list_presets', 'json', 'emit_yaml', 'preset'))
    if listing:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if as_json else
              '\n'.join(f"{item['name']:<35} {item['description']}" for item in found))
        return 0
    try:
        report = analyze(preset, **{field: value for field, value in options.items() if value is not None})
    except CurfewDynamicsError as error:
        if as_json:
            print(json.dumps(refusal(error, preset), indent=2))
        else:
            print(f'error: {error.message}', file=sys.stderr)
        return 2
    if emit:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if as_json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 a refusal."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
