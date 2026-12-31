"""Garage door-open and door-closed profile switch, transmission-loss and neighbor-limit engine (stdlib only).

``evaluate(profile)`` takes a plain dict (see ``DEFAULTS``) and returns plain JSON data: the level at the property line,
the cut that brings it to the limit, and which profile should be active. ``camilladsp_config(report)`` and
``emit_yaml(report)`` turn that report into a linted, cut-only CamillaDSP configuration. A refused request raises
``DoorProfileError`` with a stable ``code``; the command then exits with 2.

Model, single-number and A-weighted:

* Facade, which includes the door: tau_door = 10^(-TL_door / 10), tau_wall = 10^(-30 / 10), and an opening has tau = 1.
  With f = door_open_fraction, door area Ad and facade area Af:
      tau_door_eff    = (1 - f) * tau_door + f
      tau_facade      = (Ad * tau_door_eff + (Af - Ad) * tau_wall) / Af
      tl_effective_db = -10 * log10(tau_facade)
* Property line: indoor_spl_dba - tl_effective_db - 20 * log10(max(property_line_m, 1 m) / 1 m). Nearer than 1 m the
  distance loss is 0 dB, never a gain.
* Trim: door_open_trim_db = min(0, neighbor_limit_dba - spl_property_line_dba), rounded towards more cut.
* Cabin bass: with the door closed 0 dB, otherwise -(3 + 3 * f) dB, the 3 to 6 dB of open_door_advisor. It is lost
  boundary support. It is reported and never compensated.

``door_open_fraction`` is authoritative: 0 is DOOR_CLOSED, 0.9 and above DOOR_OPEN, the rest DOOR_PARTIAL. A
``door_state`` that disagrees is refused. If only the state is given, the fraction is 0, 0.5 or 1.

Switching, in this order:

1. Closed door: STAY_CLOSED_PROFILE, at once.
2. Open for debounce_sec or longer: SWITCH_TO_PARTIAL_PROFILE or SWITCH_TO_OPEN_PROFILE, by the door state.
3. Shorter, but more than 6 dB above the limit: SWITCH_TO_OPEN_PROFILE, at once, for a partly open door too.
4. Otherwise HOLD_CLOSED_DEBOUNCING: the closed profile stays, with the trim that the closed door needs.

indoor_spl_dba is the level with the present master gain. The credit of a bass cut is not counted. Not modeled: octave
bands, dBC, gaps around the closed door, barriers, wind and reflections.

Read-only: no network, file writes, playback or sensor reads. The caller supplies the door state and its duration.
"""
import argparse
import json
import math
import sys

from garage_audio.acoustic_leakage_neighbor_engine import to_yaml
from garage_audio.dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
DOOR_STATES = {'DOOR_CLOSED': 0.0, 'DOOR_PARTIAL': 0.5, 'DOOR_OPEN': 1.0}   # with the default fraction
OPEN_FRACTION = 0.9
DOOR_TL_DB = {'insulated_steel_r16': 26.0, 'uninsulated_steel': 20.0, 'solid_wood': 22.0}
WALL_TL_DB = 30.0
CRITICAL_SPIKE_DB = 6.0
QUIET_HOURS_BASS_CUT_DB = -3.0
BASS_SHELF_HZ = 100.0
MAX_SHELF_Q = 0.7071
LONG_DEBOUNCE_SEC = 60.0
SAMPLE_RATE_HZ = 48000

HOLD, STAY = 'HOLD_CLOSED_DEBOUNCING', 'STAY_CLOSED_PROFILE'
TO_OPEN, TO_PARTIAL = 'SWITCH_TO_OPEN_PROFILE', 'SWITCH_TO_PARTIAL_PROFILE'
ACTIVE_PROFILE = {HOLD: 'closed', STAY: 'closed', TO_OPEN: 'open', TO_PARTIAL: 'partial'}

