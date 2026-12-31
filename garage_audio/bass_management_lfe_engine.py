"""Subwoofer bass management: mono summing headroom, LFE offset and crossover blending (stdlib only).

``analyze_design`` judges one 2.1, 2.2 or 5.1 bass-managed layout: the highest level the digital sum into each sub can
reach, the cut-only mixer trim that prevents clipping, and the complex sum of mains and sub from 20 to 300 Hz.
``build_config`` turns a design that does not fail into a CamillaDSP 4.1 configuration and refuses any other.

The filter coefficients are the RBJ cookbook ones that CamillaDSP uses. The analysis is a model of the electrical
signal with level-matched arms: it knows nothing about the room, and it does not replace a measurement.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import argparse
import cmath
import decimal
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
BAND_HZ = (20.0, 300.0)
POINTS_PER_OCTAVE = 48
TABLE_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 300.0)

# Safety bounds. A design outside one of them fails; nothing is moved back inside silently.
MAX_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
LIMITER_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS = -12.0
MAX_IDENTIFY_DBFS = -20.0
MIN_TWEETER_HPF_HZ = 800.0
MIN_SUBSONIC_HZ = 18.0
SUBSONIC_SHARE_OF_FB = 0.7
SUB_DELAY_MS = (0.0, 20.0)
MAX_PLAY_MIN = 240.0
# Judgement, not safety.
LOSS_WARN_DB, LOSS_FAIL_DB = 1.5, 6.0
LOCALIZATION_HZ = 100.0
CINEMA_LFE_DB = 10.0

MAX_INPUT_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_EQ = 8
TRIM_STEP = 10_000          # emitted gains have four decimals, rounded toward more cut

# Butterworth and Linkwitz-Riley: (CamillaDSP BiquadCombo family, order, Q of each second-order section)
SLOPES = {
    'LR2': ('LinkwitzRiley', 2, (0.5,)),
    'LR4': ('LinkwitzRiley', 4, (math.sqrt(0.5), math.sqrt(0.5))),
    'BW2': ('Butterworth', 2, (math.sqrt(0.5),)),
    'BW4': ('Butterworth', 4, (1 / (2 * math.sin(math.pi / 8)), 1 / (2 * math.sin(3 * math.pi / 8)))),
}
# mains: (label, capture channel); buses: the mains that are summed into each sub.
TOPOLOGIES = {
    '2.1': {'mains': (('left', 0), ('right', 1)), 'subs': ('sub',), 'buses': ((0, 1),), 'lfe_capture': 2},
    '2.2-dual-mono': {'mains': (('left', 0), ('right', 1)), 'subs': ('sub_left', 'sub_right'),
                      'buses': ((0, 1), (0, 1)), 'lfe_capture': 2},
    '2.2-stereo': {'mains': (('left', 0), ('right', 1)), 'subs': ('sub_left', 'sub_right'), 'buses': ((0,), (1,)),
                   'lfe_capture': 2},
    '5.1': {'mains': (('front_left', 0), ('front_right', 1), ('center', 2), ('surround_left', 4),
                      ('surround_right', 5)), 'subs': ('sub',), 'buses': ((0, 1, 2, 4, 5),), 'lfe_capture': 3},
}
DEFAULTS = {
    'topology': '2.1', 'crossover_hz': 80.0, 'slope': 'LR4', 'sub_polarity': 'normal', 'sub_delay_ms': 0.0,
    'sub_arrival_lead_ms': 0.0, 'sum_trim_db': None, 'lfe': None, 'lfe_offset_db': CINEMA_LFE_DB,
    'ported_fb_hz': None, 'subsonic_hz': None, 'biamp': False, 'tweeter_hpf_hz': None, 'sub_eq': (),
    'limiter_dbfs': -3.0, 'sweep_ceiling_dbfs': -12.0, 'identify_ceiling_dbfs': -20.0, 'play_cap_min': 60.0,
}
# What can be given at all; the safety bounds are narrower and are judged, so that an unsafe value gets a finding.
RANGES = {
    'crossover_hz': (40.0, 200.0), 'sub_delay_ms': (-1000.0, 1000.0), 'sub_arrival_lead_ms': (0.0, 20.0),
    'sum_trim_db': (-60.0, 24.0), 'lfe_offset_db': (0.0, 10.0), 'ported_fb_hz': (15.0, 80.0),
    'subsonic_hz': (5.0, 200.0), 'tweeter_hpf_hz': (20.0, 20000.0), 'limiter_dbfs': (-60.0, 24.0),
    'sweep_ceiling_dbfs': (-80.0, 24.0), 'identify_ceiling_dbfs': (-80.0, 24.0), 'play_cap_min': (0.001, 100000.0),
}
OPTIONAL = ('sum_trim_db', 'ported_fb_hz', 'subsonic_hz', 'tweeter_hpf_hz')
EQ_KINDS = ('Peaking', 'Lowshelf', 'Highshelf')
EQ_RANGES = {'freq_hz': (10.0, 500.0), 'q': (0.1, 10.0), 'gain_db': (-60.0, 24.0)}

PRESETS = {
    'garage-21-lr4-80': ('2.1 garage: sealed sub, LR4 at 80 Hz, solved trim', {'subsonic_hz': 20.0}),
    'unattenuated-lr-sum': ('2.1 with L+R summed at 0 dB: clips', {'sum_trim_db': 0.0}),
    'garage-22-stereo': ('2.2 garage: one sub per side, no L+R sum', {'topology': '2.2-stereo'}),
    'garage-22-dual-mono': ('2.2 garage: two subs, both fed L+R', {'topology': '2.2-dual-mono'}),
    'cinema-51-lfe': ('5.1: five mains redirected plus LFE at +10 dB', {'topology': '5.1'}),
    'inverted-polarity': ('LR4 with the sub inverted: cancels at the crossover', {'sub_polarity': 'inverted'}),
    'ported-subsonic': ('Ported sub tuned to 32 Hz with a 23 Hz subsonic high-pass',
                        {'ported_fb_hz': 32.0, 'subsonic_hz': 23.0}),
    'high-crossover': ('Small satellites crossed at 150 Hz: the sub can be located', {'crossover_hz': 150.0}),
    'unsafe-delay': ('25 ms of sub delay: outside the 20 ms bound', {'sub_delay_ms': 25.0}),
    'biamp-21': ('2.1 with bi-amped mains, tweeters from 2000 Hz', {'biamp': True, 'tweeter_hpf_hz': 2000.0}),
}
SAFETY_NOTE = 'Read-only: nothing was applied and no sound was played.'


class BassError(ValueError):
    """An input that cannot be judged, with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits):
    """A finite float in ``limits``. A bool is not a number; NaN fails every comparison."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not limits[0] <= value <= limits[1]:
        raise BassError(f'{field}: must be a finite number from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0


def _choice(value, field, choices):
    if not isinstance(value, str) or value not in choices:
        raise BassError(f"{field}: must be one of {', '.join(choices)}")
    return value


def _flag(value, field):
    if not isinstance(value, bool):
        raise BassError(f'{field}: must be true or false')
    return value


def _eq(value):
    if not isinstance(value, (list, tuple)) or len(value) > MAX_EQ:
        raise BassError(f'sub_eq: must be a list of at most {MAX_EQ} filters')
    filters = []
    for index, item in enumerate(value):
        label = f'sub_eq[{index}]'
        if not isinstance(item, dict) or set(item) != {'type', *EQ_RANGES}:
            raise BassError(f'{label}: must have exactly type, freq_hz, q and gain_db')
        filters.append({'type': _choice(item['type'], f'{label}.type', EQ_KINDS),
                        **{key: _number(item[key], f'{label}.{key}', limits) for key, limits in EQ_RANGES.items()}})
    return filters


def normalize_design(design):
    """A complete design from a dict of some of the fields in DEFAULTS. Raises BassError."""
    if not isinstance(design, dict):
        raise BassError('the design must be an object')
    unknown = sorted(ascii(key)[:40] for key in design if key not in DEFAULTS)
    if unknown:
        raise BassError(f"unknown field: {', '.join(unknown[:8])}", 'unknown_field')
    given = {**DEFAULTS, **design}
    result = {
        'topology': _choice(given['topology'], 'topology', TOPOLOGIES),
        'slope': _choice(given['slope'], 'slope', SLOPES),
        'sub_polarity': _choice(given['sub_polarity'], 'sub_polarity', ('normal', 'inverted')),
        'biamp': _flag(given['biamp'], 'biamp'),
        'sub_eq': _eq(given['sub_eq']),
    }
    for field, limits in RANGES.items():
        value = given[field]
        result[field] = None if value is None and field in OPTIONAL else _number(value, field, limits)
    cinema = result['topology'] == '5.1'
    result['lfe'] = cinema if given['lfe'] is None else _flag(given['lfe'], 'lfe')
    if cinema and not result['lfe']:
        raise BassError('lfe: a 5.1 layout has an LFE channel')
    if result['biamp'] and cinema:
        raise BassError('biamp: only the 2.1 and 2.2 layouts are modelled bi-amped')
    if not result['biamp'] and result['tweeter_hpf_hz'] is not None:
        raise BassError('tweeter_hpf_hz: needs biamp')
    return {key: result[key] for key in DEFAULTS}


def _depth(text):
    """The deepest nesting of arrays and objects, without recursion."""
    depth = deepest = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            deepest = max(deepest, depth)
        elif char in ']}':
            depth -= 1
    return deepest


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise BassError('the input has a key twice', 'invalid_file')
    return result


def _constant(name):
    raise BassError(f'the input has {name}, which is not a finite number', 'invalid_file')


def load_design(path):
    """The object in a JSON file, within the size and depth bounds. Raises BassError."""
    try:
        # Without O_NONBLOCK a pipe that nobody writes to would wait for ever.
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as handle:
            data = handle.read(MAX_INPUT_BYTES + 1) or b''
    except (OSError, ValueError):
        raise BassError('the input file cannot be read', 'file_unreadable') from None
    if len(data) > MAX_INPUT_BYTES:
        raise BassError(f'the input is larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    try:
        text = data.decode('utf-8')
        if _depth(text) > MAX_DEPTH:
            raise BassError(f'the input is nested deeper than {MAX_DEPTH} levels', 'invalid_file')
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except BassError:
        raise
    except (ValueError, RecursionError):
        raise BassError('the input is not valid JSON', 'invalid_file') from None
    if not isinstance(value, dict):
        raise BassError('the input must be a JSON object', 'invalid_file')
    return value


def preset_design(name):
    """The fields that the preset ``name`` sets."""
    return dict(PRESETS[_choice(name, 'preset', PRESETS)][1])


# ---- headroom ------------------------------------------------------------------------------------
def _db(value):
    return max(20 * math.log10(value), -120.0) if value > 0 else -120.0


def _linear(db):
    return 10 ** (db / 20)


def _cut_floor(db):
    """``db`` rounded down to four decimals, that is toward more cut."""
    nearest = round(db, 4)
    return (nearest if nearest <= db else round(nearest - 1 / TRIM_STEP, 4)) + 0.0


def sum_headroom(mains, lfe=False, lfe_offset_db=CINEMA_LFE_DB):
    """Peak and power sum of one sub bus fed by ``mains`` full-scale channels and perhaps an LFE channel.

    The peak (all inputs in phase at 0 dBFS) decides about clipping. The power sum of uncorrelated inputs is only
    information. ``trim_db`` is the gain of every main input, and ``lfe_gain_db`` that of the LFE input, rounded so
    that the peak of the sum with exactly these numbers is at most 0 dBFS.
    """
    offset = _linear(lfe_offset_db) if lfe else 0.0
    peak = mains + offset
    power = math.sqrt(mains + offset * offset)
    exact = -_db(peak)
    steps = math.floor(exact * TRIM_STEP)
    while True:
        trim = steps / TRIM_STEP + 0.0
        lfe_gain = _cut_floor(trim + lfe_offset_db) if lfe else None
        if mains * _linear(trim) + (_linear(lfe_gain) if lfe else 0.0) <= 1.0:
            break
        steps -= 1
    return {'correlated_gain_db': _db(peak), 'uncorrelated_gain_db': _db(power), 'exact_trim_db': exact + 0.0,
            'trim_db': trim, 'lfe_gain_db': lfe_gain}


def _headroom(design):
    """The headroom of the fullest sub bus with the gains the design would use."""
    layout = TOPOLOGIES[design['topology']]
    mains = max(map(len, layout['buses']))
    result = sum_headroom(mains, design['lfe'], design['lfe_offset_db'])
    trim, lfe_gain = result['trim_db'], result['lfe_gain_db']
    if design['sum_trim_db'] is not None:
        trim = design['sum_trim_db']
        lfe_gain = trim + design['lfe_offset_db'] if design['lfe'] else None
    peak = mains * _linear(trim) + (_linear(lfe_gain) if design['lfe'] else 0.0)
    return {**result, 'summed_mains': mains, 'applied_trim_db': trim, 'applied_lfe_gain_db': lfe_gain,
            'peak_after_trim_dbfs': _db(peak), 'peak_after_trim_linear': peak}


# ---- responses -----------------------------------------------------------------------------------
def _biquad(kind, freq, q, gain_db=0.0):
    """(b0, b1, b2, a1, a2) of the RBJ filter at SAMPLE_RATE_HZ."""
    omega = 2 * math.pi * freq / SAMPLE_RATE_HZ
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain_db / 40)
    if kind in ('Lowshelf', 'Highshelf'):
        side = 1 if kind == 'Highshelf' else -1
        up, down, root = size + 1, (size - 1) * side, 2 * math.sqrt(size) * alpha
        a0 = up - down * cosine + root
        values = (size * (up + down * cosine + root), -2 * side * size * (size - 1 + (size + 1) * cosine * side),
                  size * (up + down * cosine - root), 2 * side * (size - 1 - (size + 1) * cosine * side),
                  up - down * cosine - root)
    elif kind == 'Peaking':
        a0 = 1 + alpha / size
        values = (1 + alpha * size, -2 * cosine, 1 - alpha * size, -2 * cosine, 1 - alpha / size)
    else:
        a0 = 1 + alpha
        edge = (1 + cosine) / 2 if kind == 'Highpass' else (1 - cosine) / 2
        middle = -(1 + cosine) if kind == 'Highpass' else 1 - cosine
        values = (edge, middle, edge, -2 * cosine, 1 - alpha)
    return tuple(value / a0 for value in values)


def _sections(kind, slope, freq):
    return [_biquad(kind, freq, q) for q in SLOPES[slope][2]]


def _response(sections, freq):
    delay = cmath.exp(-2j * math.pi * freq / SAMPLE_RATE_HZ)
    total = 1 + 0j
    for b0, b1, b2, a1, a2 in sections:
        total *= (b0 + (b1 + b2 * delay) * delay) / (1 + (a1 + a2 * delay) * delay)
    return total


def _arms(design):
    """A function of the frequency that gives the complex (mains, sub) signals, with level-matched arms."""
    xo, slope = design['crossover_hz'], design['slope']
    main = _sections('Highpass', slope, xo)
    sub = _sections('Lowpass', slope, xo)
    if design['subsonic_hz'] is not None:
        sub += _sections('Highpass', 'BW4', design['subsonic_hz'])
    sub += [_biquad(item['type'], item['freq_hz'], item['q'], item['gain_db']) for item in design['sub_eq']]
    tweeter = design['tweeter_hpf_hz'] if design['biamp'] else None
    ways = None if tweeter is None else (_sections('Lowpass', 'LR4', tweeter), _sections('Highpass', 'LR4', tweeter))
    sign = -1 if design['sub_polarity'] == 'inverted' else 1
    seconds = (design['sub_delay_ms'] - design['sub_arrival_lead_ms']) / 1000

    def at(freq):
        upper = _response(main, freq)
        if ways:        # as emitted: the main high-pass feeds the woofer only, the tweeter has its own
            upper = upper * _response(ways[0], freq) + _response(ways[1], freq)
        return upper, sign * _response(sub, freq) * cmath.exp(-2j * math.pi * freq * seconds)

    return at


def _grid(crossover_hz):
    low, high = BAND_HZ
    count = math.ceil(math.log2(high / low) * POINTS_PER_OCTAVE)
    band = (max(low, crossover_hz / 2), min(high, 2 * crossover_hz))
    return sorted({*(low * (high / low) ** (index / count) for index in range(count)), high, crossover_hz, *band}), band


def blend(design):
    """The complex sum of mains and sub from 20 to 300 Hz of a normalized design.

    The summation loss is how far the sum stays below the two arms added in phase, so a roll-off that is meant does
    not count. The ripple is the spread of the summed level from half to twice the crossover.
    """
    arms = _arms(design)
    grid, band = _grid(design['crossover_hz'])
    worst, worst_hz, levels = 0.0, design['crossover_hz'], []
    for freq in grid:
        upper, lower = arms(freq)
        total, coherent = abs(upper + lower), abs(upper) + abs(lower)
        loss = _db(total / coherent) if coherent > 1e-9 else 0.0
        if loss < worst - 1e-9:
            worst, worst_hz = loss, freq
        if band[0] <= freq <= band[1]:
            levels.append(_db(total))
    table = []
    for freq in TABLE_HZ:
        upper, lower = arms(freq)
        table.append({'freq_hz': freq, 'mains_db': _db(abs(upper)), 'sub_db': _db(abs(lower)),
                      'sum_db': _db(abs(upper + lower)), 'sum_phase_deg': math.degrees(cmath.phase(upper + lower))})
    upper, lower = arms(design['crossover_hz'])
    return {'band_hz': list(band), 'ripple_db': max(levels) - min(levels), 'summation_loss_db': -worst + 0.0,
            'summation_loss_hz': worst_hz, 'sum_at_crossover_db': _db(abs(upper + lower)), 'response': table}


def cancellation_status(loss_db):
    """'pass', 'warn' or 'fail' for a summation loss in dB."""
    return 'fail' if loss_db > LOSS_FAIL_DB else 'warn' if loss_db > LOSS_WARN_DB else 'pass'


def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass accepted for a port tuned to ``fb_hz``."""
    return max(MIN_SUBSONIC_HZ, round(SUBSONIC_SHARE_OF_FB * fb_hz, 9))   # 0.7 is not exact in binary


