"""Subwoofer placement from the 3D modes of a rigid rectangular room, and cut-only trims of its peaks (stdlib only).

Coordinates are in metres from the front left floor corner: x along the length from the front wall (0..L), y along the
width (0..W), z up from the floor (0..H).

Modes are all (nx, ny, nz) with indexes 0 to 6, without (0, 0, 0), up to ``max_freq_hz``:

    f_m      = c / 2 sqrt((nx / L)^2 + (ny / W)^2 + (nz / H)^2)
    phi_m    = cos(nx pi x / L) cos(ny pi y / W) cos(nz pi z / H)        rigid walls (Neumann)
    w_m      = sqrt(2)^(number of indexes that are not zero)
    P(f)     = sum of phi_m(sub) phi_m(listener) w_m / (f_m^2 - f^2 + j 2 zeta f_m f)

The level is 20 log10 |P| on a 1 Hz grid from 20 Hz, minus its median from 30 Hz up. ``modal_std_db`` is the population
standard deviation of that curve. A local peak is an interior grid point above the one before and not below the one
after; a local dip is the reverse. The worst peak is the highest local peak and the worst null the lowest local dip; a
curve without any uses its maximum or minimum. They are limited to >= 0 and <= 0 dB.

The model has no direct sound, no pressure mode (0, 0, 0), no furniture and no open door. It ranks spots; it does not
replace a measurement. Filters only ever cut. Nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import itertools
import json
import math
import statistics
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .target_curves import peaking_response_db

SCHEMA_VERSION = 1

# ---- limits; no option relaxes them, and both ends are allowed
SIDE_M = (2.0, 20.0)
HEIGHT_M = (1.8, 8.0)
DAMPING_RATIO = (0.01, 0.25)
MAX_FREQ_HZ = (60.0, 200.0)
LIMITER_DB = (-12.0, -0.1)
PORT_TUNING_HZ = (5.0, 200.0)               # what the linter accepts
SUBSONIC_FLOOR_HZ = 18.0
SUBSONIC_PORT_SHARE = 0.75
ENCLOSURE_TYPES = ('sealed', 'ported')

# ---- model
MAX_INDEX = 6
GRID_START_HZ = 20
MEDIAN_START_HZ = 30
NODE_TOLERANCE = 1e-12                      # a cosine below this is a node: cos(pi / 2) is not quite 0 in floats
PRESSURE_FLOOR = 1e-15                      # keeps the logarithm of a perfect null finite

# ---- trims
MAX_TRIMS = 3
TRIM_START_HZ = 25
TRIM_THRESHOLD_DB = 3.0
MAX_CUT_DB = 9.0
TRIM_Q = (3.0, 10.0)

# ---- flags
SUB_PLACEMENT_SMOOTH = 'SUB_PLACEMENT_SMOOTH'
DEAD_CENTER_MODAL_NULL_WARN = 'DEAD_CENTER_MODAL_NULL_WARN'
CORNER_MAX_MODE_EXCITATION_INFO = 'CORNER_MAX_MODE_EXCITATION_INFO'
MODAL_PEAKS_TRIMMED_CUT_ONLY = 'MODAL_PEAKS_TRIMMED_CUT_ONLY'
BETTER_PHYSICAL_SPOT_FOUND = 'BETTER_PHYSICAL_SPOT_FOUND'
NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED = 'NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED'
SMOOTH_STD_DB, SMOOTH_NULL_DB = 4.5, -12.0
DEEP_NULL_DB = -15.0
CENTER_SHARE = (0.42, 0.58)
CORNER_DISTANCE_M = 0.5
BETTER_SPOT_DB = 1.0

SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

DEFAULTS = {
    'length_m': 6.5, 'width_m': 6.0, 'height_m': 2.7,
    'sub_xyz_m': (0.3, 0.3, 0.3), 'listener_xyz_m': (4.2, 2.4, 1.2),
    'modal_damping_ratio': 0.04, 'max_freq_hz': 120.0,
    'enclosure_type': 'sealed', 'fb_hz': None, 'sub_hpf_hz': None,
    'limiter_db': -1.0, 'speed_of_sound_mps': 343.0, 'boost_modal_null': False,
}
PRESETS = {
    'two_car_front_corner_high_output_trimmed': {
        'description': 'Two-car garage, sealed sub in the front corner: every mode excited, peaks cut.'},
    'two_car_quarter_wall_smooth_balanced': {
        'description': 'Two-car garage, sealed sub at a quarter of the front wall, judged up to an 80 Hz crossover.',
        'sub_xyz_m': (0.0, 1.5, 0.3), 'listener_xyz_m': (3.8, 2.0, 1.5), 'max_freq_hz': 80.0},
    'two_car_dead_center_null_disaster_warn': {
        'description': 'Two-car garage, sub in the middle of the floor: it sits in the null of every odd mode.',
        'sub_xyz_m': (3.25, 3.0, 0.3)},
    'one_car_ported_30hz_mid_front_wall_guarded': {
        'description': 'One-car garage, ported sub tuned to 30 Hz at the middle of the front wall, subsonic guard.',
        'length_m': 6.0, 'width_m': 3.6, 'height_m': 2.6, 'sub_xyz_m': (0.3, 1.8, 0.3),
        'listener_xyz_m': (4.0, 1.4, 1.2), 'enclosure_type': 'ported', 'fb_hz': 30.0},
    'unsafe_boost_modal_null': {
        'description': 'Refused: asks for a boost into a modal null.', 'unsafe': True, 'boost_modal_null': True},
    'unsafe_sub_outside_room_bounds': {
        'description': 'Refused: the sub is behind the back wall.', 'unsafe': True, 'sub_xyz_m': (7.2, 1.0, 0.3)},
}
DEFAULT_PRESET = 'two_car_front_corner_high_output_trimmed'


class SubPlacementError(ValueError):
    """A refused input. The message starts with the name of the field."""


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits=None):
    """A finite float inside ``limits``; bools, texts, NaN and infinities are refused."""
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise SubPlacementError(f'{field}: must be a finite number')
    if limits and not limits[0] <= value <= limits[1]:
        raise SubPlacementError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}, not {value:g}')
    return float(value) + 0.0               # no -0.0


def _point(value, field, room):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise SubPlacementError(f'{field}: must be three numbers, x y z')
    point = tuple(_number(item, f'{field}.{axis}') for axis, item in zip('xyz', value))
    for axis, item, size in zip('xyz', point, room):
        if not 0 <= item <= size:
            raise SubPlacementError(f'{field}.{axis}: {item:g} m is outside the room, 0 to {size:g} m')
    return point


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest high-pass corner that is accepted: 18 Hz, and for a port also 0.75 of its tuning."""
    if enclosure_type == 'ported':
        return max(SUBSONIC_FLOOR_HZ, SUBSONIC_PORT_SHARE * fb_hz)
    return SUBSONIC_FLOOR_HZ


