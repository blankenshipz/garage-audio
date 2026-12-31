"""Speaker wiring polarity and arrival alignment from impulse responses, with a cut-only proposal (stdlib only).

``analyze_impulse_polarity(preset=None, **values)`` takes the fields of ``DEFAULTS`` and returns a plain JSON dict.
``build_camilladsp_config`` makes a CamillaDSP configuration of the same values and ``render_yaml`` its text. The parts
are there on their own: ``find_peak``, ``arrival_delta_ms``, ``alignment_delays_ms``, ``align_pair``,
``normalized_correlation``, ``mono_sum_vs_diff_db`` and ``subsonic_floor_hz``.

* Arrival is the sample with the largest magnitude, the first one on a tie; its sign is the polarity.
* delta_ms = (idx_right - idx_left) / sample_rate_hz * 1000. The channel that arrives *earlier* is delayed, so a delay
  is never negative, and one above 20 ms is refused.
* The left/right correlation and the mono sum/difference ratio are those of the signals as measured, after alignment.
* The subwoofer is compared with the mains *after* their own polarity correction. With one main flipped, L + R as
  measured cancels and says nothing; with both flipped, a sub that matches them would be left behind.

An unusable value raises ``ImpulsePolarityError``, a ``ValueError``. One that breaks a safety limit raises its subclass
``ImpulsePolaritySafetyError``. The command line exits 2 for both.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATES_HZ = (44100, 48000, 96000)
ENCLOSURES = ('sealed', 'ported')
MIN_IR_SAMPLES, MAX_IR_SAMPLES = 32, 4096
MAX_SAMPLE = 1000.0                         # an impulse response in full-scale units is far below
SILENCE = 1e-9                              # a peak below this is an empty measurement
MAX_MEASUREMENT_DBFS, MAX_IDENTIFY_DBFS, MIN_LEVEL_DBFS = -12.0, -20.0, -120.0
LIMITER_RANGE_DB = (-12.0, -0.1)
MAX_DELAY_MS = 20.0
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE, DEFAULT_SUBSONIC_HZ, MAX_SUBSONIC_HZ = 18.0, 0.75, 20.0, 200.0
FB_RANGE_HZ = (10.0, 200.0)
OPTIMAL_CORRELATION, TIMING_TOLERANCE_MS = 0.7, 0.25
INVERTED_CORRELATION, MATCHED_CORRELATION = -0.5, 0.5
SUB_OPPOSED_CORRELATION, SUB_MATCHED_CORRELATION = -0.3, 0.3
CHANNELS = ('left', 'right', 'sub')         # outputs 0, 1 and 2

POLARITY_AND_TIMING_OPTIMAL = 'POLARITY_AND_TIMING_OPTIMAL'
SINGLE_CHANNEL_INVERTED_POLARITY = 'SINGLE_CHANNEL_INVERTED_POLARITY'
ABSOLUTE_POLARITY_INVERTED = 'ABSOLUTE_POLARITY_INVERTED'
SUB_OPPOSED_TO_MAINS_POLARITY = 'SUB_OPPOSED_TO_MAINS_POLARITY'
ASYMMETRIC_ARRIVAL_DELAY_APPLIED = 'ASYMMETRIC_ARRIVAL_DELAY_APPLIED'
MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED = 'MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED'
NON_NEGATIVE_DELAY_VERIFIED = 'NON_NEGATIVE_DELAY_VERIFIED'

DEFAULTS = {
    'sample_rate_hz': 48000, 'left_ir': None, 'right_ir': None, 'sub_ir': None,
    'measurement_level_dbfs': -18.0, 'identify_level_dbfs': -24.0, 'limiter_db': -1.0,
    'enclosure_type': None, 'fb_hz': None, 'subsonic_hpf_hz': None,
    'allow_negative_delay': False, 'allow_positive_gain_compensation': False}

# 'speakers' holds (sign, arrival in ms) for a synthetic response; everything else is a field of DEFAULTS.
PRESETS = {
    'matched_stereo_in_phase_optimal': {
        'description': 'Both speakers wired correctly and at the same distance',
        'speakers': {'left': (1, 1.0), 'right': (1, 1.0)}},
    'right_speaker_swapped_wires_inverted': {
        'description': 'The + and - wires of the right speaker are swapped',
        'speakers': {'left': (1, 1.0), 'right': (-1, 1.0)}},
    'asymmetric_workbench_offset_3ms': {
        'description': 'The right speaker is about 1 m further away and arrives 3 ms later',
        'speakers': {'left': (1, 1.0), 'right': (1, 4.0)}},
    'two_one_ported_sub_opposed_polarity': {
        'description': '2.1 with a ported sub that is wired against the mains and arrives 2 ms later',
        'speakers': {'left': (1, 1.0), 'right': (1, 1.0), 'sub': (-1, 3.0)},
        'enclosure_type': 'ported', 'fb_hz': 32.0, 'subsonic_hpf_hz': 27.0},
    'unsafe_measurement_above_neg12_dbfs': {
        'description': 'Refused: a measurement at -6 dBFS',
        'speakers': {'left': (1, 1.0), 'right': (1, 1.0)}, 'measurement_level_dbfs': -6.0},
    'unsafe_identify_above_neg20_dbfs': {
        'description': 'Refused: an identify tone at -12 dBFS',
        'speakers': {'left': (1, 1.0), 'right': (1, 1.0)}, 'identify_level_dbfs': -12.0},
    'unsafe_negative_delay_override': {
        'description': 'Refused: a request to allow negative delays',
        'speakers': {'left': (1, 1.0), 'right': (1, 4.0)}, 'allow_negative_delay': True},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))
PRESET_IR_SAMPLES = 2048
SAFETY_NOTE = 'Read-only: no sound was played and nothing was applied. Check the wiring with the amplifier off.'
PROPOSAL_NOTE = ('# Offline proposal: replace both device placeholders and check it with camilladsp --check.\n'
                 '# An inverted channel here replaces a wire swap. Do one of the two, never both.\n'
                 '# There is no crossover: a subwoofer keeps the low-pass it has now.\n')


class ImpulsePolarityError(ValueError):
    """An unusable input."""


class ImpulsePolaritySafetyError(ImpulsePolarityError):
    """An input or a configuration that breaks a safety limit."""


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        usable = False
    if not usable:
        raise ImpulsePolarityError(f'{name}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _within(value, name, low, high, unit, reason=''):
    number = _number(value, name)
    if not low <= number <= high:
        raise ImpulsePolaritySafetyError(f'{name}: {number:g} {unit} is refused; it must be from {low:g} to {high:g} '
                                         f'{unit}{reason}')
    return number


def _rate(value):
    if type(value) is not int or value not in SAMPLE_RATES_HZ:
        raise ImpulsePolaritySafetyError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    return value


def _ir(value, name):
    if not isinstance(value, (list, tuple)):
        raise ImpulsePolaritySafetyError(f'{name}: must be a list of samples')
    if not MIN_IR_SAMPLES <= len(value) <= MAX_IR_SAMPLES:
        raise ImpulsePolaritySafetyError(f'{name}: must have {MIN_IR_SAMPLES} to {MAX_IR_SAMPLES} samples, '
                                         f'not {len(value)}')
    samples = []
    for index, sample in enumerate(value):
        try:
            number = _number(sample, f'{name}[{index}]')
        except ImpulsePolarityError as error:
            raise ImpulsePolaritySafetyError(str(error)) from None
        if abs(number) > MAX_SAMPLE:
            raise ImpulsePolaritySafetyError(f'{name}[{index}]: the magnitude must be at most {MAX_SAMPLE:g}')
        samples.append(number)
    if max(map(abs, samples)) < SILENCE:
        raise ImpulsePolaritySafetyError(f'{name}: is silent, so it has no polarity; check the microphone and the '
                                         'speaker connection')
    return samples


def subsonic_floor_hz(fb_hz):
    """The lowest high-pass that protects a box with this port tuning: max(18, 0.75 fb)."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE * _within(fb_hz, 'fb_hz', *FB_RANGE_HZ, 'Hz'))


