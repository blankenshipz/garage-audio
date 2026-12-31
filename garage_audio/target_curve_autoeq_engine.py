"""Target-curve Auto-EQ: a cut-only parametric biquad planner that never touches a phase null (stdlib only).

``analyze`` takes one measured room response and a named target curve, and plans up to 12 peaking filters that lower
the peaks. It never boosts: a deep dip is a cancellation, and more power does not fill it.

Target curves T(f) in dB, with oct(a, b) = log2(b / a) and s(u) = 3 u^2 - 2 u^3, u clamped to 0..1 (a smooth step):

    flat_reference           0
    harman_garage_warm       -0.8 oct(50, f) from 50 Hz to 16 kHz; 0 below, level above (-6.66 dB)
    bk_gentle_tilt           -0.4 oct(200, f) from 200 Hz to 16 kHz; 0 below, level above (-2.53 dB)
    workshop_speech_clear    -6 s(ln(150 / f) / ln(150 / 40)) - 3 s(ln(f / 6000) / ln(16000 / 6000))
                             so 0 from 150 Hz to 6 kHz, -6 dB at and below 40 Hz, -3 dB at and above 16 kHz

They are the target shapes of this module, named after well-known house curves; they are not copies of published data.

Cut-only anchor, with P25 the 25th percentile (linear interpolation) over the points from 200 to 4000 Hz:

    offset = P25(measured - T)        T_anchored(f) = T(f) + offset        excess(f) = measured(f) - T_anchored(f)

A low percentile puts the target near the bottom of the response, so cuts alone can reach it. A positive excess is a
peak. A point with an excess below -4.0 dB is a phase null: it is reported, left out of the error, and never a centre.

Peaking filter: the RBJ Audio EQ Cookbook biquad, which CamillaDSP uses. With A = 10^(gain / 40),
w0 = 2 pi f0 / fs and alpha = sin(w0) / (2 Q), its exact digital magnitude at z = e^(j 2 pi f / fs) is

    |H| = |(1 + alpha A) - 2 cos(w0) z^-1 + (1 - alpha A) z^-2| / |(1 + alpha / A) - 2 cos(w0) z^-1 + (1 - alpha / A) z^-2|

The planner takes the highest remaining peak of at least 1.0 dB, estimates Q from its half-height width, tries nearby
centres, Qs and gains, and keeps the filter with the lowest cost over the points that are not nulls:

    cost = sum(max(residual, 0)^2) + sum(new_overcut^2)

``new_overcut`` is how far the filters push a point below the target, or further below it if it was there already. It
keeps a wide filter from digging a hole next to a peak. The planner stops when no peak is left, when ``max_bands`` is
reached, or when no candidate improves both the cost and the peak-band error.

``max_cut_db`` limits each filter, not the sum of overlapping ones. RMSE is over the given points, so a log-spaced
sweep weighs every octave alike. The subsonic high-pass is protection and is not part of the predicted error.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import dataclasses
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, NAME
from .target_curves import TargetCurveError, peaking_response_db, read_json_file

SCHEMA_VERSION = 1
TARGET_CURVES = {
    'flat_reference': 'flat, 0 dB everywhere',
    'harman_garage_warm': '-0.8 dB per octave from 50 Hz to 16 kHz',
    'bk_gentle_tilt': '-0.4 dB per octave from 200 Hz to 16 kHz',
    'workshop_speech_clear': '-6 dB at 40 Hz rising to 0 at 150 Hz, and -3 dB at 16 kHz',
}

# ---- hard safety limits; no option relaxes them
POINTS = (16, 500)
SPAN_HZ = (40.0, 8000.0)                    # the measurement must reach both
BAND_COUNT = (1, 12)
LOWEST_MAX_CUT_DB = -24.0                   # max_cut_db: from here to below 0
MIN_Q, MAX_Q = 0.5, 12.0
SAMPLE_RATES_HZ = (44100, 48000, 96000)
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE = 18.0, 0.75
ENCLOSURES = ('sealed', 'ported')

# ---- recommended ranges; outside of them there is a warning
NOMINAL = {'max_cut_db': (-18.0, -1.0), 'min_q': (0.7, 2.0), 'max_q': (2.0, 10.0)}

# ---- input limits, defaults and search
LEVEL_DB = (-200.0, 200.0)
LOWEST_FREQ_HZ = 1.0
FB_HZ, SUBSONIC_HZ = (10.0, 200.0), (10.0, 200.0)
MAX_INPUT_BYTES = 256 * 1024
DEFAULT_MAX_BANDS, DEFAULT_MAX_CUT_DB, DEFAULT_MIN_Q, DEFAULT_MAX_Q = 8, -12.0, 0.7, 8.0
DEFAULT_SAMPLE_RATE_HZ, DEFAULT_LIMITER_DB = 48000, -1.0
ANCHOR_HZ, ANCHOR_PERCENTILE, MIN_ANCHOR_POINTS = (200.0, 4000.0), 25.0, 3
NULL_DB = -4.0
MIN_PEAK_DB = 1.0
SMALLEST_CUT_DB = -0.5
FLATTENED_DB = 0.5
CENTER_HZ, MAX_CENTER_SHARE = (20.0, 20000.0), 0.45     # filter centres, and the highest share of the sample rate
Q_FACTORS = (0.5, 0.7, 0.85, 1.0, 1.2, 1.5, 2.0)
GAIN_SHARES = (1.0, 0.9, 0.75, 0.55, 0.35)
TOLERANCE = 1e-9

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
_REQUIRED = ('freqs_hz', 'measured_spl_db', 'target_curve')
_FIELDS = (*_REQUIRED, 'name', 'max_bands', 'max_cut_db', 'min_q', 'max_q', 'sample_rate_hz', 'limiter_db',
           'enclosure_type', 'fb_hz', 'subsonic_hpf_hz', 'allow_positive_boost', 'allow_fill_nulls')


class AutoEqError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(AutoEqError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Band:
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class Request:
    """A checked request."""
    name: str
    freqs_hz: tuple
    measured_spl_db: tuple
    target_curve: str
    max_bands: int
    max_cut_db: float
    min_q: float
    max_q: float
    sample_rate_hz: int
    limiter_db: float
    enclosure_type: object
    fb_hz: object
    subsonic_hpf_hz: float                  # of the emitted high-pass, given or derived


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits=None, error=AutoEqError):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise AutoEqError(f'{field}: must be a finite number')
    if limits and not limits[0] <= value <= limits[1]:
        raise error(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AutoEqError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _numbers(value, field, limits):
    if not isinstance(value, (list, tuple)) or not POINTS[0] <= len(value) <= POINTS[1]:
        raise AutoEqError(f'{field}: must be a list of {POINTS[0]} to {POINTS[1]} numbers')
    return tuple(_number(item, f'{field}[{index}]', limits) for index, item in enumerate(value))


def _refuse_flag(value, field, reason):
    flag = value.get(field, False)
    if flag is True:
        raise UnsafeRequestError(f'{field}: {reason}')
    if flag is not False:
        raise AutoEqError(f'{field}: must be false')


def required_subsonic_hz(fb_hz):
    """The lowest subsonic high-pass for a port tuned to ``fb_hz``: max(18, 0.75 fb)."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE * fb_hz)


