"""Delay, polarity and level alignment of two subwoofers at one listening position (stdlib only).

``solve_alignment(...)`` takes the fields of ``DualSubSetup`` and an optional ``preset`` and returns a JSON-ready dict.
``build_dsp_config(...)`` adds the CamillaDSP configuration of the same setup, checked with ``dsp_linter``.

Model: direct sound only. Each sub is its enclosure alignment (sealed: 2nd-order Butterworth high-pass at f3, ported:
4th-order Butterworth high-pass at the port tuning Fb), times its 4th-order Butterworth subsonic high-pass, times the
path delay exp(-j 2 pi f d / c), times its DSP delay, polarity and level. The crossover low-pass is the same on both
subs, so it changes no result and is left out. Room modes and reflections are not modeled.

Summation gain is 20 log10(|H1 + H2| / (|H1| + |H2|)): 0 dB is fully coherent, which for two equal subs is +6.02 dB
over one of them. The solver tries every delay from 0 to 20 ms in 0.25 ms steps on the closer sub, with sub 2 normal
and inverted, and takes the highest score = mean gain - 0.5 * ripple (peak to dip) in the passband. A candidate whose
mean is below the baseline (0 ms, both normal) is not eligible. Ties go to normal polarity, then to the shorter delay.

Every unsafe value raises ``DualSubError``; nothing is ever clamped. Read-only: nothing here writes a file, opens a
device or changes live sound.
"""
from __future__ import annotations

import argparse
import cmath
import dataclasses
import json
import math
import os
import sys
from typing import Optional

from .agent_policy_engine import SUBSONIC_MIN_HZ, subsonic_floor_hz
from .dsp_linter import DspLinterError, lint_dsp_config
from .ops_mcp.room import to_yaml

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
ENCLOSURES = ('sealed', 'ported')
POLARITIES = ('normal', 'inverted')
DEFAULT_SEALED_F3_HZ = 30.0
ANALYSIS_HZ = (25.0, 160.0)
GRID_STEP_HZ = 0.5
PASSBAND_LOW_HZ = 30.0
MIN_PASSBAND_HZ = 5.0
MAX_DELAY_MS = 20.0
DELAY_STEP_MS = 0.25
RIPPLE_WEIGHT = 0.5
COHERENT_PHASE_DEG = 45.0
SEVERE_DIP_DB = -4.0
OPTIMAL_MEAN_DB, OPTIMAL_DIP_DB = -0.5, -3.0
LEVEL_FLOOR_DB = -60.0
TABLE_HZ = (25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0)
LIMITS = {   # field: low, high, unit; both ends are allowed
    'sub1_fb_hz': (5.0, 200.0, 'Hz'), 'sub2_fb_hz': (5.0, 200.0, 'Hz'),
    'sub1_sens_db': (60.0, 130.0, 'dB'), 'sub2_sens_db': (60.0, 130.0, 'dB'),
    'crossover_hz': (40.0, 200.0, 'Hz'), 'speed_of_sound_m_s': (300.0, 400.0, 'm/s'),
    'requested_delay_ms': (0.0, MAX_DELAY_MS, 'ms'), 'limiter_db': (-12.0, -0.1, 'dBFS'),
}
MAX_LENGTH_M = 100.0
SAFETY_NOTE = 'Read-only: nothing was applied and no sound was played.'
ASSUMPTIONS = (
    'Direct sound at one listening position; room modes, walls and reflections are not modeled.',
    'Enclosures are ideal Butterworth alignments. Measure both subs together before you trust a number.',
    'The time alignment of the subs against the mains is not calculated.',
)