def validate(**values):
    """The checked inputs, with ``DEFAULTS`` for what is not given. Raises SubPlacementError."""
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise SubPlacementError(f"{unknown[0]}: unknown field; allowed: {', '.join(DEFAULTS)}")
    values = {**DEFAULTS, **values}
    if type(values['boost_modal_null']) is not bool:
        raise SubPlacementError('boost_modal_null: must be true or false')
    if values['boost_modal_null']:
        raise SubPlacementError('boost_modal_null: refused. A modal null is a cancellation in the room: a boost costs '
                                'amplifier power and cone travel and does not fill it. Move the sub or the listener')
    length = _number(values['length_m'], 'length_m', SIDE_M)
    width = _number(values['width_m'], 'width_m', SIDE_M)
    height = _number(values['height_m'], 'height_m', HEIGHT_M)
    room = (length, width, height)
    speed = _number(values['speed_of_sound_mps'], 'speed_of_sound_mps')
    if speed <= 0:
        raise SubPlacementError('speed_of_sound_mps: must be above 0')
    result = {'length_m': length, 'width_m': width, 'height_m': height,
              'sub_xyz_m': _point(values['sub_xyz_m'], 'sub_xyz_m', room),
              'listener_xyz_m': _point(values['listener_xyz_m'], 'listener_xyz_m', room),
              'modal_damping_ratio': _number(values['modal_damping_ratio'], 'modal_damping_ratio', DAMPING_RATIO),
              'max_freq_hz': _number(values['max_freq_hz'], 'max_freq_hz', MAX_FREQ_HZ)}
    kind, tuning, corner = values['enclosure_type'], values['fb_hz'], values['sub_hpf_hz']
    if not isinstance(kind, str) or kind not in ENCLOSURE_TYPES:
        raise SubPlacementError(f"enclosure_type: must be one of {', '.join(ENCLOSURE_TYPES)}")
    if kind == 'ported':
        if tuning is None:
            raise SubPlacementError('fb_hz: a ported enclosure needs its port tuning for the subsonic high-pass')
        tuning = _number(tuning, 'fb_hz', PORT_TUNING_HZ)
    elif tuning is not None:
        raise SubPlacementError('fb_hz: only a ported enclosure has a port tuning; set enclosure_type to ported')
    floor = subsonic_floor_hz(kind, tuning)
    corner = (floor if kind == 'ported' else 20.0) if corner is None else _number(corner, 'sub_hpf_hz')
    if corner < floor:
        raise SubPlacementError(f'sub_hpf_hz: {corner:g} Hz is below the subsonic floor of {floor:g} Hz for this '
                                f'{kind} enclosure')
    if corner >= result['max_freq_hz']:
        raise SubPlacementError(f"sub_hpf_hz: {corner:g} Hz must be below max_freq_hz, {result['max_freq_hz']:g} Hz")
    return {**result, 'enclosure_type': kind, 'fb_hz': tuning, 'sub_hpf_hz': corner,
            'limiter_db': _number(values['limiter_db'], 'limiter_db', LIMITER_DB),
            'speed_of_sound_mps': speed, 'boost_modal_null': False}


