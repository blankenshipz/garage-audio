"""Sub-to-mains vector sum, crossover polarity and delay alignment, and a cut-only overlap trim (stdlib only).

``analyze_sum(...)`` takes the fields of ``DEFAULTS`` and an optional ``preset`` and returns a plain JSON dict.
``build_camilladsp_config`` makes a complete 2.1 CamillaDSP configuration of the recommendation, and ``render_yaml`` its
text. The parts are also there on their own: ``electrical_response``, ``mains_response``, ``sub_response``,
``evaluate_sum``, ``solve_alignment``, ``overlap_trim`` and ``list_presets``. Anything unusable or unsafe raises
``BassManagementSafetyError``, a ``ValueError`` whose message starts with the name of the field.

Model, at s = jw, with c the speed of sound and all delays in seconds:

* H_mains = HP(crossover) * BW2 HP(mains_natural_f3) * exp(-jw (mains_distance / c + mains delay))
* H_sub = LP(crossover) * BW2 HP(sub_hpf) * polarity * exp(-jw (sub_distance / c + sub latency + sub delay))
* The subsonic high-pass is part of H_sub because the emitted configuration contains it: at 80 Hz a 20 Hz one still
  turns the phase by about 21 degrees. The roll-off of the subwoofer box itself is not modeled.
* Slopes: ``bw2`` is one 2nd-order Butterworth section (Q 0.7071), ``lr2`` is one 2nd-order section with Q 0.5
  (two cascaded 1st-order sections, -6 dB at the crossover), ``lr4`` is two Butterworth sections in series,
  ``bw4`` is sections with a Q of 0.5412 and 1.3066. The configuration gets the filter that was modeled.
* Grid: 49 log-spaced points from half to twice the crossover; the middle one is the crossover.

Two references, for two questions:

* Alignment: the deviation is 20 log10(|H_mains + H_sub| / (|H_mains| + |H_sub|)). It is 0 dB in phase and negative for a
  cancellation. By the triangle inequality it is never positive, so it cannot show an overlap hump.
* Overlap bump: that reference cannot show a hump, so ``max_bump_db`` is the highest level of the sum on the grid above
  the 0 dB passband of the filters, and ``overlap_bump_db`` is that level at the crossover itself. Two in-phase -3 dB Butterworth slopes give +3 dB.

The solver tries both polarities and 0 to 20 ms in steps of 0.25 ms on the subwoofer or on the mains, never on both. The
result replaces the current delays and polarity. The trim is one peaking cut on the mains and the subwoofer alike, so it
does not change their relative phase. A null is never boosted.

Read-only: nothing here plays, applies a setting, writes a file or opens a device.
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import os
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
SLOPES = ('lr2', 'lr4', 'bw2', 'bw4')
POLARITIES = ('normal', 'inverted')
ENCLOSURES = ('sealed', 'ported')
BW2_Q = (1 / math.sqrt(2),)
LR2_Q = (0.5,)
BW4_Q = tuple(1 / (2 * math.sin(math.pi * k / 8)) for k in (3, 1))      # 0.5412 and 1.3066
SECTION_Q = {'lr2': LR2_Q, 'bw2': BW2_Q, 'lr4': BW2_Q * 2, 'bw4': BW4_Q}
COMBO = {'lr2': ('LinkwitzRiley', 2), 'bw2': ('Butterworth', 2), 'lr4': ('LinkwitzRiley', 4), 'bw4': ('Butterworth', 4)}

GRID_POINTS = 49
MAX_DELAY_MS, DELAY_STEP_MS = 20.0, 0.25
DELAY_STEPS = round(MAX_DELAY_MS / DELAY_STEP_MS)
FLOOR_DB = -200.0                           # a perfect null, so that the JSON stays finite

COHERENT_PHASE_DEG, COHERENT_DIP_DB = 35.0, -2.5
SUCKOUT_DIP_DB = -4.0
DELAY_IMPROVEMENT_DB = 1.5
TRIM_THRESHOLD_DB, MAX_TRIM_DB, TRIM_Q = 1.5, 4.0, 1.0

SEALED_HPF_HZ, HPF_FLOOR_HZ, PORT_HPF_SHARE = 20.0, 18.0, 0.75
NORMAL_CROSSOVER_HZ = (40.0, 200.0)
SAMPLE_RATE_HZ = 48000

# Outside these, inclusive, a value is refused.
LIMITS = {
    'crossover_hz': (30.0, 250.0, 'Hz'), 'mains_natural_f3_hz': (1.0, 1000.0, 'Hz'),
    'mains_distance_m': (0.5, 15.0, 'm'), 'sub_distance_m': (0.5, 15.0, 'm'),
    'sub_internal_dsp_latency_ms': (0.0, 15.0, 'ms'), 'current_sub_delay_ms': (0.0, MAX_DELAY_MS, 'ms'),
    'current_mains_delay_ms': (0.0, MAX_DELAY_MS, 'ms'), 'fb_hz': (5.0, 200.0, 'Hz'),
    'sub_hpf_hz': (HPF_FLOOR_HZ, 250.0, 'Hz'), 'limiter_db': (-12.0, -0.1, 'dBFS'),
    'speed_of_sound_mps': (300.0, 370.0, 'm/s')}
CHOICES = {'mains_slope': SLOPES, 'sub_slope': SLOPES, 'current_sub_polarity': POLARITIES,
           'enclosure_type': ENCLOSURES}
# None: fb_hz is needed for a ported subwoofer, sub_hpf_hz follows from the enclosure.
DEFAULTS = {
    'crossover_hz': 80.0, 'mains_slope': 'lr4', 'sub_slope': 'lr4', 'mains_natural_f3_hz': 65.0,
    'mains_distance_m': 3.0, 'sub_distance_m': 3.0, 'sub_internal_dsp_latency_ms': 0.0,
    'current_sub_delay_ms': 0.0, 'current_mains_delay_ms': 0.0, 'current_sub_polarity': 'normal',
    'enclosure_type': 'sealed', 'fb_hz': None, 'sub_hpf_hz': None, 'limiter_db': -1.0,
    'speed_of_sound_mps': 343.0, 'boost_crossover_null': False}
OPTIONAL = ('fb_hz', 'sub_hpf_hz')

DEFAULT_PRESET = 'lr4_80hz_time_aligned_coherent'
PRESETS = {
    'lr4_80hz_time_aligned_coherent': {
        'description': 'LR4 at 80 Hz, large mains already delayed to line up with the subwoofer',
        'mains_natural_f3_hz': 30.0, 'current_mains_delay_ms': 0.25},
    'lr2_vs_lr4_inverted_suckout_fixed': {
        'description': 'different slopes and an inverted subwoofer: a deep suck-out that a polarity flip fixes',
        'mains_slope': 'lr2', 'sub_slope': 'lr4', 'current_sub_polarity': 'inverted'},
    'sub_plate_amp_10ms_latency_mains_delayed': {
        'description': 'ported powered subwoofer with 10 ms of plate-amp DSP latency: the mains have to wait',
        'mains_natural_f3_hz': 30.0, 'sub_internal_dsp_latency_ms': 10.0, 'enclosure_type': 'ported', 'fb_hz': 28.0},
    'bw2_overlap_bump_cut_only_trimmed': {
        'description': 'BW2 slopes on large mains: the aligned sum has a hump, which is trimmed by a cut',
        'mains_slope': 'bw2', 'sub_slope': 'bw2', 'mains_natural_f3_hz': 30.0, 'current_sub_polarity': 'inverted'},
    'unsafe_boost_crossover_null': {
        'description': 'REFUSED: asks for a boost to fill the null',
        'current_sub_polarity': 'inverted', 'boost_crossover_null': True},
    'unsafe_negative_sub_delay': {
        'description': 'REFUSED: asks for a negative subwoofer delay',
        'current_sub_delay_ms': -2.5}}


class BassManagementSafetyError(ValueError):
    """A value that is refused. The message starts with the name of the field."""


# ---- input ---------------------------------------------------------------------------------------
def _number(value, name, limits=None):
    if type(value) not in (int, float):
        raise BassManagementSafetyError(f'{name}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise BassManagementSafetyError(f'{name}: must be finite')
    if limits:
        low, high, unit = limits
        if not low <= value <= high:
            raise BassManagementSafetyError(f'{name}: {value:g} {unit} is refused; it must be from {low:g} to {high:g} '
                                            f'{unit}')
    return value + 0.0                      # no -0.0


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest subsonic high-pass: 18 Hz, and for a ported box also 0.75 of its tuning."""
    return max(HPF_FLOOR_HZ, PORT_HPF_SHARE * fb_hz) if enclosure_type == 'ported' else HPF_FLOOR_HZ