def _subsonic(setup):
    """The (fb_hz, subsonic_hpf_hz) of a setup."""
    enclosure, fb, highpass = setup['enclosure_type'], setup['fb_hz'], setup['subsonic_hpf_hz']
    if enclosure is not None and (type(enclosure) is not str or enclosure not in ENCLOSURES):
        raise ImpulsePolarityError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    floor, reason = SUBSONIC_FLOOR_HZ, ''
    if enclosure == 'ported':
        if fb is None:
            raise ImpulsePolarityError('fb_hz: is required for a ported enclosure')
        floor, fb = subsonic_floor_hz(fb), float(fb)
        reason = f'. A ported box tuned to {fb:g} Hz needs at least max(18, 0.75 * fb)'
    elif fb is not None:
        raise ImpulsePolarityError('fb_hz: is only for a ported enclosure')
    if highpass is None:
        return fb, max(DEFAULT_SUBSONIC_HZ, floor)
    return fb, _within(highpass, 'subsonic_hpf_hz', floor, MAX_SUBSONIC_HZ, 'Hz', reason)


def _setup(preset, values):
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise ImpulsePolarityError(f'{unknown[0]}: is not a known field')
    setup = dict(DEFAULTS)
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise ImpulsePolarityError(f"preset: must be one of {', '.join(PRESETS)}")
        setup.update({key: value for key, value in PRESETS[preset].items() if key in DEFAULTS})
    setup.update(values)

    for name, meaning in (('allow_negative_delay', 'a delay below 0 ms cannot be played, and hides which speaker is '
                           'early; delay the earlier speaker instead'),
                          ('allow_positive_gain_compensation', 'a gain above 0 dB is never given out; correct polarity '
                           'and timing instead')):
        if type(setup[name]) is not bool:
            raise ImpulsePolarityError(f'{name}: must be true or false')
        if setup[name]:
            raise ImpulsePolaritySafetyError(f'{name}: is refused; {meaning}')
    rate = setup['sample_rate_hz'] = _rate(setup['sample_rate_hz'])
    for name, high in (('measurement_level_dbfs', MAX_MEASUREMENT_DBFS), ('identify_level_dbfs', MAX_IDENTIFY_DBFS)):
        setup[name] = _within(setup[name], name, MIN_LEVEL_DBFS, high, 'dBFS')
    setup['limiter_db'] = _within(setup['limiter_db'], 'limiter_db', *LIMITER_RANGE_DB, 'dBFS')
    setup['fb_hz'], setup['subsonic_hpf_hz'] = _subsonic(setup)

    if preset is not None:
        for name, (sign, arrival_ms) in PRESETS[preset]['speakers'].items():
            if f'{name}_ir' not in values:
                setup[f'{name}_ir'] = synthetic_ir(rate, arrival_ms, sign, sub=name == 'sub')
    for name in ('left_ir', 'right_ir', 'sub_ir'):
        if name != 'sub_ir' or setup[name] is not None:
            setup[name] = _ir(setup[name], name)
            if len(setup[name]) != len(setup['left_ir']):
                raise ImpulsePolaritySafetyError(f"{name}: has {len(setup[name])} samples and left_ir has "
                                                 f"{len(setup['left_ir'])}; the lengths must be equal")
    return setup


