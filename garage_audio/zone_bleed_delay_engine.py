"""Garage and driveway zones in step: Haas precedence delay, acoustic bleed margin and cut-only trim of the fill.

``analyze(values)`` gives the report, ``dsp_config(values)`` a checked cut-only CamillaDSP configuration and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in DEFAULTS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``ZoneBleedError``.

* c = 331.3 sqrt(1 + T / 273.15). The sound of the garage mains needs tof = distance / c to reach the secondary fill.
* The fill waits for that time plus a Haas offset, so that the mains are heard first and keep the image. The mains are
  never delayed. The delay stops at 20 ms; what is missing is reported as ``residual_delay_gap_ms``.
* With the door open or partially open, the fill has to stay 3 dB below the mains at the boundary between the zones. A
  louder fill is cut by up to 18 dB. Nothing is ever boosted.
* Without a delay, both arrivals cancel first at 1000 / (2 tof) Hz, with tof in ms.

Both zones have to play from the same clock with the same latency. Standard library and this package only. Read-only:
nothing is played, written or applied.
"""
import argparse
import json
import sys

from .biamp_crossover_alignment_engine import render_yaml, speed_of_sound
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
DOORWAY_STATES = ('open', 'partially_open', 'closed')
ENCLOSURES = ('sealed', 'ported')
PRIMARY_CHANNELS, SECONDARY_CHANNELS = (0, 1), (2, 3)
SAMPLE_RATE_HZ = 48000

MAX_DELAY_MS = 20.0
BLEED_MARGIN_DB = 3.0
MIN_TRIM_DB = -18.0
MIN_COMB_TOF_MS = 0.1
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
BUTTERWORTH_Q = 0.7071                      # sqrt(0.5) rounded down, so that the high-pass never peaks

# name: (lowest, highest, unit). A distance of 0 is refused too.
LIMITS = {
    'distance_between_zones_m': (0.0, 100.0, 'm'),
    'temperature_c': (-10.0, 45.0, 'C'),
    'haas_precedence_offset_ms': (0.0, 15.0, 'ms'),
    'primary_zone_spl_at_boundary_db': (50.0, 110.0, 'dB'),
    'secondary_zone_spl_at_boundary_db': (50.0, 110.0, 'dB'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (15.0, 150.0, 'Hz'),
    'subsonic_hpf_hz': (MIN_SUBSONIC_HPF_HZ, 200.0, 'Hz'),
}
# Values outside of these are accepted with a note.
USUAL = {'distance_between_zones_m': (0.5, 25.0), 'haas_precedence_offset_ms': (0.0, 8.0)}
OPTIONAL = ('fb_hz', 'subsonic_hpf_hz')
# True is always refused.
UNSAFE_FLAGS = {
    'allow_negative_delay': 'a delay cannot be negative: the fill waits for the mains, never the other way round',
    'allow_delay_above_20ms': 'the delay cap of 20 ms cannot be raised: separate the zones or lower the fill',
    'allow_positive_zone_boost': 'zone levels are cut-only: lower the louder zone, never boost the quieter one',
}
DEFAULTS = {
    'distance_between_zones_m': 4.0, 'temperature_c': 20.0, 'haas_precedence_offset_ms': 2.0,
    'primary_zone_spl_at_boundary_db': 88.0, 'secondary_zone_spl_at_boundary_db': 84.0,
    'doorway_state': 'open', 'limiter_db': -1.0,
    'enclosure_type': 'sealed', 'fb_hz': None, 'subsonic_hpf_hz': None,
    **dict.fromkeys(UNSAFE_FLAGS, False),
}
DEFAULT_PRESET = 'two_bay_workshop_fill_4m_aligned'
PRESETS = {
    'two_bay_workshop_fill_4m_aligned': ('Second bay 4 m from the mains, fill already 4 dB lower', {}),
    'open_driveway_fill_5_5m_trimmed': ('Driveway fill at 5.5 m, too loud at the open door', {
        'distance_between_zones_m': 5.5, 'primary_zone_spl_at_boundary_db': 84.0,
        'secondary_zone_spl_at_boundary_db': 86.0}),
    'far_patio_10m_20ms_cap_warn': ('Patio at 10 m, further than 20 ms can align', {
        'distance_between_zones_m': 10.0, 'primary_zone_spl_at_boundary_db': 78.0,
        'secondary_zone_spl_at_boundary_db': 74.0}),
    'closed_door_ported_shop_isolated': ('Ported boxes with the door between the zones closed', {
        'distance_between_zones_m': 5.0, 'primary_zone_spl_at_boundary_db': 70.0,
        'secondary_zone_spl_at_boundary_db': 78.0, 'doorway_state': 'closed',
        'enclosure_type': 'ported', 'fb_hz': 45.0, 'subsonic_hpf_hz': 35.0}),
    'unsafe_negative_zone_delay': ('Refused: fill ahead of the mains', {'allow_negative_delay': True}),
    'unsafe_exceed_20ms_delay_cap': ('Refused: patio at 10 m with the full delay', {
        'distance_between_zones_m': 10.0, 'allow_delay_above_20ms': True}),
    'unsafe_positive_zone_boost': ('Refused: fill boosted over the mains', {'allow_positive_zone_boost': True}),
}
SAFETY_NOTE = ('Calculated from entered values: measure at low level before playing loud. '
               'Nothing was played or changed.')


class ZoneBleedError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def subsonic_floor_hz(fb_hz=None):
    """The lowest high-pass: 18 Hz, or 0.75 x Fb if that is higher."""
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * (fb_hz or 0.0))


