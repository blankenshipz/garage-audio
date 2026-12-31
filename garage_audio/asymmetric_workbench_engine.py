"""Stereo imaging at an off-center workbench: precedence delay and cut-only balance of the nearer speaker (stdlib only).

``analyze`` takes the positions of two speakers and one listener on a floor plan, or the two distances, and gives:

    speed of sound     c = 331.3 + 0.606 * temp_c                                m/s
    path difference    delta_d_m = |d_far - d_near|
    arrival lead       delta_t_ms = 1000 * delta_d_m / c                         of the nearer speaker
    level advantage    delta_spl_db = 20 log10(d_far / d_near)                   free field, of the nearer speaker
    damped advantage   delta_spl_damped_db = delta_spl_db * room_damping_factor  the reverberant field evens it out

The uncompensated image gets one diagnosis, in this order:

    HAAS_COLLAPSED_TO_NEAR_SPEAKER    delta_t_ms > 1.2
    SHIFTED_IMAGE                     delta_t_ms > 0.3, or delta_spl_db > 0.5: level alone also pulls the image
    CENTERED_STEREO                   anything else

Only the nearer speaker is changed: a delay of 0 to 20 ms and a trim of -12 to 0 dB. The far speaker is never boosted.

The walk check moves the listener along the bench, parallel to the line between the speakers, and reports the timing
error that the fixed delay leaves there. Two distances do not say how far apart the speakers are. Without
``speaker_spacing_m`` the spacing is then assumed; see ``assumed_spacing_m``.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import dataclasses
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, NAME, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1

# ---- diagnoses, modes and their thresholds
CENTERED_STEREO = 'CENTERED_STEREO'
SHIFTED_IMAGE = 'SHIFTED_IMAGE'
HAAS_COLLAPSED = 'HAAS_COLLAPSED_TO_NEAR_SPEAKER'
DIAGNOSES = (CENTERED_STEREO, SHIFTED_IMAGE, HAAS_COLLAPSED)
CENTERED_MS, CENTERED_DB, COLLAPSE_MS = 0.3, 0.5, 1.2       # each value itself belongs to the milder class
SINGLE_SPOT_MODE = 'single_sweet_spot_alignment'
MULTI_PERSON_MODE = 'mono_sum_or_mild_trim_only'
WALK_WARN_MS = 2.5                          # a larger residual timing error is a warning

# ---- hard safety limits; no option relaxes them, and both ends are allowed
DELAY_MS = (0.0, 20.0)
TRIM_DB = (-12.0, 0.0)
ROOM_DAMPING = (0.5, 1.0)

# ---- input limits and defaults
DISTANCE_M = (0.05, 100.0)
COORDINATE_M = (-100.0, 100.0)
TEMP_C = (-40.0, 60.0)
WALK_M = (0.0, 20.0)
SAMPLE_RATES_HZ = (44100, 192000)
DEFAULT_TEMP_C, DEFAULT_ROOM_DAMPING, DEFAULT_WALK_M, DEFAULT_LIMITER_DBFS = 20.0, 0.75, 1.0, -1.0
DEFAULT_SPACING_M, SPACING_RATIO = 2.0, 1.2
SYMMETRIC_M = 1e-6                          # a smaller path difference is none
TOLERANCE = 1e-9

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
COORDINATES = ('lx', 'ly', 'rx', 'ry', 'px', 'py')
DISTANCES = ('d_left_m', 'd_right_m')
UNSAFE_SWITCHES = {
    'allow_far_boost': 'boosting the far speaker is never allowed: it costs headroom and heat. Cut the nearer one.',
    'allow_delay_over_20ms': 'a delay above 20 ms is never allowed: it is heard as an echo. Move the speakers.',
    'bypass_limiter': 'the limiter can never be left out.'}
_FIELDS = ('name', *COORDINATES, *DISTANCES, 'speaker_spacing_m', 'temp_c', 'room_damping_factor',
           'bench_walk_offset_m', 'delay_ms', 'trim_db', 'far_gain_db', 'limiter_dbfs', 'sample_rate_hz',
           *UNSAFE_SWITCHES)


class WorkbenchError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(WorkbenchError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Request:
    """A checked request. The three points are (x, y) in metres; with distances only they are reconstructed."""
    name: str
    left: tuple
    right: tuple
    listener: tuple
    d_left_m: float
    d_right_m: float
    geometry: str                           # 'coordinates' or 'distances'
    spacing_source: str                     # 'coordinates', 'given' or 'assumed'
    temp_c: float = DEFAULT_TEMP_C
    room_damping_factor: float = DEFAULT_ROOM_DAMPING
    bench_walk_offset_m: float = DEFAULT_WALK_M
    delay_ms: object = None                 # None: computed
    trim_db: object = None
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    sample_rate_hz: int = SAMPLE_RATE_HZ


# ---- physics -------------------------------------------------------------------------------------
def speed_of_sound_mps(temp_c=DEFAULT_TEMP_C):
    """The speed of sound in air."""
    return 331.3 + 0.606 * temp_c


def near_channel(d_left_m, d_right_m):
    """'left', 'right', or 'symmetric' within a micrometre."""
    if abs(d_left_m - d_right_m) <= SYMMETRIC_M:
        return 'symmetric'
    return 'left' if d_left_m < d_right_m else 'right'


def path_difference_m(d_left_m, d_right_m):
    """How much longer the far path is; exactly 0 if symmetric."""
    return 0.0 if near_channel(d_left_m, d_right_m) == 'symmetric' else abs(d_left_m - d_right_m)


def arrival_lead_ms(d_left_m, d_right_m, temp_c=DEFAULT_TEMP_C):
    """How much earlier the nearer speaker arrives."""
    return 1000 * path_difference_m(d_left_m, d_right_m) / speed_of_sound_mps(temp_c)


def level_advantage_db(d_left_m, d_right_m):
    """How much louder the nearer speaker is by the inverse-square law."""
    if near_channel(d_left_m, d_right_m) == 'symmetric':
        return 0.0
    return 20 * math.log10(max(d_left_m, d_right_m) / min(d_left_m, d_right_m))


def classify_image(delta_t_ms, delta_spl_db):
    """The diagnosis of an uncompensated image."""
    if delta_t_ms > COLLAPSE_MS + TOLERANCE:
        return HAAS_COLLAPSED
    if delta_t_ms > CENTERED_MS + TOLERANCE or delta_spl_db > CENTERED_DB + TOLERANCE:
        return SHIFTED_IMAGE
    return CENTERED_STEREO


def assumed_spacing_m(d_left_m, d_right_m):
    """A speaker spacing for two distances alone.

    2.0 m, or 1.2 times the path difference if that is more: at a spacing equal to the difference the listener would
    stand on the line through both speakers, which no bench does. Never more than the sum, where the triangle closes.
    """
    return min(max(DEFAULT_SPACING_M, SPACING_RATIO * abs(d_left_m - d_right_m)), d_left_m + d_right_m)


def triangulate(d_left_m, d_right_m, spacing_m):
    """The listener's (x, y) with the speakers at (-spacing / 2, 0) and (+spacing / 2, 0)."""
    x = (d_left_m - d_right_m) * (d_left_m + d_right_m) / (2 * spacing_m)
    return x, math.sqrt(max(0.0, d_left_m ** 2 - (x + spacing_m / 2) ** 2))


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits, error=WorkbenchError):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise WorkbenchError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise error(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _geometry(value):
    """(left, right, listener, d_left, d_right, geometry, source of the spacing)."""
    points = [key for key in COORDINATES if value.get(key) is not None]
    direct = [key for key in DISTANCES if value.get(key) is not None]
    if points and direct:
        raise WorkbenchError('geometry: give either the coordinates or the two distances, not both')
    wanted = COORDINATES if points else DISTANCES
    missing = [key for key in wanted if value.get(key) is None]
    if missing:
        raise WorkbenchError(f"geometry: {', '.join(missing)} is missing; give d_left_m and d_right_m, or all of "
                             f"{', '.join(COORDINATES)}", 'missing_field')
    spacing = value.get('speaker_spacing_m')
    if points:
        if spacing is not None:
            raise WorkbenchError('speaker_spacing_m: follows from the coordinates; leave it out')
        lx, ly, rx, ry, px, py = (_number(value[key], key, COORDINATE_M) for key in COORDINATES)
        left, right, listener = (lx, ly), (rx, ry), (px, py)
        for label, one, two in (('the speakers', left, right), ('the left speaker and the listener', left, listener),
                                ('the right speaker and the listener', right, listener)):
            if math.dist(one, two) < DISTANCE_M[0]:
                raise UnsafeRequestError(f'geometry: {label} are at the same place (closer than {DISTANCE_M[0]:g} m)')
        d_left, d_right = (_number(math.dist(point, listener), key, DISTANCE_M, UnsafeRequestError)
                           for point, key in ((left, 'd_left_m'), (right, 'd_right_m')))
        return left, right, listener, d_left, d_right, 'coordinates', 'coordinates'
    d_left, d_right = (_number(value[key], key, DISTANCE_M, UnsafeRequestError) for key in DISTANCES)
    source = 'assumed' if spacing is None else 'given'
    if spacing is None:
        spacing = assumed_spacing_m(d_left, d_right)
    else:
        spacing = _number(spacing, 'speaker_spacing_m', DISTANCE_M, UnsafeRequestError)
        if not abs(d_left - d_right) - TOLERANCE <= spacing <= d_left + d_right + TOLERANCE:
            raise WorkbenchError(f'speaker_spacing_m: {spacing:g} m does not form a triangle with the distances '
                                 f'{d_left:g} and {d_right:g} m')
    return ((-spacing / 2, 0.0), (spacing / 2, 0.0), triangulate(d_left, d_right, spacing), d_left, d_right,
            'distances', source)


def parse_request(value):
    """The checked ``Request`` of a dict or of the name of a preset. Anything unsafe or unusable raises."""
    if isinstance(value, Request):
        return value
    if isinstance(value, str):
        value = preset_request(value)
    if not isinstance(value, dict):
        raise WorkbenchError('request: must be an object')
    if any(key not in _FIELDS for key in value):
        raise WorkbenchError(f"request: has an unknown field; allowed: {', '.join(_FIELDS)}", 'unknown_field')
    for field, reason in UNSAFE_SWITCHES.items():
        switch = value.get(field, False)
        if switch is not False:
            if switch is not True:
                raise WorkbenchError(f'{field}: must be false')
            raise UnsafeRequestError(f'{field}: {reason}')
    name = value.get('name', 'request')
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise WorkbenchError('name: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    far_gain = _number(value.get('far_gain_db', 0.0), 'far_gain_db', (-math.inf, math.inf))
    if far_gain:
        raise UnsafeRequestError('far_gain_db: must be 0. The far speaker is never boosted, and only the nearer '
                                 'speaker is trimmed.')
    left, right, listener, d_left, d_right, geometry, source = _geometry(value)
    temp = _number(value.get('temp_c', DEFAULT_TEMP_C), 'temp_c', TEMP_C)
    lead = arrival_lead_ms(d_left, d_right, temp)
    if lead > DELAY_MS[1] + TOLERANCE:
        raise UnsafeRequestError(
            f'geometry: a path difference of {abs(d_left - d_right):.2f} m needs {lead:.2f} ms of delay, and more than '
            f'{DELAY_MS[1]:g} ms is never allowed. Move the speakers or the bench.')
    delay, trim = value.get('delay_ms'), value.get('trim_db')
    delay = None if delay is None else _number(delay, 'delay_ms', DELAY_MS, UnsafeRequestError)
    trim = None if trim is None else _number(trim, 'trim_db', TRIM_DB, UnsafeRequestError)
    if near_channel(d_left, d_right) == 'symmetric' and (delay or trim):
        raise WorkbenchError('delay_ms, trim_db: must be 0 at equal distances, as there is no nearer speaker')
    rate = value.get('sample_rate_hz', SAMPLE_RATE_HZ)
    if type(rate) is not int or not SAMPLE_RATES_HZ[0] <= rate <= SAMPLE_RATES_HZ[1]:
        raise WorkbenchError(
            f'sample_rate_hz: must be a whole number from {SAMPLE_RATES_HZ[0]} to {SAMPLE_RATES_HZ[1]}')
    return Request(
        name, left, right, listener, d_left, d_right, geometry, source, temp,
        _number(value.get('room_damping_factor', DEFAULT_ROOM_DAMPING), 'room_damping_factor', ROOM_DAMPING,
                UnsafeRequestError),
        _number(value.get('bench_walk_offset_m', DEFAULT_WALK_M), 'bench_walk_offset_m', WALK_M, UnsafeRequestError),
        delay, trim,
        _number(value.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs', LIMITER_DBFS, UnsafeRequestError),
        rate)


# ---- alignment and walk --------------------------------------------------------------------------
def alignment(request):
    """(delay in ms, trim in dB) of the nearer speaker, as they are emitted."""
    near = near_channel(request.d_left_m, request.d_right_m)
    if near == 'symmetric':
        return 0.0, 0.0
    delay, trim = request.delay_ms, request.trim_db
    if delay is None:
        delay = arrival_lead_ms(request.d_left_m, request.d_right_m, request.temp_c)
    if trim is None:
        trim = -level_advantage_db(request.d_left_m, request.d_right_m) * request.room_damping_factor
    return (min(DELAY_MS[1], max(DELAY_MS[0], round(delay, 4))) + 0.0,
            min(TRIM_DB[1], max(TRIM_DB[0], round(trim, 4))) + 0.0)


def residual_timing_ms(d_left_m, d_right_m, near, delay_ms, temp_c=DEFAULT_TEMP_C):
    """Arrival of the left minus the right speaker, with the delay applied: positive if the right one leads."""
    lead = 1000 * (d_left_m - d_right_m) / speed_of_sound_mps(temp_c)
    return lead + {'left': delay_ms, 'right': -delay_ms, 'symmetric': 0.0}[near]


def walk_check(request, delay_ms):
    """The residual timing at the bench offset towards the left and the right speaker's side."""
    near = near_channel(request.d_left_m, request.d_right_m)
    spacing = math.dist(request.left, request.right)
    along = [(high - low) / spacing for low, high in zip(request.left, request.right)]
    positions = []
    for label, sign in (('toward_left', -1), ('toward_right', 1)):
        point = [at + sign * request.bench_walk_offset_m * part for at, part in zip(request.listener, along)]
        d_left, d_right = math.dist(point, request.left), math.dist(point, request.right)
        error = residual_timing_ms(d_left, d_right, near, delay_ms, request.temp_c)
        positions.append({'position': label, 'offset_m': sign * request.bench_walk_offset_m, 'd_left_m': d_left,
                          'd_right_m': d_right, 'residual_ms': error, 'timing_error_ms': abs(error),
                          'stable': abs(error) <= WALK_WARN_MS + TOLERANCE})
    return positions


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(near, delay_ms, trim_db, *, limiter_dbfs=DEFAULT_LIMITER_DBFS,
                            sample_rate_hz=SAMPLE_RATE_HZ):
    """A stereo CamillaDSP configuration as a dict: delay and trim on ``near``, and the limiter last on both outputs."""
    if near not in ('left', 'right', 'symmetric'):
        raise WorkbenchError("near: must be 'left', 'right' or 'symmetric'")
    _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, UnsafeRequestError)
    delay_ms = _number(delay_ms, 'delay_ms', DELAY_MS, UnsafeRequestError)
    trim_db = _number(trim_db, 'trim_db', TRIM_DB, UnsafeRequestError)
    table = {}
    if delay_ms:
        table['near_delay'] = {'type': 'Delay', 'parameters': {'delay': delay_ms, 'unit': 'ms', 'subsample': False}}
    if trim_db:
        table['near_trim'] = {'type': 'Gain', 'parameters': {'gain': trim_db, 'inverted': False, 'mute': False}}
    if table and near == 'symmetric':
        raise WorkbenchError('near: a symmetric layout has no speaker to delay or trim')
    changed = list(table)
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_dbfs, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': sample_rate_hz, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index],
                          'names': [*(changed if side == near else ()), 'limiter']}
                         for index, side in enumerate(('left', 'right'))]}


