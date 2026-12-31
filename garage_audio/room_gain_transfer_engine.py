"""Pressure-vessel room gain of a garage, and what it does to a sealed or a ported subwoofer (stdlib only).

``analyze(values)`` gives the report, ``dsp_config(values)`` a linted cut-only CamillaDSP configuration and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in DEFAULTS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``RoomGainError``; nothing is clamped into range.

* c = 331.3 sqrt(1 + T / 273.15) and f_pressure = c / (2 x longest dimension).
* Room gain below f_pressure: slope x log2(f_pressure / f), at most +12 dB. The slope of the closed room depends on the
  walls (9, 6 or 3 dB/oct), a cracked door leaves 30 % of it and an open door nothing.
* Sealed: 2nd-order Butterworth high-pass at sub_f3_hz (12 dB/oct).
* Ported: 4th-order Butterworth high-pass at sub_f3_hz (24 dB/oct), plus the 2nd-order Butterworth subsonic high-pass.
  This is a smooth stand-in for a maximally flat vented alignment, not a simulation of the driver and the port. A real
  F3 stated for the box WITHOUT its subsonic filter is the right input.
* A sealed box has no subsonic high-pass by default. One that is asked for is in the curve as well as in the YAML.
* in-room = anechoic + room gain. If that exceeds 0 dB by 2 dB or more from 20 to 80 Hz, a low shelf cuts it.
  The curves and metrics are those before that cut. Bass that is missing, such as with the door open, is never boosted.

Standard library and this package only. Read-only: nothing is played, written or applied.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
SUB_CHANNELS = (0, 1)

CLOSED_SLOPE_DB_PER_OCT = {'concrete_cmu_stiff': 9.0, 'insulated_stud_drywall': 6.0, 'thin_metal_barn': 3.0}
DOOR_SHARE = {'closed': 1.0, 'cracked': 0.3, 'open': 0.0}
ENCLOSURES = ('sealed', 'ported')
CHOICES = {'wall_rigidity': tuple(CLOSED_SLOPE_DB_PER_OCT), 'garage_door_state': tuple(DOOR_SHARE),
           'enclosure_type': ENCLOSURES}

MAX_ROOM_GAIN_DB = 12.0
BOOM_THRESHOLD_DB = 2.0
MAX_SHELF_CUT_DB = -12.0
MAX_Q = 0.7071                              # sqrt(0.5) rounded down, so that no filter ever peaks
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
F3_LEVEL_DB = -3.0
GRID_HZ = tuple(range(15, 121))
BOOM_BAND_HZ = (20, 80)

# name: (lowest, highest, unit)
LIMITS = {
    'length_m': (2.5, 25.0, 'm'),
    'width_m': (2.5, 20.0, 'm'),
    'height_m': (2.0, 8.0, 'm'),
    'temperature_c': (-10.0, 45.0, 'C'),
    'sub_f3_hz': (18.0, 90.0, 'Hz'),
    'fb_hz': (18.0, 70.0, 'Hz'),
    'subsonic_hpf_hz': (10.0, 90.0, 'Hz'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
}
OPTIONAL = ('fb_hz', 'subsonic_hpf_hz')
# Each of these asks for something that can destroy a driver. True is always refused.
UNSAFE_FLAGS = {
    'allow_open_door_bass_boost': 'bass lost through the open door cannot be boosted back: every 3 dB doubles the '
                                  'amplifier power, and the driver overheats or bottoms out',
    'allow_positive_eq_boost': 'room-gain correction is cut-only: no filter may have a gain above 0 dB',
}
DEFAULTS = {
    'length_m': 4.8, 'width_m': 3.0, 'height_m': 2.4, 'temperature_c': 20.0,
    'wall_rigidity': 'concrete_cmu_stiff', 'garage_door_state': 'closed',
    'enclosure_type': 'sealed', 'sub_f3_hz': 34.0, 'fb_hz': None, 'subsonic_hpf_hz': None, 'limiter_db': -1.0,
    **dict.fromkeys(UNSAFE_FLAGS, False),
}
PORTED_28 = {'length_m': 3.6, 'enclosure_type': 'ported', 'sub_f3_hz': 28.0, 'fb_hz': 28.0}
PRESETS = {
    'closed_cmu_sealed_12in_deep_coupling': ('Sealed 12 inch in a closed single garage with block walls', {}),
    'closed_cmu_ported_28hz_cabin_boom_trimmed': (
        'Ported box tuned to 28 Hz in a small closed block-wall bay, boom cut', PORTED_28),
    'open_door_driveway_vented_no_boost': (
        'The sealed 12 inch with the door rolled up: less bass, no boost', {'garage_door_state': 'open'}),
    'insulated_stud_cracked_door_mild_gain': ('Sealed sub, stud walls and a door left ajar', {
        'length_m': 5.0, 'width_m': 4.8, 'height_m': 2.7, 'wall_rigidity': 'insulated_stud_drywall',
        'garage_door_state': 'cracked', 'sub_f3_hz': 30.0}),
    'unsafe_open_door_bass_boost': ('Refused: boost to replace the bass lost through the door', {
        'garage_door_state': 'open', 'allow_open_door_bass_boost': True}),
    'unsafe_positive_cabin_eq': ('Refused: positive EQ gain', {'allow_positive_eq_boost': True}),
    'unsafe_ported_subsonic_below_floor': ('Refused: 20 Hz subsonic high-pass on a box tuned to 40 Hz', {
        **PORTED_28, 'sub_f3_hz': 40.0, 'fb_hz': 40.0, 'subsonic_hpf_hz': 20.0}),
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))
OPEN_DOOR_ADVICE = ('The door is open, so there is no room gain: accept the reduced 30 Hz extension, or close the door. '
                    'Do not boost the bass.')
SAFETY_NOTE = ('Calculated from entered values: measure at low level before playing loud. '
               'Nothing was played or changed.')


class RoomGainError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass that still protects a cone that the port no longer loads."""
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * fb_hz)


