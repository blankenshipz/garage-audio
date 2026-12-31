"""Subwoofer to mains crossover: complex sum, delay and polarity sweep, and group delay (stdlib only).

``evaluate(preset=None, **values)`` judges one 2.1 setup. It takes the fields of ``DEFAULTS`` and returns a plain JSON
dict. Nothing is played, applied or written: the CamillaDSP configuration in the result is a proposal.

* Branch = electrical crossover x acoustic roll-off x flight time. Analog prototypes with s = j f / corner.
* LR2 = 1 / (1 + s)^2 and s^2 / (1 + s)^2; LR4 is a Butterworth of order 2, squared; BW2 and BW4 are Butterworth.
* Roll-off of a sealed box: Butterworth high-pass of order 2 at f3. Ported mains: order 4 at f3. Ported subwoofer:
  order 4 at the port tuning, and the electrical subsonic high-pass of order 4 on top.
* Flight time: exp(-j 2 pi f d / c), with c = 343.0 m/s, or 331.3 + 0.606 T if a temperature is given.
* The delay goes on the closer speaker, so that it is never negative. The polarity is that of the subwoofer.
* The sweep minimizes the RMS deviation in dB of the sum from 0 dB, over 0.5 to 2 times the crossover. Between equal
  results, the smaller phase difference at the crossover wins.
* Group delay = -d(phase) / d(2 pi f), without the flight time of the farther speaker.

Both branches are taken as equally loud after the trims, which only cut. A value that breaks a safety limit raises
``PhaseSlopeSafetyError``; an unusable one raises ``PhaseSlopeError``.
"""
import argparse
import cmath
from decimal import Decimal
import json
import math
import sys

from garage_audio.dsp_linter import lint_dsp_config

SPEED_OF_SOUND_MPS = 343.0
CROSSOVER_RANGE_HZ = (40.0, 200.0)
DELAY_RANGE_MS = (0.0, 20.0)
LIMITER_RANGE_DBFS = (-12.0, -0.1)
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
SUBSONIC_ORDER = 4
COARSE_STEP_MS, FINE_STEP_MS = 0.2, 0.05
POINTS_PER_OCTAVE = 24                      # the crossover itself is a point
LEVEL_FLOOR_DB = -120.0                     # a perfect null is minus infinity, which JSON cannot hold
UNDEFINED_DELAY_DB = -60.0                  # in a deeper null the phase jumps, and the group delay means nothing
MONO_SUM_DB = -6.0206                       # left + right into one subwoofer without a level above 0 dB
Q_BUTTERWORTH = {2: (math.sqrt(0.5),), 4: (1 / (2 * math.cos(math.pi / 8)), 1 / (2 * math.cos(3 * math.pi / 8)))}
CROSSOVERS = {'LR2': ('LinkwitzRiley', 2), 'LR4': ('LinkwitzRiley', 4),
              'BW2': ('Butterworth', 2), 'BW4': ('Butterworth', 4)}
ENCLOSURES = ('sealed', 'ported')
MAINS_CHANNELS, SUB_CHANNEL = (0, 1), 2

DEFAULTS = {
    'crossover_type': 'LR4', 'crossover_hz': 80.0,
    'mains_enclosure': 'sealed', 'mains_f3_hz': 55.0, 'mains_distance_m': 3.0,
    'sub_enclosure': 'sealed', 'sub_f3_hz': 28.0, 'sub_fb_hz': 28.0, 'sub_distance_m': 3.0,
    'subsonic_hpf_hz': None, 'delay_ms': None, 'polarity': None, 'temperature_c': None,
    'mains_trim_db': 0.0, 'sub_trim_db': 0.0, 'limiter_db': -1.0}
CHOICES = {'crossover_type': tuple(CROSSOVERS), 'mains_enclosure': ENCLOSURES, 'sub_enclosure': ENCLOSURES}
OPTIONAL = ('subsonic_hpf_hz', 'delay_ms', 'polarity', 'temperature_c')
# What the model is meant for. Safety limits are checked apart from these.
LIMITS = {
    'mains_f3_hz': (15.0, 200.0), 'mains_distance_m': (0.1, 30.0), 'sub_f3_hz': (10.0, 100.0),
    'sub_fb_hz': (10.0, 80.0), 'sub_distance_m': (0.1, 30.0), 'temperature_c': (-40.0, 60.0)}