# ---- physics -------------------------------------------------------------------------------------
def synthetic_ir(sample_rate_hz, arrival_ms, sign=1, sub=False, length=PRESET_IR_SAMPLES):
    """A damped cosine that starts with its peak at ``arrival_ms``: a deterministic stand-in for a measurement."""
    start = round(arrival_ms * sample_rate_hz / 1000)
    freq, decay_s, level = (60.0, 0.003, 0.4) if sub else (120.0, 0.002, 0.5)
    samples = [0.0] * length
    for index in range(start, length):
        time = (index - start) / sample_rate_hz
        samples[index] = sign * level * math.exp(-time / decay_s) * math.cos(2 * math.pi * freq * time)
    return samples


def find_peak(samples):
    """(index, signed value, polarity sign) of the first sample with the largest magnitude."""
    index = max(range(len(samples)), key=lambda item: abs(samples[item]))
    return index, samples[index], 1 if samples[index] > 0 else -1


def arrival_delta_ms(idx_left, idx_right, sample_rate_hz):
    """How much later the right speaker arrives; negative if it is the earlier one."""
    return (idx_right - idx_left) / sample_rate_hz * 1000.0


def alignment_delays_ms(arrivals, sample_rate_hz):
    """The delay of each channel that makes all of them arrive with the latest one, from 0 to 20 ms."""
    latest = max(arrivals)
    spread = latest - min(arrivals)
    if spread * 1000 > MAX_DELAY_MS * sample_rate_hz:           # exact, so that 20 ms itself is accepted
        raise ImpulsePolaritySafetyError(f'delay: the arrivals are {spread / sample_rate_hz * 1000:.3f} ms apart; more '
                                         f'than {MAX_DELAY_MS:g} ms is refused. Check the measurement or move a speaker')
    return [min(MAX_DELAY_MS, round((latest - index) / sample_rate_hz * 1000.0, 6)) for index in arrivals]


