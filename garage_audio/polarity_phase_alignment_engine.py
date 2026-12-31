"""Speaker polarity, time-of-flight and crossover phase-alignment engine (stdlib only, offline, deterministic).

``analyze(setup)`` finds inverted wiring, late arrivals and crossover nulls and solves a non-negative delay and a polarity
per channel. ``dsp_config(setup)`` writes the same as a linted CamillaDSP configuration. Both take a plain dict, as
``--input`` does. Anything invalid or unsafe raises ``AlignmentRefused``, with the field at the start of its message.

Model:

* Speed of sound c = 331.3 + 0.606 * T m/s, T in Celsius. Arrival in ms = distance / c * 1000.
* Phase of a channel: phi(f) = crossover_phase_offset_deg + (180 if inverted) - 360 * f * arrival_s. The crossover offset
  is taken as constant over the band. The channels of an in-phase crossover, such as LR4, all have offset 0; the two sides
  of an LR2 differ by 180 degrees. A positive offset leads.
* Every pair of channels is judged at Fc, the geometric mean of their crossovers, and at 49 log-spaced points from
  0.5 Fc to 2 Fc. Summation = 20 log10 |1 + exp(j dphi)| dB relative to ONE of two equal sources: +6.02 dB in phase, 0 dB
  at 120 degrees. It is floored at -30 dB, as no room and no pair of drivers cancels perfectly, so the recovery that is
  reported stays credible. Gain trims do not enter: equal level is the worst case for a null.
* The average of a band is the mean of the power, in dB. Bass recovery = average after - average before.

Flags:

* POLARITY_INVERTED: the main impulse peak is negative, or a pair is 135 degrees or more apart at Fc. For a pair,
  ``opposition_cause`` says whether polarity/crossover or only the arrival time explains it.
* DELAY_MISALIGNED: an arrival difference above 0.1 ms, or one that turns the phase at Fc by 20 degrees or more.
* PHASE_NULL_RISK: the summation falls below -6 dB somewhere from 0.5 Fc to 2 Fc.

Solver: the latest arrival is the reference and is not delayed; every other channel gets reference - own arrival.
``reference_channel`` can name another reference, which is refused if any channel arrives later. ``requested_delay_ms``
replaces the solved delay of a channel, within the same bounds. Then every combination of polarities is compared, after
the delays, by the average summation of all pairs, then by the worst one. A tie takes the fewest flips, then the
fewest outputs with a negative peak, then no flip on the channels listed first. Nothing is ever boosted.

Hard limits, all inclusive: delay 0 to 20 ms, gains 0 dB or less, limiter -12.0 to -0.1 dBFS.

Command line exit codes: 0 a report or configuration was made, whatever it found; 2 refused or wrong usage. With
``--json`` a refusal is {"error": {"code", "message"}} on stdout, otherwise one line on stderr. Wrong usage is on stderr.
"""
import argparse
import copy
import itertools
import json
import math
import re
import sys

from .dsp_linter import lint_dsp_config
from .listening_fatigue_hearing_engine import to_yaml

SCHEMA_VERSION = 1
POLARITY_INVERTED, DELAY_MISALIGNED = 'POLARITY_INVERTED', 'DELAY_MISALIGNED'
PHASE_NULL_RISK = 'PHASE_NULL_RISK'
FLAGS = (POLARITY_INVERTED, DELAY_MISALIGNED, PHASE_NULL_RISK)

MIN_DELAY_MS, MAX_DELAY_MS = 0.0, 20.0
LIMITER_DBFS, GAIN_DB = (-12.0, -0.1), (-60.0, 0.0)
SAMPLE_RATE_HZ, TEMPERATURE_C = (8000, 768_000), (-40.0, 60.0)
MAX_DISTANCE_M, MAX_ARRIVAL_MS, MAX_OFFSET_DEG = 100.0, 1000.0, 360.0
MIN_CHANNELS, MAX_CHANNELS = 2, 8
OPPOSITION_DEG, MISALIGNED_DEG, MISALIGNED_MS, NULL_DB = 135.0, 20.0, 0.1, -6.0
FLOOR_DB, BAND_POINTS = -30.0, 49
MAX_INPUT_BYTES = 256 * 1024
MONO_GAIN_DB = -6.0206                      # left + right stays at 0 dB
TOLERANCE = 1e-9
SAFETY_NOTE = 'Read-only: nothing was played or applied. Recovery comes from delay and polarity only, never from a boost.'