MIN_TRIM_DB = -24.0
OVERRIDES = {
    'allow_negative_delay': 'a negative delay does not exist; delay the closer speaker instead',
    'allow_delay_over_20ms': 'more than 20 ms is no alignment of a garage crossover',
    'allow_positive_trim': 'trims only cut; a boost uses up headroom and excursion',
    'bypass_limiter': 'the limiter is mandatory and last on every output'}
PRESETS = {
    'lr4_80hz_sealed_sub_aligned': {
        'summary': 'LR4 at 80 Hz, sealed mains and sealed subwoofer 1.2 m closer: the subwoofer is delayed',
        'values': {'mains_distance_m': 3.4, 'sub_distance_m': 2.2}},
    'lr2_80hz_polarity_flip_required': {
        'summary': 'LR2 at 80 Hz, full-range mains, equal distances: a null unless the subwoofer is inverted',
        'values': {'crossover_type': 'LR2', 'mains_f3_hz': 30.0, 'sub_f3_hz': 25.0}},
    'lr4_70hz_ported_28hz_sub_phase_matched': {
        'summary': 'LR4 at 70 Hz, ported subwoofer (28 Hz, subsonic 21 Hz) 2.1 m farther: the mains are delayed',
        'values': {'crossover_hz': 70.0, 'mains_enclosure': 'ported', 'mains_f3_hz': 45.0, 'mains_distance_m': 2.0,
                   'sub_enclosure': 'ported', 'sub_fb_hz': 28.0, 'sub_distance_m': 4.1}},
    'bw4_100hz_compact_workbench_satellites': {
        'summary': 'BW4 at 100 Hz, 4 inch satellites (f3 85 Hz) on the bench and a subwoofer below it',
        'values': {'crossover_type': 'BW4', 'crossover_hz': 100.0, 'mains_f3_hz': 85.0, 'mains_distance_m': 1.2,
                   'sub_f3_hz': 35.0, 'sub_distance_m': 0.8}},
    'unsafe_negative_sub_delay': {
        'summary': 'REFUSED: asks for a delay of -3 ms', 'values': {'delay_ms': -3.0}},
    'unsafe_delay_over_20ms': {
        'summary': 'REFUSED: asks for a delay of 24 ms', 'values': {'delay_ms': 24.0}},
    'unsafe_ported_subsonic_below_floor': {
        'summary': 'REFUSED: a 15 Hz subsonic high-pass for a port tuned to 28 Hz, which needs 21 Hz',
        'values': {'crossover_hz': 70.0, 'sub_enclosure': 'ported', 'sub_fb_hz': 28.0, 'subsonic_hpf_hz': 15.0}}}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


class PhaseSlopeError(ValueError):
    """An unusable value or an unknown name."""
    code = 'invalid_input'


class PhaseSlopeSafetyError(PhaseSlopeError):
    """A usable value that asks for something unsafe."""
    code = 'safety_refusal'


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=-math.inf, high=math.inf, error=PhaseSlopeError):
    if type(value) not in (int, float):
        raise PhaseSlopeError(f'{name}: must be a number, not {type(value).__name__}')
    try:
        value = float(value) + 0.0            # no minus zero
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise PhaseSlopeError(f'{name}: must be finite')
    if not low <= value <= high:
        raise error(f'{name}: must be from {low:g} to {high:g}, got {value:g}')
    return value


def _positive(value, name):
    value = _number(value, name)
    if value <= 0:
        raise PhaseSlopeError(f'{name}: must be more than 0, got {value:g}')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise PhaseSlopeError(f'{name}: unknown {value!r}; one of {", ".join(allowed)}')
    return value


def check_delay(value, name='delay_ms'):
    value = _number(value, name)
    if value < 0:
        raise PhaseSlopeSafetyError(f'{name}: {value:g} ms refused; {OVERRIDES["allow_negative_delay"]}')
    return _number(value, name, *DELAY_RANGE_MS, PhaseSlopeSafetyError)


