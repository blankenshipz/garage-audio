"""Loudspeaker sensitivity, Hopkins-Stryker distance falloff and target-SPL amplifier headroom (stdlib only).

``analyze_spl_headroom`` works out whether an amplifier and its speakers reach a target level cleanly:

    room constant        R = 0.161 V / RT60                                 Sabine absorption area, m^2
    critical distance    D_c = sqrt(Q R / (16 pi))                          about 0.057 sqrt(Q V / RT60)
    direct field         10 log10(Q / d^2)                                  dB re 1 m in a free field
    in-room gain         10 log10(Q / d^2 + 16 pi / R)                      dB re 1 m in a free field
    coupling gain        10 log10(N) incoherent, 20 log10(N) coherent       N speakers with the same power each
    level for 1 W        sensitivity + in-room gain + coupling gain         every one of the N channels gets 1 W
    watts per channel    10^((target - level for 1 W) / 10)

Convention: one channel drives one speaker, and "level for 1 W" has 1 W in EVERY channel. So the watts are already per
channel and are not divided by N again; the total is N times as much. A division would count the coupling twice and
hide clipping. The rated watts of the amplifier are taken as its ceiling for peaks as well, without a burst allowance.

If the target does not fit, the engine recommends a trim, never a boost. Nothing here plays sound, opens a device or
applies a setting. The results are estimates, not measurements.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.spl_headroom_distance_engine'
SABINE = 0.161
SAMPLE_RATE_HZ = 48000
CHUNK_SIZE = 1024
DEFAULT_LIMITER_DB = -1.0
DEFAULT_PEAK_RATIO = 2.0                    # speaker peak watts per RMS watt, if not given
TOLERANCE = 1e-9
HEARING_WARNING_DB = 85.0

BOUNDARY_Q = {'free_space': 1, 'half_space_wall': 2, 'quarter_space_wall_floor': 4, 'eighth_space_corner': 8}
COUPLING_FACTOR = {'incoherent': 10.0, 'coherent': 20.0}

# Inclusive bounds (lowest, highest, unit). A lowest value of None means "above zero".
LIMITS = {
    'sensitivity_db_1w1m': (50.0, 125.0, 'dB'),
    'distance_m': (0.1, 100.0, 'm'),
    'room_volume_m3': (None, math.inf, 'm^3'),
    'rt60_s': (None, math.inf, 's'),
    'target_avg_spl_db': (40.0, 115.0, 'dB'),
    'crest_factor_db': (3.0, 30.0, 'dB'),
    'amp_watts_per_ch': (None, math.inf, 'W'),
    'speaker_rms_watts': (None, math.inf, 'W'),
    'speaker_peak_watts': (None, math.inf, 'W'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
}
SPEAKER_COUNT = (1, 8)

AMP_CLIPPING_RISK = 'AMP_CLIPPING_RISK'
SPEAKER_PEAK_LIMIT_EXCEEDED = 'SPEAKER_PEAK_LIMIT_EXCEEDED'
SPEAKER_RMS_LIMIT_EXCEEDED = 'SPEAKER_RMS_LIMIT_EXCEEDED'
FAR_FIELD_REVERB_DOMINATED = 'FAR_FIELD_REVERB_DOMINATED'
ANTI_CLIP_TRIM_APPLIED = 'ANTI_CLIP_TRIM_APPLIED'
SPL_HEADROOM_SAFE = 'SPL_HEADROOM_SAFE'
RISK_FLAGS = (AMP_CLIPPING_RISK, SPEAKER_PEAK_LIMIT_EXCEEDED, SPEAKER_RMS_LIMIT_EXCEEDED)

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class SplHeadroomError(ValueError):
    """An unsafe or unusable request, with a short ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- input checks --------------------------------------------------------------------------------
def _number(value, field):
    low, high, unit = LIMITS[field]
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError
        number = float(value)
    except (TypeError, OverflowError):
        raise SplHeadroomError(f'{field}: must be a finite number') from None
    if not math.isfinite(number):
        raise SplHeadroomError(f'{field}: must be a finite number')
    if low is None:
        if number <= 0:
            raise SplHeadroomError(f'{field}: must be above 0 {unit}', 'out_of_range')
    elif not low <= number <= high:
        raise SplHeadroomError(f'{field}: must be {low:g} to {high:g} {unit}', 'out_of_range')
    return number