def _number(name, value):
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise RoomGainError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}')
    return float(value) + 0.0               # no -0.0


def validate(values=None):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise RoomGainError('values: must be a dict')
    unknown = [name for name in values if name not in DEFAULTS]
    if unknown:
        raise RoomGainError(f'unknown input: {unknown[0]!r}')
    result = {**DEFAULTS, **values}
    for name, reason in UNSAFE_FLAGS.items():
        if type(result[name]) is not bool:
            raise RoomGainError(f'{name}: must be true or false')
        if result[name]:
            raise RoomGainError(f'{name}: {reason}', 'unsafe_request')
    for name, allowed in CHOICES.items():
        if type(result[name]) is not str or result[name] not in allowed:
            raise RoomGainError(f"{name}: must be one of {', '.join(allowed)}")
    for name in LIMITS:
        if result[name] is not None or name not in OPTIONAL:
            result[name] = _number(name, result[name])
    if result['enclosure_type'] == 'sealed':
        if result['fb_hz'] is not None:
            raise RoomGainError('fb_hz: a sealed box has no port tuning')
        return result
    if result['fb_hz'] is None:
        raise RoomGainError('fb_hz: required for a ported box, whose subsonic high-pass depends on it',
                            'missing_port_tuning')
    floor = subsonic_floor_hz(result['fb_hz'])
    if result['subsonic_hpf_hz'] is None:
        result['subsonic_hpf_hz'] = floor
    elif result['subsonic_hpf_hz'] < floor:
        raise RoomGainError(f"subsonic_hpf_hz: {result['subsonic_hpf_hz']:g} Hz is below the floor of {floor:g} Hz, "
                            'max(18 Hz, 0.75 x Fb): below its tuning a ported driver is unloaded', 'unsafe_subsonic_hpf')
    return result