DEFAULTS = {
    'door_state': None, 'door_open_fraction': None, 'door_construction': 'insulated_steel_r16',
    'indoor_spl_dba': 80.0, 'property_line_m': 15.0, 'neighbor_limit_dba': 50.0, 'quiet_hours_active': False,
    'debounce_sec': 15.0, 'door_state_duration_sec': 0.0,
    'door_area_m2': 10.3944,                # two cars: 4.88 m x 2.13 m
    'facade_area_m2': 17.55,                # 6.5 m x 2.7 m, with the door
    'master_gain_db': 0.0, 'bass_shelf_gain_db': 0.0, 'bass_shelf_q': 0.7071, 'limiter_dbfs': -1.0,
    'allow_bass_boost_when_open': False, 'allow_ordinance_violation': False,
}
FLAGS = ('quiet_hours_active', 'allow_bass_boost_when_open', 'allow_ordinance_violation')
CHOICES = {'door_state': tuple(DOOR_STATES), 'door_construction': tuple(DOOR_TL_DB)}
# Lowest and highest value, and the code of the refusal. None is no limit.
RANGES = {
    'door_open_fraction': (0.0, 1.0, 'DOOR_OPEN_FRACTION_OUT_OF_RANGE'),
    'indoor_spl_dba': (30.0, 125.0, 'INDOOR_SPL_OUT_OF_RANGE'),
    'property_line_m': (0.0, None, 'PROPERTY_LINE_NOT_POSITIVE'),
    'neighbor_limit_dba': (25.0, 90.0, 'NEIGHBOR_LIMIT_OUT_OF_RANGE'),
    'debounce_sec': (0.0, None, 'DEBOUNCE_NEGATIVE'),
    'door_state_duration_sec': (0.0, None, 'DOOR_STATE_DURATION_NEGATIVE'),
    'door_area_m2': (0.5, 100.0, 'AREA_OUT_OF_RANGE'),
    'facade_area_m2': (0.5, 1000.0, 'AREA_OUT_OF_RANGE'),
    'master_gain_db': (-40.0, 0.0, 'GAIN_OUT_OF_RANGE'),
    'bass_shelf_gain_db': (-24.0, 0.0, 'GAIN_OUT_OF_RANGE'),
    'bass_shelf_q': (0.1, MAX_SHELF_Q, 'SHELF_Q_OUT_OF_RANGE'),
    'limiter_dbfs': (-12.0, -0.1, 'LIMITER_OUT_OF_RANGE'),
}
_OPEN_BOUND = ('property_line_m',)          # must be above the lowest value, not at it

DEFAULT_PRESET = 'closed_insulated_2car_daytime'
PRESETS = {
    'closed_insulated_2car_daytime': ('Insulated two-car door closed, daytime', {
        'door_open_fraction': 0.0, 'indoor_spl_dba': 85.0, 'neighbor_limit_dba': 55.0,
        'door_state_duration_sec': 3600.0}),
    'open_door_evening_neighbor_trim': ('Door fully open for two minutes in the evening', {
        'door_open_fraction': 1.0, 'door_state_duration_sec': 120.0}),
    'partial_door_quiet_hours_bass_cut': ('Door 30 % open for ventilation in quiet hours', {
        'door_open_fraction': 0.3, 'indoor_spl_dba': 78.0, 'neighbor_limit_dba': 45.0, 'quiet_hours_active': True,
        'door_state_duration_sec': 60.0}),
    'brief_door_crack_debouncing': ('Door cracked open four seconds ago', {
        'door_open_fraction': 0.15, 'indoor_spl_dba': 75.0, 'door_state_duration_sec': 4.0}),
    'unsafe_boost_open_door_bass': ('REFUSED: asks for a bass boost with the door open', {
        'door_open_fraction': 1.0, 'door_state_duration_sec': 120.0, 'bass_shelf_gain_db': 6.0,
        'allow_bass_boost_when_open': True}),
    'unsafe_ordinance_override': ('REFUSED: asks to ignore the neighbor limit', {
        'door_open_fraction': 1.0, 'indoor_spl_dba': 95.0, 'door_state_duration_sec': 120.0,
        'allow_ordinance_violation': True}),
}


class DoorProfileError(ValueError):
    """A refused request, with a stable code."""

    def __init__(self, code, message):
        super().__init__(f'{code}: {message}')
        self.code, self.message = code, message


def _tidy(value):
    return round(value, 4) + 0.0            # + 0.0 turns -0.0 into 0.0


