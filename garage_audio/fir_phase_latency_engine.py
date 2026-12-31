"""FIR phase mode, pre-ringing, frequency resolution and latency budget of a CamillaDSP filter (stdlib only).

``analyze(values)`` judges one FIR plan. ``values`` is a dict with the fields in FIELDS, or the name of a preset. The report
also has a cut-only configuration for CamillaDSP that protects the drivers with minimum-phase IIR filters, in ``config`` and
as text in ``yaml``. An invalid or unsafe value raises ``FirPhaseLatencyError`` and is never adjusted.

With N taps at the sample rate fs, a chunk of C samples and the lowest target frequency f:

* FIR delay: linear phase 1000 (N - 1) / (2 fs) ms, mixed phase 0.25 * 1000 (N - 1) / fs ms, minimum phase 0.
  That is the bulk delay: a minimum-phase filter still has group delay near its corners.
* Buffer delay = 2000 C / fs ms. Total = FIR delay + buffer delay. The sound device and the source come on top of it.
* Bin resolution = fs / N. Fewest taps for the target = ceil(4 fs / f), that is four periods of f.
* Pre-ringing: a linear-phase filter that works below 150 Hz rings before the sound for min(FIR delay, 2000 / f) ms.
* Most linear-phase taps in a budget: the largest N with 1000 (N - 1) / (2 fs) + buffer delay <= budget.

Budgets: 500 ms for music alone, 45 ms for a TV, 12 ms for a live microphone. ITU-R BT.1359 gives 45 ms as the limit of
detectability for sound that is early and 125 ms for sound that is late. A filter makes the sound late, so 45 ms is strict here.

Refused: ``allow_unsafe_tweeter_xover``, a bi-amped tweeter without a high-pass of at least 800 Hz, a subsonic high-pass below
max(18 Hz, 0.75 times the port tuning), a limiter outside -12.0 to -0.1 dBFS, and every value outside its limits.

Read-only: nothing here opens a device, plays sound, writes a file or applies a setting. Exit status of the command: 0 for a
safe plan, also one with warnings, and 2 for one that is refused or invalid.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml

SCHEMA_VERSION = 1
SAMPLE_RATES = (44100, 48000, 88200, 96000, 192000)
PHASE_MODES = ('linear_phase', 'minimum_phase', 'mixed_phase')
BUDGET_MS = {'music_only': 500, 'tv_lipsync': 45, 'live_mic_pa': 12}            # whole numbers: compared exactly
ENCLOSURES = ('sealed', 'ported')
NUM_TAPS = (64, 131072)
CHUNKSIZE = (64, 8192)
MIN_TARGET_HZ, TARGET_RATE_DIVISOR = 15.0, 2.2
LIMITER_DB = (-12.0, -0.1)
MIN_TWEETER_HPF_HZ = 800.0
MIN_SUBSONIC_HZ, SUBSONIC_FACTOR, MAX_SUBSONIC_HZ = 18.0, 0.75, 200.0
FB_HZ = (10.0, 120.0)
PRERING_BELOW_HZ, LINEAR_PHASE_FROM_HZ = 150.0, 300.0
HIGHPASS_Q = 0.7071                         # just below sqrt(0.5), so the high-pass has no resonance
TOLERANCE = 1e-9

FIR_CONFIG_OPTIMAL = 'FIR_CONFIG_OPTIMAL'
LATENCY_BUDGET_EXCEEDED_WARN = 'LATENCY_BUDGET_EXCEEDED_WARN'
INSUFFICIENT_TAP_RESOLUTION_WARN = 'INSUFFICIENT_TAP_RESOLUTION_WARN'
LINEAR_PHASE_LOW_FREQ_PRERING_WARN = 'LINEAR_PHASE_LOW_FREQ_PRERING_WARN'
MINIMUM_PHASE_IIR_RECOMMENDED = 'MINIMUM_PHASE_IIR_RECOMMENDED'
HARD_SAFETY_BOUNDS_VERIFIED = 'HARD_SAFETY_BOUNDS_VERIFIED'

REQUIRED = ('num_taps', 'phase_mode', 'lowest_target_freq_hz', 'use_case')
DEFAULTS = {'sample_rate_hz': 48000, 'dsp_chunksize_samples': 1024, 'limiter_db': -1.0, 'is_biamp_tweeter': False,
            'tweeter_hpf_hz': None, 'enclosure_type': None, 'fb_hz': None, 'sub_hpf_hz': None,
            'allow_unsafe_tweeter_xover': False}
FIELDS = (*REQUIRED, *DEFAULTS)
CHOICES = {'phase_mode': PHASE_MODES, 'use_case': tuple(BUDGET_MS), 'enclosure_type': ENCLOSURES}
FLAGS = ('is_biamp_tweeter', 'allow_unsafe_tweeter_xover')
SAFETY_NOTE = 'Calculated from entered values: measure before playing loud. Nothing was played or changed.'

PRESETS = {
    'tv_lipsync_minimum_phase_iir_safe': {
        'description': 'TV sound with a minimum-phase filter inside the 45 ms budget',
        'values': {'num_taps': 4096, 'phase_mode': 'minimum_phase', 'lowest_target_freq_hz': 80.0,
                   'use_case': 'tv_lipsync', 'enclosure_type': 'sealed'}},
    'music_65k_taps_linear_bass_prering_and_latency_warn': {
        'description': '65536 linear-phase taps for an 80 Hz crossover: late, and it rings before the bass',
        'values': {'num_taps': 65536, 'phase_mode': 'linear_phase', 'lowest_target_freq_hz': 80.0,
                   'use_case': 'music_only', 'enclosure_type': 'ported', 'fb_hz': 32.0}},
    'mid_high_2048_tap_linear_phase_optimal': {
        'description': '2048 linear-phase taps from 300 Hz up, bi-amped with the tweeter from 1800 Hz',
        'values': {'num_taps': 2048, 'phase_mode': 'linear_phase', 'lowest_target_freq_hz': 300.0,
                   'use_case': 'music_only', 'is_biamp_tweeter': True, 'tweeter_hpf_hz': 1800.0}},
    'live_pa_512_tap_insufficient_sub_resolution_warn': {
        'description': 'Live microphone with 512 taps: fast enough, but too short to shape 80 Hz',
        'values': {'num_taps': 512, 'phase_mode': 'minimum_phase', 'lowest_target_freq_hz': 80.0,
                   'use_case': 'live_mic_pa', 'dsp_chunksize_samples': 128, 'limiter_db': -3.0,
                   'enclosure_type': 'ported', 'fb_hz': 45.0, 'sub_hpf_hz': 40.0}},
    'unsafe_biamp_500hz_tweeter_xover': {
        'description': 'A bi-amped tweeter from 500 Hz, below the 800 Hz floor',
        'values': {'num_taps': 2048, 'phase_mode': 'linear_phase', 'lowest_target_freq_hz': 500.0,
                   'use_case': 'music_only', 'is_biamp_tweeter': True, 'tweeter_hpf_hz': 500.0}},
    'unsafe_262k_taps_excessive': {
        'description': '262144 taps, twice the limit',
        'values': {'num_taps': 262144, 'phase_mode': 'linear_phase', 'lowest_target_freq_hz': 40.0,
                   'use_case': 'music_only'}},
}


class FirPhaseLatencyError(ValueError):
    """A refusal with a stable ``code``. Its message is one line."""

    def __init__(self, message, code='invalid_argument'):
        message = ' '.join(message.split())
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'verdict': 'fail', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value, low, high, unit=''):
    """The value as a finite float inside its limits; bools, texts, NaN and infinities are refused."""
    if type(value) not in (int, float) or not low <= value <= high:             # NaN fails every comparison
        raise FirPhaseLatencyError(f'{name}: must be a finite number from {low:.6g} to {high:.6g} {unit}', 'out_of_range')
    return float(value)


def _whole(name, value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise FirPhaseLatencyError(f'{name}: must be a whole number from {low} to {high}', 'out_of_range')
    return value


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES:
        raise FirPhaseLatencyError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES))}", 'out_of_range')
    return value


def subsonic_floor_hz(fb_hz=None):
    """The lowest subsonic high-pass: 18 Hz, and for a ported box at least 0.75 times its tuning."""
    return MIN_SUBSONIC_HZ if fb_hz is None else max(MIN_SUBSONIC_HZ, SUBSONIC_FACTOR * _number('fb_hz', fb_hz, *FB_HZ, 'Hz'))


def preset_values(name):
    """A copy of the values of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise FirPhaseLatencyError(f"preset: unknown, must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name]['values'])


def validate(values):
    """All fields, checked and with defaults. None counts as not given."""
    if type(values) is not dict:
        raise FirPhaseLatencyError('input: must be a dict of fields or the name of a preset', 'invalid_input')
    for key in values:
        if key not in FIELDS:
            raise FirPhaseLatencyError(f'input: unknown field {ascii(key)[:60]}', 'unknown_field')
    result = dict.fromkeys(REQUIRED) | DEFAULTS | {key: value for key, value in values.items() if value is not None}
    for name in FLAGS:
        if type(result[name]) is not bool:
            raise FirPhaseLatencyError(f'{name}: must be true or false')
    if result['allow_unsafe_tweeter_xover']:
        raise FirPhaseLatencyError('allow_unsafe_tweeter_xover: the tweeter protection cannot be switched off',
                                   'unsafe_override')
    for name in REQUIRED:
        if result[name] is None:
            raise FirPhaseLatencyError(f'{name}: is required', 'missing_field')
    for name, allowed in CHOICES.items():
        value = result[name]
        if value is not None and (type(value) is not str or value not in allowed):
            raise FirPhaseLatencyError(f"{name}: must be one of {', '.join(allowed)}")

    rate = _sample_rate(result['sample_rate_hz'])
    _whole('num_taps', result['num_taps'], *NUM_TAPS)
    _whole('dsp_chunksize_samples', result['dsp_chunksize_samples'], *CHUNKSIZE)
    highest = rate / TARGET_RATE_DIVISOR
    target = result['lowest_target_freq_hz']
    if type(target) not in (int, float) or not MIN_TARGET_HZ <= target < highest:
        raise FirPhaseLatencyError(f'lowest_target_freq_hz: must be a finite number from {MIN_TARGET_HZ:g} to below '
                                   f'{highest:.6g} Hz (sample rate / {TARGET_RATE_DIVISOR})', 'out_of_range')
    result['lowest_target_freq_hz'] = float(target)
    result['limiter_db'] = _number('limiter_db', result['limiter_db'], *LIMITER_DB, 'dBFS')

    if result['is_biamp_tweeter']:
        if result['tweeter_hpf_hz'] is None:
            raise FirPhaseLatencyError('tweeter_hpf_hz: is required for a bi-amped tweeter, at least 800 Hz',
                                       'tweeter_protection')
        try:
            result['tweeter_hpf_hz'] = _number('tweeter_hpf_hz', result['tweeter_hpf_hz'], MIN_TWEETER_HPF_HZ,
                                               min(20000.0, highest), 'Hz (tweeter protection)')
        except FirPhaseLatencyError as error:
            raise FirPhaseLatencyError(error.message, 'tweeter_protection') from None
    elif result['tweeter_hpf_hz'] is not None:
        raise FirPhaseLatencyError('tweeter_hpf_hz: only applies with is_biamp_tweeter', 'conflict')

    if result['enclosure_type'] == 'ported':
        if result['fb_hz'] is None:
            raise FirPhaseLatencyError('fb_hz: is required for a ported enclosure', 'missing_field')
        result['fb_hz'] = _number('fb_hz', result['fb_hz'], *FB_HZ, 'Hz')
    elif result['fb_hz'] is not None:
        raise FirPhaseLatencyError('fb_hz: only applies to a ported enclosure', 'conflict')
    floor = subsonic_floor_hz(result['fb_hz'])
    if result['sub_hpf_hz'] is None:
        result['sub_hpf_hz'] = floor
    result['sub_hpf_hz'] = _number('sub_hpf_hz', result['sub_hpf_hz'], floor, MAX_SUBSONIC_HZ, 'Hz (subsonic protection)')
    return result


# ---- calculation ---------------------------------------------------------------------------------
def fir_latency_ms(num_taps, sample_rate_hz, phase_mode):
    """The bulk delay of the filter."""
    _whole('num_taps', num_taps, *NUM_TAPS)
    _sample_rate(sample_rate_hz)
    if phase_mode == 'linear_phase':
        return ((num_taps - 1) / (2.0 * sample_rate_hz)) * 1000.0
    if phase_mode == 'mixed_phase':
        return 0.25 * ((num_taps - 1) / sample_rate_hz) * 1000.0
    if phase_mode == 'minimum_phase':
        return 0.0
    raise FirPhaseLatencyError(f"phase_mode: must be one of {', '.join(PHASE_MODES)}")


def buffer_latency_ms(chunksize, sample_rate_hz):
    _whole('dsp_chunksize_samples', chunksize, *CHUNKSIZE)
    return (2.0 * chunksize / _sample_rate(sample_rate_hz)) * 1000.0


def min_taps_for_target(sample_rate_hz, lowest_target_freq_hz):
    return math.ceil(4.0 * sample_rate_hz / lowest_target_freq_hz)


def max_linear_phase_taps(sample_rate_hz, chunksize, use_case):
    """The most linear-phase taps inside the budget, at most the limit of num_taps. None if not even the fewest fit."""
    # 1000 (N - 1) / (2 fs) + 2000 C / fs <= budget, in whole numbers so that float noise does not decide.
    most = (2 * sample_rate_hz * BUDGET_MS[use_case] - 4000 * chunksize) // 1000 + 1
    return min(most, NUM_TAPS[1]) if most >= NUM_TAPS[0] else None


def max_chunksize(sample_rate_hz, use_case):
    """The largest power of two whose buffer alone is inside the budget, at most the limit of the chunksize."""
    return min(1 << (BUDGET_MS[use_case] * sample_rate_hz // 2000).bit_length() - 1, CHUNKSIZE[1])


def _exceeds_budget(inputs):
    """Whether (the total, the buffer alone) is above the budget; both sides times 2 fs, in whole numbers."""
    share = {'linear_phase': 1000, 'mixed_phase': 500, 'minimum_phase': 0}[inputs['phase_mode']]
    budget = 2 * inputs['sample_rate_hz'] * BUDGET_MS[inputs['use_case']]
    buffer = 4000 * inputs['dsp_chunksize_samples']
    return share * (inputs['num_taps'] - 1) + buffer > budget, buffer > budget


def _recommendations(inputs, latency, resolution, late, buffer_late, short, ringing):
    needed, most, mode = resolution['min_taps_for_target'], latency['max_linear_phase_taps'], inputs['phase_mode']
    target = f"{inputs['lowest_target_freq_hz']:g} Hz"
    if buffer_late:
        yield (f"The buffer alone takes {latency['buffer_latency_ms']:.2f} ms, more than the budget of {latency['budget_ms']} "
               f"ms: use a chunksize of {latency['max_chunksize_samples']} or less"
               + ('.' if mode == 'minimum_phase' else ', and minimum-phase filters.'))
    elif late:
        text = 'Use minimum-phase filters, which add no bulk delay'
        if ringing and most is not None and most >= needed:
            yield text + '.'                # fewer linear-phase taps would fit the budget and still ring
        elif most is None:
            yield text + ': no linear-phase FIR fits this budget at this chunksize.'
        elif most < needed:
            yield (f'{text}: the budget leaves room for {most} linear-phase taps, and {target} needs {needed}.')
        else:
            yield f'{text}, or at most {most} linear-phase taps.'
    if ringing:
        yield (f'Use minimum-phase IIR filters for bass and sub crossovers below {PRERING_BELOW_HZ:g} Hz, and linear-phase '
               f'FIR only above {LINEAR_PHASE_FROM_HZ:g} Hz.')
    elif mode == 'linear_phase' and inputs['lowest_target_freq_hz'] < LINEAR_PHASE_FROM_HZ:
        yield f'Linear-phase FIR is recommended only above {LINEAR_PHASE_FROM_HZ:g} Hz: listen for pre-ringing at {target}.'
    if short:
        yield (f"Shaping {target} needs {needed} taps, not {inputs['num_taps']}: use an IIR filter there"
               + ('.' if late or mode != 'minimum_phase' else f', or {needed} minimum-phase taps.'))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _build(inputs):
    """The configuration for checked inputs: a stereo pair, or a pair of woofers and a pair of tweeters."""
    # Rounded up, so that the text is not below the floor.
    subsonic = math.ceil(inputs['sub_hpf_hz'] * 1000 - 1e-6) / 1000
    filters = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': subsonic,
                                                                      'q': HIGHPASS_Q}}}
    outputs = {'main': [0, 1]}
    chains = {'main': ['subsonic_highpass']}
    if inputs['is_biamp_tweeter']:
        corner = math.ceil(inputs['tweeter_hpf_hz'] * 1000 - 1e-6) / 1000
        for driver, kind in (('woofer', 'Lowpass'), ('tweeter', 'Highpass')):
            filters[f'{driver}_{kind.lower()}'] = {'type': 'BiquadCombo', 'parameters': {
                'type': 'LinkwitzRiley' + kind, 'freq': corner, 'order': 4}}
        outputs = {'woofer': [0, 1], 'tweeter': [2, 3]}
        chains = {'woofer': ['subsonic_highpass', 'woofer_lowpass'], 'tweeter': ['tweeter_highpass']}
    # Rounded down: the limiter never allows more than was asked for.
    filters['limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': max(math.floor(inputs['limiter_db'] * 1000 + 1e-6) / 1000, LIMITER_DB[0])}}
    count = 2 * len(outputs)
    config = {'devices': {'samplerate': inputs['sample_rate_hz'], 'chunksize': inputs['dsp_chunksize_samples'],
                          'volume_limit': 0.0, 'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                          'playback': {'type': 'Stdout', 'channels': count, 'format': 'F32_LE'}}}
    steps = []
    if count > 2:
        config['mixers'] = {'drivers': {'channels': {'in': 2, 'out': count}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(count)]}}
        steps.append({'type': 'Mixer', 'name': 'drivers'})
    steps += [{'type': 'Filter', 'channels': outputs[name], 'names': [*chains[name], 'limiter']} for name in outputs]
    return config | {'filters': filters, 'pipeline': steps}, outputs


def _flow(value):
    """A value in YAML flow style that is also JSON; floats in fixed notation, as YAML 1.1 reads 1e-05 as a text."""
    if type(value) is dict:
        return '{' + ', '.join(f'{json.dumps(key)}: {_flow(item)}' for key, item in value.items()) + '}'
    if type(value) is list:
        return '[' + ', '.join(map(_flow, value)) + ']'
    if type(value) is float and math.isfinite(value):
        text = f'{value + 0.0:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) in (int, str):
        return json.dumps(value)
    raise FirPhaseLatencyError('yaml: unsupported value', 'internal')


def render_yaml(config, comments=()):
    """The configuration as YAML text, one filter or pipeline step per line."""
    lines = [f'# {text}' for text in comments]
    for section, value in config.items():
        lines.append(f'{section}:')
        lines += [f'  - {_flow(item)}' for item in value] if type(value) is list else [
            f'  {key}: {_flow(item)}' for key, item in value.items()]
    return '\n'.join(lines) + '\n'


def check_config(config, outputs, fb_hz=None):
    """The report of the DSP linter, after every bound was checked again. Raises unless it passes without a warning."""
    limits = {'subsonic_highpass': ('freq', subsonic_floor_hz(fb_hz) - TOLERANCE, MAX_SUBSONIC_HZ),
              'tweeter_highpass': ('freq', MIN_TWEETER_HPF_HZ, 20001.0), 'limiter': ('clip_limit', *LIMITER_DB)}
    for name, (key, low, high) in limits.items():
        if name in config['filters']:
            _number(f'filters.{name}.{key}', config['filters'][name]['parameters'][key], low, high)
    if any(step['names'][-1] != 'limiter' for step in config['pipeline'] if step['type'] == 'Filter'):
        raise FirPhaseLatencyError('config: the limiter must be the last filter', 'unsafe_config')
    options = {'speaker_mode': 'stereo'}
    if 'tweeter' in outputs:
        options = {'speaker_mode': 'biamp', 'tweeter_channels': outputs['tweeter'],
                   'tweeter_hpf_floor_hz': MIN_TWEETER_HPF_HZ}
    if fb_hz is not None:
        options |= {'ported_sub_channels': outputs.get('woofer') or outputs['main'], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, **options)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise FirPhaseLatencyError('config: the DSP linter refuses it: '
                                   + ' '.join([*report['violations'], *report['warnings']]), 'unsafe_config')
    return report


# ---- report --------------------------------------------------------------------------------------
def analyze(values):
    """The report of one plan, given as a dict of fields or the name of a preset."""
    name = values if type(values) is str else None
    inputs = validate(preset_values(values) if name else values)
    rate, taps, target = inputs['sample_rate_hz'], inputs['num_taps'], inputs['lowest_target_freq_hz']
    chunksize, use_case = inputs['dsp_chunksize_samples'], inputs['use_case']
    fir, buffer = fir_latency_ms(taps, rate, inputs['phase_mode']), buffer_latency_ms(chunksize, rate)
    latency = {'fir_latency_ms': fir, 'buffer_latency_ms': buffer, 'total_latency_ms': fir + buffer,
               'budget_ms': BUDGET_MS[use_case], 'max_linear_phase_taps': max_linear_phase_taps(rate, chunksize, use_case),
               'max_chunksize_samples': max_chunksize(rate, use_case)}
    resolution = {'bin_resolution_hz': rate / taps, 'min_taps_for_target': min_taps_for_target(rate, target)}
    late, buffer_late = _exceeds_budget(inputs)
    short = taps < resolution['min_taps_for_target']
    ringing = inputs['phase_mode'] == 'linear_phase' and target < PRERING_BELOW_HZ
    flags = [flag for flag, active in (
        (FIR_CONFIG_OPTIMAL, not (late or short or ringing)), (LATENCY_BUDGET_EXCEEDED_WARN, late),
        (INSUFFICIENT_TAP_RESOLUTION_WARN, short), (LINEAR_PHASE_LOW_FREQ_PRERING_WARN, ringing),
        (MINIMUM_PHASE_IIR_RECOMMENDED, late or ringing), (HARD_SAFETY_BOUNDS_VERIFIED, True)) if active]

    config, outputs = _build(inputs)
    text = render_yaml(config, (
        'Cut-only minimum-phase IIR protection for CamillaDSP. It has no FIR filter. Not applied.',
        'Set the devices before use. Outputs: ' + ', '.join(
            f"{key} {' and '.join(map(str, channels))}" for key, channels in outputs.items())))
    lint = check_config(parse_emitted_yaml(text), outputs, inputs['fb_hz'])     # the text itself is what is checked
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True, 'refused': False,
            'verdict': 'warn' if late or short or ringing else 'pass', 'name': name, 'inputs': inputs, 'latency': latency,
            'resolution': resolution, 'pre_ring_ms': min(fir, 2000.0 / target) if ringing else 0.0, 'flags': flags,
            'recommendations': list(_recommendations(inputs, latency, resolution, late, buffer_late, short, ringing)),
            'outputs': outputs, 'config': config,
            'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'yaml': text,
            'safety_note': SAFETY_NOTE}