def _shift(samples, count):
    return [0.0] * count + samples[:len(samples) - count]


def align_pair(left, right):
    """Both responses with the earlier one shifted, zero-padded, to the peak of the later one."""
    delta = find_peak(right)[0] - find_peak(left)[0]
    return _shift(list(left), max(0, delta)), _shift(list(right), max(0, -delta))


def normalized_correlation(first, second):
    """sum(a b) / sqrt(sum(a^2) sum(b^2)), from -1 to +1; 0 if either is silent."""
    norm = math.sqrt(math.fsum(a * a for a in first)) * math.sqrt(math.fsum(b * b for b in second))
    if norm == 0:
        return 0.0
    return max(-1.0, min(1.0, math.fsum(a * b for a, b in zip(first, second)) / norm))


def _rms(samples):
    return math.sqrt(math.fsum(item * item for item in samples) / len(samples))


def mono_sum_vs_diff_db(left, right):
    """20 log10(rms(L + R) / rms(L - R)), with a floor of 1e-9 below both, so it is always finite."""
    total = _rms([a + b for a, b in zip(left, right)])
    difference = _rms([a - b for a, b in zip(left, right)])
    return 20 * math.log10(max(1e-9, total) / max(1e-9, difference))


def _analyze(setup):
    rate = setup['sample_rate_hz']
    names = [name for name in CHANNELS if setup[f'{name}_ir'] is not None]
    peaks = {name: find_peak(setup[f'{name}_ir']) for name in names}
    arrivals = [peaks[name][0] for name in names]
    delays = dict(zip(names, alignment_delays_ms(arrivals, rate)))
    signs = {name: peaks[name][2] for name in names}
    inverted = dict.fromkeys(names, False)
    delta_ms = arrival_delta_ms(peaks['left'][0], peaks['right'][0], rate)
    left, right = align_pair(setup['left_ir'], setup['right_ir'])
    correlation, ratio = normalized_correlation(left, right), mono_sum_vs_diff_db(left, right)
    flags, advice, warnings = [], [], []

    if correlation < INVERTED_CORRELATION and signs['left'] != signs['right']:
        flags.append(SINGLE_CHANNEL_INVERTED_POLARITY)
        name = 'left' if signs['left'] < 0 else 'right'
        inverted[name] = True
        advice.append(f'Invert the {name} channel (inverted: true, gain: 0.0 dB), or swap its wires. Do one, not both.')
        warnings.append(f'Check the + and - speaker wire terminals of the {name} speaker, at the amplifier and at the '
                        'speaker, with the amplifier off.')
    elif correlation > MATCHED_CORRELATION and signs['left'] == signs['right'] == -1:
        flags.append(ABSOLUTE_POLARITY_INVERTED)
        inverted['left'] = inverted['right'] = True
        advice.append('Invert both main channels (inverted: true, gain: 0.0 dB) to restore the absolute polarity.')
        warnings.append('Both mains start with a negative peak. Check the + and - terminals of both speakers, and that '
                        'the microphone or its preamplifier does not invert.')
    elif correlation < OPTIMAL_CORRELATION or signs['left'] != signs['right']:
        warnings.append('The left and right responses do not match well enough to judge the polarity. Measure again, '
                        'closer and with the microphone at the same place in front of each speaker.')

    sub_correlation = None
    if 'sub' in names:
        latest = max(arrivals)
        shifted = {name: _shift(setup[f'{name}_ir'], latest - peaks[name][0]) for name in names}
        gains = [-1 if inverted[name] else 1 for name in ('left', 'right')]
        mains = [gains[0] * a + gains[1] * b for a, b in zip(shifted['left'], shifted['right'])]
        sub_correlation = normalized_correlation(shifted['sub'], mains)
        opposite = find_peak(mains)[2] != signs['sub']
        if opposite and sub_correlation < SUB_OPPOSED_CORRELATION:
            flags.append(SUB_OPPOSED_TO_MAINS_POLARITY)
            inverted['sub'] = True
            advice.append('Invert the sub channel (inverted: true, gain: 0.0 dB), or correct its wiring or phase switch. '
                          'Do one, not both.')
            warnings.append('Check the + and - terminals of the subwoofer and its 0/180 degree phase switch.')
        elif opposite or sub_correlation < SUB_MATCHED_CORRELATION:
            warnings.append('The subwoofer and the mains do not match well enough to judge the polarity of the sub. '
                            'Compare both settings of its phase switch at the crossover frequency.')

    if abs(delta_ms) > TIMING_TOLERANCE_MS:
        flags.append(ASYMMETRIC_ARRIVAL_DELAY_APPLIED)
    if any(delays.values()):
        late = ', '.join(f'{name} by {delay:g} ms' for name, delay in delays.items() if delay)
        advice.append(f'Delay {late}, so that every speaker arrives with the latest one.')
    if (correlation >= OPTIMAL_CORRELATION and signs['left'] == signs['right'] == 1
            and abs(delta_ms) <= TIMING_TOLERANCE_MS and SUB_OPPOSED_TO_MAINS_POLARITY not in flags):
        flags.insert(0, POLARITY_AND_TIMING_OPTIMAL)
        if not advice and not warnings:
            advice.append('Nothing to correct: polarity and timing of the speakers match.')
    # Both hold for every result: a level above its ceiling or an unusable delay was refused before.
    flags += [MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED, NON_NEGATIVE_DELAY_VERIFIED]

    return {
        'idx_left': peaks['left'][0], 'idx_right': peaks['right'][0],
        'idx_sub': peaks['sub'][0] if 'sub' in peaks else None,
        'peak_amplitudes': {name: peaks[name][1] for name in names}, 'peak_signs': signs,
        'delta_ms': round(delta_ms, 6), 'lr_correlation': round(correlation, 6),
        'mono_sum_vs_diff_db': round(ratio, 3),
        'sub_mains_correlation': None if sub_correlation is None else round(sub_correlation, 6),
        'delays_ms': delays, 'inverted': inverted, 'gains_db': dict.fromkeys(names, 0.0),
        'flags': flags, 'recommendations': advice, 'warnings': warnings}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _ported_channels(setup):
    """The enclosure is that of the subwoofer if there is one, else that of the mains."""
    if setup['enclosure_type'] != 'ported':
        return None
    return [0, 1] if setup['sub_ir'] is None else [2]


