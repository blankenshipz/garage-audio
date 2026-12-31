"""Floor and ceiling bounce: image-source comb filtering (Allison effect) and a cut-only peak trim (stdlib only).

``analyze(...)`` takes the position of one midwoofer and one listener between a concrete floor and a garage ceiling, and
returns a plain dict that is ready for JSON. The parts are also there on their own: ``bounce``, ``null_separation``,
``recommend_woofer_height``, ``peak_trim``, ``required_subsonic_hpf_hz``, ``camilladsp_config``, ``assert_safe_config``,
``emit_yaml`` (also as ``camilladsp_yaml``) and ``list_presets``.

Every invalid or unsafe value raises ``FloorCeilingBounceError``, a ``ValueError`` whose message starts with the name of
the parameter. Bools, NaN, infinities and texts are no numbers.

Geometry, for a woofer at height w, ears at height e, a horizontal distance d and a ceiling at height h:

* direct = sqrt(d^2 + (e - w)^2), over the floor = sqrt(d^2 + (e + w)^2), over the ceiling = sqrt(d^2 + (2h - w - e)^2).
* delta = reflected - direct. The first null is at c / (2 delta) and the first peak at c / delta.
* r_eff = R * direct / reflected. The peak is 20 log10(1 + r_eff) and the null 20 log10(max(0.001, 1 - r_eff)) dB.
* The floor bounce is at d * w / (w + e) from the speaker, the ceiling bounce at d * (h - w) / ((h - w) + (h - e)).

Rules:

* First nulls within 15 % of each other are coincident. Woofer heights from 0.3 m to h - 0.3 m are then searched in steps
  of 0.05 m, and the nearest one that separates the nulls by 35 % or more is recommended.
* The stronger of the two peaks gets one broad cut of half its height, 3.5 dB at most, if it is above 2.5 dB and from 80 to
  1200 Hz. A null is never boosted: the reflection gets the same boost and still cancels.
* The configuration always has a subsonic high-pass first and exactly one limiter last. A ported box needs the high-pass
  at max(18, 0.75 * Fb) Hz or higher.

R is one number per surface for all frequencies. Real rugs and mats reflect more than that in the bass, so measure before
you rely on them. Each surface is judged alone, without walls, other bounces or the directivity of the speaker.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'floor_ceiling_bounce'

FLOOR_SURFACES = {'bare_concrete': 0.97, 'epoxy_concrete': 0.95, 'rubber_anti_fatigue_mat': 0.78, 'heavy_shop_rug': 0.65}
CEILING_SURFACES = {'painted_drywall': 0.90, 'open_rafters_insulation': 0.55, 'acoustic_cloud': 0.35}
CONCRETE_FLOORS = ('bare_concrete', 'epoxy_concrete')
ENCLOSURE_TYPES = ('sealed', 'ported')
DEFAULTS = {
    'floor_surface': 'bare_concrete', 'ceiling_surface': 'painted_drywall', 'speed_of_sound_mps': 343.0,
    'limiter_db': -1.0, 'enclosure_type': 'sealed', 'fb_hz': None, 'sub_hpf_hz': None}
GEOMETRY = ('woofer_height_m', 'ear_height_m', 'horizontal_distance_m', 'ceiling_height_m')

# Limits of the accepted values. The heights also depend on the ceiling.
CEILING_LIMITS_M, DISTANCE_LIMITS_M = (1.8, 10.0), (0.3, 20.0)
MIN_WOOFER_M, MIN_EAR_M, CEILING_GAP_M = 0.1, 0.3, 0.1
SPEED_LIMITS_MPS, LIMITER_LIMITS_DB = (300.0, 400.0), (-12.0, -0.1)
FB_LIMITS_HZ, HPF_LIMITS_HZ = (10.0, 120.0), (5.0, 200.0)
TOLERANCE = 1e-9

COINCIDENT_SHARE, STAGGERED_SHARE = 0.15, 0.35
SEARCH_MARGIN_M, SEARCH_STEP_M = 0.3, 0.05
DEEP_NULL_DB, MIN_AMPLITUDE = -10.0, 1e-3
TRIM_ABOVE_DB, TRIM_BAND_HZ, TRIM_SHARE, MAX_TRIM_DB, TRIM_Q = 2.5, (80.0, 1200.0), 0.5, 3.5, 1.0
HPF_FLOOR_HZ, HPF_RATIO, SEALED_HPF_HZ, HPF_Q = 18.0, 0.75, 20.0, 0.7071
SAMPLE_RATE_HZ = 48000
HPF_NAME, TRIM_NAME, LIMITER_NAME = 'subsonic_highpass', 'bounce_peak_trim', 'output_limiter'

PRESETS = {
    'standing_workbench_concrete_floor_stand_mounted': {
        'description': 'Stand-mounted speaker on bare concrete, heard standing at the workbench.',
        'woofer_height_m': 0.9, 'ear_height_m': 1.65, 'horizontal_distance_m': 3.0, 'ceiling_height_m': 3.0,
        'floor_surface': 'bare_concrete', 'ceiling_surface': 'painted_drywall'},
    'mid_height_wall_mount_coincident_double_null_warn': {
        'description': 'Speaker halfway up the wall: floor and ceiling cancel at nearly the same frequency.',
        'woofer_height_m': 1.35, 'ear_height_m': 1.65, 'horizontal_distance_m': 3.0, 'ceiling_height_m': 2.9,
        'floor_surface': 'bare_concrete', 'ceiling_surface': 'painted_drywall'},
    'high_wall_bracket_open_rafters_staggered': {
        'description': 'Speaker on a high bracket below open, insulated rafters.',
        'woofer_height_m': 2.4, 'ear_height_m': 1.65, 'horizontal_distance_m': 3.5, 'ceiling_height_m': 3.2,
        'floor_surface': 'epoxy_concrete', 'ceiling_surface': 'open_rafters_insulation'},
    'seated_shop_rug_damped_moderate': {
        'description': 'Ported speaker, heard seated, with a heavy rug at the floor bounce and a cloud above.',
        'woofer_height_m': 0.8, 'ear_height_m': 1.05, 'horizontal_distance_m': 2.8, 'ceiling_height_m': 2.6,
        'floor_surface': 'heavy_shop_rug', 'ceiling_surface': 'acoustic_cloud', 'enclosure_type': 'ported',
        'fb_hz': 40.0},
    'unsafe_boost_floor_bounce_null': {
        'description': 'UNSAFE, always refused: asks to fill the floor null with a boost.',
        'woofer_height_m': 0.9, 'ear_height_m': 1.65, 'horizontal_distance_m': 3.0, 'ceiling_height_m': 3.0,
        'boost_floor_bounce_null': True},
    'unsafe_woofer_above_ceiling': {
        'description': 'UNSAFE, refused: the woofer is above the ceiling.',
        'woofer_height_m': 3.2, 'ear_height_m': 1.65, 'horizontal_distance_m': 3.0, 'ceiling_height_m': 2.7}}
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the '
               'volume down before you load a configuration, and raise it slowly.')


class FloorCeilingBounceError(ValueError):
    """An invalid or unsafe value. The message starts with the name of the parameter."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False, 'verdict': 'fail',
            'error': {'code': error.code, 'message': error.message}, 'safety_note': SAFETY_NOTE}