def _count(value):
    low, high = SPEAKER_COUNT
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise SplHeadroomError(f'speaker_count: must be a whole number from {low} to {high}', 'out_of_range')
    return value


def _choice(value, field, choices):
    if not isinstance(value, str) or value not in choices:
        raise SplHeadroomError(f"{field}: must be one of {', '.join(choices)}", 'unknown_choice')
    return value


# ---- physics -------------------------------------------------------------------------------------
def room_constant_m2(room_volume_m3, rt60_s):
    """R = 0.161 V / RT60, the Sabine absorption area."""
    result = SABINE * _number(room_volume_m3, 'room_volume_m3') / _number(rt60_s, 'rt60_s')
    if not math.isfinite(result) or not math.isfinite(16 * math.pi / result if result else math.inf):
        raise SplHeadroomError('room_volume_m3 / rt60_s: the ratio is out of range', 'out_of_range')
    return result


def critical_distance_m(room_volume_m3, rt60_s, boundary_placement='free_space'):
    """The distance at which the direct and the reverberant field are equally strong."""
    q = BOUNDARY_Q[_choice(boundary_placement, 'boundary_placement', BOUNDARY_Q)]
    return math.sqrt(q * room_constant_m2(room_volume_m3, rt60_s) / (16 * math.pi))


def direct_field_gain_db(distance_m, boundary_placement='free_space'):
    """The direct sound alone (inverse-square law), in dB relative to 1 m in a free field."""
    q = BOUNDARY_Q[_choice(boundary_placement, 'boundary_placement', BOUNDARY_Q)]
    return 10 * math.log10(q / _number(distance_m, 'distance_m') ** 2)


def hopkins_stryker_gain_db(distance_m, room_volume_m3, rt60_s, boundary_placement='free_space'):
    """Direct plus reverberant sound, in dB relative to 1 m in a free field."""
    q = BOUNDARY_Q[_choice(boundary_placement, 'boundary_placement', BOUNDARY_Q)]
    distance, constant = _number(distance_m, 'distance_m'), room_constant_m2(room_volume_m3, rt60_s)
    return 10 * math.log10(q / distance ** 2 + 16 * math.pi / constant)


def coupling_gain_db(speaker_count, coupling_mode='incoherent'):
    """The gain of N speakers over one, if each gets the same power as the one."""
    factor = COUPLING_FACTOR[_choice(coupling_mode, 'coupling_mode', COUPLING_FACTOR)]
    return factor * math.log10(_count(speaker_count))


