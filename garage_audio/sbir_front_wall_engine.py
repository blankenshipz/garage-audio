"""Speaker-boundary interference (SBIR) of front wall, side wall and floor, with a cut-only peak trim (stdlib only).

``analyze_sbir(...)`` sums the direct sound of one speaker and its reflection off three boundaries, says where they
cancel and add up, and returns a plain JSON dict with flags, recommendations and a linted CamillaDSP snippet. The parts
are also there on their own: ``quarter_wave_null_hz``, ``half_wave_peak_hz``, ``reflection_gain``,
``transfer_function``, ``response``, ``coincident_pairs``, ``synthesize_cuts``, ``camilladsp_config``, ``render_yaml``,
``run_preset`` and ``list_presets``. Every refused value raises ``SbirFrontWallError``, a ``ValueError`` whose message
starts with the name of the parameter. Bools, NaN, infinities and texts are no numbers.

Model, for the distance d from the acoustic center to a surface with the reflection coefficient R:

* The reflection travels 2 d further: first null at c / (4 d), first reinforcement peak at c / (2 d).
* H(f) = 1 + sum(R / (1 + 2 d / d_ref) * exp(-j 2 pi f 2 d / c)), from 30 to 500 Hz in steps of 0.5 Hz. The
  image source is further away than the speaker, so a reflection is always weaker than the direct sound.
* ``deepest_null`` is the lowest level of the band. If that is at an end of the band, ``deepest_null_at_band_edge``
  is true: the real null may be deeper and outside.
* ``strongest_peak`` is the highest *local* maximum. The level at 30 Hz, where all reflections are nearly in phase, is
  the broad boundary gain and no interference peak: it is reported as ``low_edge_gain_db`` and never trimmed. Without
  a local maximum the highest level of the band is reported, with ``strongest_peak_at_band_edge`` true.

The existing ``sbir_reflection_advisor`` judges distances only, and also ceilings and benches. This engine adds the
combined response with its depth, and a trim derived from it.

Equalizer: only cuts, only on local maxima above +2 dB. A null is a cancellation: a boost feeds direct sound and
reflection alike, so it fills nothing and only costs power and excursion.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
BAND_LOW_HZ, BAND_HIGH_HZ, STEP_HZ = 30.0, 500.0, 0.5
PASSBAND_TOP_HZ = 300.0
FLUSH_MAX_M = 0.15
COINCIDENT_RATIO = 0.15
NULL_FLAG_DB = -4.0
PEAK_TRIM_ABOVE_DB = 2.0
Q_MIN, Q_MAX = 2.0, 8.0
MAX_CUTS = 8
LEVEL_FLOOR_DB = -120.0
TOLERANCE = 1e-9

FRONT_NULL = 'FRONT_WALL_SBIR_NULL_IN_PASSBAND'
COINCIDENT = 'COINCIDENT_BOUNDARY_NULLS_WARN'
NEVER_BOOST = 'NEVER_BOOST_SBIR_NULL'
CUT_APPLIED = 'BOUNDARY_PEAK_CUT_APPLIED'
FLUSH = 'FLUSH_WALL_PLACEMENT_OPTIMAL'
CLEAN = 'SBIR_PASSBAND_CLEAN'
PROBLEM_FLAGS = (FRONT_NULL, COINCIDENT, NEVER_BOOST, CUT_APPLIED)

# name: (lowest, highest, lowest is allowed, unit)
LIMITS = {
    'd_front_m': (0.0, 20.0, False, 'm'), 'd_side_m': (0.0, 20.0, False, 'm'), 'd_floor_m': (0.0, 20.0, False, 'm'),
    'r_front': (0.0, 1.0, True, ''), 'r_side': (0.0, 1.0, True, ''), 'r_floor': (0.0, 1.0, True, ''),
    'sub_crossover_hz': (0.0, 500.0, False, 'Hz'), 'speed_of_sound_m_s': (300.0, 380.0, True, 'm/s'),
    'd_ref_m': (0.0, math.inf, False, 'm'), 'max_peak_cut_db': (-math.inf, 0.0, True, 'dB'),
    'limiter_db': (-12.0, -0.1, True, 'dBFS')}

DEFAULTS = {
    'd_front_m': 0.80, 'd_side_m': 1.20, 'd_floor_m': 0.60, 'r_front': 0.95, 'r_side': 0.75, 'r_floor': 0.95,
    'sub_crossover_hz': 80.0, 'speed_of_sound_m_s': 343.0, 'd_ref_m': 1.0, 'max_peak_cut_db': -6.0,
    'limiter_db': -1.0, 'allow_null_boost_eq': False}
DEFAULT_PRESET = 'classic_80cm_front_wall_107hz_null'
# name: (description, what differs from DEFAULTS)
PRESETS = {
    'flush_wall_mounted_optimal': (
        'Flush on a drywall front wall, woofer low over bare concrete: no null or peak that needs work', {
            'd_front_m': 0.10, 'd_side_m': 0.60, 'd_floor_m': 0.35, 'r_front': 0.75}),
    DEFAULT_PRESET: ('Acoustic center 0.80 m in front of bare concrete: a null at 107 Hz', {}),
    'cubic_stacked_coincident_nulls_1m': (
        'Front wall, side wall and floor all 1 m away: three nulls stacked at 86 Hz', {
            'd_front_m': 1.0, 'd_side_m': 1.0, 'd_floor_m': 1.0}),
    'rockwool_treated_front_wall_damped': (
        'The classic position with an absorbing front wall, R 0.45: the same null, but shallower', {'r_front': 0.45}),
    'unsafe_boost_sbir_null': ('REFUSED: asks for a boost of the null', {'allow_null_boost_eq': True}),
    'unsafe_limiter_0db': ('REFUSED: a limiter at 0 dBFS', {'limiter_db': 0.0}),
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


class SbirFrontWallError(ValueError):
    """A refused input. The message starts with the name of the parameter."""


# ---- checks --------------------------------------------------------------------------------------
def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SbirFrontWallError(f'{name}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise SbirFrontWallError(f'{name}: must be a finite number')
    low, high, inclusive, unit = LIMITS[name]
    if value < low or value > high or (value == low and not inclusive):
        bounds = [f"{'at least' if inclusive else 'above'} {low:g}"] if math.isfinite(low) else []
        bounds += [f'at most {high:g}'] if math.isfinite(high) else []
        raise SbirFrontWallError(f"{name}: {value:g} is refused, it must be {' and '.join(bounds)} {unit}".rstrip())
    return value


def _inputs(values):
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise SbirFrontWallError(f'{unknown[0]}: is no parameter')
    merged = {**DEFAULTS, **values}
    boost = merged['allow_null_boost_eq']
    if not isinstance(boost, bool):
        raise SbirFrontWallError('allow_null_boost_eq: must be true or false')
    if boost:
        raise SbirFrontWallError(
            'allow_null_boost_eq: refused. A boost feeds direct sound and reflection alike, so it cannot fill a '
            'cancellation null; it wastes amplifier power and risks the woofer')
    return {**{name: _number(merged[name], name) for name in LIMITS}, 'allow_null_boost_eq': False}


# ---- physics -------------------------------------------------------------------------------------
def quarter_wave_null_hz(distance_m, speed_of_sound_m_s=343.0):
    """The first cancellation of a boundary, c / (4 d)."""
    return _number(speed_of_sound_m_s, 'speed_of_sound_m_s') / (4 * _number(distance_m, 'd_front_m'))


def half_wave_peak_hz(distance_m, speed_of_sound_m_s=343.0):
    """The first reinforcement of a boundary, c / (2 d)."""
    return 2 * quarter_wave_null_hz(distance_m, speed_of_sound_m_s)


def reflection_gain(distance_m, coefficient, d_ref_m=1.0):
    """The level of the reflection against the direct sound, R / (1 + 2 d / d_ref)."""
    return _number(coefficient, 'r_front') / (1 + 2 * _number(distance_m, 'd_front_m') / _number(d_ref_m, 'd_ref_m'))


def level_db(value):
    """20 log10 |value|, not below -120 dB."""
    size = abs(value)
    return max(LEVEL_FLOOR_DB, 20 * math.log10(size)) if size > 0 else LEVEL_FLOOR_DB


def transfer_function(frequency_hz, boundaries, speed_of_sound_m_s=343.0):
    """The complex H(f) for ``boundaries`` as pairs (distance in m, gain of the reflection)."""
    return 1 + sum(gain * cmath.exp(-2j * math.pi * frequency_hz * 2 * distance / speed_of_sound_m_s)
                   for distance, gain in boundaries)


def response(boundaries, speed_of_sound_m_s=343.0):
    """[(Hz, dB)] from 30 to 500 Hz."""
    count = round((BAND_HIGH_HZ - BAND_LOW_HZ) / STEP_HZ)
    grid = [BAND_LOW_HZ + STEP_HZ * index for index in range(count + 1)]
    return [(freq, level_db(transfer_function(freq, boundaries, speed_of_sound_m_s))) for freq in grid]


def local_peaks(curve):
    """The indexes of the local maxima, without the ends of the band."""
    return [index for index in range(1, len(curve) - 1)
            if curve[index - 1][1] < curve[index][1] >= curve[index + 1][1]]


def coincident_pairs(nulls):
    """The pairs of names in {name: Hz} whose first nulls are within 15 % of the lower one."""
    names = list(nulls)
    return [(one, two) for index, one in enumerate(names) for two in names[index + 1:]
            if abs(nulls[one] - nulls[two]) / min(nulls[one], nulls[two]) <= COINCIDENT_RATIO + TOLERANCE]


# ---- equalizer -----------------------------------------------------------------------------------
def _peak_q(curve, index):
    """Hz of the peak over its width at half its height in dB, kept from 2 to 8."""
    half, low, high = curve[index][1] / 2, index, index
    while low > 0 and curve[low][1] > half:
        low -= 1
    while high < len(curve) - 1 and curve[high][1] > half:
        high += 1
    return round(min(Q_MAX, max(Q_MIN, curve[index][0] / (curve[high][0] - curve[low][0]))), 2)


def synthesize_cuts(curve, max_peak_cut_db=-6.0):
    """Peaking cuts for the local maxima above +2 dB, at most the 8 highest, in order of frequency."""
    deepest = -_number(max_peak_cut_db, 'max_peak_cut_db')
    peaks = [index for index in local_peaks(curve) if curve[index][1] > PEAK_TRIM_ABOVE_DB]
    cuts = []
    for index in sorted(sorted(peaks, key=lambda item: -curve[item][1])[:MAX_CUTS]):
        gain = -round(min(curve[index][1], deepest), 2)
        if gain < 0:
            cuts.append({'freq_hz': curve[index][0], 'peak_db': round(curve[index][1], 2), 'gain_db': gain,
                         'q': _peak_q(curve, index)})
    return cuts


def camilladsp_config(cuts, limiter_db=-1.0):
    """The filters and the pipeline of CamillaDSP as a dict. Refuses a boost, an odd Q and an unsafe limiter."""
    limiter_db = _number(limiter_db, 'limiter_db')
    filters = {}
    for number, cut in enumerate(cuts, 1):
        freq, gain, q = cut['freq_hz'], cut['gain_db'], cut['q']
        if not gain <= 0:
            raise SbirFrontWallError(f'gain_db: {gain:g} dB is refused, only cuts are allowed')
        if not Q_MIN <= q <= Q_MAX:
            raise SbirFrontWallError(f'q: {q:g} is refused, it must be from {Q_MIN:g} to {Q_MAX:g}')
        filters[f'sbir_peak_cut_{number}'] = {
            'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': freq, 'gain': gain, 'q': q}}
    filters['sbir_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    return {'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):            # never in the form 1e-05, which YAML 1.1 reads as text
        return repr(value) if 'e' not in repr(value) else f'{value:.12f}'
    return str(value)


def render_yaml(config):
    """The dict of ``camilladsp_config`` as YAML text."""
    lines = ['# Cut-only SBIR peak trim. Merge it into a complete CamillaDSP configuration; never boost a null.',
             'filters:']
    for name, item in config['filters'].items():
        lines += [f'  {name}:', f"    type: {item['type']}", '    parameters:']
        lines += [f'      {key}: {_scalar(value)}' for key, value in item['parameters'].items()]
    lines.append('pipeline:')
    for step in config['pipeline']:
        lines += [f"  - type: {step['type']}", f"    channels: [{', '.join(map(str, step['channels']))}]", '    names:']
        lines += [f'      - {name}' for name in step['names']]
    return '\n'.join(lines) + '\n'


# ---- report --------------------------------------------------------------------------------------
def _boundary(distance, coefficient, d_ref_m, speed):
    gain = reflection_gain(distance, coefficient, d_ref_m)
    null = quarter_wave_null_hz(distance, speed)
    return {'distance_m': distance, 'reflection_coefficient': coefficient, 'reflection_gain': round(gain, 4),
            'f_null_1_hz': round(null, 2), 'f_peak_1_hz': round(2 * null, 2),
            'null_depth_db': round(level_db(1 - gain), 2), 'peak_height_db': round(level_db(1 + gain), 2)}


def _recommendations(inputs, flags, front_null, pairs, null, cuts, low_gain):
    advice = []
    if FRONT_NULL in flags:
        flush_null = inputs['speed_of_sound_m_s'] / (4 * FLUSH_MAX_M)
        advice.append(
            f'Front wall: the null at {front_null:.1f} Hz is in the passband. Move the speaker flush, with d_front_m at '
            f'most {FLUSH_MAX_M:g} m: the null goes above {math.floor(flush_null)} Hz, where the speaker beams and '
            'absorption works.')
        advice.append(
            f'Or raise sub_crossover_hz above {front_null:.1f} Hz, if the subwoofer plays that high without being heard '
            'as a separate source, or put 4-inch porous absorption directly behind the speaker. Absorption makes the '
            'null shallower and does not move it, and 4 inches do little below about 200 Hz: measure it.')
    if pairs:
        advice.append('Nulls are stacked: ' + ', '.join(f'{one} and {two}' for one, two in pairs)
                      + '. Make the distances differ, so that the nulls are more than 15 % apart.')
    if NEVER_BOOST in flags:
        advice.append(
            f'Never boost the null at {null[0]:.1f} Hz ({null[1]:.1f} dB). A boost feeds direct sound and reflection '
            'alike, so the null stays; it wastes amplifier power and risks the woofer.')
    if cuts:
        advice.append(f'{len(cuts)} cut-only peak trim(s) are suggested. Use them only where a measurement at the '
                      'listening position shows the peak.')
    if FLUSH in flags:
        advice.append(f'The front wall distance is at most {FLUSH_MAX_M:g} m: keep it. Leave a rear port room to breathe.')
    if CLEAN in flags:
        advice.append('No null or peak of these three boundaries needs a correction.')
    if low_gain > PEAK_TRIM_ABOVE_DB:
        advice.append(f'The walls lift the low end broadly, by {low_gain:+.1f} dB at 30 Hz. That is no interference peak '
                      'and is not trimmed here: match the levels of speaker and subwoofer by measurement.')
    return advice


def analyze_sbir(**values):
    """Judge one position. The keywords and their defaults are those of ``DEFAULTS``."""
    inputs = _inputs(values)
    speed = inputs['speed_of_sound_m_s']
    boundaries = {name: _boundary(inputs[f'd_{name}_m'], inputs[f'r_{name}'], inputs['d_ref_m'], speed)
                  for name in ('front', 'side', 'floor')}
    nulls = {name: quarter_wave_null_hz(inputs[f'd_{name}_m'], speed) for name in boundaries}
    curve = response([(inputs[f'd_{name}_m'],
                       reflection_gain(inputs[f'd_{name}_m'], inputs[f'r_{name}'], inputs['d_ref_m']))
                      for name in boundaries], speed)
    null = min(curve, key=lambda point: point[1])
    peaks = local_peaks(curve)
    peak = max((curve[index] for index in peaks) if peaks else curve, key=lambda point: point[1])
    pairs = coincident_pairs(nulls)
    cuts = synthesize_cuts(curve, inputs['max_peak_cut_db'])

    flags = []
    if inputs['sub_crossover_hz'] <= nulls['front'] <= PASSBAND_TOP_HZ:
        flags.append(FRONT_NULL)
    if pairs:
        flags.append(COINCIDENT)
    if null[1] <= NULL_FLAG_DB:
        flags.append(NEVER_BOOST)
    if cuts:
        flags.append(CUT_APPLIED)
    clean = not flags
    if inputs['d_front_m'] <= FLUSH_MAX_M:
        flags.append(FLUSH)
    if clean:
        flags.append(CLEAN)

    config = camilladsp_config(cuts, inputs['limiter_db'])
    lint = lint_dsp_config(config)
    if lint['violations'] or lint['warnings']:
        raise SbirFrontWallError('camilladsp: the generated configuration did not pass the linter')
    return {
        'schema_version': SCHEMA_VERSION, 'inputs': inputs, 'boundaries': boundaries,
        'deepest_null_hz': null[0], 'deepest_null_db': round(null[1], 2),
        'deepest_null_at_band_edge': null[0] in (BAND_LOW_HZ, BAND_HIGH_HZ),
        'strongest_peak_hz': peak[0], 'strongest_peak_db': round(peak[1], 2), 'strongest_peak_at_band_edge': not peaks,
        'low_edge_gain_db': round(curve[0][1], 2),
        'coincident_pairs': [list(pair) for pair in pairs], 'flags': flags,
        'recommendations': _recommendations(inputs, flags, nulls['front'], pairs, null, cuts, curve[0][1]),
        'peak_cuts': cuts, 'camilladsp_config': config, 'camilladsp_yaml': render_yaml(config),
        'lint': {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']},
        'applied': False, 'live_sound_changed': False}


def run_preset(name=DEFAULT_PRESET, **overrides):
    """``analyze_sbir`` for a preset. Stated values win over those of the preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise SbirFrontWallError(f"preset: unknown, choose one of {', '.join(PRESETS)}")
    return {'preset': name, **analyze_sbir(**{**PRESETS[name][1], **overrides})}