# ---- values --------------------------------------------------------------------------------------
def _is_finite(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise FloorCeilingBounceError(f'{name}: must be a finite number')
    return float(value)


def _within(value, name, limits, unit):
    number, (low, high) = _finite(value, name), limits
    if not low <= number <= high:
        raise FloorCeilingBounceError(f'{name}: must be from {low:g} to {high:g} {unit}')
    return number


def _height(value, name, low, ceiling):
    """A height above ``low`` and below the gap under the ceiling. Both limits themselves are refused."""
    number, high = _finite(value, name), ceiling - CEILING_GAP_M
    if not low + TOLERANCE < number < high - TOLERANCE:
        raise FloorCeilingBounceError(f'{name}: must be above {low:g} m and below {high:g} m, which is {CEILING_GAP_M:g} m '
                                      'under the ceiling')
    return number


def _choice(value, name, choices, code='invalid_value'):
    if type(value) is not str or value not in choices:
        raise FloorCeilingBounceError(f"{name}: must be one of {', '.join(choices)}", code)
    return value


def required_subsonic_hpf_hz(fb_hz):
    """The lowest high-pass that protects a ported speaker: max(18, 0.75 * Fb) Hz."""
    return max(HPF_FLOOR_HZ, HPF_RATIO * _within(fb_hz, 'fb_hz', FB_LIMITS_HZ, 'Hz'))


def _subsonic_hpf(enclosure, fb, stated):
    """The checked corner of the high-pass that goes into the configuration."""
    if stated is not None:
        stated = _within(stated, 'sub_hpf_hz', HPF_LIMITS_HZ, 'Hz')
    if enclosure == 'sealed':
        if fb is not None:
            raise FloorCeilingBounceError('fb_hz: is only for a ported enclosure, so state enclosure_type ported')
        return max(SEALED_HPF_HZ, stated or 0.0)
    if fb is None:
        raise FloorCeilingBounceError('fb_hz: is required for a ported enclosure', 'missing_field')
    required = required_subsonic_hpf_hz(fb)
    if stated is None:
        return required
    if stated < required:
        raise FloorCeilingBounceError(f'sub_hpf_hz: must be {required:g} Hz or higher for a port tuned to {fb:g} Hz',
                                      'unsafe_request')
    return stated


def _checked(given, preset, boost):
    """All inputs, checked: what is given, else what the preset has, else the default."""
    values = dict(DEFAULTS)
    if preset is not None:
        values.update(PRESETS[_choice(preset, 'preset', PRESETS, 'unknown_preset')])
        del values['description']
    # A preset that asks for the boost stays refused, whatever else is given.
    if values.pop('boost_floor_bounce_null', False) is not False or boost is not False:
        raise FloorCeilingBounceError('boost_floor_bounce_null: must be false. A boost cannot fill a geometric null, it only '
                                      'costs headroom and cone excursion', 'unsafe_request')
    values.update({name: value for name, value in given.items() if value is not None})
    for name in GEOMETRY:
        if name not in values:
            raise FloorCeilingBounceError(f'{name}: is required without a preset', 'missing_field')
    ceiling = _within(values['ceiling_height_m'], 'ceiling_height_m', CEILING_LIMITS_M, 'm')
    distance = _finite(values['horizontal_distance_m'], 'horizontal_distance_m')
    if not DISTANCE_LIMITS_M[0] < distance <= DISTANCE_LIMITS_M[1]:
        raise FloorCeilingBounceError('horizontal_distance_m: must be above {:g} m and up to {:g} m'.format(*DISTANCE_LIMITS_M))
    enclosure = _choice(values['enclosure_type'], 'enclosure_type', ENCLOSURE_TYPES)
    fb = None if values['fb_hz'] is None else _within(values['fb_hz'], 'fb_hz', FB_LIMITS_HZ, 'Hz')
    return {
        'woofer_height_m': _height(values['woofer_height_m'], 'woofer_height_m', MIN_WOOFER_M, ceiling),
        'ear_height_m': _height(values['ear_height_m'], 'ear_height_m', MIN_EAR_M, ceiling),
        'horizontal_distance_m': distance, 'ceiling_height_m': ceiling,
        'floor_surface': _choice(values['floor_surface'], 'floor_surface', FLOOR_SURFACES),
        'ceiling_surface': _choice(values['ceiling_surface'], 'ceiling_surface', CEILING_SURFACES),
        'speed_of_sound_mps': _within(values['speed_of_sound_mps'], 'speed_of_sound_mps', SPEED_LIMITS_MPS, 'm/s'),
        'limiter_db': _within(values['limiter_db'], 'limiter_db', LIMITER_LIMITS_DB, 'dBFS'),
        'enclosure_type': enclosure, 'fb_hz': fb,
        'sub_hpf_hz': _subsonic_hpf(enclosure, fb, values['sub_hpf_hz']),
        'boost_floor_bounce_null': False}


# ---- geometry ------------------------------------------------------------------------------------
def bounce(woofer_gap_m, ear_gap_m, distance_m, reflection, speed_mps=DEFAULTS['speed_of_sound_mps']):
    """One reflection off a flat surface. The gaps are the distances of woofer and ears to that surface.

    For the floor the gaps are the heights, for the ceiling what is left above them. The values are not checked here.
    """
    direct = math.sqrt(distance_m ** 2 + (ear_gap_m - woofer_gap_m) ** 2)
    path = math.sqrt(distance_m ** 2 + (ear_gap_m + woofer_gap_m) ** 2)
    delta, r_eff = path - direct, reflection * (direct / path)
    return {'path_m': path, 'delta_m': delta, 'delay_ms': delta / speed_mps * 1000,
            'null_1_hz': speed_mps / (2 * delta), 'peak_1_hz': speed_mps / delta, 'r_eff': r_eff,
            'peak_db': 20 * math.log10(1 + r_eff), 'null_depth_db': 20 * math.log10(max(MIN_AMPLITUDE, 1 - r_eff)),
            'x_bounce_m': distance_m * woofer_gap_m / (woofer_gap_m + ear_gap_m)}


def null_separation(first_hz, second_hz):
    """How far two nulls are apart, as a share of the lower one."""
    return abs(first_hz - second_hz) / min(first_hz, second_hz)


def _separation_at(woofer, ear, distance, ceiling):
    # The speed of sound and the surfaces scale or damp both nulls alike, so they do not matter here.
    return null_separation(bounce(woofer, ear, distance, 1.0)['null_1_hz'],
                           bounce(ceiling - woofer, ceiling - ear, distance, 1.0)['null_1_hz'])


def recommend_woofer_height(woofer_height_m, ear_height_m, horizontal_distance_m, ceiling_height_m):
    """The nearest woofer height that separates the first nulls by 35 % or more, or None.

    Of two that are equally near, the one with the better separation is taken.
    """
    steps = math.floor((ceiling_height_m - 2 * SEARCH_MARGIN_M) / SEARCH_STEP_M + 1e-6)
    found = []
    for step in range(steps + 1):
        height = round(SEARCH_MARGIN_M + step * SEARCH_STEP_M, 6)
        separation = _separation_at(height, ear_height_m, horizontal_distance_m, ceiling_height_m)
        if separation >= STAGGERED_SHARE:
            found.append((round(abs(height - woofer_height_m), 6), -separation, height))
    if not found:
        return None
    _, separation, height = min(found)
    return {'woofer_height_m': height, 'null_separation': -separation}


# ---- filters and configuration -------------------------------------------------------------------
def peak_trim(peak_db, freq_hz):
    """The cut-only trim {freq_hz, q, gain_db} for a constructive peak, or None if it is too weak or out of the band."""
    if not (peak_db > TRIM_ABOVE_DB and TRIM_BAND_HZ[0] <= freq_hz <= TRIM_BAND_HZ[1]):
        return None
    return {'freq_hz': freq_hz, 'q': TRIM_Q, 'gain_db': -min(MAX_TRIM_DB, TRIM_SHARE * peak_db)}


def _filter(kind, **parameters):
    return {'type': kind, 'parameters': parameters}


def camilladsp_config(sub_hpf_hz, trim=None, limiter_db=DEFAULTS['limiter_db']):
    """A complete stereo configuration as a dict: high-pass, the trim if there is one, limiter. Set your device names."""
    filters = {HPF_NAME: _filter('Biquad', type='Highpass', freq=round(sub_hpf_hz, 6), q=HPF_Q)}
    if trim is not None:
        filters[TRIM_NAME] = _filter('Biquad', type='Peaking', freq=round(trim['freq_hz'], 6), q=trim['q'],
                                     gain=round(trim['gain_db'], 6))
    filters[LIMITER_NAME] = _filter('Limiter', clip_limit=limiter_db, soft_clip=False)
    return assert_safe_config({
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]})