def format_report(report):
    inputs, latency, resolution = report['inputs'], report['latency'], report['resolution']
    most = latency['max_linear_phase_taps']
    lint = report['lint']
    return '\n'.join([
        f"{report['verdict'].upper()}: {report['name'] or 'input'}",
        f"  FIR              {inputs['num_taps']} taps, {inputs['phase_mode']}, {inputs['sample_rate_hz']} Hz",
        f"  FIR delay        {latency['fir_latency_ms']:.2f} ms",
        f"  Buffer delay     {latency['buffer_latency_ms']:.2f} ms (chunksize {inputs['dsp_chunksize_samples']})",
        f"  Total delay      {latency['total_latency_ms']:.2f} ms, budget {latency['budget_ms']} ms ({inputs['use_case']})",
        f"  Resolution       {resolution['bin_resolution_hz']:.2f} Hz per bin",
        f"  Taps needed      {resolution['min_taps_for_target']} for {inputs['lowest_target_freq_hz']:g} Hz",
        f"  Pre-ringing      {report['pre_ring_ms']:.2f} ms",
        f"  Most linear taps {'none' if most is None else most} in this budget",
        'Flags:', *(f'  {flag}' for flag in report['flags']),
        *(['Recommendations:'] if report['recommendations'] else []),
        *(f'  - {text}' for text in report['recommendations']),
        f"dsp_linter: {lint['verdict']}, {len(lint['violations'])} violations, {len(lint['warnings'])} warnings",
        report['safety_note']])