def _config(setup, result):
    names = list(result['delays_ms'])
    # The same high-pass everywhere, so that it does not shift the phase between the channels.
    filters = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': setup['subsonic_hpf_hz'], 'order': 4}}}
    for name in names:
        filters[f'{name}_delay'] = {'type': 'Delay', 'parameters': {
            'delay': result['delays_ms'][name], 'unit': 'ms', 'subsample': False}}
        filters[f'{name}_polarity'] = {'type': 'Gain', 'parameters': {
            'gain': 0.0, 'inverted': result['inverted'][name], 'mute': False}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': setup['limiter_db'], 'soft_clip': False}}
    config = {
        'title': 'Polarity and arrival alignment, cut-only',
        'devices': {
            'samplerate': setup['sample_rate_hz'], 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': len(names), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters}
    steps = []
    if 'sub' in names:                      # the sum of both inputs stays below 0 dB
        routes = [[(0, 0.0)], [(1, 0.0)], [(0, -6.1), (1, -6.1)]]
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': 3},
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                   for channel, gain in sources]}
                        for dest, sources in enumerate(routes)]}}
        steps.append({'type': 'Mixer', 'name': 'outputs'})
    for index, name in enumerate(names):
        steps.append({'type': 'Filter', 'channels': [index],
                      'names': ['subsonic_highpass', f'{name}_delay', f'{name}_polarity', 'output_limiter']})
    config['pipeline'] = steps
    return config