def _setup(preset, values):
    if preset is not None and (not isinstance(preset, str) or preset not in PRESETS):
        raise BassManagementSafetyError(f"preset: must be one of {', '.join(PRESETS)}")
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise BassManagementSafetyError(f'{unknown[0]}: is not a known field')
    chosen = {key: item for key, item in PRESETS.get(preset, {}).items() if key != 'description'}
    setup = {**DEFAULTS, **chosen, **values}
    boost = setup['boost_crossover_null']
    if type(boost) is not bool:
        raise BassManagementSafetyError('boost_crossover_null: must be true or false')
    if boost:
        raise BassManagementSafetyError('boost_crossover_null: refused. A boost raises both sides of a cancellation '
                                        'alike, so the null stays; correct the polarity and the delay instead')
    for name, allowed in CHOICES.items():
        if not isinstance(setup[name], str) or setup[name] not in allowed:
            raise BassManagementSafetyError(f"{name}: must be one of {', '.join(allowed)}")
    for name, limits in LIMITS.items():
        if setup[name] is not None or name not in OPTIONAL:
            setup[name] = _number(setup[name], name, limits)
    if setup['enclosure_type'] == 'sealed':
        setup['fb_hz'] = None               # there is no port
    elif setup['fb_hz'] is None:
        raise BassManagementSafetyError('fb_hz: is required for a ported subwoofer')
    floor = subsonic_floor_hz(setup['enclosure_type'], setup['fb_hz'])
    if setup['sub_hpf_hz'] is None:
        setup['sub_hpf_hz'] = SEALED_HPF_HZ if setup['enclosure_type'] == 'sealed' else floor
    if setup['sub_hpf_hz'] < floor:
        raise BassManagementSafetyError(f"sub_hpf_hz: {setup['sub_hpf_hz']:g} Hz is refused; a port tuned to "
                                        f"{setup['fb_hz']:g} Hz needs at least {floor:g} Hz")
    if setup['sub_hpf_hz'] >= setup['crossover_hz']:
        raise BassManagementSafetyError(f"sub_hpf_hz: {setup['sub_hpf_hz']:g} Hz must be below crossover_hz "
                                        f"({setup['crossover_hz']:g} Hz)")
    return setup