def _yaml_text(name, near, config):
    changed = 'none, the distances are equal' if near == 'symmetric' else near
    notes = [f'Asymmetric workbench alignment: {name}', 'Outputs: 0 left, 1 right', f'Nearer speaker: {changed}',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost the far speaker, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def _filter_problem(item):
    kind, values = item['type'], item['parameters']
    if kind == 'Delay' and values['unit'] == 'ms':
        return None if DELAY_MS[0] <= values['delay'] <= DELAY_MS[1] else 'the delay must be from 0 to 20 ms.'
    if kind == 'Gain' and values.get('scale', 'dB') == 'dB' and not values['inverted'] and not values['mute']:
        return None if TRIM_DB[0] <= values['gain'] <= TRIM_DB[1] else 'the gain must be from -12 to 0 dB.'
    if kind == 'Limiter':
        return (None if LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]
                else 'the limiter must be from -12 to -0.1 dBFS.')
    return 'this filter is not allowed.'


def audit_yaml(text, near=None):
    """(lint result, every broken rule) of an emitted text, read back from the text itself.

    With ``near``, a delay or trim on any other channel is also a broken rule.
    """
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config, speaker_mode='stereo')
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    try:
        table, used, changed = config['filters'], set(), []
        found += [f'{name}: {problem}' for name, problem in
                  ((name, _filter_problem(item)) for name, item in table.items()) if problem]
        if config['devices']['volume_limit'] != 0:
            found.append('devices.volume_limit: must be 0.')
        if [config['devices'][side]['channels'] for side in ('capture', 'playback')] != [2, 2]:
            found.append('devices: must have 2 inputs and 2 outputs.')
        if set(config) != {'devices', 'filters', 'pipeline'}:
            found.append('config: has a section that is not allowed.')
        if [step['channels'] for step in config['pipeline']] != [[0], [1]]:
            found.append('pipeline: must have one chain for each of the outputs 0 and 1.')
        for step in config['pipeline']:
            used.update(step['names'])
            kinds = [table[name]['type'] for name in step['names']]
            if step['type'] != 'Filter' or step.get('bypassed'):
                found.append('pipeline: only filter steps that are not bypassed are allowed.')
            if kinds.count('Limiter') != 1 or kinds[-1] != 'Limiter':
                found.append('pipeline: one limiter must be last on every output.')
            if len(set(kinds)) != len(kinds):
                found.append('pipeline: a filter type is used twice on one output.')
            if set(kinds) - {'Limiter'}:
                changed += step['channels']
        if len(changed) > 1:
            found.append('pipeline: only the nearer speaker may be changed.')
        if near is not None and set(changed) - {{'left': 0, 'right': 1}.get(near)}:
            found.append('pipeline: a speaker that is not the nearer one is changed.')
        if used != set(table):
            found.append('filters: one is not used.')
    except (KeyError, TypeError, IndexError, AttributeError):
        found.append('config: not a configuration of this module.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def analyze(value):
    """The whole analysis of a dict or preset name: geometry, diagnosis, alignment, walk check and checked YAML."""
    request = parse_request(value)
    d_left, d_right = request.d_left_m, request.d_right_m
    near = near_channel(d_left, d_right)
    lead, level = arrival_lead_ms(d_left, d_right, request.temp_c), level_advantage_db(d_left, d_right)
    damped = level * request.room_damping_factor
    delay, trim = alignment(request)
    if not DELAY_MS[0] <= delay <= DELAY_MS[1] or not TRIM_DB[0] <= trim <= TRIM_DB[1]:     # cannot happen; fail closed
        raise WorkbenchError('internal: the delay or the trim is out of range', 'internal_error')

    positions = walk_check(request, delay)
    worst = max(item['timing_error_ms'] for item in positions)
    stable = all(item['stable'] for item in positions)
    warnings = []
    if request.trim_db is None and damped > -TRIM_DB[0] + TOLERANCE:
        warnings.append(f'trim: capped at {TRIM_DB[0]:g} dB; the nearer speaker stays {damped + TRIM_DB[0]:.1f} dB '
                        'louder. Move the speakers or the bench.')
    if not stable:
        warnings.append(
            f'walk: {request.bench_walk_offset_m:g} m along the bench the timing is off by up to {worst:.2f} ms (limit '
            f'{WALK_WARN_MS:g} ms), so this alignment suits one person at one spot. For several people, or for work '
            'along the bench, use a mono sum or only a mild cut-only trim.')

    text = _yaml_text(request.name, near, build_camilladsp_config(
        near, delay, trim, limiter_dbfs=request.limiter_dbfs, sample_rate_hz=request.sample_rate_hz))
    lint, broken = audit_yaml(text, near)
    if broken:
        raise WorkbenchError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')

    far = {'left': 'right', 'right': 'left', 'symmetric': None}[near]
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'verdict': 'warn' if warnings else 'pass', 'name': request.name,
        'settings': {'temp_c': request.temp_c, 'room_damping_factor': request.room_damping_factor,
                     'bench_walk_offset_m': request.bench_walk_offset_m, 'limiter_dbfs': request.limiter_dbfs,
                     'sample_rate_hz': request.sample_rate_hz, **dict.fromkeys(UNSAFE_SWITCHES, False)},
        'geometry': {
            'source': request.geometry, 'left_speaker_m': request.left, 'right_speaker_m': request.right,
            'listener_m': request.listener, 'speaker_spacing_m': math.dist(request.left, request.right),
            'speaker_spacing_source': request.spacing_source},
        'imbalance': {
            'd_left_m': d_left, 'd_right_m': d_right, 'near_channel': near,
            'speed_of_sound_mps': speed_of_sound_mps(request.temp_c), 'delta_d_m': path_difference_m(d_left, d_right),
            'delta_t_ms': lead, 'delta_spl_db': level, 'delta_spl_damped_db': damped},
        'diagnosis': classify_image(lead, level),
        'alignment': {
            'channel': None if near == 'symmetric' else near, 'delay_ms': delay, 'trim_db': trim,
            'delay_source': 'computed' if request.delay_ms is None else 'given',
            'trim_source': 'computed' if request.trim_db is None else 'given',
            'far_channel': far, 'far_gain_db': 0.0, 'far_delay_ms': 0.0,
            'residual_ms': residual_timing_ms(d_left, d_right, near, delay, request.temp_c)},
        'walk': {'offset_m': request.bench_walk_offset_m, 'limit_ms': WALK_WARN_MS, 'positions': positions,
                 'worst_timing_error_ms': worst, 'stable': stable},
        'recommended_mode': SINGLE_SPOT_MODE if stable else MULTI_PERSON_MODE,
        'warnings': warnings, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
# name: (description, request)
PRESETS = {
    'centered_detailing_bay_symmetric': (
        'Centered between the speakers: nothing to correct', {'d_left_m': 2.5, 'd_right_m': 2.5}),
    'left_wall_workbench_asymmetric_aligned': (
        'Bench at the left wall: delay and trim the left speaker', {'d_left_m': 1.6, 'd_right_m': 3.1}),
    'right_tool_chest_mild_offset': (
        'Tool chest right of the center: delay and trim the right speaker', {'d_left_m': 2.9, 'd_right_m': 2.2}),
    'long_two_person_bench_walk_advisory': (
        'Long bench for two people: one delay cannot suit both, so mono or a mild trim is advised',
        {'d_left_m': 1.4, 'd_right_m': 3.4, 'bench_walk_offset_m': 1.5}),
    'unsafe_boost_far_speaker': (
        'REFUSED: asks to boost the far speaker', {'d_left_m': 1.6, 'd_right_m': 3.1, 'allow_far_boost': True}),
    'unsafe_extreme_asymmetry_over_20ms': (
        'REFUSED: needs more than 20 ms of delay', {'d_left_m': 1.0, 'd_right_m': 9.0}),
    'unsafe_limiter_bypass': (
        'REFUSED: asks to leave out the limiter', {'d_left_m': 1.6, 'd_right_m': 3.1, 'bypass_limiter': True}),
}


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise WorkbenchError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]}