# ---- judgement -----------------------------------------------------------------------------------
def _findings(design, headroom, blending):
    found = []

    def add(severity, code, message):
        found.append({'severity': severity, 'code': code, 'message': message})

    gains = [('sum_trim_db', headroom['applied_trim_db']), ('LFE input gain', headroom['applied_lfe_gain_db'])]
    gains += [(f'sub_eq[{index}].gain_db', item['gain_db']) for index, item in enumerate(design['sub_eq'])]
    for name, gain in gains:
        if gain is not None and gain > MAX_GAIN_DB:
            add('fail', 'BOOST_GAIN_FAIL', f'{name} is {gain:+.2f} dB; every gain must be 0 dB or less.')
    for index, item in enumerate(design['sub_eq']):
        if item['type'] != 'Peaking' and item['q'] > MAX_SHELF_Q:
            add('fail', 'SHELF_Q_FAIL', f"sub_eq[{index}]: a shelf Q of {item['q']:g} is above {MAX_SHELF_Q}.")
    if headroom['peak_after_trim_linear'] > 1.0:
        add('fail', 'DIGITAL_SUM_CLIPPING_FAIL',
            f"Correlated full-scale inputs reach {headroom['peak_after_trim_dbfs']:+.4f} dBFS at the sub output. "
            f"Cut the mains inputs to {headroom['trim_db']:.4f} dB or lower.")
    limiter = design['limiter_dbfs']
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        add('fail', 'LIMITER_RANGE_FAIL', f'limiter_dbfs {limiter:g} is outside {LIMITER_DBFS[0]:g} to '
            f'{LIMITER_DBFS[1]:g} dBFS.')
    for field, code, limit in (('sweep_ceiling_dbfs', 'SWEEP_CEILING_FAIL', MAX_SWEEP_DBFS),
                               ('identify_ceiling_dbfs', 'IDENTIFY_CEILING_FAIL', MAX_IDENTIFY_DBFS)):
        if design[field] > limit:
            add('fail', code, f'{field} {design[field]:g} is above {limit:g} dBFS.')
    delay = design['sub_delay_ms']
    if not SUB_DELAY_MS[0] <= delay <= SUB_DELAY_MS[1]:
        add('fail', 'SUB_DELAY_FAIL', f'sub_delay_ms {delay:g} is outside {SUB_DELAY_MS[0]:g} to '
            f'{SUB_DELAY_MS[1]:g} ms.')
    if design['play_cap_min'] > MAX_PLAY_MIN:
        add('fail', 'PLAY_CAP_FAIL', f"play_cap_min {design['play_cap_min']:g} is above {MAX_PLAY_MIN:g} minutes.")
    if design['biamp']:
        tweeter = design['tweeter_hpf_hz']
        if tweeter is None or tweeter < MIN_TWEETER_HPF_HZ:
            state = 'is missing' if tweeter is None else f'is {tweeter:g} Hz'
            add('fail', 'TWEETER_HPF_FAIL', f'tweeter_hpf_hz {state}; a bi-amped tweeter needs a high-pass at '
                f'{MIN_TWEETER_HPF_HZ:g} Hz or above.')
    subsonic = design['subsonic_hz']
    if design['ported_fb_hz'] is not None:
        floor = subsonic_floor_hz(design['ported_fb_hz'])
        if subsonic is None or subsonic < floor:
            state = 'is missing' if subsonic is None else f'is {subsonic:g} Hz'
            add('fail', 'PORTED_SUBSONIC_FAIL', f"subsonic_hz {state}; a port tuned to {design['ported_fb_hz']:g} Hz "
                f'needs at least {floor:g} Hz.')
    if subsonic is not None and subsonic >= design['crossover_hz']:
        add('fail', 'SUBSONIC_ABOVE_CROSSOVER_FAIL', f"subsonic_hz {subsonic:g} is not below the crossover at "
            f"{design['crossover_hz']:g} Hz, so the sub has no pass band.")
    status = cancellation_status(blending['summation_loss_db'])
    if status != 'pass':
        add(status, f'POLARITY_CANCELLATION_{status.upper()}',
            f"Mains and sub lose {blending['summation_loss_db']:.1f} dB against an in-phase sum at "
            f"{blending['summation_loss_hz']:.1f} Hz. Check the polarity, the delay and the slopes.")
    if design['crossover_hz'] > LOCALIZATION_HZ:
        add('warn', 'HIGH_CROSSOVER_LOCALIZATION_WARN', f"A crossover at {design['crossover_hz']:g} Hz is above "
            f'{LOCALIZATION_HZ:g} Hz, where a single sub can often be located by ear.')
    return found