def _require(condition, reason):
    if not condition:
        raise FloorCeilingBounceError(f'config: {reason}', 'unsafe_filter')


def _between(value, limits):
    return _is_finite(value) and limits[0] <= value <= limits[1]


def assert_safe_config(config):
    """Refuse a configuration that is not exactly high-pass, optional cut and limiter on both channels."""
    try:
        devices, filters, steps = config['devices'], config['filters'], config['pipeline']
        limit, rate = devices['volume_limit'], devices['samplerate']
        sides = [devices[side]['channels'] for side in ('capture', 'playback')]
        shapes = [(name, entry['type'], entry['parameters'].get('type'), set(entry['parameters']))
                  for name, entry in filters.items()]
        values = {name: entry['parameters'] for name, entry in filters.items()}
    except (KeyError, TypeError, AttributeError):       # a part is missing or of another type
        _require(False, 'is not complete')
    first = (HPF_NAME, 'Biquad', 'Highpass', {'type', 'freq', 'q'})
    trim = (TRIM_NAME, 'Biquad', 'Peaking', {'type', 'freq', 'q', 'gain'})
    last = (LIMITER_NAME, 'Limiter', None, {'clip_limit', 'soft_clip'})
    _require(shapes in ([first, last], [first, trim, last]),
             'must have a high-pass, at most one peaking cut, and a limiter as the last filter')
    _require(_between(values[HPF_NAME]['freq'], (HPF_FLOOR_HZ, HPF_LIMITS_HZ[1])) and values[HPF_NAME]['q'] == HPF_Q,
             'the high-pass is out of range')
    if TRIM_NAME in values:
        cut = values[TRIM_NAME]
        _require(_between(cut['gain'], (-MAX_TRIM_DB, 0.0)), f'the trim must be from {-MAX_TRIM_DB:g} to 0 dB')
        _require(_between(cut['freq'], TRIM_BAND_HZ) and cut['q'] == TRIM_Q, 'the trim is out of range')
    _require(_between(values[LIMITER_NAME]['clip_limit'], LIMITER_LIMITS_DB) and values[LIMITER_NAME]['soft_clip'] is False,
             'the limiter is out of range')
    _require(set(config) == {'devices', 'filters', 'pipeline'} and sides == [2, 2] and rate == SAMPLE_RATE_HZ
             and _is_finite(limit) and limit <= 0, 'must be plain stereo with a volume_limit of 0 dB or below')
    _require(steps == [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}],
             'the pipeline must be one step with all filters, in their order, on both channels')
    return config