def assert_config_safe(config, ported_channels=None, port_tuning_hz=None):
    """Refuse a boost, a delay or limiter out of range, a chain without the limiter last, or any linter finding."""
    try:
        filters = config['filters']
        for name, item in filters.items():
            values = item['parameters']
            if 'gain' in values:
                _within(values['gain'], f'filters.{name}.gain', -150.0, 0.0, 'dB')
            if item['type'] == 'Delay':
                if values['unit'] != 'ms':
                    raise ImpulsePolaritySafetyError(f'filters.{name}.unit: must be ms')
                _within(values['delay'], f'filters.{name}.delay', 0.0, MAX_DELAY_MS, 'ms')
            if item['type'] == 'Limiter':
                _within(values['clip_limit'], f'filters.{name}.clip_limit', *LIMITER_RANGE_DB, 'dBFS')
        for mixer in config.get('mixers', {}).values():
            for target in mixer['mapping']:
                for source in target['sources']:
                    _within(source['gain'], 'mixers.gain', -150.0, 0.0, 'dB')
        for step in config['pipeline']:
            if step['type'] == 'Filter':
                kinds = [filters[name]['type'] for name in step['names']]
                if kinds[-1:] != ['Limiter'] or kinds.count('Limiter') != 1:
                    raise ImpulsePolaritySafetyError('pipeline: the limiter must be the last filter of every channel')
        lint = lint_dsp_config(config, ported_sub_channels=ported_channels, port_tuning_hz=port_tuning_hz)
    except DspLinterError as error:
        raise ImpulsePolaritySafetyError(f'config: {error}') from None
    except (KeyError, TypeError, AttributeError):
        raise ImpulsePolarityError('config: is not a configuration of build_camilladsp_config') from None
    if lint['violations'] or lint['warnings'] or lint['verdict'] != 'pass':
        raise ImpulsePolaritySafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def _evaluate(preset, values):
    """(setup, result, configuration, lint report) of one set of inputs."""
    setup = _setup(preset, values)
    result = _analyze(setup)
    config = _config(setup, result)
    return setup, result, config, assert_config_safe(config, _ported_channels(setup), setup['fb_hz'])


def build_camilladsp_config(preset=None, **values):
    """A CamillaDSP configuration as a dict that ``dsp_linter`` passed without a violation or a warning."""
    return _evaluate(preset, values)[2]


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


def render_yaml(config, ported_channels=None, port_tuning_hz=None):
    """The YAML text of a configuration of ``build_camilladsp_config``. One that was made unsafe is refused."""
    assert_config_safe(config, ported_channels, port_tuning_hz)
    return PROPOSAL_NOTE + '\n'.join(_yaml_lines(config, 0)) + '\n'


def emit_camilladsp_yaml(preset=None, **values):
    """The YAML text for a preset or for measured responses."""
    setup, _, config, _ = _evaluate(preset, values)
    return render_yaml(config, _ported_channels(setup), setup['fb_hz'])


# ---- reports and command line --------------------------------------------------------------------
def analyze_impulse_polarity(preset=None, **values):
    """Judge polarity and timing of two speakers and an optional subwoofer. Returns a plain JSON dict."""
    setup, result, _, lint = _evaluate(preset, values)
    shown = ('sample_rate_hz', 'measurement_level_dbfs', 'identify_level_dbfs', 'limiter_db', 'enclosure_type', 'fb_hz',
             'subsonic_hpf_hz')
    return {
        'schema_version': SCHEMA_VERSION, 'preset': preset,
        'inputs': {**{name: setup[name] for name in shown}, 'ir_samples': len(setup['left_ir'])},
        **result,
        'safety': {
            'max_measurement_level_dbfs': MAX_MEASUREMENT_DBFS, 'max_identify_level_dbfs': MAX_IDENTIFY_DBFS,
            'delay_range_ms': [0.0, MAX_DELAY_MS], 'limiter_range_dbfs': list(LIMITER_RANGE_DB), 'max_gain_db': 0.0,
            'dsp_lint': {'verdict': lint['verdict'], 'violations': len(lint['violations']),
                         'warnings': len(lint['warnings'])},
            'note': SAFETY_NOTE}}