def list_presets():
    rows = []
    for name, entry in PRESETS.items():
        try:
            verdict = analyze(name)['verdict']
        except FirPhaseLatencyError:
            verdict = 'refused'
        rows.append({'name': name, 'verdict': verdict, 'refused': verdict == 'refused',
                     'description': entry['description']})
    return rows


# ---- command line --------------------------------------------------------------------------------
def _emit(text, stream_name='stdout'):
    """Print. False if it could not be written; a reader that left is no error."""
    stream = getattr(sys, stream_name)
    if stream is None:                      # a closed descriptor
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        try:                                # so that the flush at exit does not fail again
            sink = os.open(os.devnull, os.O_WRONLY)
            os.dup2(sink, stream.fileno())
            os.close(sink)
        except (OSError, ValueError):       # no file behind the stream
            pass
        return isinstance(error, BrokenPipeError)
    return True


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise FirPhaseLatencyError(f'arguments: {message}', 'usage')


def _cli_number(text):
    """An int if it is one, so that 2048.5 taps are refused and not cut off."""
    try:
        return int(text)
    except ValueError:
        return float(text)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.fir_phase_latency_engine', allow_abbrev=False,
                     description='Delay, pre-ringing and resolution of a FIR filter in CamillaDSP. Read-only.',
                     epilog='Exit status: 0 safe, also with warnings; 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help='a preset (see --list-presets); the fields replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the minimum-phase protection for CamillaDSP')
    fields = parser.add_argument_group('fields')
    for name in FIELDS:
        option = '--' + name.replace('_', '-')
        if name in FLAGS:
            fields.add_argument(option, action='store_true', default=None,
                                help='always refused' if name == 'allow_unsafe_tweeter_xover' else
                                'one output pair feeds tweeters; needs --tweeter-hpf-hz')
        elif name in CHOICES:
            fields.add_argument(option, metavar='VALUE', help=', '.join(CHOICES[name]))
        else:
            default = DEFAULTS.get(name)
            fields.add_argument(option, type=_cli_number, metavar='VALUE',
                                help=None if default is None else f'default {default}')
    return parser