def _number(name, value):
    low, high, unit = LIMITS[name]
    above_zero = name == 'distance_between_zones_m'
    if type(value) not in (int, float) or not low <= value <= high or above_zero and value == 0:    # NaN fails too
        bounds = f'above 0 and at most {high:g}' if above_zero else f'from {low:g} to {high:g}'
        raise ZoneBleedError(f'{name}: must be a finite number {bounds} {unit}',
                             'out_of_bounds' if type(value) in (int, float) else 'invalid_input')
    return float(value) + 0.0               # no -0.0


def validate(values=None):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ZoneBleedError('values: must be a dict')
    unknown = [name for name in values if name not in DEFAULTS]
    if unknown:
        raise ZoneBleedError(f'unknown input: {unknown[0]!r}')
    result = {**DEFAULTS, **values}
    for name, reason in UNSAFE_FLAGS.items():
        if type(result[name]) is not bool:
            raise ZoneBleedError(f'{name}: must be true or false')
        if result[name]:
            raise ZoneBleedError(f'{name}: {reason}', 'unsafe_override')
    for name, choices in (('doorway_state', DOORWAY_STATES), ('enclosure_type', ENCLOSURES)):
        if not isinstance(result[name], str) or result[name] not in choices:
            raise ZoneBleedError(f"{name}: must be one of {', '.join(choices)}")
    for name in LIMITS:
        if result[name] is not None or name not in OPTIONAL:
            result[name] = _number(name, result[name])
    ported = result['enclosure_type'] == 'ported'
    if ported and result['fb_hz'] is None:
        raise ZoneBleedError('fb_hz: is needed for a ported box')
    if not ported and result['fb_hz'] is not None:
        raise ZoneBleedError('fb_hz: only a ported box has a port tuning')
    floor = subsonic_floor_hz(result['fb_hz'])
    if result['subsonic_hpf_hz'] is None:
        result['subsonic_hpf_hz'] = floor
    elif result['subsonic_hpf_hz'] < floor:
        raise ZoneBleedError(f"subsonic_hpf_hz: {result['subsonic_hpf_hz']:g} Hz is below {floor:g} Hz, "
                             'max(18, 0.75 x Fb) for this port', 'unsafe_subsonic_hpf')
    return result


def preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise ZoneBleedError(f"preset: must be one of {', '.join(PRESETS)}")
    return {**DEFAULTS, **PRESETS[name][1]}


# ---- physics -------------------------------------------------------------------------------------
def time_of_flight_ms(distance_m, temperature_c):
    return distance_m / speed_of_sound(temperature_c) * 1000.0


def secondary_delay_ms(ideal_delay_ms):
    """(applied, missing): the applied delay stays within 0 to 20 ms."""
    return min(MAX_DELAY_MS, max(0.0, ideal_delay_ms)), max(0.0, ideal_delay_ms - MAX_DELAY_MS)


def fill_trim_db(primary_spl_db, secondary_spl_db, doorway_state):
    """The cut that puts the fill 3 dB below the mains at the boundary, from -18 to 0 dB. A closed door needs none."""
    if doorway_state == 'closed':
        return 0.0
    # Rounded, so that 95.1 - 3 - 92.1 is 0 and not a cut of 1e-14 dB.
    needed = round(primary_spl_db - BLEED_MARGIN_DB - secondary_spl_db, 6)
    return max(MIN_TRIM_DB, min(0.0, needed)) + 0.0