def preset_values(name):
    """The complete inputs of a preset, also of the unsafe ones."""
    if type(name) is not str or name not in PRESETS:
        raise RoomGainError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {**DEFAULTS, **PRESETS[name][1]}


# ---- acoustics -----------------------------------------------------------------------------------
def speed_of_sound(temperature_c):
    return 331.3 * math.sqrt(1.0 + temperature_c / 273.15)


def pressure_frequency_hz(length_m, width_m, height_m, temperature_c=20.0):
    """The first axial mode. Below it the room has no modes left and is pressurised as a whole."""
    return speed_of_sound(temperature_c) / (2.0 * max(length_m, width_m, height_m))


def room_gain_slope(wall_rigidity, garage_door_state):
    """dB per octave below the pressure frequency."""
    return CLOSED_SLOPE_DB_PER_OCT[wall_rigidity] * DOOR_SHARE[garage_door_state]


def room_gain_db(freq_hz, f_pressure_hz, slope_db_per_oct):
    if freq_hz >= f_pressure_hz:
        return 0.0
    return min(MAX_ROOM_GAIN_DB, slope_db_per_oct * math.log2(f_pressure_hz / freq_hz))


def butterworth_highpass_db(freq_hz, corner_hz, order):
    power = (freq_hz / corner_hz) ** (2 * order)
    return 10.0 * math.log10(power / (1.0 + power))


def anechoic_db(freq_hz, enclosure_type, sub_f3_hz, subsonic_hpf_hz=None):
    """The subwoofer without a room, relative to its passband."""
    level = butterworth_highpass_db(freq_hz, sub_f3_hz, 4 if enclosure_type == 'ported' else 2)
    if subsonic_hpf_hz is not None:
        level += butterworth_highpass_db(freq_hz, subsonic_hpf_hz, 2)
    return level


def _curves(inputs, f_pressure, slope):
    curves = []
    for freq in GRID_HZ:
        dry = anechoic_db(freq, inputs['enclosure_type'], inputs['sub_f3_hz'], inputs['subsonic_hpf_hz'])
        gain = room_gain_db(freq, f_pressure, slope)
        curves.append({'freq_hz': freq, 'anechoic_db': dry, 'room_gain_db': gain, 'in_room_db': dry + gain})
    return curves


def _f3(curves, key):
    return next((point['freq_hz'] for point in curves if point[key] >= F3_LEVEL_DB), None)


def _metrics(inputs, curves, f_pressure):
    closed, opened = (room_gain_db(30.0, f_pressure, room_gain_slope(inputs['wall_rigidity'], door))
                      for door in ('closed', 'open'))
    low, high = BOOM_BAND_HZ
    peak = max(point['in_room_db'] for point in curves if low <= point['freq_hz'] <= high)
    return {'anechoic_f3_hz': _f3(curves, 'anechoic_db'), 'in_room_f3_hz': _f3(curves, 'in_room_db'),
            'closed_vs_open_delta_30hz_db': closed - opened, 'excess_cabin_boom_db': max(0.0, peak)}


def boom_shelf(excess_cabin_boom_db, f_pressure_hz):
    """The cut-only low shelf, or None if the boom is below 2 dB."""
    if excess_cabin_boom_db < BOOM_THRESHOLD_DB:
        return None
    return {'type': 'Lowshelf', 'freq_hz': f_pressure_hz, 'gain_db': max(MAX_SHELF_CUT_DB, -excess_cabin_boom_db),
            'q': MAX_Q}


# ---- configuration -------------------------------------------------------------------------------
def _tidy(value, digits=6):
    if type(value) is float:
        return round(value, digits) + 0.0
    if type(value) is dict:
        return {key: _tidy(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item, digits) for item in value]
    return value