# ---- transfer functions --------------------------------------------------------------------------
def _section(freq_hz, corner_hz, q, highpass):
    s = 1j * freq_hz / corner_hz
    return (s * s if highpass else 1.0) / (s * s + s / q + 1.0)


def electrical_response(freq_hz, corner_hz, slope, kind):
    """The complex response of a crossover slope. ``kind`` is 'highpass' or 'lowpass'."""
    if not isinstance(slope, str) or slope not in SLOPES:
        raise BassManagementSafetyError(f"slope: must be one of {', '.join(SLOPES)}")
    if kind not in ('highpass', 'lowpass'):
        raise BassManagementSafetyError('kind: must be highpass or lowpass')
    limits = (0.01, 100000.0, 'Hz')
    freq_hz, corner_hz = _number(freq_hz, 'freq_hz', limits), _number(corner_hz, 'corner_hz', limits)
    result = 1.0 + 0j
    for q in SECTION_Q[slope]:
        result *= _section(freq_hz, corner_hz, q, kind == 'highpass')
    return result


def _late(freq_hz, delay_ms):
    return cmath.exp(-2j * math.pi * freq_hz * delay_ms / 1000.0)


def _travel_ms(setup, path):
    return setup[f'{path}_distance_m'] / setup['speed_of_sound_mps'] * 1000.0


def _mains(setup, freq, delay_ms):
    return (electrical_response(freq, setup['crossover_hz'], setup['mains_slope'], 'highpass')
            * _section(freq, setup['mains_natural_f3_hz'], BW2_Q[0], True)
            * _late(freq, _travel_ms(setup, 'mains') + delay_ms))