PRESETS = {
    'matched_dual_sealed_asymmetric_2_5m_vs_5_0m': {
        'description': 'Two equal sealed subs, one at 2.5 m and one at 5.0 m',
        'sub1_distance_m': 2.5, 'sub2_distance_m': 5.0, 'sub1_enclosure': 'sealed', 'sub2_enclosure': 'sealed',
        'sub1_fb_hz': 30.0, 'sub2_fb_hz': 30.0, 'sub1_sens_db': 90.0, 'sub2_sens_db': 90.0, 'crossover_hz': 80.0},
    'diagonal_dual_ported_30hz_garage_corners': {
        'description': 'Two ported subs tuned to 30 Hz in opposite garage corners',
        'sub1_distance_m': 5.4, 'sub2_distance_m': 2.2, 'sub1_enclosure': 'ported', 'sub2_enclosure': 'ported',
        'sub1_fb_hz': 30.0, 'sub2_fb_hz': 30.0, 'sub1_sens_db': 93.0, 'sub2_sens_db': 93.0, 'crossover_hz': 80.0,
        'room_length_m': 6.5},
    'mixed_sealed_12_and_ported_15_phase_risk': {
        'description': 'Sealed 12 inch with a louder ported 15 inch: their phase differs near the port tuning',
        'sub1_distance_m': 3.0, 'sub2_distance_m': 4.2, 'sub1_enclosure': 'sealed', 'sub2_enclosure': 'ported',
        'sub1_fb_hz': 35.0, 'sub2_fb_hz': 32.0, 'sub1_sens_db': 88.0, 'sub2_sens_db': 93.0, 'crossover_hz': 80.0},
    'co_located_front_wall_subs_zero_delay': {
        'description': 'Two equal sealed subs side by side at the front wall',
        'sub1_distance_m': 3.5, 'sub2_distance_m': 3.5, 'sub1_enclosure': 'sealed', 'sub2_enclosure': 'sealed',
        'sub1_fb_hz': 30.0, 'sub2_fb_hz': 30.0, 'sub1_sens_db': 90.0, 'sub2_sens_db': 90.0, 'crossover_hz': 80.0},
    'unsafe_delay_exceeds_20ms_cap': {
        'description': 'REFUSED: 8 m path difference needs more than 20 ms',
        'sub1_distance_m': 1.0, 'sub2_distance_m': 9.0, 'sub1_enclosure': 'sealed', 'sub2_enclosure': 'sealed'},
    'unsafe_ported_hpf_below_floor': {
        'description': 'REFUSED: 18 Hz subsonic high-pass on a sub tuned to 30 Hz',
        'sub1_distance_m': 2.5, 'sub2_distance_m': 4.0, 'sub1_enclosure': 'ported', 'sub2_enclosure': 'ported',
        'sub1_fb_hz': 30.0, 'sub2_fb_hz': 30.0, 'sub1_hpf_hz': 18.0},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


class DualSubError(ValueError):
    """An input that is refused. ``code`` is stable, ``message`` is for people."""

    def __init__(self, message, code='out_of_range'):
        super().__init__(message)
        self.message, self.code = message, code


@dataclasses.dataclass(frozen=True)
class DualSubSetup:
    """``subN_fb_hz`` is the port tuning of a ported sub and the f3 of a sealed one."""
    sub1_distance_m: float
    sub2_distance_m: float
    sub1_enclosure: str = 'sealed'
    sub2_enclosure: str = 'sealed'
    sub1_fb_hz: Optional[float] = None
    sub2_fb_hz: Optional[float] = None
    sub1_sens_db: float = 90.0
    sub2_sens_db: float = 90.0
    sub1_hpf_hz: Optional[float] = None
    sub2_hpf_hz: Optional[float] = None
    crossover_hz: float = 80.0
    speed_of_sound_m_s: float = 343.0
    room_length_m: Optional[float] = None
    requested_delay_ms: Optional[float] = None
    limiter_db: float = -1.0
    allow_positive_sub_boost: bool = False


FIELDS = tuple(field.name for field in dataclasses.fields(DualSubSetup))


# ---- input ---------------------------------------------------------------------------------------
def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DualSubError(f'{name}: must be a number, not {value!r}', 'invalid_number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise DualSubError(f'{name}: must be a finite number', 'invalid_number')
    return value


def _limited(value, name):
    value = _number(value, name)
    low, high, unit = LIMITS[name]
    if not low <= value <= high:
        raise DualSubError(f'{name}: must be from {low:g} to {high:g} {unit}, not {value:g}')
    return value


def _length(value, name):
    value = _number(value, name)
    if not 0 < value <= MAX_LENGTH_M:
        raise DualSubError(f'{name}: must be above 0 and at most {MAX_LENGTH_M:g} m, not {value:g}')
    return value


def make_setup(preset=None, **values):
    """A checked setup with every default filled in. Given values replace those of the preset."""
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise DualSubError(f'unknown field: {unknown[0]}', 'unknown_field')
    base = {}
    if preset is not None:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise DualSubError(f"unknown preset {preset!r}; choose one of {', '.join(PRESETS)}", 'unknown_preset')
        base = {key: value for key, value in PRESETS[preset].items() if key != 'description'}
    base.update({key: value for key, value in values.items() if value is not None})

    boost = base.get('allow_positive_sub_boost', False)
    if not isinstance(boost, bool):
        raise DualSubError('allow_positive_sub_boost: must be true or false', 'invalid_value')
    if boost:
        raise DualSubError('allow_positive_sub_boost: refused, level matching only ever cuts the louder sub',
                           'boost_refused')
    for name in ('sub1_distance_m', 'sub2_distance_m'):
        if name not in base:
            raise DualSubError(f'{name}: is required', 'missing_parameter')
        base[name] = _length(base[name], name)
    if 'room_length_m' in base:
        base['room_length_m'] = _length(base['room_length_m'], 'room_length_m')
    for name in LIMITS:
        if name in base:
            base[name] = _limited(base[name], name)
    for sub in ('sub1', 'sub2'):
        enclosure = base.setdefault(f'{sub}_enclosure', 'sealed')
        if enclosure not in ENCLOSURES:
            raise DualSubError(f'{sub}_enclosure: must be sealed or ported, not {enclosure!r}', 'invalid_value')
        ported = enclosure == 'ported'
        if ported and f'{sub}_fb_hz' not in base:
            raise DualSubError(f'{sub}_fb_hz: the port tuning is required for a ported sub', 'missing_parameter')
        fb = base.setdefault(f'{sub}_fb_hz', DEFAULT_SEALED_F3_HZ)
        floor = subsonic_floor_hz(fb) if ported else SUBSONIC_MIN_HZ
        hpf = base[f'{sub}_hpf_hz'] = _number(base.get(f'{sub}_hpf_hz', floor), f'{sub}_hpf_hz')
        if hpf < floor:
            why = f'max(18, 0.75 * {fb:g} Hz port tuning)' if ported else 'the lowest subsonic high-pass'
            raise DualSubError(f'{sub}_hpf_hz: {hpf:g} Hz is below {floor:g} Hz, {why}', 'subsonic_below_floor')
    setup = DualSubSetup(**base)
    needed = path_difference_ms(setup)
    if needed > MAX_DELAY_MS + 1e-9:
        raise DualSubError(f'path difference: {needed:.3f} ms is above the {MAX_DELAY_MS:g} ms delay limit; '
                           'move the subs to more equal distances', 'delay_out_of_range')
    low = passband(setup)[0]
    if setup.crossover_hz - low < MIN_PASSBAND_HZ:
        raise DualSubError(f'crossover_hz: {setup.crossover_hz:g} Hz leaves less than {MIN_PASSBAND_HZ:g} Hz of '
                           f'passband above {low:g} Hz', 'passband_too_narrow')
    return setup


# ---- model ---------------------------------------------------------------------------------------
def path_difference_ms(setup):
    return abs(setup.sub1_distance_m - setup.sub2_distance_m) / setup.speed_of_sound_m_s * 1000


def closer_sub(setup):
    """The sub that gets the delay; sub1 if both are equally far."""
    return 'sub2' if setup.sub2_distance_m < setup.sub1_distance_m else 'sub1'


def passband(setup):
    return max(PASSBAND_LOW_HZ, setup.sub1_hpf_hz, setup.sub2_hpf_hz), setup.crossover_hz


def sensitivity_trims(setup):
    """Cuts that bring the louder sub down to the quieter one. The quieter one is never raised."""
    quiet = min(setup.sub1_sens_db, setup.sub2_sens_db)
    # quiet - x and not -(x - quiet): this gives 0.0 and never -0.0.
    return quiet - setup.sub1_sens_db, quiet - setup.sub2_sens_db


def butterworth_highpass(freq, corner, order):
    """The complex response of an analog Butterworth high-pass of order 2 or 4."""
    s = 1j * freq / corner
    result = 1 + 0j
    for damping in {2: (math.sqrt(2),), 4: (2 * math.sin(math.pi / 8), 2 * math.cos(math.pi / 8))}[order]:
        result *= s * s / (s * s + damping * s + 1)
    return result


def enclosure_response(freq, enclosure, fb_hz):
    """Sealed turns the phase by 180 degrees in total, ported by 360."""
    return butterworth_highpass(freq, fb_hz, 4 if enclosure == 'ported' else 2)


def sub_response(setup, sub, freq, delay_ms=0.0, polarity='normal'):
    """One sub at the listening position, level-matched, as a complex number."""
    get = lambda name: getattr(setup, f'{sub}_{name}')   # noqa: E731
    level = get('sens_db') + sensitivity_trims(setup)[0 if sub == 'sub1' else 1]
    time_s = get('distance_m') / setup.speed_of_sound_m_s + delay_ms / 1000
    return (10 ** (level / 20) * (-1 if polarity == 'inverted' else 1)
            * enclosure_response(freq, get('enclosure'), get('fb_hz'))
            * butterworth_highpass(freq, get('hpf_hz'), 4)
            * cmath.exp(-2j * math.pi * freq * time_s))


def summation_gain_db(first, second):
    """0 dB if both add up fully, lower if they cancel. Stops at -60 dB."""
    whole = abs(first) + abs(second)
    ratio = abs(first + second) / whole if whole else 0.0
    return max(LEVEL_FLOOR_DB, min(0.0, 20 * math.log10(ratio))) if ratio > 0 else LEVEL_FLOOR_DB


def phase_difference_deg(first, second):
    """The phase of sub 2 relative to sub 1, from -180 to 180 degrees."""
    return math.degrees(cmath.phase(second * first.conjugate()))


def frequency_grid(low, high):
    count = math.ceil((high - low) / GRID_STEP_HZ - 1e-9)
    return [low + index * GRID_STEP_HZ for index in range(count)] + [high]


def _pair(setup, freq, delay_ms, polarity):
    closer = closer_sub(setup)
    return (sub_response(setup, 'sub1', freq, delay_ms if closer == 'sub1' else 0.0),
            sub_response(setup, 'sub2', freq, delay_ms if closer == 'sub2' else 0.0, polarity))


def evaluate(setup, delay_ms=0.0, sub2_polarity='normal'):
    """Summation of both subs in the passband for one delay and polarity, not rounded."""
    grid = frequency_grid(*passband(setup))
    pairs = [_pair(setup, freq, delay_ms, sub2_polarity) for freq in grid]
    gains = [summation_gain_db(*pair) for pair in pairs]
    worst = min(range(len(grid)), key=gains.__getitem__)
    mean, ripple = math.fsum(gains) / len(gains), max(gains) - gains[worst]
    coherent = sum(abs(phase_difference_deg(*pair)) <= COHERENT_PHASE_DEG for pair in pairs)
    return {'closer_sub_delay_ms': delay_ms, 'sub2_polarity': sub2_polarity, 'mean_summation_gain_db': mean,
            'worst_dip_db': gains[worst], 'worst_dip_hz': grid[worst], 'ripple_db': ripple,
            'phase_coherence_pct': 100 * coherent / len(grid), 'score': mean - RIPPLE_WEIGHT * ripple}


def search(setup, polarities=POLARITIES):
    """The best delay and polarity. With ``requested_delay_ms`` only the polarity is searched."""
    baseline = evaluate(setup)
    if setup.requested_delay_ms is None:
        delays = [index * DELAY_STEP_MS for index in range(round(MAX_DELAY_MS / DELAY_STEP_MS) + 1)]
    else:
        delays = [setup.requested_delay_ms]
    candidates = [evaluate(setup, delay, polarity) for polarity in polarities for delay in delays]
    # A requested delay is used even if it is worse than the baseline; the report shows the loss.
    eligible = [item for item in candidates
                if item['mean_summation_gain_db'] >= baseline['mean_summation_gain_db'] - 1e-9] or candidates
    # Rounded so that rounding errors cannot decide a tie; max takes the first of equals.
    return max(eligible, key=lambda item: round(item['score'], 9))


# ---- report --------------------------------------------------------------------------------------
def _tidy(value, digits=2):
    return round(value, digits) + 0.0       # + 0.0 turns -0.0 into 0.0


def _rounded(result):
    return {**{key: _tidy(value) if isinstance(value, float) else value for key, value in result.items()},
            'closer_sub_delay_ms': result['closer_sub_delay_ms'],
            'mean_gain_over_one_sub_db': _tidy(result['mean_summation_gain_db'] + 20 * math.log10(2))}


def _flags(setup, before, after):
    flags = []

    def add(code, message):
        flags.append({'code': code, 'message': message})

    enclosures = {setup.sub1_enclosure, setup.sub2_enclosure}
    optimal = after['mean_summation_gain_db'] >= OPTIMAL_MEAN_DB and after['worst_dip_db'] >= OPTIMAL_DIP_DB
    if optimal:
        add('DUAL_SUB_ALIGNMENT_OPTIMAL', f"Mean summation is within {-OPTIMAL_MEAN_DB:g} dB of fully coherent and no "
                                          f"dip is deeper than {-OPTIMAL_DIP_DB:g} dB.")
    if after['closer_sub_delay_ms'] > 0:
        add('CLOSER_SUB_DELAY_APPLIED', f"{closer_sub(setup)} is delayed by {after['closer_sub_delay_ms']:g} ms.")
    if after['sub2_polarity'] == 'inverted':
        add('SUB2_POLARITY_INVERT_BENEFICIAL', 'Inverting sub2 scores better than leaving it normal.')
    if len(enclosures) == 2:
        fb = setup.sub1_fb_hz if setup.sub1_enclosure == 'ported' else setup.sub2_fb_hz
        angle = abs(enclosure_phase_difference_deg(setup, fb))
        add('MIXED_SEALED_PORTED_PHASE_RISK', f'Sealed and ported differ by {angle:.0f} degrees at the {fb:g} Hz port '
                                              'tuning; one delay cannot correct this at every frequency.')
    if 'ported' in enclosures:
        add('PORTED_SUBSONIC_GUARD_ACTIVE', 'Every ported sub has a subsonic high-pass at max(18 Hz, 0.75 * Fb) or '
                                            'above.')
    if before['worst_dip_db'] <= SEVERE_DIP_DB and after['worst_dip_db'] > before['worst_dip_db']:
        add('UNALIGNED_PASSBAND_CANCELLATION_SEVERE', f"Without alignment the subs cancel by "
                                                      f"{-before['worst_dip_db']:.1f} dB at "
                                                      f"{before['worst_dip_hz']:g} Hz.")
    return flags


def enclosure_phase_difference_deg(setup, freq):
    """Sub 2 relative to sub 1 from the enclosures alone, without distance and subsonic filters."""
    return phase_difference_deg(enclosure_response(freq, setup.sub1_enclosure, setup.sub1_fb_hz),
                                enclosure_response(freq, setup.sub2_enclosure, setup.sub2_fb_hz))


def _report(preset, setup):
    before, after = evaluate(setup), search(setup)
    closer, trims = closer_sub(setup), sensitivity_trims(setup)
    delay, polarity = after['closer_sub_delay_ms'], after['sub2_polarity']
    subs = {}
    for name, trim in zip(('sub1', 'sub2'), trims):
        subs[name] = {**{key: getattr(setup, f'{name}_{key}') for key in
                         ('distance_m', 'enclosure', 'fb_hz', 'sens_db', 'hpf_hz')},
                      'trim_db': _tidy(trim, 4), 'delay_ms': delay if name == closer else 0.0,
                      'polarity': polarity if name == 'sub2' else 'normal'}
    rows = []
    for freq in TABLE_HZ:
        first, second = _pair(setup, freq, 0.0, 'normal'), _pair(setup, freq, delay, polarity)
        rows.append({'freq_hz': freq, 'before_db': _tidy(summation_gain_db(*first)),
                     'after_db': _tidy(summation_gain_db(*second)),
                     'before_phase_deg': _tidy(phase_difference_deg(*first), 1),
                     'after_phase_deg': _tidy(phase_difference_deg(*second), 1)})
    low, high = passband(setup)
    modes = []
    if setup.room_length_m is not None:
        first = setup.speed_of_sound_m_s / (2 * setup.room_length_m)
        modes = [_tidy(first * order) for order in range(1, int(ANALYSIS_HZ[1] / first) + 1)]
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'status': 'pass', 'preset': preset,
        'inputs': dataclasses.asdict(setup), 'passband_hz': [low, high],
        'path_difference_ms': _tidy(path_difference_ms(setup), 3), 'closer_sub': closer,
        'solution': {'closer_sub_delay_ms': delay, 'sub2_polarity': polarity,
                     'sub1_trim_db': subs['sub1']['trim_db'], 'sub2_trim_db': subs['sub2']['trim_db'],
                     'delay_source': 'solver' if setup.requested_delay_ms is None else 'requested'},
        'subs': subs, 'before': _rounded(before), 'after': _rounded(after),
        'summation_improvement_db': _tidy(after['mean_summation_gain_db'] - before['mean_summation_gain_db']),
        'phase_coherence_pct': _tidy(after['phase_coherence_pct']),
        'flags': _flags(setup, before, after), 'response': rows, 'room_length_modes_hz': modes,
        'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE, 'applied': False, 'live_sound_changed': False,
    }


def solve_alignment(preset=None, **values):
    """Solve one setup. Raises DualSubError for everything that is refused."""
    return _report(preset, make_setup(preset, **values))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _pass_filter(kind, freq):
    # Not rounded: rounding could put a high-pass below the floor that its value was checked against.
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _config(setup, report):
    labels = ['left', 'right', 'sub1', 'sub2']
    mapping = [{'dest': index, 'sources': [{'channel': index, 'gain': 0.0}]} for index in (0, 1)]
    # -6.0206 dB from each side: the same bass on left and right adds up to unity, never above it.
    mapping += [{'dest': index, 'sources': [{'channel': 0, 'gain': -6.0206}, {'channel': 1, 'gain': -6.0206}]}
                for index in (2, 3)]
    filters = {'mains_highpass': _pass_filter('LinkwitzRileyHighpass', setup.crossover_hz),
               'sub_lowpass': _pass_filter('LinkwitzRileyLowpass', setup.crossover_hz),
               'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': setup.limiter_db,
                                                                    'soft_clip': True}}}
    pipeline = [{'type': 'Mixer', 'name': 'dual_sub_mixer'}]
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': ['mains_highpass', 'output_limiter']}
                 for index in (0, 1)]
    for index, name in ((2, 'sub1'), (3, 'sub2')):
        sub = report['subs'][name]
        filters[f'{name}_subsonic'] = _pass_filter('ButterworthHighpass', sub['hpf_hz'])
        filters[f'{name}_gain'] = {'type': 'Gain', 'parameters': {
            'gain': sub['trim_db'], 'inverted': sub['polarity'] == 'inverted', 'scale': 'dB'}}
        names = [f'{name}_subsonic', 'sub_lowpass', f'{name}_gain']
        if name == report['closer_sub']:
            filters[f'{name}_delay'] = {'type': 'Delay', 'parameters': {
                'delay': sub['delay_ms'], 'unit': 'ms', 'subsample': True}}
            names.append(f'{name}_delay')
        pipeline.append({'type': 'Filter', 'channels': [index], 'names': [*names, 'output_limiter']})
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 4, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'dual_sub_mixer': {'channels': {'in': 2, 'out': 4}, 'labels': labels, 'mapping': mapping}},
        'pipeline': pipeline,
    }