def watts_for_level(target_spl_db, spl_at_1w_db):
    """Watts per channel for a level, given the level with 1 W in every channel."""
    return 10 ** ((target_spl_db - spl_at_1w_db) / 10)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(trim_db, limiter_db=DEFAULT_LIMITER_DB):
    """A stereo CamillaDSP configuration as a dict: the trim, then the limiter, on both outputs."""
    limiter = _number(limiter_db, 'limiter_db')
    if isinstance(trim_db, bool) or not isinstance(trim_db, (int, float)) or not -math.inf < trim_db <= 0:
        raise SplHeadroomError('trim_db: must be 0 dB or a cut', 'boost_refused')
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    table = {'anti_clip_trim': {'type': 'Gain', 'parameters': {'gain': trim_db + 0.0, 'inverted': False}},
             'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def _yaml_text(name, config):
    notes = [f'Cut-only target-SPL headroom trim: {name}', 'Outputs: 0 left, 1 right',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config, speaker_mode='stereo')
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    table = config['filters']
    for name, item in table.items():
        values = item['parameters']
        if item['type'] == 'Gain' and values['gain'] > 0:
            found.append(f'{name}: boosts.')
        if item['type'] == 'Limiter' and not -12.0 <= values['clip_limit'] <= -0.1:
            found.append(f'{name}: clip_limit is out of range.')
    for step in config['pipeline']:
        if [table[name]['type'] for name in step['names']] != ['Gain', 'Limiter']:
            found.append('pipeline: must be the trim and then the limiter.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):            # 4 decimals, but small watts keep 6 digits
        return (round(value, 4) if abs(value) >= 1 else float(f'{value:.6g}')) + 0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return value


def analyze_spl_headroom(*, sensitivity_db_1w1m, distance_m, room_volume_m3, rt60_s, target_avg_spl_db,
                         crest_factor_db, amp_watts_per_ch, speaker_rms_watts, speaker_peak_watts=None,
                         speaker_count=2, coupling_mode='incoherent', boundary_placement='free_space',
                         limiter_db=DEFAULT_LIMITER_DB, allow_amp_clipping=False, name='custom'):
    """The whole analysis: levels, watts, headroom, flags, trim and checked YAML. Raises SplHeadroomError."""
    if allow_amp_clipping is not False:
        raise SplHeadroomError('allow_amp_clipping: refused. A clipped amplifier can destroy tweeters.',
                               'amp_clipping_refused')
    if not isinstance(name, str) or not name.isprintable():
        raise SplHeadroomError('name: must be printable text')
    count = _count(speaker_count)
    sensitivity = _number(sensitivity_db_1w1m, 'sensitivity_db_1w1m')
    distance = _number(distance_m, 'distance_m')
    volume, rt60 = _number(room_volume_m3, 'room_volume_m3'), _number(rt60_s, 'rt60_s')
    target, crest = _number(target_avg_spl_db, 'target_avg_spl_db'), _number(crest_factor_db, 'crest_factor_db')
    amp, rms = _number(amp_watts_per_ch, 'amp_watts_per_ch'), _number(speaker_rms_watts, 'speaker_rms_watts')
    peak = _number(DEFAULT_PEAK_RATIO * rms if speaker_peak_watts is None else speaker_peak_watts,
                   'speaker_peak_watts')
    if peak < rms:
        raise SplHeadroomError('speaker_peak_watts: must not be below speaker_rms_watts', 'out_of_range')
    limiter = _number(limiter_db, 'limiter_db')

    constant = room_constant_m2(volume, rt60)
    critical = critical_distance_m(volume, rt60, boundary_placement)
    direct = direct_field_gain_db(distance, boundary_placement)
    room = hopkins_stryker_gain_db(distance, volume, rt60, boundary_placement)
    coupling = coupling_gain_db(count, coupling_mode)
    q = BOUNDARY_Q[boundary_placement]
    doubled = 10 * math.log10(q / (2 * distance) ** 2 + 16 * math.pi / constant)
    at_1w = sensitivity + room + coupling

    target_peak = target + crest
    need_avg, need_peak = watts_for_level(target, at_1w), watts_for_level(target_peak, at_1w)
    max_peak = at_1w + 10 * math.log10(min(amp, peak))
    max_avg = at_1w + 10 * math.log10(min(amp, rms))
    margin = min(max_peak - target_peak, max_avg - target)
    # Rounded down, so that the trimmed level is really inside the limits. Noise at an exact limit is no overload.
    trim = 0.0 if margin >= -TOLERANCE else math.floor(margin * 1e4) / 1e4

    def over(need, limit):
        return 10 * math.log10(need / limit) > TOLERANCE

    flags = [flag for flag, found in (
        (AMP_CLIPPING_RISK, over(need_peak, amp)), (SPEAKER_PEAK_LIMIT_EXCEEDED, over(need_peak, peak)),
        (SPEAKER_RMS_LIMIT_EXCEEDED, over(need_avg, rms)), (FAR_FIELD_REVERB_DOMINATED, distance > critical),
        (ANTI_CLIP_TRIM_APPLIED, trim < 0)) if found]
    safe = not set(flags) & set(RISK_FLAGS)
    if safe:
        flags.append(SPL_HEADROOM_SAFE)

    notes = []
    if amp * 10 ** (limiter / 10) > peak * (1 + TOLERANCE):
        notes.append('The amplifier can deliver more than the speaker peak limit even with the limiter at '
                     f'{limiter:g} dBFS. The limiter alone does not protect the speaker.')
    if target + trim > HEARING_WARNING_DB:
        notes.append(f'An average level above {HEARING_WARNING_DB:g} dB can damage hearing. Limit the time or wear '
                     'ear protection.')

    text = _yaml_text(name, build_camilladsp_config(trim, limiter))
    lint, broken = audit_yaml(text)
    if broken:
        raise SplHeadroomError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'verdict': 'pass' if safe else 'warn', 'name': name,
        'inputs': {'sensitivity_db_1w1m': sensitivity, 'speaker_count': count, 'coupling_mode': coupling_mode,
                   'distance_m': distance, 'room_volume_m3': volume, 'rt60_s': rt60,
                   'boundary_placement': boundary_placement, 'target_avg_spl_db': target, 'crest_factor_db': crest,
                   'amp_watts_per_ch': amp, 'speaker_rms_watts': rms, 'speaker_peak_watts': peak,
                   'limiter_db': limiter, 'allow_amp_clipping': False},
        'directivity_q': q, 'room_constant_m2': constant, 'critical_distance_m': critical,
        'direct_field_gain_db': direct, 'hopkins_stryker_gain_db': room,
        'reverberant_gain_over_direct_db': room - direct, 'next_doubling_loss_db': room - doubled,
        'coupling_gain_db': coupling, 'spl_at_1w_one_speaker_db': sensitivity + room, 'spl_at_1w_db': at_1w,
        'target_avg_spl_db': target, 'target_peak_spl_db': target_peak,
        'required_avg_watts_per_ch': need_avg, 'required_peak_watts_per_ch': need_peak,
        'required_total_avg_watts': count * need_avg, 'required_total_peak_watts': count * need_peak,
        'max_clean_avg_spl_db': max_avg, 'max_clean_peak_spl_db': max_peak, 'headroom_margin_db': margin,
        'recommended_trim_db': trim, 'recommended_limiter_db': limiter,
        'trimmed_target_avg_spl_db': target + trim, 'flags': flags, 'notes': notes,
        'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


# ---- presets -------------------------------------------------------------------------------------
DEFAULT_PRESET = 'workbench_nearfield_bookshelf_safe'
_WORKBENCH = {
    'sensitivity_db_1w1m': 86.0, 'speaker_count': 2, 'coupling_mode': 'incoherent', 'distance_m': 0.9,
    'room_volume_m3': 100.0, 'rt60_s': 0.6, 'boundary_placement': 'half_space_wall', 'target_avg_spl_db': 82.0,
    'crest_factor_db': 14.0, 'amp_watts_per_ch': 50.0, 'speaker_rms_watts': 60.0}
# name: (description, request)
PRESETS = {
    DEFAULT_PRESET: ('Bookshelf pair 0.9 m from the workbench chair, inside the critical distance', _WORKBENCH),
    'driveway_8m_underpowered_amp_clipping': (
        'Small 20 W amplifier for listeners 8 m down the open driveway: it clips', {
            'sensitivity_db_1w1m': 87.0, 'speaker_count': 2, 'coupling_mode': 'incoherent', 'distance_m': 8.0,
            'room_volume_m3': 100000.0, 'rt60_s': 0.3, 'boundary_placement': 'half_space_wall',
            'target_avg_spl_db': 82.0, 'crest_factor_db': 15.0, 'amp_watts_per_ch': 20.0,
            'speaker_rms_watts': 100.0}),
    'high_efficiency_pa_100db_party_headroom': (
        'PA pair with 100 dB sensitivity, 100 dB average at 5 m in a hard garage', {
            'sensitivity_db_1w1m': 100.0, 'speaker_count': 2, 'coupling_mode': 'incoherent', 'distance_m': 5.0,
            'room_volume_m3': 120.0, 'rt60_s': 1.2, 'boundary_placement': 'half_space_wall',
            'target_avg_spl_db': 100.0, 'crest_factor_db': 15.0, 'amp_watts_per_ch': 300.0,
            'speaker_rms_watts': 300.0}),
    'corner_loaded_sub_coherent_coupled': (
        'Two subwoofers stacked in a corner, coupled coherently', {
            'sensitivity_db_1w1m': 88.0, 'speaker_count': 2, 'coupling_mode': 'coherent', 'distance_m': 3.0,
            'room_volume_m3': 120.0, 'rt60_s': 1.2, 'boundary_placement': 'eighth_space_corner',
            'target_avg_spl_db': 100.0, 'crest_factor_db': 12.0, 'amp_watts_per_ch': 300.0,
            'speaker_rms_watts': 300.0}),
    'unsafe_allow_amp_clipping': ('REFUSED: asks for permission to clip', {**_WORKBENCH, 'allow_amp_clipping': True}),
    'unsafe_target_125db': ('REFUSED: an average level of 125 dB', {**_WORKBENCH, 'target_avg_spl_db': 125.0}),
}


def preset_request(name):
    """A new dict of the arguments of a preset."""
    return {'name': name, **PRESETS[_choice(name, 'preset', PRESETS)][1]}


def analyze_preset(name, /, **overrides):
    """``analyze_spl_headroom`` of a preset, with some inputs replaced."""
    return analyze_spl_headroom(**{**preset_request(name), **overrides})


def list_presets():
    """Every preset with its description and whether it is refused."""
    result = []
    for name, (description, _) in PRESETS.items():
        try:
            analyze_preset(name)
            refused = False
        except SplHeadroomError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    given = report['inputs']
    return '\n'.join([
        f"{report['name']}: {report['verdict']}",
        f"  Speakers           {given['speaker_count']} x {given['sensitivity_db_1w1m']:g} dB @ 1 W / 1 m, "
        f"{given['coupling_mode']} ({report['coupling_gain_db']:+.2f} dB)",
        f"  Placement          {given['boundary_placement']}, Q = {report['directivity_q']}",
        f"  Room               R = {report['room_constant_m2']:.2f} m^2, "
        f"critical distance {report['critical_distance_m']:.2f} m",
        f"  Listener           {given['distance_m']:g} m: direct {report['direct_field_gain_db']:+.2f} dB, "
        f"in room {report['hopkins_stryker_gain_db']:+.2f} dB",
        f"  Twice as far       costs {report['next_doubling_loss_db']:.2f} dB",
        f"  Level for 1 W/ch   {report['spl_at_1w_db']:.2f} dB",
        f"  Target             {report['target_avg_spl_db']:.2f} dB average, "
        f"{report['target_peak_spl_db']:.2f} dB peak",
        f"  Needs per channel  {report['required_avg_watts_per_ch']:.3g} W average, "
        f"{report['required_peak_watts_per_ch']:.3g} W peak",
        f"  Has per channel    amplifier {given['amp_watts_per_ch']:g} W, speaker {given['speaker_rms_watts']:g} W RMS / "
        f"{given['speaker_peak_watts']:g} W peak",
        f"  Clean maximum      {report['max_clean_avg_spl_db']:.2f} dB average, "
        f"{report['max_clean_peak_spl_db']:.2f} dB peak",
        f"  Headroom margin    {report['headroom_margin_db']:+.2f} dB",
        f"  Trim / limiter     {report['recommended_trim_db']:.2f} dB / {report['recommended_limiter_db']:g} dBFS",
        f"  Flags              {', '.join(report['flags'])}",
        *(f'  NOTE: {text}' for text in report['notes']),
        f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings",
        report['safety_note']])


def _whole_or_float(text):
    try:
        return int(text)
    except ValueError:
        return float(text)


_OPTIONS = {'--sensitivity-db': 'sensitivity_db_1w1m', **{f"--{field.replace('_', '-')}": field for field in LIMITS
                                                        if field != 'sensitivity_db_1w1m'}}


def _parser():
    parser = argparse.ArgumentParser(
        prog=PROG, allow_abbrev=False,
        description='Target SPL, distance and amplifier headroom of loudspeakers in a garage. Read-only.',
        epilog='The other options replace single inputs of the preset. Exit status: 0 analysed, 2 refused.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET,
                        help=f"{', '.join(PRESETS)} (default: {DEFAULT_PRESET})")
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--speaker-count', type=_whole_or_float, metavar='N', help='1 to 8')
    parser.add_argument('--coupling-mode', metavar='MODE', help=', '.join(COUPLING_FACTOR))
    parser.add_argument('--boundary-placement', metavar='PLACE', help=', '.join(BOUNDARY_Q))
    for option, field in _OPTIONS.items():
        low, high, unit = LIMITS[field]
        parser.add_argument(option, dest=field, type=float, metavar='X',
                            help=f'{unit}, above 0' if low is None else f'{low:g} to {high:g} {unit}')
    parser.add_argument('--allow-amp-clipping', action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<41} {item['description']}" for item in found))
        return 0
    fields = (*LIMITS, 'speaker_count', 'coupling_mode', 'boundary_placement', 'allow_amp_clipping')
    changed = {field: getattr(options, field) for field in fields if getattr(options, field) is not None}
    try:
        if changed:
            changed['name'] = f'{options.preset} (modified)'
        report = analyze_preset(options.preset, **changed)
    except SplHeadroomError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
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