def _sub(setup, freq, delay_ms, polarity):
    return (electrical_response(freq, setup['crossover_hz'], setup['sub_slope'], 'lowpass')
            * _section(freq, setup['sub_hpf_hz'], BW2_Q[0], True) * (-1.0 if polarity == 'inverted' else 1.0)
            * _late(freq, _travel_ms(setup, 'sub') + setup['sub_internal_dsp_latency_ms'] + delay_ms))


def mains_response(freq_hz, preset=None, **values):
    """H_mains with the current delay of the mains."""
    setup = _setup(preset, values)
    return _mains(setup, _number(freq_hz, 'freq_hz', (0.01, 100000.0, 'Hz')), setup['current_mains_delay_ms'])


def sub_response(freq_hz, preset=None, **values):
    """H_sub with the current delay and polarity of the subwoofer."""
    setup = _setup(preset, values)
    return _sub(setup, _number(freq_hz, 'freq_hz', (0.01, 100000.0, 'Hz')), setup['current_sub_delay_ms'],
                setup['current_sub_polarity'])


def frequency_grid(crossover_hz):
    """49 log-spaced frequencies from half to twice the crossover."""
    middle = GRID_POINTS // 2
    return [crossover_hz * 2.0 ** ((index - middle) / middle) for index in range(GRID_POINTS)]


# ---- sum and solver ------------------------------------------------------------------------------
def _db(ratio):
    return max(FLOOR_DB, 20.0 * math.log10(ratio)) if ratio > 0 else FLOOR_DB


def _deviations(mains, sub):
    """dB below the in-phase sum. Rounding can give 1e-16 too much, which the limit at 0 dB removes."""
    return [min(0.0, _db(abs(one + two) / (abs(one) + abs(two)))) for one, two in zip(mains, sub)]


def _rms(values):
    return math.sqrt(sum(value * value for value in values) / len(values))


def _evaluate(setup, polarity, sub_delay_ms, mains_delay_ms):
    grid = frequency_grid(setup['crossover_hz'])
    mains = [_mains(setup, freq, mains_delay_ms) for freq in grid]
    sub = [_sub(setup, freq, sub_delay_ms, polarity) for freq in grid]
    deviations = _deviations(mains, sub)
    middle = GRID_POINTS // 2
    dip = min(range(GRID_POINTS), key=deviations.__getitem__)
    level = _db(abs(mains[middle] + sub[middle]))
    return {
        'polarity': polarity, 'sub_delay_ms': sub_delay_ms, 'mains_delay_ms': mains_delay_ms,
        'phase_delta_deg': abs(math.degrees(cmath.phase(mains[middle] * sub[middle].conjugate()))),
        'max_dip_db': deviations[dip], 'max_dip_freq_hz': grid[dip],
        'max_bump_db': max(0.0, *(_db(abs(one + two)) for one, two in zip(mains, sub))),
        'rms_flatness_error_db': _rms(deviations),
        'sum_level_at_crossover_db': level, 'overlap_bump_db': max(0.0, level)}


def _solve(setup):
    grid = frequency_grid(setup['crossover_hz'])
    mains = [_mains(setup, freq, 0.0) for freq in grid]
    subs = {name: [_sub(setup, freq, 0.0, name) for freq in grid] for name in POLARITIES}
    best = None
    for step in range(DELAY_STEPS + 1):
        delay = step * DELAY_STEP_MS
        turn = [_late(freq, delay) for freq in grid]
        for path in ('sub', 'mains') if step else ('none',):
            for polarity in POLARITIES:
                one, two = mains, subs[polarity]
                if path == 'sub':
                    two = [value * factor for value, factor in zip(two, turn)]
                elif path == 'mains':
                    one = [value * factor for value, factor in zip(one, turn)]
                # Rounded, so that equal results are a tie and not decided by the last bit.
                key = (round(_rms(_deviations(one, two)), 9), delay, polarity != setup['current_sub_polarity'])
                if best is None or key < best[0]:
                    best = key, polarity, path, delay
    _, polarity, path, delay = best
    return {'delayed_path': path, 'delay_ms': delay,
            **_evaluate(setup, polarity, delay if path == 'sub' else 0.0, delay if path == 'mains' else 0.0)}