def check_trim(value, name='trim_db'):
    value = _number(value, name)
    if value > 0:
        raise PhaseSlopeSafetyError(f'{name}: {value:+g} dB refused; {OVERRIDES["allow_positive_trim"]}')
    return _number(value, name, MIN_TRIM_DB, 0.0)


def check_limiter(value, name='limiter_db'):
    return _number(value, name, *LIMITER_RANGE_DBFS, PhaseSlopeSafetyError)


def check_polarity(value, name='polarity'):
    if type(value) is not int or value not in (1, -1):
        raise PhaseSlopeError(f'{name}: must be 1 or -1, got {value!r}')
    return value


def subsonic_floor_hz(sub_fb_hz):
    """The lowest allowed subsonic high-pass of a ported subwoofer."""
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * _positive(sub_fb_hz, 'sub_fb_hz'))


def resolve(preset=None, **values):
    """All values of a setup, checked: the defaults, then those of the preset, then the given ones."""
    for name, reason in OVERRIDES.items():
        asked = values.pop(name, False)
        if type(asked) is not bool:
            raise PhaseSlopeError(f'{name}: must be true or false')
        if asked:
            raise PhaseSlopeSafetyError(f'{name}: refused; {reason}')
    if preset is not None:
        _choice(preset, 'preset', PRESETS)
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise PhaseSlopeError(f'{unknown[0]}: unknown parameter')
    setup = {**DEFAULTS, **(PRESETS[preset]['values'] if preset else {}), **values}
    for name, allowed in CHOICES.items():
        _choice(setup[name], name, allowed)
    setup['crossover_hz'] = _number(setup['crossover_hz'], 'crossover_hz', *CROSSOVER_RANGE_HZ, PhaseSlopeSafetyError)
    for name, limits in LIMITS.items():
        if setup[name] is not None or name not in OPTIONAL:
            setup[name] = _number(setup[name], name, *limits)
    if setup['delay_ms'] is not None:
        setup['delay_ms'] = check_delay(setup['delay_ms'])
    if setup['polarity'] is not None:
        check_polarity(setup['polarity'])
    for name in ('mains_trim_db', 'sub_trim_db'):
        setup[name] = check_trim(setup[name], name)
    setup['limiter_db'] = check_limiter(setup['limiter_db'])
    subsonic = setup['subsonic_hpf_hz']
    if setup['sub_enclosure'] == 'sealed':
        if subsonic is not None:
            raise PhaseSlopeError('subsonic_hpf_hz: is for a ported subwoofer only')
        return setup
    floor = subsonic_floor_hz(setup['sub_fb_hz'])
    subsonic = floor if subsonic is None else _number(subsonic, 'subsonic_hpf_hz')
    if subsonic < floor:
        raise PhaseSlopeSafetyError(f'subsonic_hpf_hz: {subsonic:g} Hz is below the floor of {floor:g} Hz for a port '
                                    f"tuned to {setup['sub_fb_hz']:g} Hz; the cone has no load below the tuning")
    if subsonic >= setup['crossover_hz']:
        raise PhaseSlopeError(f"subsonic_hpf_hz: {subsonic:g} Hz must be below the crossover "
                              f"({setup['crossover_hz']:g} Hz)")
    setup['subsonic_hpf_hz'] = subsonic
    return setup


# ---- transfer functions --------------------------------------------------------------------------
def speed_of_sound_mps(temperature_c=None):
    if temperature_c is None:
        return SPEED_OF_SOUND_MPS
    return 331.3 + 0.606 * _number(temperature_c, 'temperature_c', *LIMITS['temperature_c'])


def _s(freq_hz, corner_hz):
    return 1j * _positive(freq_hz, 'freq_hz') / _positive(corner_hz, 'corner_hz')


def butterworth_lowpass(freq_hz, corner_hz, order):
    if order not in Q_BUTTERWORTH:
        raise PhaseSlopeError(f'order: must be 2 or 4, got {order!r}')
    s, h = _s(freq_hz, corner_hz), 1 + 0j
    for q in Q_BUTTERWORTH[order]:
        h /= s * s + s / q + 1
    return h