_SETUP_FIELDS = ('label', 'sample_rate_hz', 'temperature_c', 'limiter_dbfs', 'master_gain_db', 'reference_channel',
                 'channels')
_CHANNEL_FIELDS = ('name', 'role', 'source', 'peak_sign', 'arrival_ms', 'distance_m', 'crossover_hz',
                   'crossover_phase_offset_deg', 'gain_db', 'requested_delay_ms')
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,31}')


def _preset(label, *channels, **more):
    return {'label': label, 'sample_rate_hz': 48000, 'temperature_c': 20.0, 'limiter_dbfs': -1.0, **more,
            'channels': [{'name': name, 'peak_sign': sign, **place, 'crossover_hz': 80.0, **extra}
                         for name, sign, place, extra in channels]}


PRESETS = {
    'inverted_right_main_wiring': _preset(
        'Right main speaker wired with + and - swapped',
        ('L', 1, {'distance_m': 2.8}, {}), ('R', -1, {'distance_m': 3.0}, {})),
    'ported_sub_180_phase_null': _preset(
        'Ported sub in opposition to the mains at the crossover',
        ('L', 1, {'distance_m': 3.0}, {}), ('R', 1, {'distance_m': 3.0}, {}),
        ('Sub1', 1, {'distance_m': 3.2}, {'crossover_phase_offset_deg': -165.0})),
    'dual_sub_asymmetric_garage_alignment': _preset(
        'Two subs at different distances in an asymmetric garage',
        ('L', 1, {'distance_m': 3.0}, {}), ('R', 1, {'distance_m': 3.1}, {}),
        ('Sub1', 1, {'distance_m': 1.5}, {}), ('Sub2', 1, {'distance_m': 5.0}, {})),
    'aligned_2_1_baseline': _preset(
        'Aligned 2.1 system',
        ('L', 1, {'distance_m': 3.0}, {}), ('R', 1, {'distance_m': 3.0}, {}), ('Sub1', 1, {'distance_m': 3.0}, {})),
    'unsafe_negative_delay': _preset(
        'Refused: asks for a negative delay',
        ('L', 1, {'arrival_ms': 8.0}, {}), ('Sub1', 1, {'arrival_ms': 10.0}, {'requested_delay_ms': -2.0})),
    'unsafe_excessive_delay_25ms': _preset(
        'Refused: needs a delay of 25 ms',
        ('L', 1, {'arrival_ms': 35.0}, {}), ('Sub1', 1, {'arrival_ms': 10.0}, {})),
}
UNSAFE_PRESETS = ('unsafe_negative_delay', 'unsafe_excessive_delay_25ms')
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