def _yaml_scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # never with an exponent, which YAML 1.1 can read as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    if type(value) is list:
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if type(item) is dict:
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def emit_yaml(config):
    """The YAML of a configuration that ``assert_safe_config`` accepts."""
    assert_safe_config(config)
    lines = _yaml_lines({'devices': config['devices'], 'filters': config['filters']}) + ['pipeline:']
    for step in config['pipeline']:
        first, *rest = _yaml_lines(step, 4)
        lines += [f'  - {first.lstrip()}', *rest]
    return '\n'.join(lines) + '\n'


camilladsp_yaml = emit_yaml


def _clean_lint(config, fb):
    """The summary of the DSP linter. Anything but a clean pass is refused."""
    ported = {} if fb is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb}
    found = lint_dsp_config(config, **ported)
    _require(found['verdict'] == 'pass' and not found['violations'] and not found['warnings'],
             'the DSP linter does not accept it')
    return {'verdict': 'pass', 'violations': 0, 'warnings': 0, 'subsonic_checked': fb is not None}


# ---- analysis ------------------------------------------------------------------------------------
def analyze(*, preset=None, woofer_height_m=None, ear_height_m=None, horizontal_distance_m=None, ceiling_height_m=None,
            floor_surface=None, ceiling_surface=None, speed_of_sound_mps=None, limiter_db=None, enclosure_type=None,
            fb_hz=None, sub_hpf_hz=None, boost_floor_bounce_null=False):
    """Bounces, flags, trim and a linted CamillaDSP configuration for one position, as a plain dict.

    A value that is None is taken from the preset, and then from DEFAULTS. The four lengths are required without a preset.
    ``inputs.sub_hpf_hz`` is the high-pass that is used. Raises FloorCeilingBounceError for invalid or unsafe values.
    """
    values = _checked({
        'woofer_height_m': woofer_height_m, 'ear_height_m': ear_height_m, 'horizontal_distance_m': horizontal_distance_m,
        'ceiling_height_m': ceiling_height_m, 'floor_surface': floor_surface, 'ceiling_surface': ceiling_surface,
        'speed_of_sound_mps': speed_of_sound_mps, 'limiter_db': limiter_db, 'enclosure_type': enclosure_type,
        'fb_hz': fb_hz, 'sub_hpf_hz': sub_hpf_hz}, preset, boost_floor_bounce_null)
    woofer, ear, distance, top = (values[name] for name in GEOMETRY)
    speed = values['speed_of_sound_mps']
    floor = bounce(woofer, ear, distance, FLOOR_SURFACES[values['floor_surface']], speed)
    ceiling = bounce(top - woofer, top - ear, distance, CEILING_SURFACES[values['ceiling_surface']], speed)

    separation = null_separation(floor['null_1_hz'], ceiling['null_1_hz'])
    coincident = separation <= COINCIDENT_SHARE
    recommended = recommend_woofer_height(woofer, ear, distance, top) if coincident else None

    surface, strongest = max((('floor', floor), ('ceiling', ceiling)), key=lambda item: item[1]['peak_db'])
    trim = peak_trim(strongest['peak_db'], strongest['peak_1_hz'])
    config = camilladsp_config(values['sub_hpf_hz'], trim, values['limiter_db'])
    lint = _clean_lint(config, values['fb_hz'])
    text = emit_yaml(config)

    warnings, notes = [], []
    if coincident:
        flags = ['COINCIDENT_FLOOR_CEILING_NULL_WARN']
        warnings.append(f"The first nulls at {floor['null_1_hz']:.0f} Hz (floor) and {ceiling['null_1_hz']:.0f} Hz (ceiling) "
                        f'are only {separation:.0%} apart and add up to one deep hole.')
        notes.append('No woofer height separates the nulls by 35 % here. Change the distance or the ear height.'
                     if recommended is None else
                     f"Move the woofer to {recommended['woofer_height_m']:.2f} m: the nulls are then "
                     f"{recommended['null_separation']:.0%} apart.")
    else:
        flags = ['BOUNCE_NULLS_WELL_STAGGERED']
    if floor['null_depth_db'] <= DEEP_NULL_DB and values['floor_surface'] in CONCRETE_FLOORS:
        flags.append('DEEP_CONCRETE_FLOOR_NULL_WARN')
        warnings.append(f"The bare floor cancels {-floor['null_depth_db']:.1f} dB at {floor['null_1_hz']:.0f} Hz.")
    if trim is not None:
        flags.append('CONSTRUCTIVE_BOUNCE_PEAK_TRIMMED')
    flags.append('NO_POSITIVE_NULL_FILL_BOOST_VERIFIED')        # assert_safe_config and the linter have passed
    notes += [
        f"Floor treatment belongs {floor['x_bounce_m']:.2f} m from the speaker toward the listener, centered there. Ceiling "
        f"treatment belongs at {ceiling['x_bounce_m']:.2f} m.",
        'The reflection factors are broadband estimates. Thin rugs and mats do little below a few hundred Hz, so measure.',
        'Set the device names and check with camilladsp --check before use.']
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': True, 'verdict': 'warn' if warnings else 'pass',
        'preset': preset, 'inputs': values, 'flags': flags,
        'd_direct_m': math.sqrt(distance ** 2 + (ear - woofer) ** 2),
        **{name: value for side, item in (('floor', floor), ('ceiling', ceiling)) for name, value in {
            f'd_{side}_m': item['path_m'], f'delta_{side}_m': item['delta_m'], f'delay_{side}_ms': item['delay_ms'],
            f'f_{side}_null_1_hz': item['null_1_hz'], f'f_{side}_peak_1_hz': item['peak_1_hz'],
            f'r_eff_{side}': item['r_eff'], f'{side}_peak_db': item['peak_db'],
            f'{side}_null_depth_db': item['null_depth_db'], f'x_{side}_bounce_m': item['x_bounce_m']}.items()},
        'null_separation': separation, 'coincident_nulls': coincident, 'recommended_woofer_height': recommended,
        'stronger_peak': {'surface': surface, 'freq_hz': strongest['peak_1_hz'], 'peak_db': strongest['peak_db']},
        'peak_trim': trim, 'warnings': warnings, 'notes': notes, 'dsp_lint': lint, 'camilladsp_config': config,
        'camilladsp_yaml': text, 'safety_note': SAFETY_NOTE}


