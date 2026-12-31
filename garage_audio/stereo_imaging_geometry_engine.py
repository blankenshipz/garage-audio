"""Stereo triangle, Haas re-centering and side-wall bass balance for an asymmetric garage (stdlib only).

``analyze(...)`` takes speaker and listener positions in metres and returns a JSON-ready dict with the geometry, the
correction of each channel and a CamillaDSP configuration that passed ``dsp_linter``.

Models:

* Speed of sound: c = 331.3 + 0.606 * T m/s, with T in C (-40 to 60 C).
* Triangle: exact 3D distances. The stereo angle is the angle at the listener between the two speakers, compared with
  the 60 degrees of ITU-R BS.775. The bands around it are conventions of this engine.
* Arrival: delta_t = 1000 * |d_l - d_r| / c in ms, and delta_spl = 20 * log10(d_max / d_min) in dB (point sources in
  free field). Only the closer speaker is corrected: delayed by delta_t and cut by delta_spl.
* Side wall: a wall at distance d reinforces the range below f_b = c / (4 d). The size is estimated as
  gain = 6.0 * exp(-d / 1.0 m) dB: +6 dB (pressure doubling) at the wall, falling smoothly with distance, 0 dB for an
  open side. This is a smooth rule of thumb, not a solution of the wave equation. Only the more loaded speaker gets a
  low shelf, which cuts the difference between both sides.

Any value outside the safety limits raises ``ImagingError``; nothing is clamped. Read-only: nothing here writes a file,
opens a device, uses the network or changes live sound.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .ops_mcp.room import to_yaml

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
IDEAL_ANGLE_DEG = 60.0
IDEAL_TOLERANCE_DEG = 2.0
CENTERED_BELOW_MS = 0.15
COLLAPSED_FROM_MS = 0.6
MAX_DELAY_MS = 20.0
MAX_SHELF_Q = 0.7071
MIN_CUT_DB = -24.0
MIN_DISTANCE_M = 0.001          # closer than this counts as the same position
EQUAL_DISTANCE_M = 1e-9         # rounding noise of a symmetric triangle
WALL_GAIN_DB = 6.0
WALL_REFERENCE_M = 1.0
MIN_SHELF_CUT_DB = 0.05         # a smaller difference between the walls gets no shelf
OPEN = 'open'

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'coordinate_m': (-100.0, 100.0, 'm'),
    'temp_c': (-40.0, 60.0, 'C'),
    'wall_dist_m': (0.1, 30.0, 'm'),
    'delay_ms': (0.0, MAX_DELAY_MS, 'ms'),
    'cut_db': (MIN_CUT_DB, 0.0, 'dB'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
}

PRESETS = {
    'symmetric_60deg_workbench': {
        'description': 'Equilateral 2 m triangle at the workbench, exactly 60 degrees',
        'left': (-1.0, 0.0, 1.2), 'right': (1.0, 0.0, 1.2), 'listener': (0.0, -math.sqrt(3.0), 1.2),
        'left_wall_dist_m': 1.5, 'right_wall_dist_m': 1.5},
    'off_axis_right_bench_seat': {
        'description': 'Seat 0.8 m right of centre: the image collapses into the right speaker',
        'left': (-1.2, 0.0, 1.2), 'right': (1.2, 0.0, 1.2), 'listener': (0.8, -2.0, 1.2),
        'left_wall_dist_m': 1.5, 'right_wall_dist_m': 1.5},
    'asymmetric_left_concrete_wall_right_open_bay': {
        'description': 'Left speaker 0.4 m from concrete, right side open to the next bay',
        'left': (-1.1, 0.0, 1.2), 'right': (1.1, 0.0, 1.2), 'listener': (-0.1, -1.9, 1.2),
        'left_wall_dist_m': 0.4, 'right_wall_dist_m': None},
    'wide_two_car_overhead_mounts': {
        'description': 'Speakers 4.4 m apart under the ceiling of a two-car garage',
        'left': (-2.2, 0.0, 2.6), 'right': (2.2, 0.0, 2.6), 'listener': (0.1, -2.6, 1.2),
        'left_wall_dist_m': 0.8, 'right_wall_dist_m': 1.2},
    'unsafe_delay_exceeds_20ms': {
        'description': 'REFUSED: one speaker over 8 m further away needs more than 20 ms',
        'left': (-1.0, 0.0, 1.2), 'right': (9.0, 0.0, 1.2), 'listener': (-1.0, -1.5, 1.2)},
    'unsafe_positive_balance_boost': {
        'description': 'REFUSED: asks for a +3 dB boost instead of a cut',
        'left': (-1.2, 0.0, 1.2), 'right': (1.2, 0.0, 1.2), 'listener': (0.8, -2.0, 1.2), 'trim_db': 3.0},
}


class ImagingError(ValueError):
    """A refused value; ``code`` is stable and ``exit_code`` is what the command returns."""

    exit_code = 2

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- values --------------------------------------------------------------------------------------
def _finite(value, name):
    if type(value) not in (int, float) or not -1e12 < value < 1e12:   # NaN and infinities fail the comparison
        raise ImagingError(f'{name}: must be a finite number')
    return float(value)


def _number(value, name, kind):
    low, high, unit = LIMITS[kind]
    value = _finite(value, name)
    if not low <= value <= high:
        raise ImagingError(f'{name}: must be from {low:g} to {high:g} {unit}, not {value:g}', 'out_of_range')
    return value


def _point(value, name):
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ImagingError(f'{name}: must be three coordinates x, y, z in metres')
    return tuple(_number(item, f'{name} {axis}', 'coordinate_m') for item, axis in zip(value, 'xyz'))


def _wall(value, name):
    """The distance to a side wall, or None for an open side."""
    if value is None or value == OPEN:
        return None
    return _number(value, name, 'wall_dist_m')


def check_delay_ms(value, name='delay_ms'):
    """An alignment delay from 0.0 to 20.0 ms. It is refused, never clamped."""
    value = _finite(value, name)
    if not 0.0 <= value <= MAX_DELAY_MS:
        raise ImagingError(f'{name}: {value:.3f} ms is outside 0.0 to {MAX_DELAY_MS:.1f} ms', 'delay_out_of_range')
    return value


def check_cut_db(value, name='gain_db'):
    """A cut-only gain. A boost is always refused."""
    value = _finite(value, name)
    if value > 0.0:
        raise ImagingError(f'{name}: {value:+g} dB is a boost; only cuts (0 dB or less) are allowed',
                           'boost_refused')
    return _number(value, name, 'cut_db')


def check_shelf_q(value, name='shelf_q'):
    value = _finite(value, name)
    if not 0.0 < value <= MAX_SHELF_Q:
        raise ImagingError(f'{name}: must be above 0 and at most {MAX_SHELF_Q}, not {value:g}', 'q_out_of_range')
    return value


def check_limiter_dbfs(value, name='limiter_dbfs'):
    return _number(value, name, 'limiter_dbfs')


def _round(value):
    return round(value, 6) + 0.0    # no -0.0


# ---- acoustics -----------------------------------------------------------------------------------
def speed_of_sound(temp_c=20.0):
    """c = 331.3 + 0.606 * T in m/s."""
    return 331.3 + 0.606 * _number(temp_c, 'temp_c', 'temp_c')


def triangle(left, right, listener):
    """``(d_l, d_r, d_lr, theta_deg)`` of the listening triangle."""
    left, right, listener = _point(left, 'left'), _point(right, 'right'), _point(listener, 'listener')
    d_l, d_r, d_lr = math.dist(left, listener), math.dist(right, listener), math.dist(left, right)
    for distance, text in ((d_l, 'left speaker and listener'), (d_r, 'right speaker and listener'),
                           (d_lr, 'left and right speaker')):
        if distance < MIN_DISTANCE_M:
            raise ImagingError(f'{text} are at the same position', 'coincident_positions')
    dot = sum((a - m) * (b - m) for a, b, m in zip(left, right, listener))
    return d_l, d_r, d_lr, math.degrees(math.acos(max(-1.0, min(1.0, dot / (d_l * d_r)))))


def classify_angle(theta_deg):
    theta = round(_finite(theta_deg, 'theta_deg'), 9)
    if theta < 40.0:
        return 'narrow'
    if theta < 45.0:
        return 'slightly_narrow'
    if abs(theta - IDEAL_ANGLE_DEG) <= IDEAL_TOLERANCE_DEG:
        return 'ideal'
    if theta <= 70.0:
        return 'good'
    return 'slightly_wide' if theta <= 80.0 else 'hole_in_the_middle'


def classify_phantom(delta_t_ms):
    delta = round(_finite(delta_t_ms, 'delta_t_ms'), 9)
    if delta < 0.0:
        raise ImagingError('delta_t_ms: must not be negative')
    if delta < CENTERED_BELOW_MS:
        return 'centered'
    return 'slight_pull' if delta < COLLAPSED_FROM_MS else 'haas_collapsed'


def boundary_frequency_hz(wall_dist_m, temp_c=20.0):
    """f_b = c / (4 d), or None for an open side."""
    distance = _wall(wall_dist_m, 'wall_dist_m')
    return None if distance is None else speed_of_sound(temp_c) / (4.0 * distance)


def boundary_gain_db(wall_dist_m):
    """The estimated reinforcement below f_b: 6.0 * exp(-d / 1.0 m) dB, or 0 dB for an open side."""
    distance = _wall(wall_dist_m, 'wall_dist_m')
    return 0.0 if distance is None else WALL_GAIN_DB * math.exp(-distance / WALL_REFERENCE_M)


# ---- configuration -------------------------------------------------------------------------------
def _config(channels, limiter_dbfs):
    filters, pipeline = {}, [{'type': 'Mixer', 'name': 'stereo'}]
    for index, side in enumerate(('left', 'right')):
        channel, names = channels[side], []
        if channel['shelf']:
            names.append(f'{side}_wall_shelf')
            filters[names[-1]] = {'type': 'Biquad', 'parameters': {
                'type': 'Lowshelf', 'freq': channel['shelf']['freq_hz'], 'q': channel['shelf']['q'],
                'gain': channel['shelf']['gain_db']}}
        if channel['trim_db']:
            names.append(f'{side}_trim')
            filters[names[-1]] = {'type': 'Gain', 'parameters': {
                'gain': channel['trim_db'], 'inverted': False, 'scale': 'dB'}}
        if channel['delay_ms']:
            names.append(f'{side}_delay')
            filters[names[-1]] = {'type': 'Delay', 'parameters': {
                'delay': channel['delay_ms'], 'unit': 'ms', 'subsample': True}}
        pipeline.append({'type': 'Filter', 'channels': [index], 'names': [*names, 'output_limiter']})
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_dbfs, 'soft_clip': True}}
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'stereo': {'channels': {'in': 2, 'out': 2}, 'labels': ['left', 'right'], 'mapping': [
            {'dest': index, 'sources': [{'channel': index, 'gain': 0.0}]} for index in range(2)]}},
        'pipeline': pipeline,
    }


def validate_config(config):
    """Check the final values again, independent of how they were calculated, and lint. Returns the lint summary."""
    for name, item in config['filters'].items():
        values = item['parameters']
        if item['type'] == 'Delay':
            check_delay_ms(values['delay'], name)
        elif item['type'] == 'Gain':
            check_cut_db(values['gain'], name)
        elif item['type'] == 'Biquad' and values['type'] == 'Lowshelf':
            check_cut_db(values['gain'], name)
            check_shelf_q(values['q'], name)
        elif item['type'] == 'Limiter':
            check_limiter_dbfs(values['clip_limit'], name)
        else:
            raise ImagingError(f'{name}: unexpected filter', 'unexpected_filter')
    for mixer in config['mixers'].values():
        for output in mixer['mapping']:
            for source in output['sources']:
                check_cut_db(source['gain'], 'mixer gain')
    lint = lint_dsp_config(config, speaker_mode='stereo')
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ImagingError('the configuration does not pass the DSP linter: '
                           + '; '.join(map(str, [*lint['violations'], *lint['warnings']])), 'lint_failed')
    return {'verdict': lint['verdict'], 'violations': len(lint['violations']), 'warnings': len(lint['warnings'])}


# ---- analysis ------------------------------------------------------------------------------------
_ANGLE_ADVICE = {
    'narrow': 'The angle is below 40 degrees and the stereo image shrinks towards mono: move the speakers apart or '
              'sit closer.',
    'slightly_narrow': 'The angle is a little narrow: move the speakers apart or sit closer.',
    'slightly_wide': 'The angle is a little wide: move the speakers together or sit further back.',
    'hole_in_the_middle': 'The angle is above 80 degrees and the centre can fall apart: move the speakers together or '
                          'sit further back.',
}


def analyze(left, right, listener, *, temp_c=20.0, left_wall_dist_m=None, right_wall_dist_m=None, delay_ms=None,
            trim_db=None, shelf_gain_db=None, shelf_q=MAX_SHELF_Q, limiter_dbfs=-1.0):
    """The report of one setup, with a linted configuration in ``yaml``. Raises ImagingError for a refused value.

    A wall distance of None or 'open' is an open side. ``delay_ms`` and ``trim_db`` replace the calculated correction
    of the closer speaker, and ``shelf_gain_db`` that of the more wall-loaded one; they have the same limits.
    """
    speed = speed_of_sound(temp_c)
    shelf_q, limiter_dbfs = check_shelf_q(shelf_q), check_limiter_dbfs(limiter_dbfs)
    walls = {'left': _wall(left_wall_dist_m, 'left_wall_dist_m'),
             'right': _wall(right_wall_dist_m, 'right_wall_dist_m')}
    if delay_ms is not None:
        delay_ms = check_delay_ms(delay_ms)
    if trim_db is not None:
        trim_db = check_cut_db(trim_db, 'trim_db')
    if shelf_gain_db is not None:
        shelf_gain_db = check_cut_db(shelf_gain_db, 'shelf_gain_db')
    d_l, d_r, d_lr, theta = triangle(left, right, listener)

    if abs(d_l - d_r) <= EQUAL_DISTANCE_M:
        closer, delta_t, delta_spl = None, 0.0, 0.0
    else:
        closer = 'left' if d_l < d_r else 'right'
        delta_t = 1000.0 * abs(d_l - d_r) / speed
        delta_spl = 20.0 * math.log10(max(d_l, d_r) / min(d_l, d_r))
    if closer is None and (delay_ms or trim_db):
        raise ImagingError('delay_ms and trim_db: both speakers are equally far away, so there is no closer one to '
                           'correct', 'no_closer_speaker')
    delay = check_delay_ms(delta_t, 'alignment delay') if delay_ms is None else delay_ms
    trim = check_cut_db(-delta_spl, 'alignment trim') if trim_db is None else trim_db

    gains = {side: boundary_gain_db(distance) for side, distance in walls.items()}
    asymmetry = gains['left'] - gains['right']
    loaded = None if abs(asymmetry) < MIN_SHELF_CUT_DB else 'left' if asymmetry > 0 else 'right'
    if loaded is None and shelf_gain_db:
        raise ImagingError('shelf_gain_db: no speaker has more wall loading than the other', 'no_loaded_speaker')
    shelf_cut = -abs(asymmetry) if shelf_gain_db is None else shelf_gain_db

    channels = {}
    for side in ('left', 'right'):
        shelf = None
        if side == loaded and _round(shelf_cut):
            shelf = {'type': 'Lowshelf', 'freq_hz': round(boundary_frequency_hz(walls[side], temp_c), 4),
                     'gain_db': _round(shelf_cut), 'q': shelf_q}
        channels[side] = {'delay_ms': _round(delay) if side == closer else 0.0,
                          'trim_db': _round(trim) if side == closer else 0.0, 'shelf': shelf}

    phantom, angle_class = classify_phantom(delta_t), classify_angle(theta)
    pulls = closer if phantom != 'centered' else None
    advice = [_ANGLE_ADVICE[angle_class]] if angle_class in _ANGLE_ADVICE else []
    if pulls:
        advice.append(f'The image pulls to the {pulls}. The correction is right for this one position only; other '
                      'seats get worse.')
    config = _config(channels, limiter_dbfs)
    lint = validate_config(config)
    header = '\n'.join(['# Stereo re-centering for one listening position. Outputs: 0 left, 1 right.',
                        '# Replace the device names, then lint it again and start with the amplifiers turned down.',
                        '---'])
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'status': 'pass', 'applied': False, 'live_sound_changed': False,
        'geometry': {
            'left_m': list(map(float, left)), 'right_m': list(map(float, right)),
            'listener_m': list(map(float, listener)), 'temp_c': float(temp_c), 'speed_of_sound_mps': _round(speed),
            'd_l_m': _round(d_l), 'd_r_m': _round(d_r), 'd_lr_m': _round(d_lr),
            'theta_deg': _round(theta), 'angle_class': angle_class},
        'imaging': {'delta_t_ms': _round(delta_t), 'delta_spl_db': _round(delta_spl), 'phantom_class': phantom,
                    'closer_speaker': closer, 'pulls_toward': pulls},
        'walls': {
            **{side: {'distance_m': walls[side],
                      'boundary_hz': None if walls[side] is None
                      else round(boundary_frequency_hz(walls[side], temp_c), 4),
                      'gain_db': _round(gains[side])} for side in ('left', 'right')},
            'asymmetry_db': _round(asymmetry), 'loaded_speaker': loaded},
        'channels': channels, 'limiter_dbfs': limiter_dbfs, 'advice': advice, 'lint': lint,
        'config': config, 'yaml': f'{header}\n{to_yaml(config)}',
    }


def analyze_preset(name, **values):
    """``analyze`` with the values of a preset; ``values`` replace them."""
    if not isinstance(name, str) or name not in PRESETS:
        raise ImagingError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    setup = {key: value for key, value in PRESETS[name].items() if key != 'description'}
    return {'preset': name, **analyze(**{**setup, **values})}


def list_presets():
    return {'schema_version': SCHEMA_VERSION, 'presets': [
        {'name': name, 'description': preset['description']} for name, preset in PRESETS.items()]}


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'status': 'fail',
            'error': {'code': error.code, 'message': error.message}, 'applied': False, 'live_sound_changed': False}


# ---- command line --------------------------------------------------------------------------------
def _text(report):
    geometry, imaging, walls = report['geometry'], report['imaging'], report['walls']
    lines = [
        f"Stereo imaging: {report['status'].upper()}" + (f" ({report['preset']})" if 'preset' in report else ''),
        f"  Speed of sound  {geometry['speed_of_sound_mps']:.2f} m/s at {geometry['temp_c']:g} C",
        f"  Distances       left {geometry['d_l_m']:.3f} m, right {geometry['d_r_m']:.3f} m, "
        f"between speakers {geometry['d_lr_m']:.3f} m",
        f"  Stereo angle    {geometry['theta_deg']:.2f} degrees: {geometry['angle_class']}",
        f"  Arrival         {imaging['delta_t_ms']:.3f} ms and {imaging['delta_spl_db']:.2f} dB apart: "
        f"{imaging['phantom_class']}" + (f", pulls {imaging['pulls_toward']}" if imaging['pulls_toward'] else '')]
    for side in ('left', 'right'):
        wall, channel = walls[side], report['channels'][side]
        place = 'open side' if wall['distance_m'] is None else \
            f"{wall['distance_m']:g} m, +{wall['gain_db']:.2f} dB below {wall['boundary_hz']:.1f} Hz"
        shelf = channel['shelf']
        lines += [f'  Wall {side:<10} {place}',
                  f"  Channel {side:<7} delay {channel['delay_ms']:.3f} ms, trim {channel['trim_db']:.2f} dB, "
                  + (f"low shelf {shelf['gain_db']:.2f} dB at {shelf['freq_hz']:.1f} Hz, Q {shelf['q']:g}"
                     if shelf else 'no shelf')]
    lint = report['lint']
    lines += [f"  Limiter         {report['limiter_dbfs']:g} dBFS",
              f"  DSP linter      {lint['verdict']}, {lint['violations']} violations, {lint['warnings']} warnings",
              *(f'  Advice: {item}' for item in report['advice']),
              'Read-only: nothing was applied. Add --yaml-only for the CamillaDSP configuration, --json for everything.']
    return '\n'.join(lines)


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _wall_argument(text):
    if text == OPEN:
        return None
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a distance in metres or 'open', not {text!r}")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.stereo_imaging_geometry_engine', allow_abbrev=False,
        argument_default=argparse.SUPPRESS,     # an option that is absent does not replace the value of a preset
        description='Stereo triangle, Haas re-centering and side-wall bass balance. Read-only.',
        epilog='Exit status: 0 safe, 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; other options replace its values')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--list-presets', action='store_true', help='list the presets')
    output.add_argument('--yaml-only', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--json', action='store_true', help='print JSON')
    for name in ('left', 'right', 'listener'):
        parser.add_argument(f'--{name}', nargs=3, type=float, metavar=('X', 'Y', 'Z'), help='position in metres')
    for flag, field, text in (
            ('--temp-c', 'temp_c', 'air temperature in C, -40 to 60 (default 20)'),
            ('--delay-ms', 'delay_ms', 'replace the delay of the closer speaker, 0 to 20'),
            ('--trim-db', 'trim_db', 'replace the trim of the closer speaker, 0 or negative'),
            ('--shelf-gain-db', 'shelf_gain_db', 'replace the shelf gain of the wall-loaded speaker, 0 or negative'),
            ('--shelf-q', 'shelf_q', 'shelf Q, at most 0.7071 (default)'),
            ('--limiter-dbfs', 'limiter_dbfs', 'limiter, -12 to -0.1 (default -1)')):
        parser.add_argument(flag, dest=field, type=float, metavar='N', help=text)
    for side in ('left', 'right'):
        parser.add_argument(f'--{side}-wall-dist', dest=f'{side}_wall_dist_m', type=_wall_argument, metavar='M',
                            help=f"metres from the {side} speaker to its side wall, or 'open' (default)")
    return parser


def main(argv=None):
    """Run the command. 0 is safe, 2 refused or invalid."""
    parser = _parser()
    options = vars(parser.parse_args(argv))
    as_json, yaml_only = options.pop('json', False), options.pop('yaml_only', False)
    if as_json and yaml_only:
        parser.error('--json and --yaml-only cannot be used together')
    if options.pop('list_presets', False):
        report = list_presets()
        width = max(map(len, PRESETS))
        _emit(json.dumps(report, indent=2) if as_json else '\n'.join(
            f"{item['name']:<{width}}  {item['description']}" for item in report['presets']))
        return 0
    try:
        if 'preset' in options:
            report = analyze_preset(options.pop('preset'), **options)
        else:
            missing = [f'--{name}' for name in ('left', 'right', 'listener') if name not in options]
            if missing:
                raise ImagingError(f"give --preset NAME or the positions; missing: {', '.join(missing)}")
            report = analyze(**options)
    except ImagingError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return error.exit_code
    _emit(report['yaml'] if yaml_only else json.dumps(report, indent=2, allow_nan=False) if as_json
          else _text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