def lint_runs(setup):
    """Options for ``lint_dsp_config``. It takes one port tuning, so two different tunings need two runs."""
    tunings = {}
    for channel, sub in ((2, 'sub1'), (3, 'sub2')):
        if getattr(setup, f'{sub}_enclosure') == 'ported':
            tunings.setdefault(getattr(setup, f'{sub}_fb_hz'), []).append(channel)
    return [{'speaker_mode': '2.2', 'ported_sub_channels': channels, 'port_tuning_hz': tuning}
            for tuning, channels in tunings.items()] or [{'speaker_mode': '2.2'}]


def build_dsp_config(preset=None, **values):
    """The report with ``config``, ``yaml`` and ``lint``. Raises DualSubError; no configuration is returned then."""
    setup = make_setup(preset, **values)
    report = _report(preset, setup)
    config = _config(setup, report)
    violations, warnings = [], []
    for options in lint_runs(setup):
        try:
            lint = lint_dsp_config(config, **options)
        except DspLinterError as error:
            raise DualSubError(f'the DSP linter cannot check this setup: {error}', 'lint_failed')
        violations += lint['violations']
        warnings += lint['warnings']
        if lint['verdict'] != 'pass' or violations or warnings:
            found = (violations + warnings or [lint['verdict']])[0]
            reason = found.get('message', found) if isinstance(found, dict) else found
            raise DualSubError(f'the configuration does not pass the DSP linter: {reason}', 'lint_failed')
    solution = report['solution']
    header = [f"# Dual subs: {report['closer_sub']} delayed by {solution['closer_sub_delay_ms']:g} ms, "
              f"sub2 polarity {solution['sub2_polarity']}",
              '# Outputs: 0 left, 1 right, 2 sub1, 3 sub2',
              '# Replace the device names, then lint it again and start with the amplifiers turned down.']
    return {**report, 'config': config, 'yaml': '\n'.join([*header, '---', to_yaml(config)]),
            'lint': {'verdict': 'pass', 'violations': len(violations), 'warnings': len(warnings)}}