class AlignmentRefused(ValueError):
    """A refusal with a stable ``code``. The command line exits with 2."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(field, value, low, high, unit='', code='invalid_value'):
    """A finite float in [low, high]. Bools, texts, NaN and infinities are refused."""
    if type(value) not in (int, float) or not abs(value) <= sys.float_info.max:
        raise AlignmentRefused(f'{field}: must be a finite number')
    if not low <= value <= high:
        raise AlignmentRefused(f'{field}: must be from {low:g} to {high:g}{unit}', code)
    return float(value) + 0.0               # no -0.0


def _positive(field, value, high, unit, code):
    if _number(field, value, -math.inf, high, unit, code) <= 0:
        raise AlignmentRefused(f'{field}: must be above 0{unit}', code)
    return float(value)


def _delay(field, value):
    value = _number(field, value, -math.inf, math.inf)
    if value < MIN_DELAY_MS:
        raise AlignmentRefused(f'{field}: {value:g} ms is negative; a delay is {MIN_DELAY_MS:g} to {MAX_DELAY_MS:g} ms',
                               'negative_delay')
    if value > MAX_DELAY_MS:
        raise AlignmentRefused(f'{field}: {value:g} ms is excessive; a delay is {MIN_DELAY_MS:g} to {MAX_DELAY_MS:g} ms',
                               'excessive_delay')
    return value


def _object(field, value, allowed):
    if not isinstance(value, dict):
        raise AlignmentRefused(f'{field}: must be an object')
    unknown = [str(key)[:40] for key in value if key not in allowed]
    if unknown:
        raise AlignmentRefused(f"{field}: unknown field {unknown[0]!r}; allowed are {', '.join(allowed)}", 'unknown_field')
    return value


def _choice(field, value, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AlignmentRefused(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _infer_source(name, role):
    """The input that feeds an output: a sub, and a main that is neither left nor right, gets both."""
    if role == 'main':
        text = name.lower()
        for side in ('left', 'right'):
            if text == side[0] or text.startswith(side) or text.endswith((side, '_' + side[0], '-' + side[0])):
                return side
    return 'mono'


def speed_of_sound(temperature_c=20.0):
    """Metres per second in dry air."""
    return 331.3 + 0.606 * _number('temperature_c', temperature_c, *TEMPERATURE_C, ' C', 'invalid_temperature')


def time_of_flight_ms(distance_m, temperature_c=20.0):
    return _positive('distance_m', distance_m, MAX_DISTANCE_M, ' m', 'invalid_distance') / speed_of_sound(temperature_c) * 1000


def _channel(item, index, rate, temperature):
    where = f'channels[{index}]'
    _object(where, item, _CHANNEL_FIELDS)
    name = item.get('name')
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise AlignmentRefused(f'{where}.name: must be 1 to 32 letters, digits, _ or -, with a letter first',
                               'invalid_name')
    sign = item.get('peak_sign')
    if type(sign) not in (int, float) or sign not in (1, -1):
        raise AlignmentRefused(f'{name}.peak_sign: must be 1 or -1', 'invalid_peak_sign')
    if ('arrival_ms' in item) == ('distance_m' in item):
        raise AlignmentRefused(f'{name}: needs either arrival_ms or distance_m, and not both', 'invalid_arrival')
    if 'arrival_ms' in item:
        arrival = _number(f'{name}.arrival_ms', item['arrival_ms'], 0.0, MAX_ARRIVAL_MS, ' ms', 'invalid_arrival')
    else:
        arrival = (_positive(f'{name}.distance_m', item['distance_m'], MAX_DISTANCE_M, ' m', 'invalid_distance')
                   / speed_of_sound(temperature) * 1000)
    if 'crossover_hz' not in item:
        raise AlignmentRefused(f'{name}.crossover_hz: is missing', 'missing_field')
    corner = _positive(f'{name}.crossover_hz', item['crossover_hz'], math.inf, ' Hz', 'invalid_crossover')
    if corner >= rate / 2:
        raise AlignmentRefused(f'{name}.crossover_hz: must be below half the sample rate, {rate / 2:g} Hz',
                               'invalid_crossover')
    role = _choice(f'{name}.role', item.get('role', 'sub' if name.lower().startswith(('sub', 'lfe')) else 'main'),
                   ('main', 'sub'))
    return {'name': name, 'role': role,
            'source': _choice(f'{name}.source', item.get('source', _infer_source(name, role)), ('left', 'right', 'mono')),
            'peak_sign': int(sign), 'arrival_ms': arrival, 'crossover_hz': corner,
            'offset_deg': _number(f'{name}.crossover_phase_offset_deg', item.get('crossover_phase_offset_deg', 0.0),
                                  -MAX_OFFSET_DEG, MAX_OFFSET_DEG, ' degrees'),
            'gain_db': _number(f'{name}.gain_db', item.get('gain_db', 0.0), *GAIN_DB, ' dB', 'unsafe_gain'),
            'requested_delay_ms': (_delay(f'{name}.requested_delay_ms', item['requested_delay_ms'])
                                   if 'requested_delay_ms' in item else None)}


def validate_setup(setup):
    """A checked copy with every default filled in."""
    _object('setup', setup, _SETUP_FIELDS)
    label = setup.get('label', 'setup')
    if not isinstance(label, str) or not 1 <= len(label) <= 120 or not label.isprintable():
        raise AlignmentRefused('label: must be 1 to 120 printable characters')
    if 'sample_rate_hz' not in setup:
        raise AlignmentRefused('sample_rate_hz: is missing', 'missing_field')
    rate = _number('sample_rate_hz', setup['sample_rate_hz'], *SAMPLE_RATE_HZ, ' Hz', 'invalid_sample_rate')
    if rate != int(rate):
        raise AlignmentRefused('sample_rate_hz: must be a whole number', 'invalid_sample_rate')
    temperature = _number('temperature_c', setup.get('temperature_c', 20.0), *TEMPERATURE_C, ' C', 'invalid_temperature')
    items = setup.get('channels')
    if not isinstance(items, list) or not MIN_CHANNELS <= len(items) <= MAX_CHANNELS:
        raise AlignmentRefused(f'channels: must be a list of {MIN_CHANNELS} to {MAX_CHANNELS} channels', 'invalid_channels')
    channels = [_channel(item, index, rate, temperature) for index, item in enumerate(items)]
    names = [channel['name'] for channel in channels]
    if len({name.lower() for name in names}) != len(names):
        raise AlignmentRefused('channels: every name must be used once, whatever its case', 'duplicate_name')
    reference = setup.get('reference_channel')
    if reference is not None and reference not in names:
        raise AlignmentRefused(f"reference_channel: must be one of {', '.join(names)}", 'invalid_reference')
    return {'label': label, 'sample_rate_hz': int(rate), 'temperature_c': temperature,
            'limiter_dbfs': _number('limiter_dbfs', setup.get('limiter_dbfs', -1.0), *LIMITER_DBFS, ' dBFS',
                                    'unsafe_limiter'),
            'master_gain_db': _number('master_gain_db', setup.get('master_gain_db', 0.0), *GAIN_DB, ' dB', 'unsafe_gain'),
            'reference_channel': reference, 'channels': channels}


# ---- phase model ---------------------------------------------------------------------------------
def wrap_deg(phase):
    """The same angle in (-180, 180]."""
    return 180.0 - (180.0 - phase) % 360.0


def summation_db(phase_deg):
    """The level of two equal sources, relative to one of them, floored at -30 dB."""
    return max(FLOOR_DB, 20 * math.log10(max(2 * abs(math.cos(math.radians(phase_deg) / 2)), 1e-9)))


def _mean_db(levels):
    return 10 * math.log10(math.fsum(10 ** (level / 10) for level in levels) / len(levels))


def _summation(static_deg, late_ms, corner):
    """At Fc and over 0.5 to 2 Fc, for a fixed phase difference and an arrival difference."""
    def level(freq):
        return summation_db(static_deg - 0.36 * freq * late_ms)

    band = [level(corner * 2 ** (2 * step / (BAND_POINTS - 1) - 1)) for step in range(BAND_POINTS)]
    return {'at_crossover_db': level(corner), 'average_db': _mean_db(band), 'worst_db': min(band)}


def _tidy(value, digits=4):
    if isinstance(value, dict):
        return {key: _tidy(item, digits) for key, item in value.items()}
    if isinstance(value, list):
        return [_tidy(item, digits) for item in value]
    return round(value, digits) + 0.0 if isinstance(value, float) else value


def _pair_state(one, two, delays, flips=(False, False)):
    """Phase, summation and flags of a pair with these delays and flips."""
    corner = math.sqrt(one['crossover_hz'] * two['crossover_hz'])
    late = two['arrival_ms'] + delays[1] - one['arrival_ms'] - delays[0]
    opposed = (one['peak_sign'] != two['peak_sign']) != (flips[0] != flips[1])
    static = two['offset_deg'] - one['offset_deg'] + 180.0 * opposed
    turn = 0.36 * corner * late
    phase, levels = wrap_deg(static - turn), _summation(static, late, corner)
    flags, cause = [], None
    if abs(phase) >= OPPOSITION_DEG - TOLERANCE:
        flags.append(POLARITY_INVERTED)
        cause = 'polarity_or_crossover' if abs(wrap_deg(static)) >= OPPOSITION_DEG - TOLERANCE else 'arrival_time'
    if abs(late) > MISALIGNED_MS + TOLERANCE or abs(turn) >= MISALIGNED_DEG - TOLERANCE:
        flags.append(DELAY_MISALIGNED)
    if levels['worst_db'] < NULL_DB:
        flags.append(PHASE_NULL_RISK)
    return {'arrival_difference_ms': late, 'delay_phase_deg': turn, 'phase_at_crossover_deg': phase,
            'summation': levels, 'flags': flags, 'opposition_cause': cause}


# ---- solver --------------------------------------------------------------------------------------
def _solve_delays(setup):
    """(reference channel, solved delays in ms, applied delays in ms)."""
    channels = setup['channels']
    reference = (max(channels, key=lambda item: item['arrival_ms']) if setup['reference_channel'] is None else
                 next(item for item in channels if item['name'] == setup['reference_channel']))
    solved = []
    for item in channels:
        # Rounded to 0.1 us first, so that arithmetic noise is not taken for a delay beyond a bound.
        delay = round(reference['arrival_ms'] - item['arrival_ms'], 4) + 0.0
        solved.append(_delay(f"{item['name']}.delay_ms (reference {reference['name']})", delay))
    applied = [delay if item['requested_delay_ms'] is None else item['requested_delay_ms']
               for item, delay in zip(channels, solved)]
    return reference, solved, applied


def _solve_polarity(channels, delays, pairs):
    """The flips with the best summation. See the module text for ties."""
    states = {(pair, flip): _pair_state(*(channels[index] for index in pair), [delays[index] for index in pair],
                                        (False, flip))['summation'] for pair in pairs for flip in (False, True)}

    def score(flips):
        found = [states[pair, flips[pair[0]] != flips[pair[1]]] for pair in pairs]
        negative = sum((item['peak_sign'] < 0) != flip for item, flip in zip(channels, flips))
        return (-round(_mean_db([item['average_db'] for item in found]), 6),
                -round(min(item['worst_db'] for item in found), 6), sum(flips), negative, flips)

    return min(itertools.product((False, True), repeat=len(channels)), key=score)


def _advice(rows, pairs, overall):
    lines = []
    for row in rows:
        if POLARITY_INVERTED in row['flags']:
            lines.append(f"{row['name']}: the impulse peak is negative. Check + and - at the amplifier and the speaker "
                         'first. ' + ('Correct the wiring or invert in the DSP, never both.' if row['invert_polarity'] else
                                      'If you correct the wiring, measure again: the polarities below are for the '
                                      'wiring as it is.'))
        if row['invert_polarity']:
            lines.append(f"{row['name']}: invert the polarity.")
        if row['delay_ms'] > 0:
            lines.append(f"{row['name']}: delay by {row['delay_ms']:.3f} ms.")
    for pair in pairs:
        if pair['after']['flags']:
            lines.append(f"{'+'.join(pair['channels'])}: still {', '.join(pair['after']['flags'])} after the correction. "
                         'Check the requested delays and the crossover phase, and measure again.')
        if pair['bass_recovery_db'] < -0.05:
            lines.append(f"{'+'.join(pair['channels'])}: this pair loses {-pair['bass_recovery_db']:.2f} dB; its arrival "
                         'difference was compensating for something else.')
    if overall['bass_recovery_db'] < -0.05:
        lines.append('The correction sums worse than the system as it is. Do not apply it.')
    return lines or ['Already aligned: change nothing.']


def _analyze(setup):
    channels = setup['channels']
    reference, solved, delays = _solve_delays(setup)
    indexes = list(itertools.combinations(range(len(channels)), 2))
    flips = _solve_polarity(channels, delays, indexes)
    rows = []
    for item, best, delay, flip in zip(channels, solved, delays, flips):
        rows.append({
            'name': item['name'], 'role': item['role'], 'source': item['source'], 'peak_sign': item['peak_sign'],
            'polarity': 'inverted' if item['peak_sign'] < 0 else 'normal', 'arrival_ms': item['arrival_ms'],
            'crossover_hz': item['crossover_hz'], 'is_reference': item is reference, 'solved_delay_ms': best,
            'delay_ms': delay, 'invert_polarity': flip, 'gain_db': setup['master_gain_db'] + item['gain_db'],
            'flags': [flag for flag, found in ((POLARITY_INVERTED, item['peak_sign'] < 0),
                                               (DELAY_MISALIGNED, best > MISALIGNED_MS)) if found]})
    pairs = []
    for one, two in indexes:
        pair = channels[one], channels[two]
        before = _pair_state(*pair, (0.0, 0.0))
        after = _pair_state(*pair, (delays[one], delays[two]), (flips[one], flips[two]))
        pairs.append({'channels': [pair[0]['name'], pair[1]['name']],
                      'crossover_hz': math.sqrt(pair[0]['crossover_hz'] * pair[1]['crossover_hz']),
                      'flags': before['flags'], 'before': before, 'after': after,
                      'bass_recovery_db': after['summation']['average_db'] - before['summation']['average_db']})
    overall = {}
    for state in ('before', 'after'):
        levels = [pair[state]['summation'] for pair in pairs]
        overall[f'{state}_db'] = _mean_db([item['average_db'] for item in levels])
        overall[f'{state}_worst_db'] = min(item['worst_db'] for item in levels)
    overall['bass_recovery_db'] = overall['after_db'] - overall['before_db']
    seen = {flag for item in rows + pairs for flag in item['flags']}
    return _tidy({
        'schema_version': SCHEMA_VERSION, 'label': setup['label'], 'sample_rate_hz': setup['sample_rate_hz'],
        'temperature_c': setup['temperature_c'], 'speed_of_sound_mps': speed_of_sound(setup['temperature_c']),
        'limiter_dbfs': setup['limiter_dbfs'], 'reference_channel': reference['name'],
        'flags': [flag for flag in FLAGS if flag in seen], 'channels': rows, 'pairs': pairs, 'overall': overall,
        'recommendations': _advice(rows, pairs, overall), 'note': SAFETY_NOTE})


def analyze(setup):
    """Flags, delays, polarities and the summation before and after, as plain JSON data."""
    return _analyze(validate_setup(setup))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _build(report):
    rows = report['channels']
    filters, steps, mapping = {}, [], []
    for index, row in enumerate(rows):
        sources = {'left': [(0, 0.0)], 'right': [(1, 0.0)], 'mono': [(0, MONO_GAIN_DB), (1, MONO_GAIN_DB)]}[row['source']]
        mapping.append({'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]})
        filters[f"{row['name']}_level"] = {'type': 'Gain', 'parameters': {
            'gain': _number(f"{row['name']}.gain", row['gain_db'], 2 * GAIN_DB[0], GAIN_DB[1], ' dB', 'unsafe_gain'),
            'scale': 'dB', 'inverted': row['invert_polarity']}}
        filters[f"{row['name']}_delay"] = {'type': 'Delay', 'parameters': {
            'delay': _delay(f"{row['name']}.delay_ms", row['delay_ms']), 'unit': 'ms', 'subsample': True}}
        steps.append({'type': 'Filter', 'channels': [index],
                      'names': [f"{row['name']}_level", f"{row['name']}_delay", 'output_limiter']})
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _number('limiter_dbfs', report['limiter_dbfs'], *LIMITER_DBFS, ' dBFS', 'unsafe_limiter'),
        'soft_clip': False}}
    return {'devices': {
        'samplerate': report['sample_rate_hz'], 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': len(rows), 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'mixers': {'outputs': {'channels': {'in': 2, 'out': len(rows)}, 'labels': [row['name'] for row in rows],
                               'mapping': mapping}},
        'filters': filters, 'pipeline': [{'type': 'Mixer', 'name': 'outputs'}, *steps]}


def dsp_config(setup):
    """{'report', 'config', 'yaml', 'lint'}. Refused unless the DSP linter passes it without a warning."""
    report = analyze(setup)
    config = _build(report)
    lint = lint_dsp_config(config, sample_rate_hz=report['sample_rate_hz'])
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise AlignmentRefused('dsp-config: the DSP linter refuses it: '
                               + ' '.join([*lint['violations'], *lint['warnings']])[:400], 'lint_failed')
    text = ('# Made by garage_audio.polarity_phase_alignment_engine. It was not applied.\n'
            '# It holds level, polarity, delay and limiter only. Keep the crossovers and the subsonic and tweeter\n'
            '# high-passes that the setup was measured with, and put them before the limiter.\n'
            '# Replace both device names and start with the amplifiers turned down.\n---\n' + to_yaml(config) + '\n')
    return {'report': report, 'config': config, 'yaml': text, 'lint': lint}


# ---- presets and input ---------------------------------------------------------------------------
def get_preset(name):
    """A copy of the setup of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise AlignmentRefused(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def list_presets():
    return [{'name': name, 'label': setup['label'], 'safe': name in SAFE_PRESETS} for name, setup in PRESETS.items()]


def parse_json(data):
    """JSON from bytes, without duplicate names, NaN or infinities."""
    def refuse(text):
        raise AlignmentRefused(f'input: {text}', 'invalid_input')

    def pairs(items):
        if len(dict(items)) != len(items):
            refuse('a name is there twice in one object')
        return dict(items)

    if len(data) > MAX_INPUT_BYTES:
        refuse(f'must be {MAX_INPUT_BYTES} bytes or less')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=lambda name: refuse(f'{name} is not allowed'))
    except AlignmentRefused:
        raise
    except (ValueError, RecursionError):
        refuse('is not valid JSON in UTF-8')