def _build(inputs, shelf):
    filters = {}
    if inputs['subsonic_hpf_hz'] is not None:
        # Rounded up, never to a value below the floor.
        corner = max(round(inputs['subsonic_hpf_hz'], 6), math.ceil(inputs['subsonic_hpf_hz'] * 1e6) / 1e6)
        filters['subsonic_highpass'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': corner, 'q': MAX_Q}}
    if shelf:
        filters['cabin_boom_trim'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': shelf['freq_hz'], 'q': shelf['q'], 'gain': shelf['gain_db']}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_db']}}
    return _tidy({
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 2, 'format': 'F32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(SUB_CHANNELS), 'names': list(filters)}]})


def lint_config(config, inputs):
    """The report of the DSP linter, with the port tuning of this subwoofer."""
    ported = inputs['enclosure_type'] == 'ported'
    return lint_dsp_config(config, ported_sub_channels=list(SUB_CHANNELS) if ported else None,
                           port_tuning_hz=inputs['fb_hz'] if ported else None)


def _evaluate(values):
    inputs = validate(values)
    ported, door = inputs['enclosure_type'] == 'ported', inputs['garage_door_state']
    f_pressure = pressure_frequency_hz(inputs['length_m'], inputs['width_m'], inputs['height_m'],
                                       inputs['temperature_c'])
    slope = room_gain_slope(inputs['wall_rigidity'], door)
    curves = _curves(inputs, f_pressure, slope)
    metrics = _metrics(inputs, curves, f_pressure)
    shelf = boom_shelf(metrics['excess_cabin_boom_db'], f_pressure)
    config = _build(inputs, shelf)
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise RoomGainError('configuration: refused by the DSP linter: '
                            + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    dry_f3, room_f3 = metrics['anechoic_f3_hz'], metrics['in_room_f3_hz']
    deeper = room_f3 is not None and (dry_f3 is None or room_f3 < dry_f3)
    flags = [name for name, found in (
        ('SEALED_CABIN_COUPLING_OPTIMAL', not ported and door == 'closed' and deeper and shelf is None),
        ('CLOSED_DOOR_CABIN_BOOM_TRIMMED', shelf is not None),
        ('OPEN_DOOR_PRESSURE_VENTED_INFO', door == 'open'),
        ('SHELF_Q_BOUND_VERIFIED', shelf is not None and shelf['q'] <= MAX_Q),
        ('PORTED_SUBSONIC_HPF_VERIFIED', ported),               # validate() and the linter refused everything else
        ('CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED', True),
    ) if found]
    report = {
        'schema_version': SCHEMA_VERSION, 'verdict': 'pass', 'refused': False, 'applied': False,
        'live_sound_changed': False,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        'speed_of_sound_mps': speed_of_sound(inputs['temperature_c']), 'f_pressure_hz': f_pressure,
        'room_gain_db_per_oct': slope, 'metrics': metrics, 'shelf': shelf,
        'subsonic_hpf_hz': inputs['subsonic_hpf_hz'], 'limiter_db': inputs['limiter_db'], 'flags': flags,
        'advice': [OPEN_DOOR_ADVICE] if door == 'open' else [],
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'curves': curves, 'safety_note': SAFETY_NOTE}
    return _tidy(report), config


def analyze(values=None):
    """The report for one room and subwoofer, as plain JSON types."""
    return _evaluate(values)[0]


def dsp_config(values=None):
    """The CamillaDSP configuration as a dict. Both channels are subwoofer outputs."""
    return _evaluate(values)[1]


def _scalar(value):
    if type(value) is int:
        return str(value)
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and value and all(c.isascii() and (c.isalnum() or c == '_') for c in value):
        return value
    raise RoomGainError('yaml: unsupported value', 'internal')


def _yaml(value, indent):
    pad, lines = ' ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) is dict or type(item) is list and item and type(item[0]) is dict:
                lines += [f'{pad}{key}:', *_yaml(item, indent + 2)]
            elif type(item) is list:
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            block = _yaml(item, indent + 2)
            lines += [f'{pad}- {block[0].lstrip()}', *block[1:]]
    return lines


def render_yaml(config):
    """A configuration of ``dsp_config`` as YAML text."""
    return '\n'.join(_yaml(config, 0)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    inputs, metrics, shelf = report['inputs'], report['metrics'], report['shelf']

    def hertz(value):
        return 'none' if value is None else f'{value:g} Hz'
    box = inputs['enclosure_type'] + (f", Fb {inputs['fb_hz']:g} Hz" if inputs['fb_hz'] is not None else '')
    trim = f"{shelf['gain_db']:.2f} dB low shelf at {shelf['freq_hz']:.1f} Hz, Q {shelf['q']:g}" if shelf else 'none'
    return '\n'.join([
        f"{title}: {report['verdict']}",
        f"  Room       {inputs['length_m']:g} x {inputs['width_m']:g} x {inputs['height_m']:g} m, "
        f"{inputs['wall_rigidity']}, door {inputs['garage_door_state']}",
        f"  Room gain  {report['room_gain_db_per_oct']:g} dB/oct below {report['f_pressure_hz']:.2f} Hz "
        f"(c {report['speed_of_sound_mps']:.1f} m/s)",
        f"  Subwoofer  {box}, F3 {inputs['sub_f3_hz']:g} Hz",
        f"  -3 dB from {hertz(metrics['anechoic_f3_hz'])} anechoic, {hertz(metrics['in_room_f3_hz'])} in the room",
        f"  Door       closed gives {metrics['closed_vs_open_delta_30hz_db']:.2f} dB more than open at 30 Hz",
        f"  Boom       {metrics['excess_cabin_boom_db']:.2f} dB, trim {trim}",
        f"  Protection subsonic high-pass {hertz(report['subsonic_hpf_hz'])}, limiter {report['limiter_db']:g} dBFS",
        f"  DSP linter {report['lint']['verdict']}",
        '  Flags      ' + ', '.join(report['flags']),
        *('  Advice     ' + text for text in report['advice'])])


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.room_gain_transfer_engine', allow_abbrev=False,
                                     description='Garage room gain and subwoofer extension. Read-only. '
                                                 'Without a preset or an input, all safe presets are evaluated.')
    parser.add_argument('--preset', help='start from this preset; inputs given as well replace its values')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true')
    for name, allowed in CHOICES.items():
        parser.add_argument('--' + name.replace('_', '-'), help=', '.join(allowed))
    for name, (low, high, unit) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=unit.upper(),
                            help=f'{low:g} to {high:g}')
    for name in UNSAFE_FLAGS:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None, help='always refused')
    return parser


def _run(args):
    if args.list_presets:
        if args.json:
            print(json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2))
        else:
            print('\n'.join(f'{name:<43}{item[0]}' for name, item in PRESETS.items()))
        return
    given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    if args.preset is None and not given:
        if args.emit_yaml:
            raise RoomGainError('--emit-yaml: needs a --preset or inputs, because it prints one configuration')
        reports = {name: analyze(preset_values(name)) for name in SAFE_PRESETS}
        if args.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': reports}, indent=2, allow_nan=False))
        else:
            print('\n\n'.join(format_report(report, name) for name, report in reports.items()))
            print('\n' + SAFETY_NOTE)
        return
    values = dict(DEFAULTS) if args.preset is None else preset_values(args.preset)
    if given.get('enclosure_type') == 'sealed':                 # the port of the preset is gone too
        values.update(fb_hz=None, subsonic_hpf_hz=None)
    report, config = _evaluate({**values, **given})
    if args.emit_yaml:
        sys.stdout.write(render_yaml(config))
    elif args.json:
        print(json.dumps({'preset': args.preset, 'overrides': given, **report}, indent=2, allow_nan=False))
    else:
        print(format_report(report, (args.preset or 'custom') + (' (changed)' if args.preset and given else '')))
        print(SAFETY_NOTE)


def main(argv=None):
    """0 is safe, 2 refused or invalid."""
    args = _parser().parse_args(argv)
    try:
        _run(args)
    except RoomGainError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