def butterworth_highpass(freq_hz, corner_hz, order):
    return butterworth_lowpass(freq_hz, corner_hz, order) * _s(freq_hz, corner_hz) ** order


def crossover_lowpass(kind, freq_hz, corner_hz):
    _choice(kind, 'crossover_type', CROSSOVERS)
    if kind == 'LR2':
        return 1 / (1 + _s(freq_hz, corner_hz)) ** 2
    if kind == 'LR4':
        return butterworth_lowpass(freq_hz, corner_hz, 2) ** 2
    return butterworth_lowpass(freq_hz, corner_hz, CROSSOVERS[kind][1])


def crossover_highpass(kind, freq_hz, corner_hz):
    return crossover_lowpass(kind, freq_hz, corner_hz) * _s(freq_hz, corner_hz) ** CROSSOVERS[kind][1]


def enclosure_highpass(enclosure, freq_hz, corner_hz):
    """The natural roll-off of a box: order 2 for sealed, 4 for ported."""
    _choice(enclosure, 'enclosure', ENCLOSURES)
    return butterworth_highpass(freq_hz, corner_hz, 2 if enclosure == 'sealed' else 4)


def delay_factor(freq_hz, delay_ms):
    """exp(-j 2 pi f t)."""
    return cmath.exp(-2j * math.pi * freq_hz * delay_ms / 1000)


def flight_time_ms(distance_m, c=SPEED_OF_SOUND_MPS):
    return 1000 * distance_m / c


def branches(setup, freq_hz):
    """(mains, subwoofer) at the listener, without alignment delay and polarity. ``setup`` comes from ``resolve``."""
    kind, corner = setup['crossover_type'], setup['crossover_hz']
    c = speed_of_sound_mps(setup['temperature_c'])
    mains = (crossover_highpass(kind, freq_hz, corner)
             * enclosure_highpass(setup['mains_enclosure'], freq_hz, setup['mains_f3_hz'])
             * delay_factor(freq_hz, flight_time_ms(setup['mains_distance_m'], c)))
    ported = setup['sub_enclosure'] == 'ported'
    sub = (crossover_lowpass(kind, freq_hz, corner)
           * enclosure_highpass(setup['sub_enclosure'], freq_hz, setup['sub_fb_hz' if ported else 'sub_f3_hz'])
           * delay_factor(freq_hz, flight_time_ms(setup['sub_distance_m'], c)))
    if ported:
        sub *= butterworth_highpass(freq_hz, setup['subsonic_hpf_hz'], SUBSONIC_ORDER)
    return mains, sub


def target_channel(setup):
    """The closer speaker, which gets the delay. At equal distances, the subwoofer."""
    return 'sub' if setup['sub_distance_m'] <= setup['mains_distance_m'] else 'mains'


def aligned(pair, target, freq_hz, delay_ms, polarity):
    """(mains, subwoofer) with the delay on the target and the polarity on the subwoofer."""
    mains, sub = pair
    factor = delay_factor(freq_hz, delay_ms)
    return (mains * factor, sub * polarity) if target == 'mains' else (mains, sub * factor * polarity)


# ---- judgement -----------------------------------------------------------------------------------
def level_db(value):
    size = abs(value)
    return max(LEVEL_FLOOR_DB, 20 * math.log10(size)) if size > 0 else LEVEL_FLOOR_DB


def wrap_deg(angle):
    """The same angle from -180 to 180 degrees."""
    return math.remainder(angle, 360.0)


def crossover_grid(crossover_hz):
    """Log-spaced from 0.5 to 2 times the crossover."""
    n = POINTS_PER_OCTAVE
    return [crossover_hz * 2 ** (i / n) for i in range(-n, n + 1)]


def unwrap(phases):
    """Phases in rad without the jumps of 2 pi."""
    result = []
    for phase in phases:
        result.append(phase if not result else result[-1] + math.remainder(phase - result[-1], 2 * math.pi))
    return result