def _trim(setup, optimal):
    bump = optimal['overlap_bump_db']
    if bump < TRIM_THRESHOLD_DB:
        return None
    return {'type': 'Peaking', 'freq_hz': setup['crossover_hz'], 'q': TRIM_Q, 'gain_db': -min(MAX_TRIM_DB, round(bump, 4))}


def evaluate_sum(preset=None, **values):
    """The metrics of the current polarity and delays."""
    setup = _setup(preset, values)
    return _evaluate(setup, setup['current_sub_polarity'], setup['current_sub_delay_ms'],
                     setup['current_mains_delay_ms'])


def solve_alignment(preset=None, **values):
    """The polarity and the one non-negative delay with the lowest RMS error, and its metrics."""
    return _solve(_setup(preset, values))


def overlap_trim(preset=None, **values):
    """The peaking cut for the hump that is left after the alignment, or None."""
    setup = _setup(preset, values)
    return _trim(setup, _solve(setup))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(slope, kind, freq):
    family, order = COMBO[slope]
    return {'type': 'BiquadCombo', 'parameters': {'type': family + kind, 'freq': freq, 'order': order}}


def _delay_filter(delay):
    return {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': False}}


def _config(setup, optimal, trim):
    filters = {'mains_highpass': _combo(setup['mains_slope'], 'Highpass', setup['crossover_hz']),
               'sub_subsonic_highpass': _combo('bw2', 'Highpass', setup['sub_hpf_hz']),
               'sub_lowpass': _combo(setup['sub_slope'], 'Lowpass', setup['crossover_hz'])}
    mains, sub = ['mains_highpass'], ['sub_subsonic_highpass', 'sub_lowpass']
    if optimal['polarity'] == 'inverted':
        filters['sub_polarity'] = {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': True, 'mute': False}}
        sub.append('sub_polarity')
    for path, names in (('mains', mains), ('sub', sub)):
        if optimal['delayed_path'] == path:
            filters[f'{path}_delay'] = _delay_filter(optimal['delay_ms'])
            names.append(f'{path}_delay')
    if trim:
        filters['overlap_trim'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': trim['freq_hz'], 'q': trim['q'], 'gain': trim['gain_db']}}
        mains.append('overlap_trim')
        sub.append('overlap_trim')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'],
                                                                   'soft_clip': False}}
    routes = [[(0, 0.0)], [(1, 0.0)], [(0, -6.1), (1, -6.1)]]       # the sum of both stays below 0 dB
    return {
        'title': 'Bass management 2.1, cut-only',
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'bass_management': {
            'channels': {'in': 2, 'out': 3},
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                   for channel, gain in sources]}
                        for dest, sources in enumerate(routes)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'bass_management'},
                     {'type': 'Filter', 'channels': [0, 1], 'names': [*mains, 'output_limiter']},
                     {'type': 'Filter', 'channels': [2], 'names': [*sub, 'output_limiter']}]}


def _assert_config_safe(config, fb_hz=None):
    """Refuse any boost, an unsafe limiter or delay, a limiter that is not last, or a linter finding."""
    try:
        for name, item in config['filters'].items():
            parameters = item['parameters']
            if _number(parameters.get('gain', 0.0), f'filters.{name}.gain') > 0:
                raise BassManagementSafetyError(f'filters.{name}.gain: a boost is refused')
            if item['type'] == 'Limiter':
                _number(parameters['clip_limit'], f'filters.{name}.clip_limit', LIMITS['limiter_db'])
            if item['type'] == 'Delay':
                _number(parameters['delay'], f'filters.{name}.delay', LIMITS['current_sub_delay_ms'])
            if name == 'sub_subsonic_highpass':
                _number(parameters['freq'], f'filters.{name}.freq', LIMITS['sub_hpf_hz'])
        for name, mixer in config['mixers'].items():
            for target in mixer['mapping']:
                for source in target['sources']:
                    if _number(source['gain'], f'mixers.{name}.gain') > 0:
                        raise BassManagementSafetyError(f'mixers.{name}.gain: a boost is refused')
        for step in config['pipeline']:
            if step['type'] == 'Filter' and config['filters'][step['names'][-1]]['type'] != 'Limiter':
                raise BassManagementSafetyError('pipeline: the limiter must be the last filter')
        ported = {} if fb_hz is None else {'ported_sub_channels': [2], 'port_tuning_hz': fb_hz}
        lint = lint_dsp_config(config, speaker_mode='2.1', **ported)
    except (KeyError, TypeError, AttributeError, IndexError):
        raise BassManagementSafetyError('config: is not a configuration of build_camilladsp_config') from None
    except DspLinterError as error:
        raise BassManagementSafetyError(f'config: {error}') from None
    if lint['violations'] or lint['warnings']:
        raise BassManagementSafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def build_camilladsp_config(preset=None, **values):
    """The recommendation as a CamillaDSP dict: outputs 0 and 1 are the mains, 2 is the subwoofer."""
    return analyze_sum(preset, **values)['camilladsp_config']


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config, fb_hz=None):
    """The YAML text of a configuration, which is checked again. Give ``fb_hz`` for a ported subwoofer."""
    _assert_config_safe(config, fb_hz)
    return '\n'.join(_yaml_lines(config, 0)) + '\n'