def _parse_enclosure(value):
    """(enclosure type or None, port tuning or None, corner of the high-pass)."""
    kind, tuning, corner = value.get('enclosure_type'), value.get('fb_hz'), value.get('subsonic_hpf_hz')
    if kind is not None:
        _choice(kind, 'enclosure_type', ENCLOSURES)
    if tuning is not None:
        tuning = _number(tuning, 'fb_hz', FB_HZ)
    if corner is not None:
        corner = _number(corner, 'subsonic_hpf_hz', SUBSONIC_HZ, UnsafeRequestError)
    if kind != 'ported':
        if tuning is not None:
            raise AutoEqError('fb_hz: is only for enclosure_type ported')
        return kind, None, SUBSONIC_FLOOR_HZ if corner is None else corner
    if tuning is None:
        raise UnsafeRequestError('fb_hz: is required for a ported enclosure; without it no safe high-pass is known')
    floor = required_subsonic_hz(tuning)
    if corner is not None and corner < floor:
        raise UnsafeRequestError(f'subsonic_hpf_hz: {corner:g} Hz is too low for a port tuned to {tuning:g} Hz; at '
                                 f'least {floor:g} Hz is needed. Below its tuning a ported driver is not held back.')
    return kind, tuning, floor if corner is None else corner


def parse_request(value):
    """The checked ``Request`` of a dict or of the name of a preset. Anything unsafe or unusable raises."""
    if isinstance(value, str):
        value = preset_request(value)
    if not isinstance(value, dict):
        raise AutoEqError('request: must be an object')
    if any(key not in _FIELDS for key in value):
        raise AutoEqError(f"request: has an unknown field; allowed: {', '.join(_FIELDS)}", 'unknown_field')
    _refuse_flag(value, 'allow_positive_boost', 'boosting is never allowed. It uses up headroom and excursion; lower '
                                                'the peaks instead.')
    _refuse_flag(value, 'allow_fill_nulls', 'a null is a cancellation. A boost raises the direct sound and its '
                                            'reflection alike, so it does not fill. Move the speaker or microphone.')
    for key in _REQUIRED:
        if key not in value:
            raise AutoEqError(f'{key}: is missing', 'missing_field')
    name = value.get('name', 'request')
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise AutoEqError('name: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    rate = value.get('sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ)
    if type(rate) is not int or rate not in SAMPLE_RATES_HZ:
        raise AutoEqError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")

    freqs = _numbers(value['freqs_hz'], 'freqs_hz', None)
    levels = _numbers(value['measured_spl_db'], 'measured_spl_db', LEVEL_DB)
    if len(freqs) != len(levels):
        raise AutoEqError(f'measured_spl_db: has {len(levels)} values for {len(freqs)} frequencies')
    if any(high <= low for low, high in zip(freqs, freqs[1:])):
        raise AutoEqError('freqs_hz: must rise from each value to the next')
    if freqs[0] < LOWEST_FREQ_HZ or freqs[-1] >= rate / 2:
        raise AutoEqError(f'freqs_hz: must be from {LOWEST_FREQ_HZ:g} Hz to below half the sample rate, {rate / 2:g} Hz')
    if freqs[0] > SPAN_HZ[0] or freqs[-1] < SPAN_HZ[1]:
        raise AutoEqError(f'freqs_hz: must cover {SPAN_HZ[0]:g} to {SPAN_HZ[1]:g} Hz')
    if sum(ANCHOR_HZ[0] <= freq <= ANCHOR_HZ[1] for freq in freqs) < MIN_ANCHOR_POINTS:
        raise AutoEqError(f'freqs_hz: at least {MIN_ANCHOR_POINTS} points from {ANCHOR_HZ[0]:g} to {ANCHOR_HZ[1]:g} Hz '
                          'are needed to anchor the target')

    curve = _choice(value['target_curve'], 'target_curve', TARGET_CURVES)
    count = value.get('max_bands', DEFAULT_MAX_BANDS)
    if type(count) is not int or not BAND_COUNT[0] <= count <= BAND_COUNT[1]:
        raise UnsafeRequestError(f'max_bands: must be a whole number from {BAND_COUNT[0]} to {BAND_COUNT[1]}')
    cut = _number(value.get('max_cut_db', DEFAULT_MAX_CUT_DB), 'max_cut_db')
    if not LOWEST_MAX_CUT_DB <= cut < 0:
        raise UnsafeRequestError(f'max_cut_db: must be from {LOWEST_MAX_CUT_DB:g} to below 0')
    low_q = _number(value.get('min_q', DEFAULT_MIN_Q), 'min_q', (MIN_Q, MAX_Q), UnsafeRequestError)
    high_q = _number(value.get('max_q', DEFAULT_MAX_Q), 'max_q', (MIN_Q, MAX_Q), UnsafeRequestError)
    if low_q > high_q:
        raise AutoEqError('min_q: must not be above max_q')
    limiter = _number(value.get('limiter_db', DEFAULT_LIMITER_DB), 'limiter_db', LIMITER_DBFS, UnsafeRequestError)
    return Request(name, freqs, levels, curve, count, cut, low_q, high_q, rate, limiter, *_parse_enclosure(value))