def group_delay_ms(response, freq_hz, step=1e-4):
    """-d(phase) / d(2 pi f) of the function ``response`` at one frequency, or None inside a null."""
    points = [freq_hz * (1 - step), freq_hz, freq_hz * (1 + step)]
    values = [response(point) for point in points]
    if min(map(level_db, values)) < UNDEFINED_DELAY_DB:
        return None
    phases = unwrap(map(cmath.phase, values))
    return -1000 * (phases[2] - phases[0]) / (2 * math.pi * (points[2] - points[0]))


def phase_error_deg(setup, delay_ms, polarity):
    """Subwoofer minus mains at the crossover, from -180 to 180 degrees."""
    corner = setup['crossover_hz']
    mains, sub = aligned(branches(setup, corner), target_channel(setup), corner, delay_ms, polarity)
    return math.degrees(cmath.phase(sub * mains.conjugate()))


def assess(setup, delay_ms=0.0, polarity=1):
    """The sum in the crossover range for one delay and polarity."""
    target, corner = target_channel(setup), setup['crossover_hz']
    far = flight_time_ms(max(setup['mains_distance_m'], setup['sub_distance_m']),
                         speed_of_sound_mps(setup['temperature_c']))

    def total(freq):
        return sum(aligned(branches(setup, freq), target, freq, delay_ms, polarity))
    grid = crossover_grid(corner)
    levels = [level_db(total(freq)) for freq in grid]
    delays = [group_delay_ms(total, freq) for freq in grid]
    delays = [delay - far for delay in delays if delay is not None]
    return {'delay_ms': delay_ms, 'polarity': polarity,
            'rms_deviation_db': _rms(levels), 'dip_db': min(levels), 'dip_hz': grid[levels.index(min(levels))],
            'peak_db': max(levels), 'level_at_crossover_db': level_db(total(corner)),
            'phase_error_deg': phase_error_deg(setup, delay_ms, polarity),
            'peak_group_delay_ms': max(delays, key=abs) if delays else None}


def _rms(levels):
    return math.sqrt(sum(level * level for level in levels) / len(levels))


def optimize(setup):
    """(delay in ms, polarity) with the flattest sum. A delay or polarity that the setup fixes is kept."""
    target, corner = target_channel(setup), setup['crossover_hz']
    points = [(freq, branches(setup, freq)) for freq in crossover_grid(corner)]

    def score(delay, polarity):
        rms = _rms([level_db(sum(aligned(pair, target, freq, delay, polarity))) for freq, pair in points])
        return round(rms, 6), round(abs(phase_error_deg(setup, delay, polarity)), 6), delay, -polarity
    found = []
    for polarity in (1, -1) if setup['polarity'] is None else (setup['polarity'],):
        if setup['delay_ms'] is not None:
            found.append(score(setup['delay_ms'], polarity))
            continue
        # In whole fine steps, so that the result is exactly a multiple of 0.05 ms from 0 to 20.
        last, ratio = round(DELAY_RANGE_MS[1] / FINE_STEP_MS), round(COARSE_STEP_MS / FINE_STEP_MS)

        def at(step):
            return score(round(step * FINE_STEP_MS, 2), polarity) + (step,)
        best = min(at(step) for step in range(0, last + 1, ratio))[-1]
        found.append(min(at(step) for step in range(max(0, best - ratio), min(last, best + ratio) + 1))[:-1])
    _, _, delay, negated = min(found)
    return delay, -negated