def preset_values(name):
    """The input fields of a preset, without its description."""
    if not isinstance(name, str) or name not in PRESETS:
        raise SubPlacementError(f"preset: unknown; choose one of {', '.join(PRESETS)}")
    return {key: value for key, value in PRESETS[name].items() if key in DEFAULTS}


# ---- physics -------------------------------------------------------------------------------------
def mode_frequency_hz(indexes, room, speed=343.0):
    return speed / 2 * math.sqrt(sum((index / size) ** 2 for index, size in zip(indexes, room)))


def mode_weight(indexes):
    return math.sqrt(2) ** sum(index > 0 for index in indexes)


def eigenfunction(indexes, point, room):
    """phi of a rigid-wall mode at a point; exactly 0 on a nodal plane."""
    value = 1.0
    for index, position, size in zip(indexes, point, room):
        factor = math.cos(index * math.pi * position / size)
        value *= 0.0 if abs(factor) < NODE_TOLERANCE else factor
    return value


def enumerate_modes(room, max_freq_hz, speed=343.0):
    """[(frequency, (nx, ny, nz))] in ascending order."""
    modes = []
    for indexes in itertools.product(range(MAX_INDEX + 1), repeat=3):
        freq = mode_frequency_hz(indexes, room, speed)
        if any(indexes) and freq <= max_freq_hz:
            modes.append((freq, indexes))
    return sorted(modes)


def mode_kind(indexes):
    return ('axial', 'tangential', 'oblique')[sum(index > 0 for index in indexes) - 1]


