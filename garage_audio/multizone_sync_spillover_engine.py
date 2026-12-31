"""Multi-zone playback delay, Haas echo and acoustic spillover. Read-only, standard library only.

    python3 -m garage_audio.multizone_sync_spillover_engine --list-presets
    python3 -m garage_audio.multizone_sync_spillover_engine --preset bay_and_patio_5m_haas_aligned --json
    python3 -m garage_audio.multizone_sync_spillover_engine --preset far_driveway_10m_clamped_20ms_cap --emit-yaml

Nothing is played, recorded, written or applied. The presets are made-up examples, not measurements.

Model
  Every zone is one point source with its listener close by (1 m or less). The reference listening position is the
  primary zone: the one with is_primary, or the first zone if none is marked. More than one is refused.

  c               = 331.3 + 0.606 * temp_c                               m/s
  travel_ms       = distance_m / c * 1000
  level(Z)        = target_spl_dba(Z) + gain_db(Z)                       dBA, after the trim
  bleed_spl_db    = level(source) - 20 * log10(max(distance_m, 1) / 1) - barrier_tl_db
  relative_db     = bleed_spl_db - level(listener)
  delta_arrival_ms = dac(source) + travel_ms - dac(listener)             before the delays; positive: the bleed is late
  aligned_delta_ms = delta_arrival_ms + delay(source) - delay(listener)  after the delays

Alignment, at the reference position R only
  arrival(Z)      = dac(Z) + travel_ms(Z to R)
  ideal_delay(Z)  = max(arrival) - arrival(Z)                            never negative; the latest zone gets 0
  delay_ms(Z)     = min(ideal_delay(Z), 20)
  trim_db(Z)      = target_spl_dba(Z) - max(target_spl_dba) + gain_db(Z)  never above 0

Delays can align the wavefronts at one position only. Elsewhere the mismatch can grow: with equal DACs, the bleed of the
primary zone reaches a neighbour 2 * travel_ms late. So both directions of every pair are checked, before and after.
"""
import argparse
import copy
import json
import math
import os
import re
import sys

from garage_audio import dsp_linter

PROG = 'multizone_sync_spillover_engine'

MIN_ZONES, MAX_ZONES = 2, 6
MAX_DELAY_MS = 20.0
MAX_SHELF_Q = 0.7071
LIMITER_DBFS = (-12.0, -0.1)
TEMP_C = (-40.0, 70.0)
DEFAULT_TEMP_C = 20.0
DEFAULT_LIMITER_DBFS = -1.0
REFERENCE_M = 1.0
ECHO_MS, ECHO_WITHIN_DB = 25.0, 10.0
COMB_MS, COMB_WITHIN_DB = 1.0, 6.0
DAC_MISMATCH_MS = 2.0
SUM_GAIN_DB = -6.03         # each side of the stereo source in the mono sum of a zone
EPSILON = 1e-9              # keeps float noise from moving a value across a threshold

# Plausibility limits: far outside any garage.
MAX_COORDINATE_M = 1000.0
MAX_DAC_LATENCY_MS = 1000.0
MAX_BARRIER_TL_DB = 100.0
TARGET_SPL_DBA = (30.0, 120.0)
MIN_GAIN_DB = -60.0
SHELF_FREQ_HZ = (20.0, 20000.0)
MIN_SHELF_Q = 0.1
MAX_SHELVES = 8

SPEC_FIELDS = ('zones', 'barriers', 'temp_c', 'limiter_dbfs', 'shelves', 'allow_negative_delay',
               'allow_delay_above_20ms')
ZONE_FIELDS = ('name', 'x_m', 'y_m', 'target_spl_dba', 'dac_latency_ms', 'is_primary', 'gain_db')
BARRIER_FIELDS = ('zones', 'barrier_tl_db')
SHELF_FIELDS = ('type', 'freq_hz', 'gain_db', 'q')
NAME = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,31}')