# ---- configuration -------------------------------------------------------------------------------
def assert_config_safe(config, sub_fb_hz=None):
    """Refuse any boost, a delay outside 0 to 20 ms, a missing or misplaced limiter, or a linter finding.

    With ``sub_fb_hz``, the subwoofer is ported and must have its subsonic high-pass. Returns the linter report.
    """
    try:
        filters, last, subsonic = config['filters'], {}, []
        for name, item in filters.items():
            kind, parameters = item['type'], item['parameters']
            if kind == 'Limiter':
                check_limiter(parameters['clip_limit'], f'{name}.clip_limit')
            elif kind == 'Gain':
                check_trim(parameters['gain'], f'{name}.gain')
            elif kind == 'Delay' and parameters['unit'] == 'ms':
                check_delay(parameters['delay'], f'{name}.delay')
            elif kind != 'BiquadCombo':
                raise PhaseSlopeSafetyError(f'{name}: this kind of filter is not allowed')
        for step in config['pipeline']:
            if step.get('bypassed'):
                raise PhaseSlopeSafetyError('pipeline: no step may be bypassed')
            if step['type'] == 'Mixer':
                last = {}                   # a limiter before a mixer protects nothing
                for route in config['mixers'][step['name']]['mapping']:
                    for source in route['sources']:
                        check_trim(source['gain'], f"{step['name']}.gain")
                continue
            for channel in step['channels']:
                last[channel] = filters[step['names'][-1]]['type']
                if channel == SUB_CHANNEL:
                    subsonic += [filters[name]['parameters']['freq'] for name in step['names']
                                 if filters[name]['parameters'].get('type') == 'ButterworthHighpass']
        if any(last.get(channel) != 'Limiter' for channel in range(config['devices']['playback']['channels'])):
            raise PhaseSlopeSafetyError('pipeline: a Limiter must be last on every output')
    except (KeyError, TypeError, IndexError, AttributeError):
        raise PhaseSlopeError('config: is not a configuration of this engine') from None
    options = {}
    if sub_fb_hz is not None:
        if max(subsonic, default=0.0) < subsonic_floor_hz(sub_fb_hz):
            raise PhaseSlopeSafetyError('pipeline: a ported subwoofer needs its subsonic high-pass')
        options = {'ported_sub_channels': [SUB_CHANNEL], 'port_tuning_hz': sub_fb_hz}
    lint = lint_dsp_config(config, speaker_mode='2.1', **options)
    if lint['violations'] or lint['warnings']:
        raise PhaseSlopeSafetyError('config: ' + ' '.join(map(str, lint['violations'] + lint['warnings'])))
    return lint


def build_config(setup, delay_ms, polarity):
    """A CamillaDSP configuration: outputs 0 and 1 are the mains, 2 the subwoofer. The device names are placeholders."""
    check_delay(delay_ms)
    check_polarity(polarity)
    family, order = CROSSOVERS[setup['crossover_type']]
    filters, chains = {}, {'mains': [], 'sub': []}

    def add(branch, name, kind, **parameters):
        filters[f'{branch}_{name}'] = {'type': kind, 'parameters': parameters}
        chains[branch].append(f'{branch}_{name}')
    add('mains', 'highpass', 'BiquadCombo', type=f'{family}Highpass', freq=setup['crossover_hz'], order=order)
    if setup['sub_enclosure'] == 'ported':
        add('sub', 'subsonic', 'BiquadCombo', type='ButterworthHighpass', freq=setup['subsonic_hpf_hz'],
            order=SUBSONIC_ORDER)
    add('sub', 'lowpass', 'BiquadCombo', type=f'{family}Lowpass', freq=setup['crossover_hz'], order=order)
    add(target_channel(setup), 'delay', 'Delay', delay=delay_ms, unit='ms', subsample=True)
    for branch in chains:
        add(branch, 'trim', 'Gain', gain=setup[f'{branch}_trim_db'], inverted=branch == 'sub' and polarity < 0,
            mute=False)
        add(branch, 'limiter', 'Limiter', clip_limit=setup['limiter_db'], soft_clip=False)
    mapping = [{'dest': channel, 'sources': [{'channel': channel, 'gain': 0.0}]} for channel in MAINS_CHANNELS]
    mapping.append({'dest': SUB_CHANNEL, 'sources': [{'channel': channel, 'gain': MONO_SUM_DB} for channel in (0, 1)]})
    return {
        'title': 'Subwoofer crossover alignment, cut-only',
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'mixers': {'stereo_to_2_1': {'channels': {'in': 2, 'out': 3}, 'mapping': mapping}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_2_1'},
                     {'type': 'Filter', 'channels': list(MAINS_CHANNELS), 'names': chains['mains']},
                     {'type': 'Filter', 'channels': [SUB_CHANNEL], 'names': chains['sub']}]}


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    if isinstance(value, float):            # never an exponent: YAML 1.1 reads 1e-05 as a text
        return format(Decimal(repr(value)), 'f')
    return json.dumps(value)