def first_comb_notch_hz(tof_ms):
    return 1000.0 / (2.0 * max(MIN_COMB_TOF_MS, tof_ms))


# ---- configuration -------------------------------------------------------------------------------
def _tidy(value, digits=6):
    if type(value) is float:
        return round(value, digits) + 0.0
    if type(value) is dict:
        return {key: _tidy(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item, digits) for item in value]
    return value


def _build(inputs, delay_ms, trim_db):
    filters = {
        'subsonic_highpass': {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': inputs['subsonic_hpf_hz'], 'q': BUTTERWORTH_Q}},
        'secondary_delay': {'type': 'Delay', 'parameters': {'delay': delay_ms, 'unit': 'ms', 'subsample': True}},
        'secondary_trim': {'type': 'Gain', 'parameters': {'gain': trim_db, 'inverted': False, 'mute': False}},
        'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_db']}},
    }
    mapping = [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)]
    return _tidy({
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 4, 'format': 'F32_LE'}},
        'mixers': {'zones': {'channels': {'in': 2, 'out': 4}, 'mapping': mapping}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'zones'},
                     {'type': 'Filter', 'channels': list(PRIMARY_CHANNELS), 'names': ['subsonic_highpass', 'limiter']},
                     {'type': 'Filter', 'channels': list(SECONDARY_CHANNELS),
                      'names': ['subsonic_highpass', 'secondary_delay', 'secondary_trim', 'limiter']}]})


def lint_config(config, inputs):
    """The report of the DSP linter. With ported boxes it also checks the high-pass of every output."""
    ported = inputs['enclosure_type'] == 'ported'
    return lint_dsp_config(config, ported_sub_channels=[*PRIMARY_CHANNELS, *SECONDARY_CHANNELS] if ported else None,
                           port_tuning_hz=inputs['fb_hz'] if ported else None)


def _advice(inputs, ideal, lag, margin):
    advice = []
    if ideal > MAX_DELAY_MS:
        advice.append(f'The alignment needs {ideal:.2f} ms, above the cap of {MAX_DELAY_MS:g} ms: separate the zones '
                      'acoustically or lower the fill, but do not raise the delay.')
    if lag < 0:
        advice.append(f'The fill is still heard {-lag:.2f} ms before the mains, so it draws the image to itself.')
    if inputs['doorway_state'] != 'closed' and margin < BLEED_MARGIN_DB - 1e-6:
        advice.append(f'The trim stops at {MIN_TRIM_DB:g} dB and the margin is only {margin:.1f} dB: '
                      'turn the fill down at its amplifier.')
    for name, (low, high) in USUAL.items():
        if not low <= inputs[name] <= high:
            advice.append(f'{name}: {inputs[name]:g} is outside the usual {low:g} to {high:g} {LIMITS[name][2]}.')
    return advice