def _run(args):
    """(report for JSON, text)"""
    given = {name: getattr(args, name) for name in FIELDS if getattr(args, name) is not None}
    if args.list_presets:
        if args.preset is not None or given or args.emit_yaml:
            raise FirPhaseLatencyError('arguments: --list-presets only goes with --json', 'usage')
        rows = list_presets()
        width = max(len(row['name']) for row in rows)
        return {'schema_version': SCHEMA_VERSION, 'presets': rows}, '\n'.join(
            f"{row['name']:<{width}}  {row['verdict']:<7}  {row['description']}" for row in rows)
    if args.preset is None and not given:
        raise FirPhaseLatencyError('arguments: give --preset NAME or the fields', 'usage')
    if args.preset is not None and not given:
        report = analyze(args.preset)
    else:
        values = {} if args.preset is None else preset_values(args.preset)
        if given.get('enclosure_type') == 'sealed':                             # what belonged to the port goes with it
            values.pop('fb_hz', None)
            values.pop('sub_hpf_hz', None)
        report = analyze(values | given)
        if args.preset is not None:
            report['name'] = args.preset + ' (changed)'
    return report, report['yaml'].rstrip('\n') if args.emit_yaml else format_report(report)


def main(argv=None):
    """0 is safe, 2 refused or invalid."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        args = _parser().parse_args(argv)
        report, text = _run(args)
    except FirPhaseLatencyError as error:
        if '--json' in argv:
            _emit(json.dumps(error_payload(error), indent=2))
        _emit('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), 'stderr')
        return 2
    if not _emit(json.dumps(report, indent=2, allow_nan=False) if args.json else text):
        _emit('refused: output: cannot be written', 'stderr')
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