def _yaml_lines(value, indent=0):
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


def render_yaml(config, sub_fb_hz=None):
    """The YAML text of a configuration of ``build_config``. One that was made unsafe is refused."""
    assert_config_safe(config, sub_fb_hz)
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- evaluation ----------------------------------------------------------------------------------
def _tidy(value):
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    return round(value, 6) + 0.0 if isinstance(value, float) else value


def _advice(setup, best):
    """(flags, recommendations)."""
    found, target = [], target_channel(setup)
    name = 'subwoofer' if target == 'sub' else 'mains'
    if best['delay_ms'] > 0:
        found.append((f'{target.upper()}_DELAYED', f"Delay the {name} by {best['delay_ms']:g} ms."))
    if best['polarity'] < 0:
        found.append(('SUB_POLARITY_INVERTED', 'Invert the subwoofer in the DSP only, not at the cable as well.'))
    if setup['delay_ms'] is None and best['delay_ms'] in DELAY_RANGE_MS:
        found.append(('DELAY_AT_RANGE_END', f"The best delay is at the end of the range, {best['delay_ms']:g} ms. "
                                            'Moving the subwoofer may improve the sum further.'))
    if setup['crossover_type'].startswith('BW'):
        found.append(('BUTTERWORTH_QUADRATURE', 'Butterworth branches are at -3 dB at the crossover, so the flattest '
                                                'sum has them about 90 degrees apart, not in phase.'))
    if setup['sub_enclosure'] == 'ported':
        found.append(('PORTED_SUBSONIC_HPF', f"Keep the subsonic high-pass at {setup['subsonic_hpf_hz']:g} Hz."))
    return [flag for flag, _ in found], [text for _, text in found]


def evaluate(preset=None, **values):
    """Judge one setup and return a JSON dict. ``values`` replace those of the preset."""
    setup = resolve(preset, **values)
    c = speed_of_sound_mps(setup['temperature_c'])
    delay, polarity = optimize(setup)
    baseline, best = assess(setup), assess(setup, delay, polarity)
    fb = setup['sub_fb_hz'] if setup['sub_enclosure'] == 'ported' else None
    config = build_config(setup, delay, polarity)
    lint = assert_config_safe(config, fb)
    flags, recommendations = _advice(setup, best)
    return {
        'preset': preset, 'inputs': setup, 'speed_of_sound_mps': _tidy(c), 'target_channel': target_channel(setup),
        'geometric_delay_ms': _tidy(flight_time_ms(abs(setup['mains_distance_m'] - setup['sub_distance_m']), c)),
        'delay_ms': delay, 'polarity': polarity,
        'delay_source': 'optimized' if setup['delay_ms'] is None else 'requested',
        'baseline': _tidy(baseline), 'optimized': _tidy(best),
        'rms_improvement_db': _tidy(baseline['rms_deviation_db'] - best['rms_deviation_db']),
        'limiter': {'type': 'Limiter', 'clip_limit_dbfs': setup['limiter_db'], 'last_in_pipeline': True},
        'flags': flags, 'recommendations': recommendations,
        'lint': {'verdict': lint['verdict'], 'violations': len(lint['violations']), 'warnings': len(lint['warnings'])},
        'camilladsp_config': config}


def refused_presets():
    """Evaluate every unsafe preset and return why each was refused."""
    rows = []
    for name in UNSAFE_PRESETS:
        try:
            evaluate(name)
        except PhaseSlopeSafetyError as error:
            rows.append({'preset': name, 'refused': True, 'code': error.code, 'reason': str(error)})
        else:
            raise PhaseSlopeSafetyError(f'{name}: was not refused')
    return rows