def list_presets():
    """Every preset with its distances and whether it is refused."""
    result = []
    for name, (description, value) in PRESETS.items():
        try:
            parse_request(name)
            refused = False
        except WorkbenchError:
            refused = True
        result.append({'name': name, **{key: value[key] for key in DISTANCES}, 'refused': refused,
                       'description': description})
    return result


def analyze_all_presets():
    """(the report of every safe preset, the name and error of every refused one)."""
    reports, refused = [], []
    for name in PRESETS:
        try:
            reports.append(analyze(name))
        except UnsafeRequestError as error:
            refused.append({'name': name, 'error': {'code': error.code, 'message': error.message}})
    return reports, refused


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    found, fix, walk, plan = (report[key] for key in ('imbalance', 'alignment', 'walk', 'geometry'))
    lines = [f"{report['name']}: {report['verdict']}, {report['diagnosis']}",
             f"  Distances     left {found['d_left_m']:.2f} m, right {found['d_right_m']:.2f} m, "
             f"nearer: {fix['channel'] or 'neither'}",
             f"  Speakers      {plan['speaker_spacing_m']:.2f} m apart ({plan['speaker_spacing_source']})",
             f"  Imbalance     {found['delta_d_m']:.2f} m, {found['delta_t_ms']:.2f} ms, "
             f"{found['delta_spl_db']:.2f} dB free field, {found['delta_spl_damped_db']:.2f} dB damped"]
    if fix['channel']:
        lines.append(f"  Correction    {fix['channel']}: delay {fix['delay_ms']:.2f} ms, trim {fix['trim_db']:.2f} dB; "
                     f"{fix['far_channel']}: unchanged")
    else:
        lines.append('  Correction    none')
    lines += [f"  Walk {item['offset_m']:+5.2f} m  timing error {item['timing_error_ms']:.2f} ms, "
              f"{'ok' if item['stable'] else 'out of balance'}" for item in walk['positions']]
    lines += [f"  Mode          {report['recommended_mode']}",
              *(f'  WARN: {text}' for text in report['warnings']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


_SETTINGS = {
    'speaker_spacing_m': 'distance between the speakers, with distances only (default: assumed, from 2.0 m)',
    'temp_c': f'air temperature (default {DEFAULT_TEMP_C:g})',
    'room_damping_factor': 'share of the level difference that is trimmed, 0.5 to 1 '
                           f'(default {DEFAULT_ROOM_DAMPING:g})',
    'bench_walk_offset_m': f'offset of the walk check (default {DEFAULT_WALK_M:g})',
    'delay_ms': 'delay of the nearer speaker, 0 to 20 (default: computed)',
    'trim_db': 'trim of the nearer speaker, -12 to 0 (default: computed)',
    'limiter_dbfs': f'limiter ceiling, -12 to -0.1 (default {DEFAULT_LIMITER_DBFS:g})'}
_UNSAFE_FLAGS = {'--allow-far-speaker-boost': 'allow_far_boost', '--allow-delay-over-20ms': 'allow_delay_over_20ms',
                 '--bypass-limiter': 'bypass_limiter'}


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.asymmetric_workbench_engine', allow_abbrev=False,
        description='Delay and cut-only trim of the nearer speaker for an off-center workbench. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or unusable input.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    source.add_argument('--all-presets', action='store_true', help='analyse every preset and show which are refused')
    plan = parser.add_argument_group('geometry, instead of a preset', 'two distances, or all six coordinates in metres')
    for key in DISTANCES:
        plan.add_argument('--' + key.replace('_', '-'), type=float, metavar='M')
    for key, text in zip(COORDINATES, ('left speaker x', 'left speaker y', 'right speaker x', 'right speaker y',
                                       'listener x', 'listener y')):
        plan.add_argument('--' + key, type=float, metavar='M', help=text)
    settings = parser.add_argument_group('settings, also on top of a preset')
    for key, text in _SETTINGS.items():
        settings.add_argument('--' + key.replace('_', '-'), type=float, metavar='X', help=text)
    refused = parser.add_argument_group('always refused')
    for flag, key in _UNSAFE_FLAGS.items():
        refused.add_argument(flag, dest=key, action='store_true', help='refused with exit status 2')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _refuse(error, as_json):
    if as_json:
        print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
    print(f'error: {error.message}', file=sys.stderr)
    return 2


def _print_all_presets(as_json):
    reports, refused = analyze_all_presets()
    if as_json:
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'reports': reports, 'refused': refused}, indent=2,
                         allow_nan=False))
        return
    print('\n\n'.join(map(format_report, reports)) + '\n')
    for item in refused:
        print(f"{item['name']}: REFUSED\n  {item['error']['message']}")