def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _judge(design):
    headroom, blending = _headroom(design), blend(design)
    findings = _findings(design, headroom, blending)
    severities = {item['severity'] for item in findings}
    verdict = 'fail' if 'fail' in severities else 'warn' if severities else 'pass'
    return verdict, headroom, blending, findings


def analyze_design(design):
    """The report of one design, given as a dict of some of the fields in DEFAULTS. Raises BassError."""
    design = normalize_design(design)
    verdict, headroom, blending, findings = _judge(design)
    linear = headroom.pop('peak_after_trim_linear')
    report = {'schema_version': SCHEMA_VERSION, 'applied': False, 'verdict': verdict, 'ok': verdict != 'fail',
              'design': design, 'headroom': _rounded(headroom), 'blend': _rounded(blending), 'findings': findings,
              'safety_note': SAFETY_NOTE}
    report['headroom']['peak_after_trim_linear'] = linear
    return report


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(slope, kind, freq):
    family, order, _ = SLOPES[slope]
    return {'type': 'BiquadCombo', 'parameters': {'type': family + kind, 'freq': freq, 'order': order}}


def _outputs(design):
    """(label, role, main index or sub index) of every output."""
    layout = TOPOLOGIES[design['topology']]
    ways = ('woofer', 'tweeter') if design['biamp'] else ('main',)
    outputs = [(f'{label}_{way}' if design['biamp'] else label, way, index)
               for way in ways for index, (label, _) in enumerate(layout['mains'])]
    return outputs + [(label, 'sub', index) for index, label in enumerate(layout['subs'])]