# ---- command line --------------------------------------------------------------------------------
def report_text(result):
    setup, lint = result['inputs'], result['lint']
    sub = (f"ported fb {setup['sub_fb_hz']:g} Hz, subsonic {setup['subsonic_hpf_hz']:g} Hz"
           if setup['sub_enclosure'] == 'ported' else f"sealed f3 {setup['sub_f3_hz']:g} Hz")
    lines = [
        f"== {result['preset'] or 'custom setup'} ==",
        f"crossover     {setup['crossover_type']} at {setup['crossover_hz']:g} Hz",
        f"mains         {setup['mains_enclosure']} f3 {setup['mains_f3_hz']:g} Hz, {setup['mains_distance_m']:g} m away",
        f"subwoofer     {sub}, {setup['sub_distance_m']:g} m away",
        f"alignment     {result['target_channel']} +{result['delay_ms']:.2f} ms ({result['delay_source']}; distance alone "
        f"{result['geometric_delay_ms']:.2f} ms), subwoofer polarity {result['polarity']:+d}"]
    for label in ('baseline', 'optimized'):
        row = result[label]
        delay = row['peak_group_delay_ms']
        lines.append(f"{label:<13} RMS {row['rms_deviation_db']:.2f} dB, dip {row['dip_db']:.2f} dB at {row['dip_hz']:.0f} Hz, "
                     f"phase error {row['phase_error_deg']:z.1f} deg, peak group delay "
                     + ('undefined' if delay is None else f'{delay:.2f} ms'))
    lines += [f"limiter       {setup['limiter_db']:g} dBFS, last on every output",
              f"dsp_linter    {lint['verdict']}, {lint['violations']} violations, {lint['warnings']} warnings",
              f"flags         {', '.join(result['flags']) or 'none'}"]
    return '\n'.join(lines + [f'- {text}' for text in result['recommendations']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise PhaseSlopeError(message)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.crossover_phase_slope_engine', allow_abbrev=False,
        description='Subwoofer crossover delay, polarity and group delay. Read-only. Without arguments: all presets.',
        epilog='Exit status: 0 evaluated, 2 refused as unsafe or invalid.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME')
    which.add_argument('--list-presets', action='store_true')
    which.add_argument('--all-presets', action='store_true', help='evaluate the safe presets, show the unsafe as refused')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    for name in DEFAULTS:
        kind = {'polarity': int}.get(name, str if name in CHOICES else float)
        parser.add_argument('--' + name.replace('_', '-'), type=kind, metavar='|'.join(CHOICES.get(name, 'X')))
    for name in OVERRIDES:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', help='always refused')
    return parser


def _yaml_of(result):
    setup = result['inputs']
    return render_yaml(result['camilladsp_config'], setup['sub_fb_hz'] if setup['sub_enclosure'] == 'ported' else None)


def _run(options):
    given = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    asked = {name: True for name in OVERRIDES if getattr(options, name)}
    if asked:
        resolve(None, **asked)              # raises
    if options.list_presets:
        rows = [{'name': name, 'safe': name in SAFE_PRESETS, 'summary': item['summary']}
                for name, item in PRESETS.items()]
        return (json.dumps({'presets': rows}, indent=2) if options.json
                else '\n'.join(f"{row['name']}\n    {row['summary']}" for row in rows))
    many = options.all_presets or not (options.preset is not None or given)
    if many and given:
        raise PhaseSlopeError('--all-presets: takes no values of its own; use --preset')
    results = [evaluate(name) for name in SAFE_PRESETS] if many else [evaluate(options.preset, **given)]
    refused = refused_presets() if many else []
    if options.json:
        if options.emit_yaml:
            for result in results:
                result['yaml'] = _yaml_of(result)
        return json.dumps({'results': results, 'refused': refused} if many else results[0], indent=2, allow_nan=False)
    if options.emit_yaml:
        text = '\n---\n'.join(f"# {result['preset'] or 'custom setup'}: a proposal, replace the placeholder devices\n"
                              + _yaml_of(result).rstrip('\n') for result in results)
        return '\n'.join([text] + [f"# REFUSED {row['preset']}: {row['reason']}" for row in refused])
    parts = list(map(report_text, results))
    if refused:
        parts.append('\n'.join(['== refused, as intended =='] + [f"{row['preset']}\n    {row['reason']}" for row in refused]))
    return '\n\n'.join(parts)


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else list(argv)
    try:
        text = _run(_parser().parse_args(arguments))
    except PhaseSlopeError as error:
        if '--json' in arguments:
            print(json.dumps({'error': {'code': error.code, 'message': str(error)}}, indent=2))
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
