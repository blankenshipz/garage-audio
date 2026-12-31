"""How an active crossover splits the program power between sub, woofer and tweeter, and what the tweeter can take.

``evaluate(...)`` integrates a program spectrum over the crossover of a 2-way or 3-way speaker and returns a plain dict:
the share, the watts, the thermal utilization and the headroom of every driver, flags, a cut-only protection trim and a
linted CamillaDSP configuration. ``evaluate_preset(name, **overrides)`` does the same for a preset. Every unsafe or
invalid value raises ``CrossoverPowerSplitError``, a ``ValueError``; the command line then exits with status 2.

Model:

* Crossover, with x = f / fc and the magnitudes of the analog prototypes: Butterworth of order n has
  |LP|^2 = 1 / (1 + x^(2n)) and |HP|^2 = x^(2n) / (1 + x^(2n)). BW2 and BW4 are these with n = 2 and 4. LR2 and LR4 are
  two Butterworth filters of order 1 and 2 in series, so their |H|^2 is the square of that with n = 1 and 2.
* The sub is low-passed at ``sub_lpf_hz``, the woofer high-passed there (3-way only) and low-passed at
  ``tweeter_hpf_hz``, and the tweeter high-passed at ``tweeter_hpf_hz``. Subsonic and other protection high-passes of the
  sub and woofer are NOT modelled and not emitted. They would only lower the power of these two drivers.
* Program, as power per octave W(f) = f * S(f), relative to pink noise:
  ``pink_noise`` W = 1.
  ``iec_268_1_music`` W = (1 + (40 / f)^2)^-2 * (1 + (f / 3000)^2)^-1. This is a closed-form approximation of the
  simulated programme signal of IEC 60268-1 (formerly IEC 268-1), not its filter network or its table.
  Its power per Hz peaks at 69 Hz; its power per octave is within 3 dB of its maximum from about 70 Hz to 3 kHz.
  ``bass_heavy_edm`` W = (1 + 7 / (1 + (f / 120)^4)) / ((1 + (30 / f)^4) * (1 + (f / 4000)^2)): 9 dB more bass below about
  120 Hz, nothing much below 30 Hz and a gentle loss of treble. This shape is an assumption and no standard.
* The integral of |H|^2 * S df is the integral of |H|^2 * W d(ln f). It is the trapezoidal rule on 2049 points that are
  evenly spaced in ln f from 20 Hz to 20 kHz.
* Shares are normalized over the ways, so they add up to 1. ``total_system_watts`` is the continuous (average) power of
  ONE complete speaker, before ``gain_db``. Equal amplifier gain, load and sensitivity of all ways are assumed.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
import functools
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'crossover_power_split'

F_LOW_HZ, F_HIGH_HZ, POINTS = 20.0, 20000.0, 2049
MIN_TWEETER_HPF_HZ = 800.0
MIN_SUB_LPF_HZ = 20.0                       # exclusive
MAX_TWEETER_FS_HZ = 10000.0
LIMITER_DB = (-12.0, -0.1)
MIN_GAIN_DB = -60.0
RESONANCE_RATIO, SHALLOW_RATIO = 2.0, 2.5
# Above this a higher crossover is no sensible advice for a woofer.
MAX_SUGGESTED_HPF_HZ, SUGGESTION_STEP_HZ = 6000.0, 50.0
SAMPLE_RATE_HZ = 48000

# Butterworth order, how many in series, and the filter family and order of CamillaDSP.
TOPOLOGIES = {'LR2': (1, 2, 'LinkwitzRiley', 2), 'LR4': (2, 2, 'LinkwitzRiley', 4),
              'BW2': (2, 1, 'Butterworth', 2), 'BW4': (4, 1, 'Butterworth', 4)}
STEEPER = {'LR2': 'LR4', 'BW2': 'BW4'}      # the shallow ones, and what to use instead
SPECTRA = ('pink_noise', 'iec_268_1_music', 'bass_heavy_edm')
WAYS = {2: ('woofer', 'tweeter'), 3: ('sub', 'woofer', 'tweeter')}

SAFE_FLAG = 'CROSSOVER_POWER_SPLIT_SAFE'
RESONANCE_FLAG = 'TWEETER_RESONANCE_PROXIMITY_WARN'
SHALLOW_FLAG = 'SHALLOW_SLOPE_TWEETER_EXCURSION_WARN'

DEFAULTS = {
    'ways': 3, 'topology': 'LR4', 'spectrum': 'iec_268_1_music', 'sub_lpf_hz': 80.0, 'tweeter_hpf_hz': 2400.0,
    'total_system_watts': 100.0, 'sub_rms_w': 300.0, 'woofer_rms_w': 100.0, 'tweeter_rms_w': 25.0,
    'tweeter_fs_hz': 900.0, 'gain_db': 0.0, 'limiter_db': -3.0, 'allow_unsafe_tweeter_overload': False}

DEFAULT_PRESET = 'three_way_80hz_2400hz_lr4_music_safe'
PRESETS = {
    DEFAULT_PRESET: {
        'description': '3-way garage speaker with music, 80 Hz and 2400 Hz LR4, everything inside its rating'},
    'two_way_low_1200hz_lr2_tweeter_overload': {
        'description': '2-way speaker with a dome tweeter crossed far too low at 1200 Hz with LR2, pink noise',
        'ways': 2, 'topology': 'LR2', 'spectrum': 'pink_noise', 'tweeter_hpf_hz': 1200.0,
        'total_system_watts': 80.0, 'woofer_rms_w': 100.0, 'tweeter_rms_w': 15.0, 'tweeter_fs_hz': 450.0},
    'edm_three_way_sub_heavy_power_split': {
        'description': '3-way party speaker with EDM, where the sub takes most of the power',
        'spectrum': 'bass_heavy_edm', 'sub_lpf_hz': 100.0, 'tweeter_hpf_hz': 2500.0, 'total_system_watts': 400.0,
        'sub_rms_w': 500.0, 'woofer_rms_w': 200.0, 'tweeter_rms_w': 40.0, 'tweeter_fs_hz': 1000.0},
    'high_fs_horn_tweeter_resonance_warn': {
        'description': '2-way horn whose tweeter resonates at 1400 Hz, crossed at 2000 Hz: too close',
        'ways': 2, 'tweeter_hpf_hz': 2000.0, 'woofer_rms_w': 200.0, 'tweeter_rms_w': 40.0, 'tweeter_fs_hz': 1400.0},
    'unsafe_tweeter_hpf_500hz': {
        'description': 'refused: a tweeter high-pass at 500 Hz, below the floor of 800 Hz',
        'ways': 2, 'tweeter_hpf_hz': 500.0, 'tweeter_fs_hz': 200.0},
    'unsafe_allow_tweeter_overload': {
        'description': 'refused: asks to allow an overloaded tweeter',
        'ways': 2, 'allow_unsafe_tweeter_overload': True},
}

SAFETY_NOTE = ('Read-only: nothing was applied. This is a calculation from stated values and not a measurement. The '
               'limiter catches peaks, it is no thermal protection. Check any configuration before you load it.')


class CrossoverPowerSplitError(ValueError):
    """A refused or invalid request."""


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise CrossoverPowerSplitError(f'{name}: must be a finite number')


def _positive(value, name):
    value = _number(value, name)
    if value <= 0:
        raise CrossoverPowerSplitError(f'{name}: must be above 0')
    return value


def _choice(value, name, allowed):
    if type(value) is not type(next(iter(allowed))) or value not in allowed:
        raise CrossoverPowerSplitError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return value


def _band_frequency(value, name):
    value = _positive(value, name)
    if value >= F_HIGH_HZ:
        raise CrossoverPowerSplitError(f'{name}: must be below {F_HIGH_HZ:g} Hz')
    return value


def validate(values):
    """The checked inputs. The values for a sub are None for a 2-way speaker."""
    ways = _choice(values['ways'], 'ways', WAYS)
    result = {'ways': ways, 'topology': _choice(values['topology'], 'topology', TOPOLOGIES),
              'spectrum': _choice(values['spectrum'], 'spectrum', SPECTRA)}
    if values['allow_unsafe_tweeter_overload'] is not False:
        raise CrossoverPowerSplitError('allow_unsafe_tweeter_overload: refused, an overloaded tweeter is never allowed')
    hpf = _band_frequency(values['tweeter_hpf_hz'], 'tweeter_hpf_hz')
    if hpf < MIN_TWEETER_HPF_HZ:
        raise CrossoverPowerSplitError(
            f'tweeter_hpf_hz: {hpf:g} Hz is below the tweeter protection floor of {MIN_TWEETER_HPF_HZ:g} Hz')
    sub_lpf = _number(values['sub_lpf_hz'], 'sub_lpf_hz')
    sub_rms = _positive(values['sub_rms_w'], 'sub_rms_w')
    if ways == 3:
        if sub_lpf <= MIN_SUB_LPF_HZ:
            raise CrossoverPowerSplitError(f'sub_lpf_hz: must be above {MIN_SUB_LPF_HZ:g} Hz')
        if sub_lpf >= hpf:
            raise CrossoverPowerSplitError('sub_lpf_hz: must be below tweeter_hpf_hz')
    result |= {'sub_lpf_hz': sub_lpf if ways == 3 else None, 'tweeter_hpf_hz': hpf,
               'total_system_watts': _positive(values['total_system_watts'], 'total_system_watts'),
               'sub_rms_w': sub_rms if ways == 3 else None,
               'woofer_rms_w': _positive(values['woofer_rms_w'], 'woofer_rms_w'),
               'tweeter_rms_w': _positive(values['tweeter_rms_w'], 'tweeter_rms_w'),
               'tweeter_fs_hz': _positive(values['tweeter_fs_hz'], 'tweeter_fs_hz')}
    if result['tweeter_fs_hz'] > MAX_TWEETER_FS_HZ:
        raise CrossoverPowerSplitError(f'tweeter_fs_hz: must be at most {MAX_TWEETER_FS_HZ:g} Hz')
    gain = _number(values['gain_db'], 'gain_db')
    if not MIN_GAIN_DB <= gain <= 0:
        raise CrossoverPowerSplitError(f'gain_db: must be from {MIN_GAIN_DB:g} to 0 dB, a boost is refused')
    limiter = _number(values['limiter_db'], 'limiter_db')
    if not LIMITER_DB[0] <= limiter <= LIMITER_DB[1]:
        raise CrossoverPowerSplitError(f'limiter_db: must be from {LIMITER_DB[0]:g} to {LIMITER_DB[1]:g} dBFS')
    return result | {'gain_db': gain, 'limiter_db': limiter}


# ---- crossover and program -----------------------------------------------------------------------
def highpass_power(freq_hz, corner_hz, topology):
    """|H|^2 of the high-pass."""
    order, stages = TOPOLOGIES[_choice(topology, 'topology', TOPOLOGIES)][:2]
    return (1 + (corner_hz / freq_hz) ** (2 * order)) ** -stages


def lowpass_power(freq_hz, corner_hz, topology):
    """|H|^2 of the low-pass, the mirror image of the high-pass."""
    return highpass_power(corner_hz, freq_hz, topology)


def program_octave_power(freq_hz, spectrum):
    """W(f) = f * S(f), the power per octave relative to pink noise."""
    _choice(spectrum, 'spectrum', SPECTRA)
    if spectrum == 'pink_noise':
        return 1.0
    if spectrum == 'iec_268_1_music':
        return (1 + (40 / freq_hz) ** 2) ** -2 / (1 + (freq_hz / 3000) ** 2)
    return (1 + 7 / (1 + (freq_hz / 120) ** 4)) / ((1 + (30 / freq_hz) ** 4) * (1 + (freq_hz / 4000) ** 2))


@functools.lru_cache(maxsize=None)
def _grid(spectrum):
    """((f, W * trapezoidal weight), ...). The common step in ln f cancels out in every share."""
    ratio = F_HIGH_HZ / F_LOW_HZ
    points = [F_LOW_HZ * ratio ** (index / (POINTS - 1)) for index in range(POINTS)]
    return tuple((freq, program_octave_power(freq, spectrum) * (0.5 if index in (0, POINTS - 1) else 1.0))
                 for index, freq in enumerate(points))


def _shares(ways, topology, spectrum, sub_lpf_hz, tweeter_hpf_hz):
    """({driver: share}, share of the tweeter from below its crossover)"""
    sums, below = dict.fromkeys(WAYS[ways], 0.0), 0.0
    for freq, weight in _grid(spectrum):
        woofer = weight * lowpass_power(freq, tweeter_hpf_hz, topology)
        if ways == 3:
            sums['sub'] += weight * lowpass_power(freq, sub_lpf_hz, topology)
            woofer *= highpass_power(freq, sub_lpf_hz, topology)
        sums['woofer'] += woofer
        tweeter = weight * highpass_power(freq, tweeter_hpf_hz, topology)
        sums['tweeter'] += tweeter
        if freq < tweeter_hpf_hz:
            below += tweeter
    total = math.fsum(sums.values())
    return {name: value / total for name, value in sums.items()}, below / total


def power_shares(**values):
    """{driver: share from 0 to 1} for the inputs of ``evaluate``."""
    checked = validate(_merge(values))
    return _shares(*(checked[key] for key in ('ways', 'topology', 'spectrum', 'sub_lpf_hz', 'tweeter_hpf_hz')))[0]


# ---- judgement -----------------------------------------------------------------------------------
def protection_trim_db(max_utilization):
    """The exact cut that brings the highest utilization to 1; 0.0 if it is not above 1."""
    value = _number(max_utilization, 'max_utilization')
    return -10 * math.log10(value) if value > 1 else 0.0


def _applied_trim(exact_db):
    """The exact trim rounded down to 0.01 dB, so that the driver ends below its rating and not on it."""
    return math.floor(exact_db * 100 - 1e-6) / 100 if exact_db < 0 else 0.0


def _suggested_hpf(inputs, watts):
    """The lowest crossover, in steps of 50 Hz, with a tweeter inside its rating and clear of its resonance, or None."""
    ratio = SHALLOW_RATIO if inputs['topology'] in STEEPER else RESONANCE_RATIO
    start = max(inputs['tweeter_hpf_hz'], ratio * inputs['tweeter_fs_hz'])

    def fits(step):
        shares, _ = _shares(inputs['ways'], inputs['topology'], inputs['spectrum'], inputs['sub_lpf_hz'],
                            step * SUGGESTION_STEP_HZ)
        return shares['tweeter'] * watts <= inputs['tweeter_rms_w']

    low, high = math.ceil(start / SUGGESTION_STEP_HZ), int(MAX_SUGGESTED_HPF_HZ / SUGGESTION_STEP_HZ)
    if low > high or not fits(high):
        return None
    while low < high:                       # the share falls with the crossover frequency
        middle = (low + high) // 2
        low, high = (low, middle) if fits(middle) else (middle + 1, high)
    return low * SUGGESTION_STEP_HZ


def _recommendations(inputs, drivers, flags, watts, trim):
    if trim < 0:
        yield (f'Lower the level of all ways by {-trim:.2f} dB (cut only). That brings every driver inside its rating '
               'and keeps the balance.')
    topology, hpf = inputs['topology'], inputs['tweeter_hpf_hz']
    steeper = STEEPER.get(topology)

    def watts_at(name, corner):
        shares, _ = _shares(inputs['ways'], name, inputs['spectrum'], inputs['sub_lpf_hz'], corner)
        return shares

    if 'TWEETER_THERMAL_OVERLOAD' in flags:
        corner = _suggested_hpf(inputs, watts)
        if corner is None:
            yield (f'No tweeter_hpf_hz up to {MAX_SUGGESTED_HPF_HZ:g} Hz is enough on its own. Raise it as far as the '
                   'woofer allows, and use the trim or a tweeter with a higher rating.')
        else:
            shares = watts_at(topology, corner)
            yield (f"Or raise tweeter_hpf_hz from {hpf:g} to {corner:g} Hz: the tweeter then gets "
                   f"{shares['tweeter'] * watts:.1f} W of {inputs['tweeter_rms_w']:g} W, and the woofer "
                   f"{shares['woofer'] * watts:.1f} W of {inputs['woofer_rms_w']:g} W.")
        if steeper:
            after = watts_at(steeper, hpf)['tweeter'] * watts
            yield (f"Upgrade {topology} to {steeper} against excursion below the crossover. It is no cure for heat: at "
                   f"{hpf:g} Hz the tweeter would get {after:.1f} W instead of {drivers['tweeter']['delivered_w']:.1f} W.")
    elif SHALLOW_FLAG in flags:
        yield f'Upgrade {topology} to {steeper}, or cross at {SHALLOW_RATIO * inputs["tweeter_fs_hz"]:g} Hz or higher.'
    if RESONANCE_FLAG in flags:
        yield (f"Cross at {RESONANCE_RATIO * inputs['tweeter_fs_hz']:g} Hz or higher, or use a tweeter with a lower "
               'resonance. The trim does not cure this.')
    for name in ('woofer', 'sub'):
        if f'{name.upper()}_THERMAL_OVERLOAD' in flags:
            yield f'Without the trim, the {name} needs a rating above {drivers[name]["delivered_w"]:.1f} W.'


def _merge(values):
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise CrossoverPowerSplitError(f"{unknown[0]}: unknown input; known are {', '.join(DEFAULTS)}")
    return DEFAULTS | values


def evaluate(**values):
    """The report for the inputs in ``DEFAULTS``, each of which can be given by keyword."""
    inputs = validate(_merge(values))
    shares, below = _shares(*(inputs[key] for key in ('ways', 'topology', 'spectrum', 'sub_lpf_hz', 'tweeter_hpf_hz')))
    watts = inputs['total_system_watts'] * 10 ** (inputs['gain_db'] / 10)
    drivers, flags = {}, []
    for name, share in shares.items():
        rating, delivered = inputs[f'{name}_rms_w'], share * watts
        utilization = delivered / rating
        if not 0 < utilization < math.inf:
            raise CrossoverPowerSplitError(f'{name}_rms_w: rating and power are too far apart to calculate')
        drivers[name] = {'share': share, 'share_pct': 100 * share, 'delivered_w': delivered, 'rms_rating_w': rating,
                         'thermal_utilization': utilization, 'headroom_db': -10 * math.log10(utilization)}
    for name in reversed(WAYS[inputs['ways']]):
        if drivers[name]['delivered_w'] > drivers[name]['rms_rating_w']:
            flags.append(f'{name.upper()}_THERMAL_OVERLOAD')
    clearance = inputs['tweeter_hpf_hz'] / inputs['tweeter_fs_hz']
    if inputs['tweeter_hpf_hz'] < RESONANCE_RATIO * inputs['tweeter_fs_hz']:
        flags.append(RESONANCE_FLAG)
    if inputs['topology'] in STEEPER and inputs['tweeter_hpf_hz'] < SHALLOW_RATIO * inputs['tweeter_fs_hz']:
        flags.append(SHALLOW_FLAG)
    exact = protection_trim_db(max(row['thermal_utilization'] for row in drivers.values()))
    applied = _applied_trim(exact)
    for row in drivers.values():
        row['delivered_after_trim_w'] = row['delivered_w'] * 10 ** (applied / 10)
        row['utilization_after_trim'] = row['delivered_after_trim_w'] / row['rms_rating_w']
    config, outputs = build_config(inputs, applied)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
            'safe': not flags, 'flags': flags or [SAFE_FLAG], 'inputs': inputs, 'effective_system_watts': watts,
            'drivers': drivers, 'tweeter_resonance_clearance': clearance,
            'tweeter_below_crossover_w': below * watts,
            'recommended_trim_db': exact, 'applied_trim_db': applied,
            'recommendations': list(_recommendations(inputs, drivers, flags, watts, applied)),
            'outputs': outputs, 'dsp_lint': lint_config(config, outputs), 'camilladsp_yaml': render_yaml(config),
            'config': config, 'safety_note': SAFETY_NOTE}


def preset_values(name):
    """The inputs of a preset, without its description."""
    if type(name) is not str or name not in PRESETS:
        raise CrossoverPowerSplitError(f"preset: must be one of {', '.join(PRESETS)}")
    return {key: value for key, value in PRESETS[name].items() if key != 'description'}


def evaluate_preset(name=DEFAULT_PRESET, **overrides):
    return evaluate(**preset_values(name) | overrides)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(inputs, trim_db):
    """(configuration, {driver: outputs}) for checked inputs: stereo in, a left and a right output for each driver."""
    family, order = TOPOLOGIES[inputs['topology']][2:]
    names = WAYS[inputs['ways']]
    # The two sides of a second-order crossover are 180 degrees apart, so every other way is inverted.
    inverted = {name for index, name in enumerate(names) if index % 2} if inputs['topology'] in STEEPER else set()

    def crossover(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': family + kind, 'freq': freq, 'order': order}}

    filters = {'tweeter_highpass': crossover('Highpass', inputs['tweeter_hpf_hz']),
               'woofer_lowpass': crossover('Lowpass', inputs['tweeter_hpf_hz'])}
    chains = {'woofer': ['woofer_lowpass'], 'tweeter': ['tweeter_highpass']}
    if inputs['ways'] == 3:
        filters['sub_lowpass'] = crossover('Lowpass', inputs['sub_lpf_hz'])
        filters['woofer_highpass'] = crossover('Highpass', inputs['sub_lpf_hz'])
        chains['sub'] = ['sub_lowpass']
        chains['woofer'].insert(0, 'woofer_highpass')
    # Down to 0.01 dB, so that the text is never louder than the calculation.
    gain = min(0.0, math.floor(round((inputs['gain_db'] + trim_db) * 100, 6)) / 100) + 0.0
    outputs, steps = {}, []
    for index, name in enumerate(names):
        outputs[name] = [2 * index, 2 * index + 1]
        filters[f'{name}_trim'] = {'type': 'Gain', 'parameters': {
            'gain': gain, 'scale': 'dB', 'inverted': name in inverted, 'mute': False}}
        steps.append({'type': 'Filter', 'channels': outputs[name],
                      'names': [*chains[name], f'{name}_trim', 'limiter']})
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_db']}}
    count = 2 * len(names)
    mapping = [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(count)]
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                        'playback': {'type': 'Stdout', 'channels': count, 'format': 'F32_LE'}},
            'mixers': {'ways': {'channels': {'in': 2, 'out': count}, 'mapping': mapping}},
            'filters': filters, 'pipeline': [{'type': 'Mixer', 'name': 'ways'}, *steps]}, outputs


def lint_config(config, outputs):
    """The result of the DSP linter. A configuration with any violation or warning is refused."""
    report = lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=outputs['tweeter'],
                             tweeter_hpf_floor_hz=MIN_TWEETER_HPF_HZ)
    found = [*report['violations'], *report['warnings']]
    if found or report['verdict'] != 'pass':
        raise CrossoverPowerSplitError(f"camilladsp_yaml: refused by the DSP linter: {' '.join(map(str, found))}")
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    return str(value)


def _yaml(value, indent):
    pad, lines = ' ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) is dict or type(item) is list and type(item[0]) is dict:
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
    return '\n'.join(_yaml(config, 0)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def format_yaml(report):
    """The configuration with comments that name the outputs and the flags."""
    outputs = ', '.join(f"{name} {' and '.join(map(str, channels))}" for name, channels in report['outputs'].items())
    lines = ['# Cut-only active crossover for CamillaDSP. Set the devices before use. Not applied.',
             f'# Outputs (left and right): {outputs}', f"# Flags before the trim: {', '.join(report['flags'])}"]
    return '\n'.join(lines) + '\n' + report['camilladsp_yaml']


def format_report(report):
    inputs, lint = report['inputs'], report['dsp_lint']
    corners = f"{inputs['tweeter_hpf_hz']:g} Hz"
    if inputs['ways'] == 3:
        corners = f"{inputs['sub_lpf_hz']:g} Hz and {corners}"
    lines = [f"{inputs['ways']}-way {inputs['topology']} at {corners}, {inputs['spectrum']}, "
             f"{report['effective_system_watts']:g} W",
             f"Flags: {', '.join(report['flags'])}", '',
             'Driver    Share %   Power W  Rating W   Used %  Headroom dB']
    lines += [f"{name:<8} {row['share_pct']:>8.2f} {row['delivered_w']:>9.2f} {row['rms_rating_w']:>9.1f} "
              f"{100 * row['thermal_utilization']:>8.1f} {row['headroom_db']:>12.2f}"
              for name, row in report['drivers'].items()]
    lines += ['', f"Tweeter crossover / resonance: {report['tweeter_resonance_clearance']:.2f}",
              f"Tweeter power from below the crossover: {report['tweeter_below_crossover_w']:.2f} W",
              f"Protection trim: {report['applied_trim_db']:.2f} dB",
              f"DSP linter: {lint['verdict']}, {len(lint['violations'])} violations, {len(lint['warnings'])} warnings"]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.crossover_power_split_engine', allow_abbrev=False,
        description='Power split of an active crossover, tweeter thermal load and driver protection. Read-only.',
        epilog='Exit status: 0 for a report, also with warnings; 2 for a refused or invalid request.')
    parser.add_argument('--preset', default=DEFAULT_PRESET, metavar='NAME', help='default: %(default)s')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--json', action='store_true', help='print JSON, which includes the YAML')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    fields = parser.add_argument_group('inputs', 'Each replaces the value of the preset.')
    for name, default in DEFAULTS.items():
        option = '--' + name.replace('_', '-')
        if type(default) is bool:
            fields.add_argument(option, action='store_true', default=None, help='always refused')
        else:
            fields.add_argument(option, type=type(default), metavar='VALUE')
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.list_presets:
            rows = {name: entry['description'] for name, entry in PRESETS.items()}
            print(json.dumps(rows, indent=2) if args.json else
                  '\n'.join(f'{name}\n    {text}' for name, text in rows.items()))
            return 0
        report = evaluate_preset(args.preset, **{name: getattr(args, name) for name in DEFAULTS
                                                 if getattr(args, name) is not None})
    except CrossoverPowerSplitError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print(format_yaml(report).rstrip('\n') if args.emit_yaml else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