def _number(name, value):
    low, high, code = RANGES[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DoorProfileError('NOT_A_NUMBER', f'{name} must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise DoorProfileError('NOT_FINITE', f'{name} must be finite')
    if name.endswith('gain_db') and value > 0:
        raise DoorProfileError('POSITIVE_GAIN_REFUSED', f'{name} must be 0 dB or a cut, not {value:+g} dB')
    if value < low or high is not None and value > high or name in _OPEN_BOUND and value == low:
        wanted = (f'above {low:g}' if name in _OPEN_BOUND else f'{low:g} or more' if high is None
                  else f'from {low:g} to {high:g}')
        raise DoorProfileError(code, f'{name} must be {wanted}, not {value:g}')
    return value


def validate(profile):
    """The profile with every default filled in, or DoorProfileError."""
    if not isinstance(profile, dict):
        raise DoorProfileError('INVALID_PROFILE', 'the profile must be a dict')
    unknown = [name for name in profile if name not in DEFAULTS]
    if unknown:
        raise DoorProfileError('UNKNOWN_FIELD', f'no such field: {ascii(unknown[0])[:80]}')
    values = {**DEFAULTS, **profile}
    for name in FLAGS:
        if not isinstance(values[name], bool):
            raise DoorProfileError('NOT_A_BOOLEAN', f'{name} must be true or false')
    if values['allow_bass_boost_when_open']:
        raise DoorProfileError('BASS_BOOST_WHEN_OPEN_REFUSED',
                               'bass lost through an open door is never boosted; there is no override')
    if values['allow_ordinance_violation']:
        raise DoorProfileError('ORDINANCE_VIOLATION_REFUSED', 'the neighbor limit has no override')
    for name, allowed in CHOICES.items():
        value = values[name]
        if name == 'door_state' and value is None:
            continue
        if not isinstance(value, str) or value not in allowed:
            raise DoorProfileError('UNKNOWN_' + name.upper(), f"{name} must be one of {', '.join(allowed)}")
    if values['door_open_fraction'] is None:
        values['door_open_fraction'] = DOOR_STATES[values['door_state'] or 'DOOR_CLOSED']
    for name in RANGES:
        values[name] = _number(name, values[name])
    if values['door_area_m2'] > values['facade_area_m2']:
        raise DoorProfileError('AREA_OUT_OF_RANGE', 'facade_area_m2 includes the door and cannot be smaller')
    state = door_state(values['door_open_fraction'])
    if values['door_state'] not in (None, state):
        raise DoorProfileError('DOOR_STATE_MISMATCH', f"door_state {values['door_state']} disagrees with "
                               f"door_open_fraction {values['door_open_fraction']:g}, which is {state}")
    values['door_state'] = state
    return values


# ---- model ---------------------------------------------------------------------------------------
def door_state(fraction):
    return 'DOOR_CLOSED' if fraction == 0 else 'DOOR_OPEN' if fraction >= OPEN_FRACTION else 'DOOR_PARTIAL'


def effective_tl_db(fraction, door_tl_db, door_area_m2=DEFAULTS['door_area_m2'],
                    facade_area_m2=DEFAULTS['facade_area_m2'], wall_tl_db=WALL_TL_DB):
    """Area-weighted transmission loss of the facade with the door open by ``fraction``."""
    door = (1 - fraction) * 10 ** (-door_tl_db / 10) + fraction
    wall = 10 ** (-wall_tl_db / 10)
    # abs: a door that is the whole facade gives -0.0 when it is open.
    return abs(10 * math.log10((door_area_m2 * door + (facade_area_m2 - door_area_m2) * wall) / facade_area_m2))


def propagation_loss_db(distance_m):
    return 20 * math.log10(max(distance_m, 1.0))


def neighbor_trim_db(limit_dba, level_dba):
    """The cut, 0 dB or less, that brings the level to the limit."""
    # The inner round keeps float noise from adding a step to the floor.
    return min(0.0, math.floor(round((limit_dba - level_dba) * 1e4, 3)) / 1e4)


def cabin_bass_loss_db(fraction):
    return -(3 + 3 * fraction) if fraction > 0 else 0.0


def switch_decision(state, duration_sec, debounce_sec, level_dba, limit_dba):
    """(decision, reason) for a door that has been in ``state`` for ``duration_sec``."""
    if state == 'DOOR_CLOSED':
        return STAY, 'door_closed'
    if duration_sec >= debounce_sec:
        return (TO_OPEN if state == 'DOOR_OPEN' else TO_PARTIAL), 'debounce_elapsed'
    if level_dba > limit_dba + CRITICAL_SPIKE_DB:
        return TO_OPEN, 'critical_spike'
    return HOLD, 'debouncing'


def evaluate(profile, preset=None):
    """The levels, the cuts and the switch decision for a profile, as plain JSON data."""
    values = validate(profile)
    fraction, limit = values['door_open_fraction'], values['neighbor_limit_dba']
    distance_loss = propagation_loss_db(values['property_line_m'])

    def outside(opened):
        loss = effective_tl_db(opened, DOOR_TL_DB[values['door_construction']], values['door_area_m2'],
                               values['facade_area_m2'])
        return loss, _tidy(values['indoor_spl_dba'] - loss - distance_loss)

    (closed_tl, closed_level), (tl, level) = outside(0.0), outside(fraction)
    decision, reason = switch_decision(values['door_state'], values['door_state_duration_sec'],
                                       values['debounce_sec'], level, limit)
    trim = neighbor_trim_db(limit, level)
    applied = neighbor_trim_db(limit, closed_level) if decision == HOLD else trim
    quiet_cut = (QUIET_HOURS_BASS_CUT_DB if values['quiet_hours_active'] and decision in (TO_OPEN, TO_PARTIAL)
                 else 0.0)
    bass_loss = cabin_bass_loss_db(fraction)
    warnings = []

    def warn(code, message):
        warnings.append({'code': code, 'message': message})

    if bass_loss < 0:
        warn('CABIN_BASS_LOSS_DO_NOT_BOOST', f'The open door costs about {-bass_loss:.1f} dB of bass inside. Do not boost '
             'bass or raise the volume to get it back.')
    if trim < 0 and applied == trim:
        warn('NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED', f'The property line would be {-trim:.1f} dB above the limit; the '
             'profile cuts that much.')
    elif applied > trim:
        warn('NEIGHBOR_LIMIT_EXCEEDED_WHILE_DEBOUNCING', f'The property line is {applied - trim:.1f} dB above the limit '
             'until the debounce ends or the door closes.')
    if reason == 'critical_spike':
        warn('CRITICAL_SPIKE_DEBOUNCE_BYPASSED', f'More than {CRITICAL_SPIKE_DB:g} dB above the limit: switched without '
             'waiting for the debounce.')
    if quiet_cut < 0:
        warn('QUIET_HOURS_BASS_CUT', f'Quiet hours with the door open: {quiet_cut:g} dB low shelf at '
             f'{BASS_SHELF_HZ:g} Hz.')
    if values['debounce_sec'] > LONG_DEBOUNCE_SEC:
        warn('LONG_DEBOUNCE', f'A debounce above {LONG_DEBOUNCE_SEC:g} s lets a level above the limit last that long.')
    return {
        'schema_version': SCHEMA_VERSION, 'preset': preset,
        **{name: values[name] for name in (
            'door_state', 'door_open_fraction', 'door_construction', 'indoor_spl_dba', 'property_line_m',
            'neighbor_limit_dba', 'quiet_hours_active', 'debounce_sec', 'door_state_duration_sec', 'door_area_m2',
            'facade_area_m2')},
        'tl_closed_db': _tidy(closed_tl), 'tl_effective_db': _tidy(tl), 'tl_drop_db': _tidy(closed_tl - tl),
        'propagation_loss_db': _tidy(distance_loss), 'spl_property_line_dba': level,
        'door_open_trim_db': _tidy(trim), 'cabin_bass_loss_db': _tidy(bass_loss),
        'switch_decision': decision, 'switch_reason': reason, 'active_profile': ACTIVE_PROFILE[decision],
        'applied_trim_db': _tidy(applied), 'spl_property_line_after_trim_dba': _tidy(level + applied),
        'quiet_hours_bass_cut_db': quiet_cut,
        'dsp': {'master_gain_db': _tidy(values['master_gain_db'] + applied),
                'bass_shelf_hz': BASS_SHELF_HZ,
                'bass_shelf_gain_db': _tidy(values['bass_shelf_gain_db'] + quiet_cut),
                'bass_shelf_q': values['bass_shelf_q'], 'limiter_dbfs': values['limiter_dbfs']},
        'warnings': warnings,
    }


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(report):
    """The CamillaDSP configuration of the active profile. It passes the linter without a warning, or this raises."""
    dsp = report['dsp']
    filters = {'door_profile_trim': {'type': 'Gain', 'parameters': {'gain': dsp['master_gain_db'], 'scale': 'dB'}}}
    if dsp['bass_shelf_gain_db'] != 0:
        filters['bass_shelf_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': dsp['bass_shelf_hz'], 'q': dsp['bass_shelf_q'],
            'gain': dsp['bass_shelf_gain_db']}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': dsp['limiter_dbfs'], 'soft_clip': True}}
    config = {'devices': {
        'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}
    # Checked here as well as by the linter, which has no limit for the Q or the limiter floor.
    for name in ('master_gain_db', 'bass_shelf_gain_db'):
        if not dsp[name] <= 0:
            raise DoorProfileError('POSITIVE_GAIN_REFUSED', f'{name} must be 0 dB or a cut')
    _number('bass_shelf_q', dsp['bass_shelf_q'])
    _number('limiter_dbfs', dsp['limiter_dbfs'])
    lint = lint_dsp_config(config)
    if lint['violations'] or lint['warnings']:
        raise DoorProfileError('UNSAFE_CONFIG', ascii([*lint['violations'], *lint['warnings']][0])[:300])
    return config


def emit_yaml(report):
    """The configuration of the active profile as YAML."""
    return '\n'.join([
        '# Cut-only garage door profile by garage_audio.garage_door_profile_engine.',
        f"# Decision: {report['switch_decision']}, active profile: {report['active_profile']}.",
        '# Replace the device placeholders. Start with the volume down.',
        '---', to_yaml(camilladsp_config(report)), ''])


# ---- command line --------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset."""
    if name not in PRESETS:
        raise DoorProfileError('UNKNOWN_PRESET', f"preset must be one of {', '.join(PRESETS)}")
    return dict(PRESETS[name][1])


def render(report):
    dsp = report['dsp']
    rows = [
        ('Preset', report['preset']),
        ('Door', f"{report['door_state']}, {report['door_open_fraction'] * 100:g} % open, "
                 f"for {report['door_state_duration_sec']:g} s"),
        ('Transmission loss', f"{report['tl_effective_db']:.1f} dB (closed {report['tl_closed_db']:.1f} dB)"),
        ('Property line', f"{report['spl_property_line_dba']:.1f} dBA, limit {report['neighbor_limit_dba']:g} dBA"),
        ('Decision', f"{report['switch_decision']} ({report['switch_reason']})"),
        ('Trim', f"{report['applied_trim_db']:.1f} dB, then {report['spl_property_line_after_trim_dba']:.1f} dBA"),
        ('Bass shelf', f"{dsp['bass_shelf_gain_db']:.1f} dB at {dsp['bass_shelf_hz']:g} Hz"),
        ('Cabin bass', f"{report['cabin_bass_loss_db']:.1f} dB"),
    ]
    return '\n'.join([f'{name + ":":<19}{value}' for name, value in rows]
                     + [f"WARNING {item['code']}: {item['message']}" for item in report['warnings']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise DoorProfileError('INVALID_ARGUMENT', message)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.garage_door_profile_engine', allow_abbrev=False,
                     description='Garage door profile switch with a neighbor limit. Read-only; nothing is applied.',
                     epilog='Exit codes: 0 evaluated, with or without warnings; 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET, help=f'default {DEFAULT_PRESET}')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print one JSON object')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    output.add_argument('--list-presets', action='store_true', help='list the presets')
    values = parser.add_argument_group('values that replace those of the preset')
    for name in DEFAULTS:
        option = '--' + name.replace('_', '-')
        if name in FLAGS:
            values.add_argument(option, action='store_true', default=None,
                                help='always refused' if name.startswith('allow_') else None)
        elif name in CHOICES:
            values.add_argument(option, metavar='NAME', help=', '.join(CHOICES[name]))
        else:
            values.add_argument(option, metavar='NUMBER', type=float)
    return parser


def _profile(options):
    profile = get_preset(options['preset'])
    given = {name: options[name] for name in DEFAULTS if options[name] is not None}
    if 'door_state' in given:               # the fraction of the preset belongs to the old state
        profile.pop('door_open_fraction', None)
    return {**profile, **given}


def main(argv=None):
    """Print a report, a configuration or the presets. 0 is evaluated, 2 refused or invalid."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        options = vars(_parser().parse_args(argv))
        if options['list_presets']:
            print('\n'.join(f'{name:<35}{text}' for name, (text, _) in PRESETS.items()))
            return 0
        report = evaluate(_profile(options), options['preset'])
        text = emit_yaml(report).rstrip('\n')   # lints, so no report is printed for an unsafe result
        if options['json']:
            text = json.dumps(report, indent=2, allow_nan=False)
        elif not options['emit_yaml']:
            text = render(report)
        print(text)
        return 0
    except DoorProfileError as error:
        if '--json' in argv:
            print(json.dumps({'error': {'code': error.code, 'message': error.message}, 'exit_code': 2}, indent=2))
        print(f'error: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