def _zone(name, x_m, y_m, target_spl_dba, dac_latency_ms, is_primary=False):
    return {'name': name, 'x_m': x_m, 'y_m': y_m, 'target_spl_dba': target_spl_dba,
            'dac_latency_ms': dac_latency_ms, 'is_primary': is_primary}


PRESETS = {
    'bay_and_patio_5m_haas_aligned': {
        'zones': [_zone('garage_bay', 0.0, 0.0, 80.0, 5.0, True), _zone('patio', 5.0, 0.0, 80.0, 5.0)]},
    'far_driveway_10m_clamped_20ms_cap': {
        'zones': [_zone('garage_bay', 0.0, 0.0, 75.0, 5.0, True), _zone('driveway', 10.0, 0.0, 88.0, 5.0)]},
    'mismatched_dac_latency_8ms_fixed': {
        'zones': [_zone('garage_bay', 0.0, 0.0, 80.0, 2.0, True), _zone('workshop_alcove', 3.0, 0.0, 80.0, 10.0)]},
    'closed_door_workshop_isolated_clean': {
        'zones': [_zone('garage_bay', 0.0, 0.0, 80.0, 5.0, True), _zone('workshop', 4.0, 0.0, 74.0, 5.0)],
        'barriers': [{'zones': ['garage_bay', 'workshop'], 'barrier_tl_db': 25.0}]},
    'unsafe_delay_above_20ms_override': {
        'zones': [_zone('garage_bay', 0.0, 0.0, 80.0, 5.0, True), _zone('driveway', 12.0, 0.0, 80.0, 5.0)],
        'allow_delay_above_20ms': True},
    'unsafe_single_zone_rejected': {'zones': [_zone('garage_bay', 0.0, 0.0, 80.0, 5.0, True)]},
}
UNSAFE_PRESETS = ('unsafe_delay_above_20ms_override', 'unsafe_single_zone_rejected')