def list_presets():
    """Every preset with its name, description and values."""
    return [{'name': name, **values} for name, values in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    values = report['inputs']
    lines = [f"Floor and ceiling bounce: {report['verdict'].upper()}",
             f"  woofer {values['woofer_height_m']:.2f} m, ears {values['ear_height_m']:.2f} m, distance "
             f"{values['horizontal_distance_m']:.2f} m, ceiling {values['ceiling_height_m']:.2f} m, direct path "
             f"{report['d_direct_m']:.3f} m",
             f"  {'':<8}{'path':>9}{'delay':>10}{'1st null':>11}{'depth':>10}{'1st peak':>11}{'height':>10}{'bounce at':>11}"]
    for side in ('floor', 'ceiling'):
        lines.append(
            f"  {side:<8}{report[f'd_{side}_m']:>7.3f} m{report[f'delay_{side}_ms']:>7.3f} ms"
            f"{report[f'f_{side}_null_1_hz']:>8.1f} Hz{report[f'{side}_null_depth_db']:>7.1f} dB"
            f"{report[f'f_{side}_peak_1_hz']:>8.1f} Hz{report[f'{side}_peak_db']:>+7.1f} dB"
            f"{report[f'x_{side}_bounce_m']:>9.2f} m")
    trim = report['peak_trim']
    lines += [f"  null separation {report['null_separation']:.1%}",
              '  peak trim: ' + ('none' if trim is None else
                                 f"{trim['gain_db']:.2f} dB at {trim['freq_hz']:.1f} Hz, Q {trim['q']:g}"),
              f"  subsonic high-pass {values['sub_hpf_hz']:g} Hz ({values['enclosure_type']}), limiter "
              f"{values['limiter_db']:g} dBFS",
              'Flags:', *(f'  {flag}' for flag in report['flags'])]
    for title in ('warnings', 'notes'):
        if report[title]:
            lines += [f'{title.capitalize()}:', *(f'  {item}' for item in report[title])]
    return '\n'.join([*lines, report['safety_note']])


def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<50} {values['description']}" for name, values in PRESETS.items())])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