def _assemble(design, headroom):
    layout = TOPOLOGIES[design['topology']]
    capture = dict((index, channel) for index, (_, channel) in enumerate(layout['mains']))
    inputs = max(capture.values()) + 1
    if design['lfe']:
        inputs = max(inputs, layout['lfe_capture'] + 1)
    inverted = design['sub_polarity'] == 'inverted'
    outputs = _outputs(design)
    mapping = []
    for dest, (_, role, index) in enumerate(outputs):
        if role == 'sub':
            # Emitted gains are rounded toward more cut, also the ones that were given.
            sources = [{'channel': channel, 'gain': _cut_floor(headroom['applied_trim_db']), 'inverted': inverted}
                       for channel in layout['buses'][index]]
            if design['lfe']:
                sources.append({'channel': layout['lfe_capture'], 'gain': _cut_floor(headroom['applied_lfe_gain_db']),
                                'inverted': inverted})
        else:
            sources = [{'channel': capture[index], 'gain': 0.0, 'inverted': False}]
        mapping.append({'dest': dest, 'sources': sources})

    xo, slope = design['crossover_hz'], design['slope']
    filters = {'main_highpass': _combo(slope, 'Highpass', xo), 'sub_lowpass': _combo(slope, 'Lowpass', xo)}
    chains = {'main': ['main_highpass'], 'sub': []}
    if design['biamp']:
        filters['woofer_lowpass'] = _combo('LR4', 'Lowpass', design['tweeter_hpf_hz'])
        filters['tweeter_highpass'] = _combo('LR4', 'Highpass', design['tweeter_hpf_hz'])
        chains = {'woofer': ['main_highpass', 'woofer_lowpass'], 'tweeter': ['tweeter_highpass'], 'sub': []}
    if design['subsonic_hz'] is not None:
        filters['sub_subsonic'] = _combo('BW4', 'Highpass', design['subsonic_hz'])
        chains['sub'].append('sub_subsonic')
    chains['sub'].append('sub_lowpass')
    for number, item in enumerate(design['sub_eq'], 1):
        filters[f'sub_eq_{number}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
        chains['sub'].append(f'sub_eq_{number}')
    if design['sub_delay_ms'] > 0:
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': design['sub_delay_ms'], 'unit': 'ms'}}
        chains['sub'].append('sub_delay')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': design['limiter_dbfs'], 'soft_clip': False}}

    pipeline = [{'type': 'Mixer', 'name': 'bass_management'}]
    for role, names in chains.items():
        channels = [dest for dest, output in enumerate(outputs) if output[1] == role]
        pipeline.append({'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']})
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                    'capture': {**device, 'channels': inputs, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': filters,
        'mixers': {'bass_management': {'channels': {'in': inputs, 'out': len(outputs)},
                                       'labels': [label for label, _, _ in outputs], 'mapping': mapping}},
        'pipeline': pipeline,
    }