def read_input(path):
    """The JSON of a file, or of stdin for '-'."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:
        reason = getattr(error, 'strerror', None) or 'not readable'
        raise AlignmentRefused(f'input: cannot be read ({reason})', 'input_unreadable') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    overall = report['overall']
    lines = [f"{report['label']}",
             f"Reference: {report['reference_channel']} (speed of sound {report['speed_of_sound_mps']:.2f} m/s at "
             f"{report['temperature_c']:g} C)",
             f"Flags: {', '.join(report['flags']) or 'none'}", '',
             f"{'channel':<12}{'peak':>5}{'arrival ms':>12}{'delay ms':>10}{'invert':>8}  flags"]
    for row in report['channels']:
        lines.append(f"{row['name']:<12}{row['peak_sign']:>+5d}{row['arrival_ms']:>12.3f}{row['delay_ms']:>10.3f}"
                     f"{'yes' if row['invert_polarity'] else 'no':>8}  {', '.join(row['flags']) or '-'}")
    lines += ['', 'Summation over 0.5 to 2 Fc, dB relative to one source (+6.02 is ideal):',
              f"{'pair':<16}{'Fc Hz':>7}{'before':>9}{'worst':>8}{'after':>8}{'worst':>8}{'recovery':>10}  flags before"]
    for pair in report['pairs']:
        before, after = pair['before']['summation'], pair['after']['summation']
        cause = ' (arrival time only)' if pair['before']['opposition_cause'] == 'arrival_time' else ''
        flags = ', '.join(flag + (cause if flag == POLARITY_INVERTED else '') for flag in pair['flags'])
        lines.append(f"{'+'.join(pair['channels']):<16}{pair['crossover_hz']:>7.1f}{before['average_db']:>+9.2f}"
                     f"{before['worst_db']:>+8.2f}{after['average_db']:>+8.2f}{after['worst_db']:>+8.2f}"
                     f"{pair['bass_recovery_db']:>+10.2f}  {flags or '-'}")
    lines += [f"{'overall':<23}{overall['before_db']:>+9.2f}{overall['before_worst_db']:>+8.2f}{overall['after_db']:>+8.2f}"
              f"{overall['after_worst_db']:>+8.2f}{overall['bass_recovery_db']:>+10.2f}", '', 'Do:']
    return '\n'.join([*lines, *(f'- {line}' for line in report['recommendations']), '', report['note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.polarity_phase_alignment_engine', allow_abbrev=False,
        description='Find inverted wiring and crossover nulls; solve polarity and non-negative delays. Read-only.',
        epilog='Exit codes: 0 done, 2 refused or wrong usage.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help='a built-in setup')
    source.add_argument('--input', metavar='FILE', help="a setup as JSON; '-' is stdin")
    source.add_argument('--list-presets', action='store_true', help='list the built-in setups')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
    output.add_argument('--emit-yaml', action='store_true', help='print a linted CamillaDSP configuration')
    return parser


def main(argv=None):
    """Run the command line. Returns 0, or 2 for a refusal."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets and options.emit_yaml:
        parser.error('--emit-yaml needs --preset or --input')
    try:
        if options.list_presets:
            result = {'schema_version': SCHEMA_VERSION, 'presets': list_presets()}
            text = '\n'.join(f"{'safe  ' if item['safe'] else 'unsafe'}  {item['name']:<38}{item['label']}"
                             for item in result['presets'])
        else:
            setup = read_input(options.input) if options.preset is None else get_preset(options.preset)
            if options.emit_yaml:
                sys.stdout.write(dsp_config(setup)['yaml'])
                return 0
            result = analyze(setup)
            text = format_report(result)
        print(json.dumps(result, indent=2, allow_nan=False) if options.json else text)
        return 0
    except AlignmentRefused as error:
        if options.json:
            print(json.dumps({'error': error_payload(error)}, indent=2))
        else:
            print(f'refused: {error.message}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