class SpilloverError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low, high, unit='', below='OUT_OF_RANGE', above='OUT_OF_RANGE'):
    """A finite float from low to high. A bool, a text, NaN or an infinity is INVALID_NUMBER."""
    try:
        good = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        good = False
    if not good:
        raise SpilloverError('INVALID_NUMBER', f'{name}: must be a finite number')
    if not low <= value <= high:
        raise SpilloverError(below if value < low else above,
                             f'{name}: {value:g} is outside {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0       # -0.0 becomes 0.0


def _flag(value, name):
    if type(value) is not bool:
        raise SpilloverError('INVALID_FIELD', f'{name}: must be true or false')
    return value


def _fields(value, name, allowed, required=()):
    if type(value) is not dict:
        raise SpilloverError('INVALID_FIELD', f'{name}: must be an object')
    unknown = sorted(str(key) for key in value if key not in allowed)
    if unknown:
        raise SpilloverError('UNKNOWN_FIELD', f"{name}: unknown field {', '.join(unknown)}")
    missing = [key for key in required if key not in value]
    if missing:
        raise SpilloverError('MISSING_FIELD', f"{name}: missing {', '.join(missing)}")
    return value


def _list(value, name):
    if type(value) not in (list, tuple):
        raise SpilloverError('INVALID_FIELD', f'{name}: must be a list')
    return value


def _read_zone(value, index):
    label = f'zones[{index}]'
    _fields(value, label, ZONE_FIELDS, ZONE_FIELDS[:5])
    name = value['name']
    if type(name) is not str or not NAME.fullmatch(name):
        raise SpilloverError('INVALID_ZONE_NAME', f'{label}.name: use 1 to 32 letters, digits, _ or -, letter first')
    return {
        'name': name,
        'x_m': _number(value['x_m'], f'{label}.x_m', -MAX_COORDINATE_M, MAX_COORDINATE_M, 'm'),
        'y_m': _number(value['y_m'], f'{label}.y_m', -MAX_COORDINATE_M, MAX_COORDINATE_M, 'm'),
        'target_spl_dba': _number(value['target_spl_dba'], f'{label}.target_spl_dba', *TARGET_SPL_DBA, 'dBA'),
        'dac_latency_ms': _number(value['dac_latency_ms'], f'{label}.dac_latency_ms', 0.0, MAX_DAC_LATENCY_MS, 'ms',
                                  below='NEGATIVE_DAC_LATENCY'),
        'is_primary': _flag(value.get('is_primary', False), f'{label}.is_primary'),
        'gain_db': _number(value.get('gain_db', 0.0), f'{label}.gain_db', MIN_GAIN_DB, 0.0, 'dB',
                           above='POSITIVE_GAIN_REFUSED'),
    }


def _read_barriers(value, names):
    """{frozenset of two names: transmission loss in dB}."""
    barriers = {}
    for index, item in enumerate(_list(value, 'barriers')):
        label = f'barriers[{index}]'
        _fields(item, label, BARRIER_FIELDS, BARRIER_FIELDS)
        pair = _list(item['zones'], f'{label}.zones')
        if len(pair) != 2 or any(type(name) is not str or name not in names for name in pair) or pair[0] == pair[1]:
            raise SpilloverError('INVALID_BARRIER', f'{label}.zones: must name two different zones of this plan')
        if frozenset(pair) in barriers:
            raise SpilloverError('INVALID_BARRIER', f'{label}: a second barrier for {pair[0]} and {pair[1]}')
        barriers[frozenset(pair)] = _number(item['barrier_tl_db'], f'{label}.barrier_tl_db', 0.0, MAX_BARRIER_TL_DB,
                                            'dB', below='NEGATIVE_BARRIER_TL')
    return barriers


def _read_shelves(value):
    shelves = []
    for index, item in enumerate(_list(value, 'shelves')):
        label = f'shelves[{index}]'
        _fields(item, label, SHELF_FIELDS, SHELF_FIELDS)
        if item['type'] not in ('Lowshelf', 'Highshelf'):
            raise SpilloverError('INVALID_FIELD', f'{label}.type: must be Lowshelf or Highshelf')
        shelves.append({
            'type': item['type'], 'freq_hz': _number(item['freq_hz'], f'{label}.freq_hz', *SHELF_FREQ_HZ, 'Hz'),
            'gain_db': _number(item['gain_db'], f'{label}.gain_db', MIN_GAIN_DB, 0.0, 'dB',
                               above='POSITIVE_GAIN_REFUSED'),
            'q': _number(item['q'], f'{label}.q', MIN_SHELF_Q, MAX_SHELF_Q, above='SHELF_Q_TOO_HIGH')})
    if len(shelves) > MAX_SHELVES:
        raise SpilloverError('OUT_OF_RANGE', f'shelves: at most {MAX_SHELVES}')
    return shelves


def read_spec(spec):
    """The checked plan with every default filled in, or SpilloverError. The input is not changed."""
    _fields(spec, 'plan', SPEC_FIELDS, ('zones',))
    if _flag(spec.get('allow_negative_delay', False), 'allow_negative_delay'):
        raise SpilloverError('NEGATIVE_DELAY_REFUSED', 'allow_negative_delay: a delay is never below 0 ms')
    if _flag(spec.get('allow_delay_above_20ms', False), 'allow_delay_above_20ms'):
        raise SpilloverError('DELAY_ABOVE_20MS_REFUSED', 'allow_delay_above_20ms: the 20 ms cap cannot be lifted')
    given = _list(spec['zones'], 'zones')
    if not MIN_ZONES <= len(given) <= MAX_ZONES:
        raise SpilloverError('ZONE_COUNT_OUT_OF_RANGE',
                             f'zones: {len(given)} given, must be {MIN_ZONES} to {MAX_ZONES}')
    zones = [_read_zone(zone, index) for index, zone in enumerate(given)]
    names = [zone['name'] for zone in zones]
    if len({name.lower() for name in names}) != len(names):
        raise SpilloverError('DUPLICATE_ZONE_NAME', 'zones: every name must be unique, ignoring case')
    marked = [index for index, zone in enumerate(zones) if zone['is_primary']]
    if len(marked) > 1:
        raise SpilloverError('MULTIPLE_PRIMARY_ZONES', 'zones: at most one may have is_primary')
    primary = marked[0] if marked else 0
    zones[primary]['is_primary'] = True
    return {
        'zones': zones, 'primary': primary, 'barriers': _read_barriers(spec.get('barriers', []), names),
        'temp_c': _number(spec.get('temp_c', DEFAULT_TEMP_C), 'temp_c', *TEMP_C, 'C',
                          'TEMPERATURE_OUT_OF_RANGE', 'TEMPERATURE_OUT_OF_RANGE'),
        'limiter_dbfs': _number(spec.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs', *LIMITER_DBFS, 'dBFS',
                                'LIMITER_OUT_OF_RANGE', 'LIMITER_OUT_OF_RANGE'),
        'shelves': _read_shelves(spec.get('shelves', []))}


def preset_spec(name):
    """A copy of the plan of a preset, to change and pass to analyze()."""
    if type(name) is not str or name not in PRESETS:
        raise SpilloverError('UNKNOWN_PRESET', f"preset: must be one of {', '.join(PRESETS)}")
    return copy.deepcopy(PRESETS[name])


# ---- acoustics -----------------------------------------------------------------------------------
def speed_of_sound(temp_c):
    return 331.3 + 0.606 * temp_c


def distance_m(one, two):
    return math.hypot(one['x_m'] - two['x_m'], one['y_m'] - two['y_m'])


def travel_ms(distance, temp_c=DEFAULT_TEMP_C):
    return distance / speed_of_sound(temp_c) * 1000.0


def bleed_spl(level_db, distance, barrier_tl_db=0.0):
    """Level of a neighbour. Nearer than 1 m counts as 1 m, so bleed is never above the level of its source."""
    return level_db - 20.0 * math.log10(max(distance, REFERENCE_M) / REFERENCE_M) - barrier_tl_db


def classify(delta_ms, relative_db):
    """The echo or comb-filter code of a bleed, or None. A bleed louder than the local sound counts as well."""
    apart = abs(delta_ms) + EPSILON
    if apart >= ECHO_MS:
        return 'ECHO_SLAPBACK_RISK' if relative_db >= -ECHO_WITHIN_DB - EPSILON else None
    if apart >= COMB_MS:
        return 'COMB_FILTER_OVERLAP_ZONE' if relative_db >= -COMB_WITHIN_DB - EPSILON else None
    return None


def _level(zone):
    return zone['target_spl_dba'] + zone['gain_db']


def _tidy(value):
    return round(value, 3) + 0.0


# ---- plan ----------------------------------------------------------------------------------------
def _align(plan):
    """[(ideal delay, delay)] of the zones."""
    primary = plan['zones'][plan['primary']]
    arrivals = [zone['dac_latency_ms'] + travel_ms(distance_m(zone, primary), plan['temp_c'])
                for zone in plan['zones']]
    latest = max(arrivals)
    return [(latest - arrival, min(_tidy(latest - arrival), MAX_DELAY_MS)) for arrival in arrivals]


def _pairs(plan, delays):
    """Both directions of every pair, not rounded."""
    pairs = []
    for i, source in enumerate(plan['zones']):
        for j, listener in enumerate(plan['zones']):
            if i == j:
                continue
            distance = distance_m(source, listener)
            barrier = plan['barriers'].get(frozenset((source['name'], listener['name'])), 0.0)
            travel = travel_ms(distance, plan['temp_c'])
            delta = source['dac_latency_ms'] + travel - listener['dac_latency_ms']
            aligned = delta + delays[i] - delays[j]
            bleed = bleed_spl(_level(source), distance, barrier)
            relative = bleed - _level(listener)
            pairs.append({'source': source['name'], 'listener': listener['name'], 'distance_m': distance,
                          'travel_ms': travel, 'barrier_tl_db': barrier, 'delta_arrival_ms': delta,
                          'aligned_delta_ms': aligned, 'bleed_spl_db': bleed, 'relative_db': relative,
                          'unaligned_issue': classify(delta, relative),
                          'aligned_issue': classify(aligned, relative)})
    return pairs


def _spillover_cut(relative_db):
    """The cut, in steps of 0.1 dB, that takes a bleed more than 10 dB below the local sound."""
    needed = relative_db + ECHO_WITHIN_DB
    return 0.0 if needed < -EPSILON else -math.ceil(needed * 10 + 0.001) / 10


def _cuts(plan, aligned, pairs):
    """{zone: recommended extra cut} at the reference position, for the zones that a clamped delay leaves apart."""
    if all(ideal <= MAX_DELAY_MS + EPSILON for ideal, _ in aligned):
        return {}
    reference = plan['zones'][plan['primary']]['name']
    return {pair['source']: _spillover_cut(pair['relative_db']) for pair in pairs
            if pair['listener'] == reference and abs(pair['aligned_delta_ms']) + EPSILON >= COMB_MS}


def _bleed_warnings(pairs):
    warnings = []
    for pair in pairs:
        stages = {}
        for stage in ('unaligned', 'aligned'):
            if pair[f'{stage}_issue']:
                stages.setdefault(pair[f'{stage}_issue'], []).append(stage)
        for code, found in stages.items():
            delta = pair['aligned_delta_ms' if 'aligned' in found else 'delta_arrival_ms']
            what = 'a separate echo' if code == 'ECHO_SLAPBACK_RISK' else 'comb filtering'
            when = ('with the delays applied' if 'aligned' in found else
                    'without the delays; the delays of this plan remove this finding')
            warnings.append({
                'code': code, 'zones': [pair['source'], pair['listener']], 'stages': found,
                'message': f"{pair['source']} arrives {abs(delta):.1f} ms {'after' if delta > 0 else 'before'} the "
                           f"local sound in {pair['listener']} at {pair['relative_db']:+.1f} dB: {what}, {when}."})
    return warnings


def _warnings(plan, aligned, pairs, cuts):
    zones, warnings = plan['zones'], _bleed_warnings(pairs)
    for zone, (ideal, _) in zip(zones, aligned):
        if ideal > MAX_DELAY_MS + EPSILON:
            wanted = [f'{name} {cut:.1f} dB' for name, cut in cuts.items() if cut < 0]
            advice = (f"Recommended extra cut-only spillover trim: {', '.join(wanted)}." if wanted else
                      'No extra spillover trim is needed: the bleed at the reference is already more than 10 dB down.')
            warnings.append({
                'code': 'DELAY_CLAMPED_TO_20MS_CAP', 'zones': [zone['name']],
                'message': f"{zone['name']} needs {ideal:.1f} ms and gets {MAX_DELAY_MS:g} ms, so "
                           f'{ideal - MAX_DELAY_MS:.1f} ms remain. {advice}'})
    for i, one in enumerate(zones):
        for two in zones[i + 1:]:
            apart = abs(one['dac_latency_ms'] - two['dac_latency_ms'])
            if apart + EPSILON >= DAC_MISMATCH_MS:
                warnings.append({
                    'code': 'DAC_LATENCY_MISMATCH_WARN', 'zones': [one['name'], two['name']],
                    'message': f"The DAC latencies of {one['name']} and {two['name']} differ by {apart:.1f} ms. The "
                               'delays include this; measure both latencies before you rely on it.'})
    return warnings


def analyze(spec, preset=None):
    """The JSON report of a plan, or SpilloverError. ``preset`` is only repeated in the report."""
    plan = read_spec(spec)
    aligned = _align(plan)
    pairs = _pairs(plan, [delay for _, delay in aligned])
    cuts = _cuts(plan, aligned, pairs)
    warnings = _warnings(plan, aligned, pairs, cuts)
    loudest = max(zone['target_spl_dba'] for zone in plan['zones'])
    zones = [{**zone, 'ideal_delay_ms': _tidy(ideal), 'delay_ms': delay,
              'delay_clamped': ideal > MAX_DELAY_MS + EPSILON,
              'trim_db': _tidy(zone['target_spl_dba'] - loudest + zone['gain_db']),
              'recommended_spillover_trim_db': cuts.get(zone['name'], 0.0) + 0.0}
             for zone, (ideal, delay) in zip(plan['zones'], aligned)]
    return {
        'preset': preset, 'status': 'warn' if warnings else 'ok', 'temp_c': plan['temp_c'],
        'speed_of_sound': _tidy(speed_of_sound(plan['temp_c'])),
        'reference_zone': plan['zones'][plan['primary']]['name'], 'max_delay_ms': MAX_DELAY_MS,
        'limiter_dbfs': plan['limiter_dbfs'], 'shelves': plan['shelves'], 'zones': zones,
        'pairs': [{key: _tidy(value) if type(value) is float else value for key, value in pair.items()}
                  for pair in pairs],
        'warnings': warnings}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _scalar(value):
    return ('true' if value else 'false') if type(value) is bool else json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """YAML of the dicts, lists, texts, numbers and bools of a CamillaDSP configuration. Texts are quoted."""
    pad, lines = '  ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (dict, list):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 1)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            if type(item) is dict:
                inner = to_yaml(item, indent + 1).split('\n')
                lines += [f'{pad}- {inner[0].lstrip()}', *inner[1:]]
            else:
                lines.append(f'{pad}- {_scalar(item)}')
    return '\n'.join(lines)


def check_bounds(config):
    """Refuse a configuration outside the limits of this engine, or one that the DSP linter does not pass cleanly."""
    for name, item in config['filters'].items():
        values = item['parameters']
        if item['type'] == 'Delay':
            good = values['unit'] == 'ms' and 0.0 <= values['delay'] <= MAX_DELAY_MS
        elif item['type'] == 'Gain':
            good = values['gain'] <= 0.0
        elif item['type'] == 'Limiter':
            good = LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]
        elif item['type'] == 'Biquad':
            good = values['gain'] <= 0.0 and values['q'] <= MAX_SHELF_Q
        else:
            good = False
        if not good:
            raise SpilloverError('UNSAFE_CONFIG', f'filter {name}: outside the safety bounds')
    report = dsp_linter.lint_dsp_config(config)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise SpilloverError('LINT_FAILED', 'Refused by the DSP linter: '
                             + '; '.join(map(str, report['violations'] + report['warnings'])))