def _evaluate(values):
    inputs = validate(values)
    primary, secondary = inputs['primary_zone_spl_at_boundary_db'], inputs['secondary_zone_spl_at_boundary_db']
    closed = inputs['doorway_state'] == 'closed'
    tof = time_of_flight_ms(inputs['distance_between_zones_m'], inputs['temperature_c'])
    ideal = tof + inputs['haas_precedence_offset_ms']
    applied, gap = secondary_delay_ms(ideal)
    trim = fill_trim_db(primary, secondary, inputs['doorway_state'])
    margin = primary - secondary - trim
    config = _build(inputs, applied, trim)
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ZoneBleedError('configuration: refused by the DSP linter: '
                             + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    flags = [name for name, found in (
        ('ZONE_HAAS_ALIGNED_OPTIMAL', ideal <= MAX_DELAY_MS and gap == 0.0),
        ('DISTANCE_EXCEEDS_20MS_DELAY_CAP_WARN', ideal > MAX_DELAY_MS),
        ('SECONDARY_FILL_CUT_TRIM_APPLIED', trim < 0.0),
        ('CLOSED_DOOR_ISOLATED_ZONES', closed),
        ('NON_NEGATIVE_DELAY_BOUND_VERIFIED', 0.0 <= applied <= MAX_DELAY_MS),
        ('CUT_ONLY_NO_BOOST_VERIFIED', trim <= 0.0),
    ) if found]
    margin_missed = not closed and margin < BLEED_MARGIN_DB - 1e-6
    report = {
        'schema_version': SCHEMA_VERSION, 'verdict': 'warn' if ideal > MAX_DELAY_MS or margin_missed else 'pass',
        'refused': False, 'applied': False, 'live_sound_changed': False,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        'speed_of_sound_mps': speed_of_sound(inputs['temperature_c']), 'tof_ms': tof, 'ideal_delay_ms': ideal,
        'primary_delay_ms': 0.0, 'applied_secondary_delay_ms': applied, 'residual_delay_gap_ms': gap,
        'secondary_lag_ms': applied - tof, 'unaligned_comb_first_notch_hz': first_comb_notch_hz(tof),
        'secondary_trim_db': trim, 'untrimmed_bleed_margin_db': primary - secondary, 'bleed_margin_db': margin,
        'subsonic_hpf_hz': inputs['subsonic_hpf_hz'], 'subsonic_floor_hz': subsonic_floor_hz(inputs['fb_hz']),
        'limiter_db': inputs['limiter_db'], 'flags': flags, 'advice': _advice(inputs, ideal, applied - tof, margin),
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'safety_note': SAFETY_NOTE}
    return _tidy(report), config


def analyze(values=None):
    """The report for one pair of zones. The verdict is warn if the delay cap or the lowest trim is not enough."""
    return _evaluate(values)[0]


def dsp_config(values=None):
    """The CamillaDSP configuration as a dict: outputs 0 and 1 are the garage mains, 2 and 3 the secondary fill."""
    return _evaluate(values)[1]


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    inputs, lag = report['inputs'], report['secondary_lag_ms']
    return '\n'.join([
        f"{title}: {report['verdict']}, {inputs['distance_between_zones_m']:g} m, door "
        + inputs['doorway_state'].replace('_', ' '),
        f"  Flight     {report['tof_ms']:.2f} ms (c {report['speed_of_sound_mps']:.1f} m/s), first comb notch without "
        f"a delay {report['unaligned_comb_first_notch_hz']:.1f} Hz",
        f"  Delay      primary {report['primary_delay_ms']:.2f} ms, secondary {report['applied_secondary_delay_ms']:.2f} "
        f"ms (ideal {report['ideal_delay_ms']:.2f} ms, missing {report['residual_delay_gap_ms']:.2f} ms)",
        f"  Precedence fill heard {abs(lag):.2f} ms {'before' if lag < 0 else 'after'} the mains",
        f"  Level      secondary trim {report['secondary_trim_db']:.1f} dB, mains above the fill by "
        f"{report['untrimmed_bleed_margin_db']:.1f} dB before and {report['bleed_margin_db']:.1f} dB after",
        f"  Protection subsonic high-pass {report['subsonic_hpf_hz']:g} Hz (floor {report['subsonic_floor_hz']:g} Hz), "
        f"limiter {report['limiter_db']:g} dBFS",
        f"  DSP linter {report['lint']['verdict']}",
        '  Flags      ' + ', '.join(report['flags']),
        *(f'  Advice     {text}' for text in report['advice']), report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.zone_bleed_delay_engine',
                                     description='Delay and trim of a second audio zone. Read-only.',
                                     allow_abbrev=False)
    parser.add_argument('--preset', default=DEFAULT_PRESET, help=f'start from this preset (default {DEFAULT_PRESET})')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true')
    parser.add_argument('--doorway-state', help=', '.join(DOORWAY_STATES))
    parser.add_argument('--enclosure-type', help=', '.join(ENCLOSURES))
    for name, (low, high, unit) in LIMITS.items():
        usual = ', usually {:g} to {:g}'.format(*USUAL[name]) if name in USUAL else ''
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=unit.upper(),
                            help=f'{low:g} to {high:g}{usual}')
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def main(argv=None):
    """0 is safe (pass or warn), 2 refused or invalid."""
    args = _parser().parse_args(argv)
    try:
        if args.list_presets:
            if args.json:
                print(json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2))
            else:
                print('\n'.join(f'{name:<36}{item[0]}' for name, item in PRESETS.items()))
            return 0
        values = preset_values(args.preset)
        given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
        if given.get('enclosure_type') == 'sealed':     # the port of the preset is gone too
            values.update(fb_hz=None, subsonic_hpf_hz=None)
        elif 'fb_hz' in given:                          # and its high-pass was for the other tuning
            values['subsonic_hpf_hz'] = None
        report, config = _evaluate({**values, **given})
    except ZoneBleedError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    if args.emit_yaml:
        sys.stdout.write(render_yaml(config))
    elif args.json:
        print(json.dumps({'preset': args.preset, 'overrides': given, **report}, indent=2, allow_nan=False))
    else:
        print(format_report(report, args.preset + (' (changed)' if given else '')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