def check_emitted(config, design):
    """The safety bounds again, on the configuration itself. Returns a list of what is wrong."""
    wrong = []

    def within(value, low, high):
        return not isinstance(value, bool) and isinstance(value, (int, float)) and low <= value <= high

    design = normalize_design(design)
    outputs = _outputs(design)
    for row in config['mixers']['bass_management']['mapping']:
        total = 0.0
        for source in row['sources']:
            if not within(source['gain'], -200.0, MAX_GAIN_DB):
                wrong.append(f"mixer output {row['dest']}: a gain is not 0 dB or less")
            else:
                total += _linear(source['gain'])
        if total > 1.0:
            wrong.append(f"mixer output {row['dest']}: the inputs can add up to more than 0 dBFS")
    filters = config['filters']
    for name, item in filters.items():
        values = item['parameters']
        if item['type'] == 'Limiter' and not within(values['clip_limit'], *LIMITER_DBFS):
            wrong.append(f'{name}: the limiter is out of range')
        elif item['type'] == 'Delay' and not within(values['delay'], *SUB_DELAY_MS):
            wrong.append(f'{name}: the delay is out of range')
        elif item['type'] == 'Biquad':
            if not within(values['gain'], -200.0, MAX_GAIN_DB):
                wrong.append(f'{name}: the gain is not 0 dB or less')
            if values['type'] != 'Peaking' and not within(values['q'], 0.0, MAX_SHELF_Q):
                wrong.append(f'{name}: the shelf Q is out of range')
        elif item['type'] == 'BiquadCombo' and not within(values['freq'], 1.0, 20000.0):
            wrong.append(f'{name}: the frequency is out of range')
    chains = {channel: step['names'] for step in config['pipeline'][1:] for channel in step['channels']}
    for channel, (label, role, _) in enumerate(outputs):
        names = chains.get(channel, [])
        if not names or filters.get(names[-1], {}).get('type') != 'Limiter':
            wrong.append(f'{label}: the last filter is not a limiter')
        corners = {name: filters[name]['parameters']['freq'] for name in names
                   if filters[name]['type'] == 'BiquadCombo' and filters[name]['parameters']['type'].endswith('Highpass')}
        if role == 'tweeter' and not within(corners.get('tweeter_highpass'), MIN_TWEETER_HPF_HZ, 20000.0):
            wrong.append(f'{label}: the tweeter has no high-pass at {MIN_TWEETER_HPF_HZ:g} Hz or above')
        if role == 'sub' and design['ported_fb_hz'] is not None \
                and not within(corners.get('sub_subsonic'), subsonic_floor_hz(design['ported_fb_hz']), 200.0):
            wrong.append(f'{label}: the ported sub has no sufficient subsonic high-pass')
    return wrong