def dsp_config(spec):
    """The CamillaDSP configuration as a dict: stereo in, one mono output for each zone in the order of the plan."""
    report = analyze(spec)
    zones, count = report['zones'], len(report['zones'])
    filters = {}
    shelves = []
    for number, shelf in enumerate(report['shelves'], 1):
        shelves.append(f'shelf_{number}')
        filters[shelves[-1]] = {'type': 'Biquad', 'parameters': {
            'type': shelf['type'], 'freq': shelf['freq_hz'], 'gain': shelf['gain_db'], 'q': shelf['q']}}
    pipeline = [{'type': 'Mixer', 'name': 'zones'}]
    for index, zone in enumerate(zones):
        delay, trim = f"delay_{zone['name']}", f"trim_{zone['name']}"
        filters[delay] = {'type': 'Delay', 'parameters': {'delay': zone['delay_ms'], 'unit': 'ms'}}
        filters[trim] = {'type': 'Gain', 'parameters': {'gain': zone['trim_db'], 'scale': 'dB'}}
        pipeline.append({'type': 'Filter', 'channels': [index], 'names': [*shelves, delay, trim, 'output_limiter']})
    filters['output_limiter'] = {'type': 'Limiter',
                                 'parameters': {'clip_limit': report['limiter_dbfs'], 'soft_clip': True}}
    config = {
        'devices': {'samplerate': 48000, 'chunksize': 1024,
                    'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER',
                                'format': 'S32_LE'},
                    'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'zones': {
            'channels': {'in': 2, 'out': count}, 'labels': [zone['name'] for zone in zones],
            'mapping': [{'dest': index, 'sources': [{'channel': side, 'gain': SUM_GAIN_DB} for side in (0, 1)]}
                        for index in range(count)]}},
        'pipeline': pipeline}
    check_bounds(config)
    return config