def _excitations(modes, sub, listener, room):
    """[(f_m, phi(sub) phi(listener) w)]"""
    return [(freq, eigenfunction(indexes, sub, room) * eigenfunction(indexes, listener, room) * mode_weight(indexes))
            for freq, indexes in modes]


def _pressure(freq, excitations, damping):
    return sum((amount / complex(mode * mode - freq * freq, 2 * damping * mode * freq)
                for mode, amount in excitations if amount), 0j)


def transfer_function(freq, modes, sub, listener, room, damping):
    """The complex P(f) of the module docstring."""
    return _pressure(freq, _excitations(modes, sub, listener, room), damping)


def frequency_grid(max_freq_hz):
    return list(range(GRID_START_HZ, math.floor(max_freq_hz) + 1))


def _normalized(grid, levels):
    middle = statistics.median(level for freq, level in zip(grid, levels) if freq >= MEDIAN_START_HZ)
    return [level - middle for level in levels]


def response_curve(modes, sub, listener, room, damping, max_freq_hz):
    """(grid, normalized levels in dB), or None if no mode couples the two points."""
    excitations = _excitations(modes, sub, listener, room)
    if not any(amount for _, amount in excitations):
        return None
    grid = frequency_grid(max_freq_hz)
    return grid, _normalized(grid, [20 * math.log10(max(abs(_pressure(freq, excitations, damping)), PRESSURE_FLOOR))
                                    for freq in grid])


def local_peaks(levels):
    """Indexes of the interior local maxima."""
    return [i for i in range(1, len(levels) - 1) if levels[i - 1] < levels[i] >= levels[i + 1]]


def local_dips(levels):
    return local_peaks([-level for level in levels])


def curve_metrics(grid, levels):
    peak = max(local_peaks(levels) or range(len(levels)), key=lambda i: levels[i])
    dip = min(local_dips(levels) or range(len(levels)), key=lambda i: levels[i])
    return {'modal_std_db': round(statistics.pstdev(levels), 3),
            'worst_peak_db': round(max(0.0, levels[peak]), 2), 'worst_peak_hz': grid[peak],
            'worst_null_db': round(min(0.0, levels[dip]), 2) + 0.0, 'worst_null_hz': grid[dip]}


# ---- placement -----------------------------------------------------------------------------------
def candidate_spots(room, z):
    length, width, height = room
    z = min(max(z, 0.0), height)
    return {'front_corner': (0.0, 0.0, z), 'quarter_width_front_wall': (0.0, 0.25 * width, z),
            'mid_front_wall': (0.0, 0.5 * width, z), 'mid_side_wall': (0.5 * length, 0.0, z),
            'room_center_bad': (0.5 * length, 0.5 * width, z)}


def near_room_center(point, room):
    return all(CENTER_SHARE[0] <= item / size <= CENTER_SHARE[1] for item, size in zip(point[:2], room))


def near_corner(point, room):
    """Within 0.5 m of the nearest wall in x and in y, and of the floor or ceiling in z."""
    return all(min(item, size - item) <= CORNER_DISTANCE_M for item, size in zip(point, room))


def rank_candidates(setup, modes, room):
    """The five spots, smoothest first. A spot that excites nothing at the listener has no metrics and comes last."""
    rows = []
    for name, spot in candidate_spots(room, setup['sub_xyz_m'][2]).items():
        curve = response_curve(modes, spot, setup['listener_xyz_m'], room, setup['modal_damping_ratio'],
                               setup['max_freq_hz'])
        metrics = curve_metrics(*curve) if curve else dict.fromkeys(
            ('modal_std_db', 'worst_peak_db', 'worst_peak_hz', 'worst_null_db', 'worst_null_hz'))
        rows.append({'name': name, 'sub_xyz_m': list(spot), **metrics})
    rows.sort(key=lambda row: (row['modal_std_db'] is None, row['modal_std_db'] or 0.0))
    return [{'rank': rank, **row} for rank, row in enumerate(rows, 1)]