# ---- report --------------------------------------------------------------------------------------
def _tidy(value):
    """Round the metrics of a report. Decisions are made before."""
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    return round(value, 4) + 0.0 if isinstance(value, float) else value


def _notes(setup, optimal):
    notes = []
    low, high = NORMAL_CROSSOVER_HZ
    if not low <= setup['crossover_hz'] <= high:
        notes.append(f"crossover_hz: {setup['crossover_hz']:g} Hz is outside the usual {low:g} to {high:g} Hz.")
    if optimal['max_dip_db'] <= SUCKOUT_DIP_DB:
        notes.append(f"A dip of {optimal['max_dip_db']:.1f} dB stays after the alignment. Move a speaker or change a "
                     'slope; do not boost it.')
    if optimal['delay_ms'] >= MAX_DELAY_MS:
        notes.append(f'The delay is at its limit of {MAX_DELAY_MS:g} ms; the true optimum can be beyond it.')
    return notes


def analyze_sum(preset=None, **values):
    """Judge the current settings and recommend a polarity, one delay and a cut. Returns a plain JSON dict."""
    setup = _setup(preset, values)
    current = _evaluate(setup, setup['current_sub_polarity'], setup['current_sub_delay_ms'],
                        setup['current_mains_delay_ms'])
    optimal = _solve(setup)
    undelayed = _evaluate(setup, optimal['polarity'], 0.0, 0.0)
    # Against the same polarity without a delay, so that a polarity flip alone does not count, and against the current
    # settings, so that a delay that is already right does not count either.
    gained = min(undelayed['rms_flatness_error_db'], current['rms_flatness_error_db']) - optimal['rms_flatness_error_db']
    trim = _trim(setup, optimal)
    config = _config(setup, optimal, trim)
    lint = _assert_config_safe(config, setup['fb_hz'])
    flags = [name for name, active in (
        ('CROSSOVER_SUM_COHERENT', current['phase_delta_deg'] <= COHERENT_PHASE_DEG
         and current['max_dip_db'] > COHERENT_DIP_DB),
        ('PHASE_CANCELLATION_SUCKOUT_DETECTED', current['max_dip_db'] <= SUCKOUT_DIP_DB),
        ('POLARITY_INVERSION_RECOMMENDED', optimal['polarity'] != setup['current_sub_polarity']),
        ('DELAY_ALIGNMENT_IMPROVES_SUM', gained >= DELAY_IMPROVEMENT_DB),
        ('OVERLAP_BUMP_TRIMMED_CUT_ONLY', trim is not None),
        ('NO_POSITIVE_NULL_BOOST_VERIFIED', True)) if active]       # _assert_config_safe raised otherwise
    return {
        'schema_version': SCHEMA_VERSION, 'preset': preset, 'safe': True, 'inputs': setup,
        'current': _tidy(current), 'optimal': _tidy(optimal),
        'delay_improvement_db': _tidy(gained),
        'flatness_improvement_db': _tidy(current['rms_flatness_error_db'] - optimal['rms_flatness_error_db']),
        'overlap_trim': trim,
        'sum_level_after_trim_db': _tidy(optimal['sum_level_at_crossover_db'] + (trim['gain_db'] if trim else 0.0)),
        'flags': flags, 'notes': _notes(setup, optimal),
        'dsp_linter': {key: lint[key] for key in ('verdict', 'safe', 'violations', 'warnings')},
        'camilladsp_config': config}