# ---- command line --------------------------------------------------------------------------------
def list_presets():
    return {'schema_version': SCHEMA_VERSION, 'presets': [
        {'name': name, 'description': values['description'], 'safe': name in SAFE_PRESETS}
        for name, values in PRESETS.items()]}


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'status': 'fail',
            'error': {'code': error.code, 'message': error.message}, 'applied': False, 'live_sound_changed': False}


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _text(report):
    lines = [f"Dual-sub alignment: {report['status'].upper()}"]
    for name, sub in report['subs'].items():
        corner = 'Fb' if sub['enclosure'] == 'ported' else 'f3'
        lines.append(f"  {name}  {sub['distance_m']:g} m, {sub['enclosure']} ({corner} {sub['fb_hz']:g} Hz), high-pass "
                     f"{sub['hpf_hz']:g} Hz, trim {sub['trim_db']:g} dB, delay {sub['delay_ms']:.2f} ms, "
                     f"{sub['polarity']}")
    low, high = report['passband_hz']
    lines += [f"  Path difference    {report['path_difference_ms']:.3f} ms, closer: {report['closer_sub']}",
              f'  Passband           {low:g} to {high:g} Hz',
              '                       before     after']
    for label, key, unit in (('Mean summation', 'mean_summation_gain_db', 'dB'), ('Worst dip', 'worst_dip_db', 'dB'),
                             ('Ripple', 'ripple_db', 'dB'), ('Over one sub', 'mean_gain_over_one_sub_db', 'dB'),
                             ('Phase coherence', 'phase_coherence_pct', '%')):
        lines.append(f"  {label:<17}{report['before'][key]:>10.2f}{report['after'][key]:>10.2f} {unit}")
    lines += [f"  Improvement        {report['summation_improvement_db']:.2f} dB",
              '  Hz       before dB  after dB  before deg  after deg']
    lines += [f"  {row['freq_hz']:<7g}{row['before_db']:>11.2f}{row['after_db']:>10.2f}{row['before_phase_deg']:>12.1f}"
              f"{row['after_phase_deg']:>11.1f}" for row in report['response']]
    if report['room_length_modes_hz']:
        lines.append('  Room length modes  ' + ', '.join(f'{mode:g}' for mode in report['room_length_modes_hz'])
                     + ' Hz (not in the model)')
    lines += [f"  [{flag['code']}] {flag['message']}" for flag in report['flags']]
    lines += ['Assumptions:', *(f'  - {item}' for item in report['assumptions']), report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.dual_sub_phase_solver_engine', allow_abbrev=False,
        description='Align two subwoofers with delay, polarity and cut-only level matching. Read-only.',
        epilog='Exit status: 0 solved, 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; other options replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print the CamillaDSP configuration; with --json it is added to the report')
    for sub in ('sub1', 'sub2'):
        for name, kind, text in (('distance_m', float, 'metres to the listening position'),
                                 ('enclosure', str, 'sealed (default) or ported'),
                                 ('fb_hz', float, 'port tuning; for a sealed sub its f3 (default 30)'),
                                 ('sens_db', float, 'sensitivity in dB (default 90)'),
                                 ('hpf_hz', float, 'subsonic high-pass (default: the lowest allowed)')):
            parser.add_argument(f"--{sub}-{name.replace('_', '-')}", type=kind, help=f'{sub}: {text}',
                                metavar='N' if kind is float else 'NAME')
    for name, text in (('crossover_hz', '40 to 200 Hz (default 80)'), ('speed_of_sound_m_s', 'default 343'),
                       ('room_length_m', 'also list the room modes along this length'),
                       ('requested_delay_ms', 'use this delay on the closer sub, 0 to 20 ms, and solve the polarity'),
                       ('limiter_db', '-12 to -0.1 dBFS (default -1)')):
        parser.add_argument(f"--{name.replace('_', '-')}", type=float, metavar='N', help=text)
    parser.add_argument('--allow-positive-sub-boost', action='store_true', default=None, help='always refused')
    return parser


def main(argv=None):
    """0 is solved, 2 refused, invalid or an unknown preset."""
    options = vars(_parser().parse_args(argv))
    as_json, emit, listing = (options.pop(name) for name in ('json', 'emit_yaml', 'list_presets'))
    if listing:
        presets = list_presets()
        _emit(json.dumps(presets, indent=2) if as_json else
              '\n'.join(f"{item['name']:<45}{item['description']}" for item in presets['presets']))
        return 0
    try:
        report = (build_dsp_config if emit else solve_alignment)(**options)
    except DualSubError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else report['yaml'] if emit else _text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