def _run(argv):
    parser = _parser()
    options = parser.parse_args(argv)
    for flag, key in _UNSAFE_FLAGS.items():         # first, so that no other option can hide one
        if getattr(options, key):
            return _refuse(UnsafeRequestError(f'{flag}: {UNSAFE_SWITCHES[key]}'), options.json)
    plan = {key: getattr(options, key) for key in (*DISTANCES, *COORDINATES) if getattr(options, key) is not None}
    settings = {key: getattr(options, key) for key in _SETTINGS if getattr(options, key) is not None}
    if options.list_presets or options.all_presets:
        if plan or settings or options.emit_yaml:
            parser.error('--list-presets and --all-presets take no other option than --json')
        if options.all_presets:
            _print_all_presets(options.json)
        elif options.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': list_presets()}, indent=2))
        else:
            print('\n'.join(f"{item['name']:<39} {item['description']}" for item in list_presets()))
        return 0
    if options.preset is None and not plan:
        parser.error('give --preset, --list-presets, --all-presets, two distances or six coordinates')
    if options.preset is not None and plan:
        parser.error('--preset has its own geometry; leave out the distances and coordinates')
    try:
        base = {'name': 'command line', **plan} if options.preset is None else preset_request(options.preset)
        report = analyze({**base, **settings})
    except WorkbenchError as error:
        return _refuse(error, options.json)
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