def load_request_file(path):
    """The dict in a regular JSON file, for ``analyze``."""
    try:
        value = read_json_file(path, 'input', MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise AutoEqError(str(error), error.code) from None
    if not isinstance(value, dict):         # a text would be taken for the name of a preset
        raise AutoEqError('input: must be a JSON object')
    return value


# ---- target and anchor ---------------------------------------------------------------------------
def _smoothstep(value):
    value = min(max(value, 0.0), 1.0)
    return value * value * (3 - 2 * value)


def _tilt(freq, slope, start):
    return slope * math.log2(min(max(freq, start), 16000.0) / start)


def target_db(curve, freq_hz):
    """T(f) of a named curve in dB, before the anchor."""
    _choice(curve, 'target_curve', TARGET_CURVES)
    if curve == 'harman_garage_warm':
        return _tilt(freq_hz, -0.8, 50.0) + 0.0
    if curve == 'bk_gentle_tilt':
        return _tilt(freq_hz, -0.4, 200.0) + 0.0
    if curve == 'workshop_speech_clear':
        return (0.0 - 6.0 * _smoothstep(math.log(150 / freq_hz) / math.log(150 / 40))
                - 3.0 * _smoothstep(math.log(freq_hz / 6000) / math.log(16000 / 6000)))
    return 0.0


def percentile(values, share):
    """The percentile ``share`` (0 to 100), with linear interpolation between the sorted values."""
    ordered = sorted(values)
    place = (len(ordered) - 1) * share / 100
    low = math.floor(place)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (place - low) * (ordered[high] - ordered[low])


def anchor_offset_db(freqs, measured, curve):
    """P25 of measured - T over 200 to 4000 Hz."""
    return percentile([level - target_db(curve, freq) for freq, level in zip(freqs, measured)
                       if ANCHOR_HZ[0] <= freq <= ANCHOR_HZ[1]], ANCHOR_PERCENTILE)


def find_nulls(freqs, excess):
    """Each contiguous run of points with an excess below -4 dB, by its deepest point."""
    found, run = [], []
    for index in range(len(freqs) + 1):
        if index < len(freqs) and excess[index] < NULL_DB:
            run.append(index)
        elif run:
            deepest = min(run, key=excess.__getitem__)
            found.append({'freq_hz': freqs[deepest], 'depth_db': excess[deepest],
                          'low_hz': freqs[run[0]], 'high_hz': freqs[run[-1]]})
            run = []
    return found


# ---- planner -------------------------------------------------------------------------------------
def bands_response_db(bands, freqs, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The exact digital response of all bands together."""
    total = [0.0] * len(freqs)
    for band in bands:
        change = peaking_response_db(freqs, band.freq_hz, band.gain_db, band.q, sample_rate_hz)
        total = [old + new for old, new in zip(total, change)]
    return total


def peak_band_rmse_db(residual, used):
    """RMS of max(residual, 0) over the indexes in ``used``."""
    return math.sqrt(math.fsum(max(residual[i], 0.0) ** 2 for i in used) / len(used)) if used else 0.0


def _cost(excess, residual, used):
    total = 0.0
    for i in used:
        over = residual[i] if residual[i] > 0 else min(excess[i], 0.0) - residual[i]
        total += over * over
    return total


def _half_height(freqs, residual, peak, nulls):
    """(low, high) frequency where the peak has fallen to half its height, interpolated over log frequency."""
    half, edges = residual[peak] / 2, []
    for step in (-1, 1):
        index = peak
        while 0 <= index + step < len(freqs) and residual[index + step] > half and index + step not in nulls:
            index += step
        after = index + step
        if 0 <= after < len(freqs) and residual[after] <= half:
            share = (residual[index] - half) / (residual[index] - residual[after])
            edges.append(freqs[index] * (freqs[after] / freqs[index]) ** share)
        else:
            edges.append(freqs[index])
    return edges


def _clamp(value, low, high):
    return min(max(value, low), high)


def _candidates(request, residual, peak, nulls):
    freqs = request.freqs_hz
    low, high = _half_height(freqs, residual, peak, nulls)
    middle, top = math.sqrt(low * high), min(CENTER_HZ[1], MAX_CENTER_SHARE * request.sample_rate_hz)
    centers = {round(_clamp(freq, CENTER_HZ[0], top), 2)
               for freq in (freqs[peak], middle, math.sqrt(middle * freqs[peak]))}
    # a centre never goes into a null, not even the middle of a lopsided peak next to one
    centers = [freq for freq in sorted(centers)
               if min(range(len(freqs)), key=lambda i: abs(math.log(freqs[i] / freq))) not in nulls]
    guess = middle / (high - low) if high > low else request.max_q
    qs = sorted({_clamp(round(guess * factor, 2), request.min_q, request.max_q) for factor in Q_FACTORS})
    gains = sorted({_clamp(round(-residual[peak] * share, 1), request.max_cut_db, SMALLEST_CUT_DB)
                    for share in GAIN_SHARES})
    return [Band(freq, q, gain) for freq in centers for q in qs for gain in gains]


def plan_bands(request, excess):
    """Up to ``max_bands`` cuts, in the order in which they were placed."""
    freqs = request.freqs_hz
    nulls = {i for i, value in enumerate(excess) if value < NULL_DB}
    used = [i for i in range(len(freqs)) if i not in nulls]
    residual, bands = list(excess), []
    if request.max_cut_db > SMALLEST_CUT_DB:        # not even the smallest filter is allowed
        return bands
    while len(bands) < request.max_bands:
        peak = max(used, key=residual.__getitem__, default=None)
        if peak is None or residual[peak] < MIN_PEAK_DB:
            break
        best, best_cost = None, _cost(excess, residual, used) - TOLERANCE
        for band in _candidates(request, residual, peak, nulls):
            change = peaking_response_db(freqs, band.freq_hz, band.gain_db, band.q, request.sample_rate_hz)
            after = [old + new for old, new in zip(residual, change)]
            cost = _cost(excess, after, used)
            if cost < best_cost and peak_band_rmse_db(after, used) < peak_band_rmse_db(residual, used):
                best, best_cost, best_after = band, cost, after
        if best is None:
            break
        bands.append(best)
        residual = best_after
    return bands


def count_boosted(bands, excess, change):
    """Filters that boost plus null points that rise. Always 0 for a plan of this module."""
    return (sum(band.gain_db > 0 for band in bands)
            + sum(value < NULL_DB and delta > TOLERANCE for value, delta in zip(excess, change)))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(request, bands):
    """A stereo CamillaDSP configuration as a dict: subsonic high-pass, cuts, and the limiter last on both outputs."""
    table = {'subsonic_hpf': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': request.subsonic_hpf_hz, 'order': 4}}}
    for index, band in enumerate(bands, 1):
        if not band.gain_db <= 0:
            raise UnsafeRequestError(f'band {index}: a filter may only cut')
        table[f'autoeq_cut_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': band.freq_hz, 'q': band.q, 'gain': band.gain_db}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request.limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': request.sample_rate_hz, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def _yaml_text(request, config):
    notes = [f'Cut-only target-curve Auto-EQ: {request.name}, target {request.target_curve}',
             'Outputs: 0 left, 1 right',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost, and never remove the high-pass or the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text, *, fb_hz=None):
    """(lint result, every broken rule) of an emitted text, read back from the text itself.

    ``fb_hz`` is the port tuning; with it both outputs are checked as ported.
    """
    config = parse_emitted_yaml(text)
    ported = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='stereo', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    table = config['filters']
    for name, item in table.items():
        values = item['parameters']
        if item['type'] == 'Biquad' and (values['type'] != 'Peaking' or not values['gain'] <= 0):
            found.append(f'{name}: is not a peaking cut.')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f'{name}: clip_limit is out of range.')
        if item['type'] == 'BiquadCombo' and fb_hz is not None and values['freq'] < required_subsonic_hz(fb_hz):
            found.append(f'{name}: is too low for the port.')
    for step in config['pipeline']:
        kinds = [table[name]['type'] for name in step['names']]
        if kinds[0] != 'BiquadCombo' or kinds.count('Limiter') != 1 or kinds[-1] != 'Limiter':
            found.append('pipeline: the high-pass must be first and the only limiter last.')
        if set(step['names']) != set(table):
            found.append('pipeline: a filter is not used.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _warnings(request, nulls, peak_after):
    found = [f'{field}: {getattr(request, field):g} is outside the recommended {low:g} to {high:g}.'
             for field, (low, high) in NOMINAL.items() if not low <= getattr(request, field) <= high]
    if request.enclosure_type is None:
        found.append(f'enclosure_type: not given, so the {request.subsonic_hpf_hz:g} Hz high-pass is not checked against '
                     'a port. State it for a ported box.')
    if nulls:
        found.append('Nulls are left alone: move the speaker, sub or microphone to change them.')
    if peak_after >= MIN_PEAK_DB:
        found.append(f'A peak of {peak_after:.1f} dB is left; more bands, a deeper cut or another Q range may lower it.')
    return found


def analyze(value):
    """The whole plan of a dict or preset name: anchor, nulls, cuts, metrics, flags and checked YAML."""
    request = parse_request(value)
    freqs, rate = request.freqs_hz, request.sample_rate_hz
    offset = anchor_offset_db(freqs, request.measured_spl_db, request.target_curve)
    target = [target_db(request.target_curve, freq) + offset for freq in freqs]
    excess = [level - goal for level, goal in zip(request.measured_spl_db, target)]
    nulls = find_nulls(freqs, excess)
    used = [i for i, level in enumerate(excess) if level >= NULL_DB]

    bands = plan_bands(request, excess)
    change = bands_response_db(bands, freqs, rate)
    residual = [old + delta for old, delta in zip(excess, change)]
    before, after = peak_band_rmse_db(excess, used), peak_band_rmse_db(residual, used)
    peak_before, peak_after = (max([0.0, *(values[i] for i in used)]) for values in (excess, residual))
    boosted = count_boosted(bands, excess, change)
    if boosted or after > before + TOLERANCE or max(change) > TOLERANCE:    # cannot happen; fail closed
        raise AutoEqError('internal: the filters boost or raise the error', 'internal_error')

    text = _yaml_text(request, build_camilladsp_config(request, bands))
    lint, broken = audit_yaml(text, fb_hz=request.fb_hz)
    if broken:
        raise AutoEqError('emitted configuration refused: ' + ' '.join(map(str, broken)), 'lint_failed')

    flags = [name for name, applies in (
        ('AUTOEQ_PEAKS_FLATTENED', before - after >= FLATTENED_DB),
        ('PHASE_NULLS_SAFELY_IGNORED', bool(nulls) and boosted == 0),
        ('CUT_ONLY_ZERO_BOOST_VERIFIED', all(band.gain_db <= 0 for band in bands)),
        ('SHELF_Q_BOUND_VERIFIED', True),   # audit_yaml lets no shelf through
        ('PORTED_SUBSONIC_HPF_VERIFIED', request.enclosure_type == 'ported'
         and request.subsonic_hpf_hz >= required_subsonic_hz(request.fb_hz))) if applies]
    settings = {key: item for key, item in dataclasses.asdict(request).items()
                if key not in ('name', 'freqs_hz', 'measured_spl_db')}
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'refused': False, 'applied': False, 'live_sound_changed': False,
        'name': request.name, 'settings': settings, 'anchor_offset_db': _rounded(offset),
        'bands': [dataclasses.asdict(band) for band in bands],      # exactly the values of the YAML
        'metrics': _rounded({
            'peak_band_rmse_before_db': before, 'peak_band_rmse_after_db': after,
            'rmse_improvement_db': before - after,
            'max_positive_peak_before_db': peak_before, 'max_positive_peak_after_db': peak_after,
            'nulls_detected_count': len(nulls), 'nulls_boosted_count': boosted}),
        'nulls_skipped_hz': [item['freq_hz'] for item in nulls], 'nulls': _rounded(nulls),
        'flags': flags, 'warnings': _warnings(request, nulls, peak_after),
        'curves': _rounded({'freqs_hz': freqs, 'measured_spl_db': request.measured_spl_db, 'target_db': target,
                            'excess_db': excess, 'eq_db': change,
                            'predicted_spl_db': [old + new for old, new in zip(request.measured_spl_db, change)]}),
        'lint': lint, 'safety_note': SAFETY_NOTE, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
PRESET_GRID_HZ = tuple(round(20 * 2 ** (step / 12), 2) for step in range(120))      # 1/12 octave, 20 Hz to 19.3 kHz


def _room(curve, *bells, base=80.0, **more):
    """A synthetic response along a target, with a 0.4 dB ripple and bells of (center Hz, dB, width in octaves)."""
    return {'freqs_hz': list(PRESET_GRID_HZ), 'target_curve': curve, 'measured_spl_db': [
        round(base + target_db(curve, freq) + 0.4 * math.sin(2 * math.pi * math.log2(freq / 20))
              + sum(gain * math.exp(-0.5 * (math.log2(freq / center) / width) ** 2) for center, gain, width in bells), 2)
        for freq in PRESET_GRID_HZ], **more}


def _boomy(**more):
    return _room('harman_garage_warm', (73, 9, 0.35), (150, 6, 0.15), enclosure_type='sealed', **more)


def _ported(**more):
    return _room('flat_reference', (42, 8, 0.2), (112, 6, 0.15), (69, -14, 0.09), enclosure_type='ported',
                 **{'fb_hz': 32.0, 'subsonic_hpf_hz': 25.0, **more})


# name: (description, builder of the request)
PRESETS = {
    'boomy_concrete_garage_harman_warm': (
        'Concrete garage: a broad boom from 60 to 90 Hz and a peak near 150 Hz', _boomy),
    'bright_metal_shop_bk_tilt': (
        'Metal shop: hard peaks near 2.5, 5 and 9 kHz', lambda: _room(
            'bk_gentle_tilt', (2500, 5, 0.25), (5000, 7, 0.2), (9000, 5, 0.25), enclosure_type='sealed')),
    'workbench_podcast_speech_clear': (
        'Workbench: boxy and nasal peaks in the speech band', lambda: _room(
            'workshop_speech_clear', (220, 6, 0.25), (800, 5, 0.2), (3000, 5, 0.25), enclosure_type='sealed')),
    'ported_sub_modal_peaks_and_null_flat': (
        'Ported sub: modal peaks near 42 and 112 Hz around a deep null near 69 Hz', _ported),
    'unsafe_positive_boost_eq': ('REFUSED: asks for boosts', lambda: _boomy(allow_positive_boost=True)),
    'unsafe_fill_phase_nulls': ('REFUSED: asks to fill a null', lambda: _ported(allow_fill_nulls=True)),
    'unsafe_ported_subsonic_too_low': (
        'REFUSED: a 15 Hz high-pass for a port tuned to 32 Hz', lambda: _ported(subsonic_hpf_hz=15.0)),
}


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise AutoEqError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]()}


def list_presets():
    """Every preset with its target curve and whether it is refused."""
    result = []
    for name, (description, _) in PRESETS.items():
        value = preset_request(name)
        try:
            parse_request(value)
            refused = False
        except AutoEqError:
            refused = True
        result.append({'name': name, 'target_curve': value['target_curve'], 'refused': refused,
                       'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    found, settings = report['metrics'], report['settings']
    lines = [f"{report['name']}: target {settings['target_curve']}, anchored at {report['anchor_offset_db']:.2f} dB",
             '  Cuts:' if report['bands'] else '  Cuts: none']
    lines += [f"  {item['freq_hz']:>9g} Hz  Q {item['q']:<5g} {item['gain_db']:>+6.1f} dB" for item in report['bands']]
    lines += [f"  Peak-band RMSE  {found['peak_band_rmse_before_db']:.2f} -> {found['peak_band_rmse_after_db']:.2f} dB "
              f"({found['rmse_improvement_db']:.2f} dB better)",
              f"  Highest peak    {found['max_positive_peak_before_db']:.2f} -> "
              f"{found['max_positive_peak_after_db']:.2f} dB",
              f"  Nulls           {found['nulls_detected_count']} detected, {found['nulls_boosted_count']} boosted"]
    lines += [f"    {item['freq_hz']:g} Hz, {item['depth_db']:.1f} dB: skipped" for item in report['nulls']]
    lines += [f"  High-pass {settings['subsonic_hpf_hz']:g} Hz, limiter {settings['limiter_db']:g} dBFS",
              f"  Flags: {', '.join(report['flags'])}",
              *(f'  WARN: {text}' for text in report['warnings']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.target_curve_autoeq_engine', allow_abbrev=False,
        description='Cut-only parametric EQ towards a target curve, which leaves phase nulls alone. Read-only.',
        epilog='Exit status: 0 planned, 2 unsafe or unusable input.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--input', metavar='PATH', help=f'JSON file, at most {MAX_INPUT_BYTES // 1024} KB')
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<37} {item['description']}" for item in found))
        return 0
    try:
        report = analyze(options.preset if options.preset is not None else load_request_file(options.input))
    except AutoEqError as error:
        if options.json:
            print(json.dumps({'ok': False, 'refused': True,
                              'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished plan, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