_NUMBERS = {
    'woofer_height_m': 'acoustic center of the midwoofer above the floor', 'ear_height_m': 'ears above the floor',
    'horizontal_distance_m': 'speaker to listener along the floor', 'ceiling_height_m': 'ceiling above the floor',
    'speed_of_sound_mps': f"speed of sound (default {DEFAULTS['speed_of_sound_mps']:g})",
    'limiter_db': f"limiter, -12 to -0.1 dBFS (default {DEFAULTS['limiter_db']:g})",
    'fb_hz': 'port tuning, required for a ported enclosure',
    'sub_hpf_hz': 'subsonic high-pass (default 20 Hz sealed, max(18, 0.75 * Fb) Hz ported)'}
_NAMES = {'floor_surface': FLOOR_SURFACES, 'ceiling_surface': CEILING_SURFACES, 'enclosure_type': ENCLOSURE_TYPES}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.floor_ceiling_bounce_engine', allow_abbrev=False,
        description='Judge the floor and ceiling bounce of a speaker position and write a cut-only trim. Read-only.',
        epilog='Exit status: 0 safe result, 2 invalid or unsafe values or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    for name, text in _NUMBERS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N', help=text)
    for name, choices in _NAMES.items():
        parser.add_argument('--' + name.replace('_', '-'), metavar='NAME',
                            help=f"{', '.join(choices)} (default {DEFAULTS[name]})")
    parser.add_argument('--boost-floor-bounce-null', action='store_true', help='always refused: a null is never boosted')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def main(argv=None):
    """Analyze the given values and print the result. 0 is a safe result, 2 invalid or unsafe values."""
    options = vars(_parser().parse_args(argv))
    as_json, as_yaml, listing = options.pop('json'), options.pop('emit_yaml'), options.pop('list_presets')
    if listing:
        print(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        report = analyze(**options)
    except FloorCeilingBounceError as error:
        if as_json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if as_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