def list_presets():
    return [{'name': name, 'safe': name in SAFE_PRESETS, 'description': item['description']}
            for name, item in PRESETS.items()]


def _report_text(report):
    names = list(report['delays_ms'])
    arrivals = ', '.join(f"{name} {report[f'idx_{name}']} ({'+' if report['peak_signs'][name] > 0 else '-'})"
                         for name in names)
    rows = [
        ('peak sample (sign)', arrivals), ('right minus left', f"{report['delta_ms']:.3f} ms"),
        ('L/R correlation', f"{report['lr_correlation']:+.3f}"),
        ('mono sum vs diff', f"{report['mono_sum_vs_diff_db']:+.1f} dB")]
    if report['sub_mains_correlation'] is not None:
        rows.append(('sub/mains correlation', f"{report['sub_mains_correlation']:+.3f}"))
    rows += [('delay', ', '.join(f'{name} {report["delays_ms"][name]:.3f} ms' for name in names)),
             ('inverted', ', '.join(name for name in names if report['inverted'][name]) or 'none'),
             ('flags', ', '.join(report['flags'][:-2]) or 'none'), ('verified', ', '.join(report['flags'][-2:]))]
    rows += [('do', text) for text in report['recommendations']] + [('check', text) for text in report['warnings']]
    return '\n'.join([report['preset'], *(f'  {label + ":":<23}{text}' for label, text in rows)])


def _parser():
    parser = argparse.ArgumentParser(
        prog='impulse_polarity_verifier_engine', allow_abbrev=False,
        description='Verify speaker polarity and arrival alignment. Without --preset, every safe preset is evaluated.')
    parser.add_argument('--preset', metavar='NAME')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true')
    options = (('--sample-rate', 'sample_rate_hz', int, 'Hz'), ('--measurement-level', 'measurement_level_dbfs', float,
               'DBFS'), ('--identify-level', 'identify_level_dbfs', float, 'DBFS'), ('--limiter', 'limiter_db', float,
               'DBFS'), ('--enclosure', 'enclosure_type', str, 'sealed|ported'), ('--fb', 'fb_hz', float, 'HZ'),
               ('--subsonic-hpf', 'subsonic_hpf_hz', float, 'HZ'))
    for flag, dest, kind, metavar in options:
        parser.add_argument(flag, dest=dest, type=kind, metavar=metavar, default=argparse.SUPPRESS)
    for flag in ('--allow-negative-delay', '--allow-positive-gain-compensation'):
        parser.add_argument(flag, action='store_true', default=argparse.SUPPRESS, help='always refused')
    return parser


def _run(options):
    if options.list_presets:
        rows = list_presets()
        if options.json:
            return json.dumps(rows, indent=2)
        return '\n'.join(f"{row['name']:<38}{row['description']}" for row in rows)
    values = {name: value for name, value in vars(options).items() if name in DEFAULTS}
    if values.get('enclosure_type', 'ported') != 'ported':      # the port of the preset goes with its enclosure
        values = {'fb_hz': None, 'subsonic_hpf_hz': None, **values}
    names = SAFE_PRESETS if options.preset is None else (options.preset,)
    if options.emit_yaml:
        texts = [emit_camilladsp_yaml(name, **values) for name in names]
        if len(texts) > 1:
            texts = [f'---\n# {name}\n{text}' for name, text in zip(names, texts)]
        return ''.join(texts).rstrip('\n')
    reports = [analyze_impulse_polarity(name, **values) for name in names]
    if options.json:
        return json.dumps(reports[0] if options.preset is not None else {'presets': reports}, indent=2, allow_nan=False)
    return '\n\n'.join(map(_report_text, reports))


def main(argv=None):
    """Run the command line and return the exit status: 0, or 2 for a refusal or an unusable value."""
    try:
        text = _run(_parser().parse_args(argv))
    except SystemExit as stop:              # --help or a usage error, already printed
        return stop.code or 0
    except ImpulsePolarityError as error:
        kind = 'safety refusal' if isinstance(error, ImpulsePolaritySafetyError) else 'error'
        print(f'{kind}: {error}', file=sys.stderr)
        return 2
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader, such as head, has left
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == '__main__':
    sys.exit(main())