def emit_yaml(spec):
    config = dsp_config(spec)
    outputs = ', '.join(f'{index} {name}' for index, name in enumerate(config['mixers']['zones']['labels']))
    header = [f'{PROG}: delays of 0 to {MAX_DELAY_MS:g} ms, cut-only. Placeholder device names: replace them.',
              f'Outputs: {outputs}']
    codes = list(dict.fromkeys(warning['code'] for warning in analyze(spec)['warnings']))
    if codes:
        header.append(f"Warnings: {', '.join(codes)}. Read them with --json.")
    return '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])


# ---- command line --------------------------------------------------------------------------------
def _write(stream, text):
    """Print and flush. A closed pipe is not an error."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: INVALID_ARGUMENT: {' '.join(message.split())}")
        self.exit(2)


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False, description='Delays, trims and spillover checks for 2 to 6 zones.',
                     epilog='Exit status: 0 a plan, also with warnings; 2 refused or invalid.')
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--preset', metavar='NAME', help='the plan to calculate')
    what.add_argument('--list-presets', action='store_true', help='print the preset names')
    how = parser.add_mutually_exclusive_group()
    how.add_argument('--json', action='store_true', help='print one JSON object')
    how.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    return parser


def format_report(report):
    lines = [f"{report['preset'] or 'plan'}: {report['status'].upper()}",
             f"Reference: {report['reference_zone']}, {report['temp_c']:g} C, {report['speed_of_sound']:.2f} m/s", '',
             'Zone                              Delay ms  Trim dB']
    lines += [f"{zone['name']:<32}  {zone['delay_ms']:8.3f}  {zone['trim_db']:7.1f}" for zone in report['zones']]
    lines += ['', 'Bleed (before > after the delays)']
    lines += [f"{pair['source']} into {pair['listener']}: {pair['distance_m']:.1f} m, {pair['delta_arrival_ms']:+.1f} > "
              f"{pair['aligned_delta_ms']:+.1f} ms, {pair['bleed_spl_db']:.1f} dBA ({pair['relative_db']:+.1f} dB)"
              for pair in report['pairs']]
    lines += [''] * bool(report['warnings'])
    return '\n'.join(lines + [f"{warning['code']}: {warning['message']}" for warning in report['warnings']])


def main(argv=None):
    """0 with a plan, also with warnings; 2 refused or invalid."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.emit_yaml:
            parser.error('argument --emit-yaml: needs --preset')
        names = list(PRESETS)
        _write(sys.stdout, json.dumps({'presets': names}, indent=2) if options.json else '\n'.join(names))
        return 0
    try:
        spec = preset_spec(options.preset)
        if options.emit_yaml:
            text = emit_yaml(spec)
        else:
            report = analyze(spec, options.preset)
            text = json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report)
    except SpilloverError as error:
        if options.json:
            _write(sys.stdout, json.dumps({'error': {'code': error.code, 'message': error.message}}, indent=2))
        _write(sys.stderr, f'error: {error.code}: {error.message}')
        return 2
    _write(sys.stdout, text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