def list_presets():
    """[{'name', 'description', 'safe', 'inputs'}]."""
    return [{'name': name, 'description': text, 'safe': name in SAFE_PRESETS, 'inputs': {**DEFAULTS, **values}}
            for name, (text, values) in PRESETS.items()]


def format_report(report):
    """The report as text."""
    edge = {True: ' (end of the band)', False: ''}
    lines = [f"SBIR front wall engine: {report['preset']}",
             '  Boundary  distance     R   null Hz   peak Hz  null dB  peak dB']
    for name, item in report['boundaries'].items():
        lines.append(f"  {name:<8} {item['distance_m']:>7.2f} m  {item['reflection_coefficient']:.2f} "
                     f"{item['f_null_1_hz']:>9.1f} {item['f_peak_1_hz']:>9.1f} {item['null_depth_db']:>8.1f} "
                     f"{item['peak_height_db']:>+8.1f}")
    lines += [
        'Combined, 30 to 500 Hz:',
        f"  Deepest null    {report['deepest_null_db']:+.1f} dB at {report['deepest_null_hz']:.1f} Hz"
        + edge[report['deepest_null_at_band_edge']],
        f"  Strongest peak  {report['strongest_peak_db']:+.1f} dB at {report['strongest_peak_hz']:.1f} Hz"
        + edge[report['strongest_peak_at_band_edge']],
        f"  Low-end lift    {report['low_edge_gain_db']:+.1f} dB at 30 Hz",
        'Flags:', *(f'  {flag}' for flag in report['flags']),
        'Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    lines.append('Cut-only peak trim:' if report['peak_cuts'] else 'Cut-only peak trim: none')
    lines += [f"  {cut['freq_hz']:.1f} Hz  {cut['gain_db']:+.2f} dB  Q {cut['q']:.2f}" for cut in report['peak_cuts']]
    lines += [f"Limiter: {report['inputs']['limiter_db']:g} dBFS",
              f"DSP linter: {len(report['lint']['violations'])} violations, {len(report['lint']['warnings'])} warnings",
              'Read-only: nothing was changed and no sound was played.']
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.sbir_front_wall_engine', allow_abbrev=False,
                                     description='SBIR nulls and a cut-only peak trim for one speaker. Read-only.')
    parser.add_argument('--preset', default=DEFAULT_PRESET, metavar='NAME', help=f'default: {DEFAULT_PRESET}')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP snippet')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and stop')
    for name in LIMITS:
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N', help='overrides the preset')
    parser.add_argument('--allow-null-boost-eq', action='store_true', default=None, help='always refused')
    return parser


def main(argv=None):
    """0 for a report, 2 for a refusal."""
    args = _parser().parse_args(argv)
    if args.list_presets:
        presets = list_presets()
        print(json.dumps(presets, indent=2) if args.json
              else '\n'.join(f"{item['name']}\n    {item['description']}" for item in presets))
        return 0
    overrides = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    try:
        report = run_preset(args.preset, **overrides)
    except SbirFrontWallError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    elif args.emit_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