def lint_emitted(config, design):
    """The dsp_linter report of an emitted configuration, told which outputs need which protection."""
    design = normalize_design(design)
    outputs = _outputs(design)
    tweeters = [index for index, output in enumerate(outputs) if output[1] == 'tweeter']
    fb = design['ported_fb_hz']
    return lint_dsp_config(
        config, speaker_mode='biamp' if design['biamp'] else None, tweeter_channels=tweeters or None,
        ported_sub_channels=None if fb is None else [i for i, output in enumerate(outputs) if output[1] == 'sub'],
        port_tuning_hz=fb)


def build_config(design):
    """The CamillaDSP configuration of a design that does not fail. Raises BassError for one that does."""
    design = normalize_design(design)
    verdict, headroom, _, findings = _judge(design)
    if verdict == 'fail':
        codes = ', '.join(dict.fromkeys(item['code'] for item in findings if item['severity'] == 'fail'))
        raise BassError(f'no configuration for a failing design: {codes}', 'unsafe_design')
    config = _assemble(design, headroom)
    wrong = check_emitted(config, design)
    report = lint_emitted(config, design)
    wrong += report['violations'] + report['warnings']
    if wrong:
        raise BassError(f"the configuration did not pass its own checks: {'; '.join(wrong[:4])}", 'unsafe_design')
    return config


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):        # exact, and never 1e-05, which some YAML readers take for a text
        text = format(decimal.Decimal(repr(value)), 'f')
        return text if '.' in text else text + '.0'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    return '[' + ', '.join(map(_scalar, value)) + ']'