def list_presets():
    """Name to description of every preset."""
    return {name: item['description'] for name, item in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _state_text(label, state):
    return (f"{label}: sub polarity {state['polarity']}, sub delay {state['sub_delay_ms']:.2f} ms, mains delay "
            f"{state['mains_delay_ms']:.2f} ms\n"
            f"  phase delta {state['phase_delta_deg']:.1f} deg, max dip {state['max_dip_db']:.2f} dB at "
            f"{state['max_dip_freq_hz']:.1f} Hz, RMS error {state['rms_flatness_error_db']:.2f} dB, overlap bump "
            f"{state['overlap_bump_db']:.2f} dB")


def _report_text(report):
    setup, trim = report['inputs'], report['overlap_trim']
    lines = [f"Crossover: {setup['crossover_hz']:g} Hz, mains {setup['mains_slope']}, sub {setup['sub_slope']}, "
             f"subsonic high-pass {setup['sub_hpf_hz']:g} Hz",
             f"Mains: {setup['mains_distance_m']:g} m, natural f3 {setup['mains_natural_f3_hz']:g} Hz. Subwoofer: "
             f"{setup['sub_distance_m']:g} m, {setup['enclosure_type']}, latency "
             f"{setup['sub_internal_dsp_latency_ms']:g} ms",
             _state_text('Current', report['current']), _state_text('Optimal', report['optimal']),
             'Overlap trim: ' + (f"{trim['gain_db']:.2f} dB at {trim['freq_hz']:g} Hz, Q {trim['q']:g}"
                                 if trim else 'none needed'),
             f"DSP linter: {report['dsp_linter']['verdict']}", 'Flags:']
    lines += [f'  {flag}' for flag in report['flags']]
    lines += [f'Note: {note}' for note in report['notes']]
    return '\n'.join(lines) + '\n'


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.bass_management_sum_engine', allow_abbrev=False,
        description='Sum of a subwoofer and the mains at the crossover: polarity, delay and a cut-only trim. Read-only.',
        epilog='Exit status: 0 done, 2 refused value or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME',
                        help=f'a preset, {DEFAULT_PRESET} if none is given; the other options replace its values')
    parser.add_argument('--list-presets', action='store_true', help='print the presets')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print the CamillaDSP configuration; with --json, add it as camilladsp_yaml')
    for name in DEFAULTS:
        option = '--' + name.replace('_', '-')
        if name == 'boost_crossover_null':
            parser.add_argument(option, action='store_true', default=argparse.SUPPRESS, help='always refused')
        elif name in CHOICES:
            parser.add_argument(option, default=argparse.SUPPRESS, metavar='NAME', help=', '.join(CHOICES[name]))
        else:
            low, high, unit = LIMITS[name]
            parser.add_argument(option, type=float, default=argparse.SUPPRESS, metavar='X',
                                help=f'{low:g} to {high:g} {unit}')
    return parser


def _run(options):
    if options.list_presets:
        presets = list_presets()
        return (json.dumps(presets, indent=2) + '\n' if options.json
                else ''.join(f'{name}: {text}\n' for name, text in presets.items()))
    values = {name: getattr(options, name) for name in DEFAULTS if hasattr(options, name)}
    report = analyze_sum(DEFAULT_PRESET if options.preset is None else options.preset, **values)
    if options.emit_yaml:
        text = render_yaml(report['camilladsp_config'], report['inputs']['fb_hz'])
        if not options.json:
            return text
        report['camilladsp_yaml'] = text
    return json.dumps(report, indent=2, allow_nan=False) + '\n' if options.json else _report_text(report)


def main(argv=None):
    """Run the command line and return the exit status: 0 done, 2 refused value or wrong arguments."""
    try:
        text = _run(_parser().parse_args(argv))
    except SystemExit as stop:              # --help or wrong arguments
        return stop.code or 0
    except BassManagementSafetyError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except BrokenPipeError:                 # the reader left early, as with | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == '__main__':
    sys.exit(main())