# ---- trims ---------------------------------------------------------------------------------------
def _half_width(grid, levels, peak, step):
    """Distance in Hz to 3 dB below the peak on one side, or None if the curve turns up or ends before."""
    goal, i = levels[peak] - 3.0, peak
    while 0 <= i + step < len(levels) and levels[i + step] <= levels[i]:
        i += step
        if levels[i] <= goal:
            before = levels[i - step]
            return abs(i - peak) - 1 + (before - goal) / (before - levels[i])
    return None


def peak_q(grid, levels, peak):
    """Center / -3 dB bandwidth, limited to 3..10. A side without a -3 dB point counts like the other one."""
    sides = [side for side in (_half_width(grid, levels, peak, step) for step in (-1, 1)) if side is not None]
    if not sides:
        return TRIM_Q[0]
    return round(min(max(grid[peak] / (2 * sum(sides) / len(sides)), TRIM_Q[0]), TRIM_Q[1]), 2)


def modal_trims(grid, levels):
    """Up to 3 cuts for the highest local peaks above +3 dB from 25 Hz, highest first."""
    peaks = [i for i in local_peaks(levels) if grid[i] >= TRIM_START_HZ and levels[i] > TRIM_THRESHOLD_DB]
    trims = []
    for i in sorted(peaks, key=lambda i: (-levels[i], grid[i]))[:MAX_TRIMS]:
        peak_db = round(levels[i], 2)
        trims.append({'type': 'Peaking', 'freq_hz': float(grid[i]), 'q': peak_q(grid, levels, i),
                      'gain_db': -min(MAX_CUT_DB, peak_db), 'peak_db': peak_db})
    return trims


# ---- configuration -------------------------------------------------------------------------------
def _config(setup, trims):
    filters = {'sub_subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': setup['sub_hpf_hz'], 'order': 4}}}
    for number, trim in enumerate(trims, 1):
        filters[f'sub_modal_trim_{number}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': trim['freq_hz'], 'q': trim['q'], 'gain': trim['gain_db']}}
    filters['sub_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'], 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 1, 'format': 'S32_LE'}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(filters)}]}


def assert_config_safe(config, setup):
    """Raise SubPlacementError unless the chain is high-pass, 0 to 3 cuts, limiter last, all inside the limits."""
    def require(condition, message):
        if not condition:
            raise SubPlacementError(f'config: {message}')

    filters, pipeline = config['filters'], config['pipeline']
    require(len(pipeline) == 1 and pipeline[0]['names'] == list(filters) and pipeline[0]['channels'] == [0],
            'every filter must be in the one pipeline step, in order')
    first, *trims, last = filters.values()
    require(first['parameters'].get('type') == 'ButterworthHighpass'
            and first['parameters']['freq'] >= subsonic_floor_hz(setup['enclosure_type'], setup['fb_hz']),
            'the subsonic high-pass is missing or too low')
    require(last['type'] == 'Limiter' and LIMITER_DB[0] <= last['parameters']['clip_limit'] <= LIMITER_DB[1],
            'the limiter must be last, from -12 to -0.1 dBFS')
    require(len(trims) <= MAX_TRIMS, 'too many trims')
    for trim in trims:
        values = trim['parameters']
        require(values.get('type') == 'Peaking' and -MAX_CUT_DB <= values['gain'] <= 0
                and TRIM_Q[0] <= values['q'] <= TRIM_Q[1], 'a trim must be a cut of at most 9 dB with a Q of 3 to 10')


def lint_config(config, setup):
    ported = {'ported_sub_channels': [0], 'port_tuning_hz': setup['fb_hz']} if setup['fb_hz'] else {}
    return lint_dsp_config(config, **ported)