def _yaml(value, indent=0):
    pad = ' ' * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) or isinstance(item, list) and item and isinstance(item[0], dict):
                lines += [f'{pad}{key}:', *_yaml(item, indent + 2)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            first, *rest = _yaml(item, indent + 2)
            lines += [f'{pad}- {first.lstrip()}', *rest]
    return lines


def config_yaml(design):
    """The configuration of ``build_config`` as YAML text, with what has to be known before it is used."""
    normal = normalize_design(design)
    config = build_config(normal)
    verdict, headroom, _, findings = _judge(normal)
    labels = config['mixers']['bass_management']['labels']
    lines = [f"# Bass management: {normal['topology']}, {normal['slope']} at {normal['crossover_hz']:g} Hz, "
             f'verdict {verdict}',
             *(f"# {item['severity']} {item['code']}: {item['message']}" for item in findings),
             '# Outputs: ' + ', '.join(f'{index} {label}' for index, label in enumerate(labels)),
             f"# Sub inputs are cut to {headroom['applied_trim_db']:.4f} dB. Cut-only: keep every gain at 0 dB or less.",
             '# Replace both device names, check the channel order, and start with the amplifiers turned down.']
    if normal['ported_fb_hz'] is None and normal['subsonic_hz'] is None:
        lines.append('# No subsonic high-pass: for a SEALED sub only.')
    return '\n'.join([*lines, '---', *_yaml(config)])


# ---- command line --------------------------------------------------------------------------------
def thresholds():
    """The safety bounds and the judgement thresholds."""
    return {
        'max_gain_db': MAX_GAIN_DB, 'max_shelf_q': MAX_SHELF_Q, 'limiter_dbfs': list(LIMITER_DBFS),
        'max_sweep_dbfs': MAX_SWEEP_DBFS, 'max_identify_dbfs': MAX_IDENTIFY_DBFS,
        'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'min_subsonic_hz': MIN_SUBSONIC_HZ,
        'subsonic_share_of_fb': SUBSONIC_SHARE_OF_FB, 'sub_delay_ms': list(SUB_DELAY_MS),
        'max_play_min': MAX_PLAY_MIN, 'summation_loss_warn_db': LOSS_WARN_DB,
        'summation_loss_fail_db': LOSS_FAIL_DB, 'localization_warn_above_hz': LOCALIZATION_HZ,
    }


def _report_text(name, report):
    design, headroom, blending = report['design'], report['headroom'], report['blend']
    lfe = f", LFE +{design['lfe_offset_db']:g} dB" if design['lfe'] else ''
    lines = [f"Bass management: {name}: {report['verdict'].upper()}",
             f"  Layout             {design['topology']}{lfe}, {design['slope']} at {design['crossover_hz']:g} Hz, "
             f"sub {design['sub_polarity']}, delay {design['sub_delay_ms']:g} ms",
             f"  Full-scale sum     {headroom['correlated_gain_db']:+.2f} dB correlated (peak), "
             f"{headroom['uncorrelated_gain_db']:+.2f} dB uncorrelated (power)",
             f"  Sub bus gain       mains {headroom['applied_trim_db']:.4f} dB"
             + (f", LFE {headroom['applied_lfe_gain_db']:.4f} dB" if design['lfe'] else '')
             + f", peak {headroom['peak_after_trim_dbfs']:+.4f} dBFS",
             f"  Crossover blend    ripple {blending['ripple_db']:.2f} dB from {blending['band_hz'][0]:g} to "
             f"{blending['band_hz'][1]:g} Hz, summation loss {blending['summation_loss_db']:.2f} dB, "
             f"{blending['sum_at_crossover_db']:+.2f} dB at the crossover"]
    lines += [f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings']]
    return '\n'.join(lines)


def _compare_text(reports):
    lines = [f"{'design':<22} {'verdict':<7} {'sub trim':>9} {'peak dBFS':>9} {'ripple':>6} {'loss':>6}"]
    for name, report in reports:
        headroom, blending = report['headroom'], report['blend']
        lines.append(f"{name:<22} {report['verdict']:<7} {headroom['applied_trim_db']:>9.4f} "
                     f"{headroom['peak_after_trim_dbfs']:>+9.2f} {blending['ripple_db']:>6.2f} "
                     f"{blending['summation_loss_db']:>6.2f}")
    return '\n'.join(lines)


def _emit(text, stream):
    """Print to stdout or stderr. A closed one keeps the exit status and gives no traceback."""
    if stream is None:          # the descriptor was already closed; print() would fall back to stdout
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:     # such as "| head", or "2>&1 | true"
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, stream.fileno())   # what is still buffered goes there when Python exits
        finally:
            os.close(devnull)


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", sys.stderr)
        self.exit(2)

    def print_help(self, file=None):
        _emit(self.format_help().rstrip('\n'), sys.stdout)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.bass_management_lfe_engine', allow_abbrev=False,
                     description='Subwoofer bass management: summing headroom, LFE offset and crossover blend. '
                                 'Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, parser_class=_Parser)
    for command, text in (('analyze', 'judge one design, or every preset'), ('compare', 'designs side by side'),
                          ('dsp-config', 'print CamillaDSP YAML for a design that does not fail'),
                          ('presets', 'list the presets'), ('thresholds', 'list the bounds')):
        sub = commands.add_parser(command, help=text, description=text, allow_abbrev=False)
        sub.add_argument('--json', action='store_true', help='print JSON')
        if command in ('analyze', 'compare', 'dsp-config'):
            sub.add_argument('--preset', action='append', metavar='NAME',
                             help=f"{', '.join(PRESETS)}" + ('; repeatable' if command == 'compare' else ''))
            sub.add_argument('--input', metavar='FILE', help='JSON object of design fields; over those of --preset')
        if command in ('analyze', 'compare'):
            sub.add_argument('--all', action='store_true', help='every preset')
    return parser


def _designs(options):
    """[(name, design)] that the options ask for."""
    names, path, every = options.preset or [], options.input, getattr(options, 'all', False)
    if every:
        if names or path is not None:
            raise BassError('--all cannot be combined with --preset or --input')
        return [(name, preset_design(name)) for name in PRESETS]
    if options.command == 'compare':
        designs = [(name, preset_design(name)) for name in names]
        if path is not None:
            designs.append(('input', load_design(path)))
        if len(designs) < 2:
            raise BassError('compare needs two or more designs: --preset, --input or --all')
        return designs
    if len(names) > 1:
        raise BassError('--preset can be given once here')
    if not names and path is None:
        raise BassError('give --preset or --input')
    design = preset_design(names[0]) if names else {}
    if path is not None:
        design.update(load_design(path))
    return [(names[0] if path is None else 'input', design)]


def _run(options):
    """(text for stdout, exit status)."""
    if options.command == 'presets':
        if options.json:
            return _json({name: {'description': text, 'design': values} for name, (text, values) in PRESETS.items()}), 0
        return '\n'.join(['Presets:', *(f'  {name:<22} {text}' for name, (text, _) in PRESETS.items())]), 0
    if options.command == 'thresholds':
        if options.json:
            return _json(thresholds()), 0
        return '\n'.join(['Thresholds:', *(f'  {name:<27} {json.dumps(value)}'
                                           for name, value in thresholds().items())]), 0
    designs = _designs(options)
    if options.command == 'dsp-config':
        design = designs[0][1]
        report = analyze_design(design)
        if not report['ok']:
            if options.json:
                return _json({'verdict': 'fail', 'config': None, 'findings': report['findings']}), 1
            for item in report['findings']:
                label = 'refused' if item['severity'] == 'fail' else 'warning'
                _emit(f"{label}: {item['code']}: {item['message']}", sys.stderr)
            return '', 1
        if options.json:
            return _json({'verdict': report['verdict'], 'config': build_config(design),
                          'findings': report['findings']}), 0
        return config_yaml(design), 0
    reports = [(name, analyze_design(design)) for name, design in designs]
    status = 0 if all(report['ok'] for _, report in reports) else 1
    if options.json:
        if options.command == 'analyze' and not options.all:
            return _json(reports[0][1]), status
        keyed = {}
        for name, report in reports:        # a preset asked for twice is kept twice, as name#2
            key, number = name, 1
            while key in keyed:
                number += 1
                key = f'{name}#{number}'
            keyed[key] = report
        return _json(keyed), status
    if options.command == 'compare':
        return _compare_text(reports), status
    return '\n\n'.join(_report_text(name, report) for name, report in reports) + f'\n{SAFETY_NOTE}', status


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail, 2 invalid values or wrong arguments."""
    options = _parser().parse_args(argv)
    try:
        text, status = _run(options)
    except BassError as error:
        if options.json:
            _emit(_json({'code': error.code, 'message': error.message}), sys.stdout)
        else:
            _emit(f'error: {error.message}', sys.stderr)
        return 2
    if text:
        _emit(text, sys.stdout)
    return status


if __name__ == '__main__':
    sys.exit(main())