# ---- report --------------------------------------------------------------------------------------
def _flags(setup, room, metrics, trims, improvement):
    centered = near_room_center(setup['sub_xyz_m'], room) or near_room_center(setup['listener_xyz_m'], room)
    checks = (
        (SUB_PLACEMENT_SMOOTH, metrics['modal_std_db'] <= SMOOTH_STD_DB and metrics['worst_null_db'] > SMOOTH_NULL_DB),
        (DEAD_CENTER_MODAL_NULL_WARN, metrics['worst_null_db'] <= DEEP_NULL_DB or centered),
        (CORNER_MAX_MODE_EXCITATION_INFO, near_corner(setup['sub_xyz_m'], room)),
        (MODAL_PEAKS_TRIMMED_CUT_ONLY, bool(trims)),
        (BETTER_PHYSICAL_SPOT_FOUND, improvement >= BETTER_SPOT_DB),
        (NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED, True))
    return [name for name, active in checks if active]


def analyze(preset=None, **values):
    """The report of a preset (or the defaults) with single fields replaced. Raises SubPlacementError."""
    setup = validate(**{**(preset_values(preset) if preset is not None else {}), **values})
    room = (setup['length_m'], setup['width_m'], setup['height_m'])
    speed, limit = setup['speed_of_sound_mps'], setup['max_freq_hz']
    modes = enumerate_modes(room, limit, speed)
    if not modes:
        raise SubPlacementError(f'max_freq_hz: this room has no mode up to {limit:g} Hz, so there is nothing to place '
                                'or trim; raise max_freq_hz')
    curve = response_curve(modes, setup['sub_xyz_m'], setup['listener_xyz_m'], room, setup['modal_damping_ratio'], limit)
    if curve is None:
        raise SubPlacementError(f'sub_xyz_m: every mode up to {limit:g} Hz has a null at the sub or at the listener; '
                                'move one of them')
    grid, levels = curve
    metrics, trims = curve_metrics(grid, levels), modal_trims(grid, levels)
    cuts = [peaking_response_db(grid, trim['freq_hz'], trim['gain_db'], trim['q'], SAMPLE_RATE_HZ) for trim in trims]
    trimmed = _normalized(grid, [sum(parts) for parts in zip(levels, *cuts)])
    ranking = rank_candidates(setup, modes, room)
    best = ranking[0]
    improvement = 0.0 if best['modal_std_db'] is None else round(metrics['modal_std_db'] - best['modal_std_db'], 3)
    config = _config(setup, trims)
    assert_config_safe(config, setup)
    text = to_yaml(config) + '\n'
    lint = lint_config(parse_emitted_yaml(text), setup)     # the text itself is what gets checked
    if lint['violations'] or lint['warnings']:
        raise SubPlacementError(f"config: refused by dsp_linter: {' '.join(lint['violations'] + lint['warnings'])}")
    notes = []
    if best['name'] == 'room_center_bad':
        notes.append('The smoothest spot by standard deviation is the room center, only because the odd modes are '
                     'missing there. It gives less output and is rarely practical: prefer the best wall spot.')
    if (MAX_INDEX + 1) * speed / (2 * max(room)) <= limit:
        notes.append(f'Modes with an index above {MAX_INDEX} fall below max_freq_hz in this room and are left out: '
                     'the upper part of the curve is incomplete.')
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'preset': preset,
            'inputs': {key: list(item) if isinstance(item, tuple) else item for key, item in setup.items()},
            'modes': [{'indexes': list(indexes), 'kind': mode_kind(indexes), 'freq_hz': round(freq, 3)}
                      for freq, indexes in modes],
            'mode_count': len(modes), 'metrics': metrics,
            'response': {'freq_hz': grid, 'level_db': [round(level, 2) + 0.0 for level in levels]},
            'trims': trims, 'predicted_after_trims': curve_metrics(grid, trimmed),
            'candidates': ranking, 'recommended_spot': best['name'],
            'recommended_wall_spot': next(row['name'] for row in ranking if row['name'] != 'room_center_bad'),
            'improvement_db': improvement, 'flags': _flags(setup, room, metrics, trims, improvement), 'notes': notes,
            'camilladsp_config': config, 'camilladsp_yaml': text,
            'dsp_linter': {key: lint[key] for key in ('verdict', 'safe', 'violations', 'warnings')},
            'safety_note': SAFETY_NOTE}


def build_camilladsp_config(preset=None, **values):
    return analyze(preset, **values)['camilladsp_config']


def emit_yaml(preset=None, **values):
    return analyze(preset, **values)['camilladsp_yaml']


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    def point(values):
        return '({})'.format(', '.join(f'{value:g}' for value in values))

    def numbers(row):
        if row['modal_std_db'] is None:
            return 'no mode reaches the listener'
        return (f"std {row['modal_std_db']:5.2f} dB  peak {row['worst_peak_db']:+6.2f} dB at {row['worst_peak_hz']} Hz"
                f"  null {row['worst_null_db']:+6.2f} dB at {row['worst_null_hz']} Hz")

    inputs, lint = report['inputs'], report['dsp_linter']
    lines = [f"Room {inputs['length_m']:g} x {inputs['width_m']:g} x {inputs['height_m']:g} m, {report['mode_count']} "
             f"modes up to {inputs['max_freq_hz']:g} Hz",
             f"Sub {point(inputs['sub_xyz_m'])}, listener {point(inputs['listener_xyz_m'])}, {inputs['enclosure_type']}",
             f"  as placed    {numbers(report['metrics'])}",
             f"  after trims  {numbers(report['predicted_after_trims'])}", 'Spots, smoothest first:']
    lines += [f"  {row['rank']}. {row['name']:<25}{numbers(row)}" for row in report['candidates']]
    lines += [f"Recommended: {report['recommended_spot']} ({report['improvement_db']:+.2f} dB smoother than as placed)",
              f"Chain: high-pass {inputs['sub_hpf_hz']:g} Hz, {len(report['trims'])} cuts, "
              f"limiter {inputs['limiter_db']:g} dBFS"]
    lines += [f"  {trim['freq_hz']:g} Hz  Q {trim['q']:g}  {trim['gain_db']:.2f} dB" for trim in report['trims']]
    lines += [f"dsp_linter: {lint['verdict']}, {len(lint['violations'])} violations, {len(lint['warnings'])} warnings",
              'Flags:', *(f'  {name}' for name in report['flags'])]
    lines += [f'Note: {note}' for note in report['notes']]
    return '\n'.join([*lines, report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.sub_placement_modal_engine', allow_abbrev=False,
                                     description='Subwoofer placement by 3D room modes, with cut-only trims.')
    parser.add_argument('--preset', help=f'default: {DEFAULT_PRESET}')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='the whole report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='only the CamillaDSP configuration')
    output.add_argument('--list-presets', action='store_true')
    for field in DEFAULTS:
        option = '--' + field.replace('_', '-')
        if field == 'boost_modal_null':
            parser.add_argument(option, action='store_true', default=None, help='always refused')
        elif field == 'enclosure_type':
            parser.add_argument(option, help=' or '.join(ENCLOSURE_TYPES))
        elif field.endswith('_xyz_m'):
            parser.add_argument(option, type=float, nargs=3, metavar=('X', 'Y', 'Z'))
        else:
            parser.add_argument(option, type=float, metavar='NUMBER')
    return parser


def main(argv=None):
    options = _parser().parse_args(argv)
    if options.list_presets:
        for name, preset in PRESETS.items():
            print(f"{name:<45}{'unsafe' if preset.get('unsafe') else 'safe':<8}{preset['description']}")
        return 0
    values = {field: getattr(options, field) for field in DEFAULTS if getattr(options, field) is not None}
    try:
        report = analyze(DEFAULT_PRESET if options.preset is None else options.preset, **values)
    except SubPlacementError as error:
        print(f'REFUSED: {error}', file=sys.stderr)
        return 2
    if options.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    elif options.emit_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
