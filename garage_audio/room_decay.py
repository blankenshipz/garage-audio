"""Room decay (EDT, T20, T30, RT60), clarity (C50, C80, D50) and which acoustic treatment helps (stdlib only).

A decay profile comes from an impulse response, from RT60 values per octave band, or, as a rough estimate, from
the dimensions and surfaces of a room. ``recommend_treatments`` says what to change in the room and
``compare_decay_profiles`` what a change did. Nothing here plays sound, reads a device or applies a filter.

The safety rule: decay is fixed in the room. An equalizer changes how loud a sound is, not how long the room keeps
it. A narrow ringing bass mode may be cut; nothing here ever suggests a gain above 0 dB.
"""
import math
import statistics

from .room_acoustics import (BOUNDARY_M, DIMENSIONS, METERS_PER_FOOT, ROOM_M, SPEED_OF_SOUND_MPS, RoomAcousticsError,
                             analyze_room_modes, feet_to_meters)
from .target_curves import TargetCurveError, read_json_file

OCTAVE_BANDS_HZ = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
LOW_BANDS_HZ, MID_BANDS_HZ, HIGH_BANDS_HZ = (63, 125, 250), (500, 1000), (2000, 4000, 8000)

SAMPLE_RATE_HZ, MAX_SAMPLES, MAX_SAMPLE = (8000, 384000), 1_000_000, 1e9
MAX_INPUT_BYTES = 32 * 1024 * 1024
RT60_S, CLARITY_DB, PERCENT = (0.02, 30.0), (-400.0, 400.0), (0.0, 100.0)

ONSET_DB = -20.0                            # the direct sound starts where the level first comes this near the peak
TRIM_DB = -200.0                            # a tail below this is digital silence
# metric: (start, end) of the part of the decay curve it is fitted to, in dB
FIT_RANGES = {'edt_s': (0.0, -10.0), 't20_s': (-5.0, -25.0), 't30_s': (-5.0, -35.0)}
NOISE_MARGIN_DB, CLEAN_MARGIN_DB = 10.0, 3.0  # the fit ends this far above the noise, or above the end of the file
FLOOR_SHARE = 0.85                          # a decay that meets the "noise" later than this has no visible noise floor
MIN_BANDWIDTH_TIME = 4.0                    # bandwidth x RT60 that a time-reversed filter can resolve (Jacobsen)
BAND_NYQUIST_SHARE = 0.85
MAX_FIT_POINTS = 20_000

ECHO_MS, SLAP_MS, FLUTTER_MS = (3.0, 200.0), 25.0, (4.0, 70.0)
ECHO_FLOOR_DB, MAX_REFLECTIONS = -30.0, 20
SPIKE_DB, REPEAT_DB = 4.5, 3.0              # how far a reflection stands out; less will do for one that repeats

BASS_RATIO_MAX, TREBLE_RATIO_MIN = 1.35, 0.70
MAX_RECOMMENDED_EQ_GAIN_DB, DEEPEST_SUGGESTED_CUT_DB = 0.0, -6.0
SABINE = 24 * math.log(10) / SPEED_OF_SOUND_MPS  # 0.161 s/m

SAFETY_RULE = ('Never boost to make up for decay, overhang, echo or a null: treat the room or move something. '
               'EQ gain stays at or below 0 dB; only a narrow ringing bass peak may be cut.')

# room type: broadband RT60 limits in seconds, lowest C50 and C80 in dB, surfaces assumed for an estimate
ROOM_TYPES = {
    'garage': {'rt60_s': (0.30, 0.70), 'c50_min_db': 2.0, 'c80_min_db': 5.0, 'surface': 'drywall'},
    'living_room': {'rt60_s': (0.30, 0.60), 'c50_min_db': 3.0, 'c80_min_db': 6.0, 'surface': 'furnished'},
    'studio_control': {'rt60_s': (0.20, 0.35), 'c50_min_db': 7.0, 'c80_min_db': 12.0, 'surface': 'treated'},
    'home_theater': {'rt60_s': (0.20, 0.40), 'c50_min_db': 6.0, 'c80_min_db': 10.0, 'surface': 'furnished'},
    'workshop': {'rt60_s': (0.40, 0.90), 'c50_min_db': 0.0, 'c80_min_db': 3.0, 'surface': 'drywall'},
}
DEFAULT_ROOM_TYPE = 'garage'
# How far the limits of a band are from the broadband ones: small rooms keep more bass, and air absorbs treble.
BAND_LIMITS = {63: (1.0, 1.5), 125: (1.0, 1.3), 250: (1.0, 1.1), 500: (1.0, 1.0), 1000: (1.0, 1.0), 2000: (0.9, 1.0),
               4000: (0.8, 1.0), 8000: (0.65, 1.0)}

# Typical absorption coefficients per octave band, for (floor, walls, ceiling). Rounded textbook values.
_CONCRETE = (0.01, 0.01, 0.01, 0.02, 0.02, 0.02, 0.03, 0.03)
_DRYWALL = (0.20, 0.25, 0.10, 0.06, 0.05, 0.07, 0.09, 0.09)
_CARPET = (0.02, 0.05, 0.15, 0.30, 0.45, 0.55, 0.60, 0.60)
_FURNISHED_WALL = (0.22, 0.28, 0.22, 0.22, 0.25, 0.28, 0.30, 0.30)
_TREATED = (0.25, 0.40, 0.45, 0.50, 0.50, 0.50, 0.50, 0.50)
SURFACES = {
    'concrete': (_CONCRETE, _CONCRETE, _CONCRETE),
    'drywall': (_CONCRETE, _DRYWALL, _DRYWALL),
    'furnished': (_CARPET, _FURNISHED_WALL, _DRYWALL),
    'treated': (_CARPET, _TREATED, _TREATED),
}
UNIFORM_ABSORPTION = (0.001, 0.99)
AIR_PER_M = (0.0, 0.0001, 0.0003, 0.0006, 0.0010, 0.0019, 0.0058, 0.0203)  # 20 C, 50% humidity
REFLECTIVE = 0.20                           # two facing surfaces that absorb less than this at 1 kHz can flutter

# What the advised products absorb per octave band.
TRAP_ABSORPTION = (0.35, 0.75, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
FACED_TRAP_ABSORPTION = (0.40, 0.80, 0.90, 0.50, 0.25, 0.15, 0.10, 0.10)
PANEL_ABSORPTION = (0.15, 0.45, 0.90, 1.0, 1.0, 1.0, 1.0, 1.0)
DIFFUSER_ABSORPTION = (0.10, 0.15, 0.20, 0.20, 0.15, 0.15, 0.15, 0.15)

BAND_FIELDS = ('edt_s', 't20_s', 't30_s', 'rt60_s')
CLARITY_FIELDS = ('c50_db', 'c80_db', 'd50_pct')
SEVERITIES = {'high': 0, 'medium': 1, 'low': 2}

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class RoomDecayError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, low, high, unit='', code='invalid_argument'):
    """A float within the limits. NaN and infinity fail the comparison too."""
    if type(value) not in (int, float) or not low <= value <= high:
        raise RoomDecayError(f'{field}: must be a number from {low:g} to {high:g}{unit}', code)
    return float(value)


def _optional(data, field, limits, unit='', where=''):
    value = data.get(field)
    return None if value is None else _number(value, where + field, *limits, unit, 'invalid_profile')


def _tidy(value, digits=3):
    return None if value is None else round(value, digits) + 0.0  # no -0.0


def _room_type(name):
    if not isinstance(name, str) or name not in ROOM_TYPES:
        raise RoomDecayError(f"room_type: must be one of {', '.join(ROOM_TYPES)}", 'unknown_room_type')
    return name


def _dimensions(length_m, width_m, height_m):
    """The three dimensions, or None if none was given."""
    given = (length_m, width_m, height_m)
    if all(value is None for value in given):
        return None
    if None in given:
        raise RoomDecayError('length, width and height must be given together')
    low, high = ROOM_M
    unit = f' m ({low / METERS_PER_FOOT:.3g} to {high / METERS_PER_FOOT:.4g} ft)'
    return tuple(_number(value, f'{name}_m', low, high, unit) for name, value in zip(DIMENSIONS, given))


def _samples(samples, sample_rate_hz):
    """The samples scaled to a peak of 1, and the rate."""
    rate = _number(sample_rate_hz, 'sample_rate_hz', *SAMPLE_RATE_HZ, ' Hz')
    if not isinstance(samples, (list, tuple)) or not samples:
        raise RoomDecayError('samples: must be a non-empty list of numbers', 'invalid_samples')
    if len(samples) > MAX_SAMPLES:
        raise RoomDecayError(f'samples: at most {MAX_SAMPLES} are accepted', 'invalid_samples')
    peak = 0.0
    for value in samples:
        if type(value) not in (int, float) or not -MAX_SAMPLE <= value <= MAX_SAMPLE:
            raise RoomDecayError(f'samples: every value must be a finite number within +/-{MAX_SAMPLE:g}',
                                 'invalid_samples')
        peak = max(peak, abs(value))
    if peak < 1e-200:
        raise RoomDecayError('samples: the impulse response is silent', 'silent_impulse')
    return [value / peak for value in samples], rate


def _from_onset(signal):
    """The signal from the start of the direct sound, without digital silence at the end."""
    start = next(index for index, value in enumerate(signal) if abs(value) >= 10 ** (ONSET_DB / 20))
    end, silence = len(signal), 10 ** (TRIM_DB / 20)
    while abs(signal[end - 1]) < silence:
        end -= 1
    return start, signal[start:end]


# ---- energy decay curve --------------------------------------------------------------------------
def _fit(points):
    """(slope, intercept, r squared) of the least-squares line, or None."""
    count = len(points)
    if count < 3:
        return None
    mean_x, mean_y = math.fsum(x for x, _ in points) / count, math.fsum(y for _, y in points) / count
    xx = math.fsum((x - mean_x) ** 2 for x, _ in points)
    yy = math.fsum((y - mean_y) ** 2 for _, y in points)
    xy = math.fsum((x - mean_x) * (y - mean_y) for x, y in points)
    if xx <= 0 or yy <= 0:
        return None
    return xy / xx, mean_y - xy / xx * mean_x, min(1.0, xy * xy / (xx * yy))


def _decibels(energy):
    return 10 * math.log10(energy) if energy > 0 else -400.0


def _late_line(remaining, onset, width, noise_db):
    """The line through the last 25 dB of the decay that are clearly above the noise, or None."""
    levels = [_decibels((remaining[at] - remaining[at + width]) / width)
              for at in range(onset, len(remaining) - width, width)]
    if not levels:
        return None
    first = levels.index(max(levels))
    stop = first
    while stop < len(levels) and levels[stop] >= noise_db + 8:
        stop += 1
    start = stop
    while start > first and levels[start - 1] <= levels[stop - 1] + 25:
        start -= 1
    line = _fit([((index + 0.5) * width, levels[index]) for index in range(start, stop)])
    return line if line and line[0] < 0 else None


def _truncation(remaining, onset, rate, shortest):
    """Where the decay meets the noise, after Lundeby: (index, noise energy per sample, energy cut off) or None.

    ``remaining`` holds the energy from each sample to the end. The energy cut off is that of the decay, had it gone
    on for ever; without it the curve would bend down at the end. A decay still going on at the end of the file has
    no visible noise floor and is used up to its last sample.
    """
    end = len(remaining) - 1
    length = end - onset
    width = max(1, round(shortest), length // 200)
    tail = onset + int(0.9 * length)
    if end - tail < 1:
        return None
    noise, settled = (remaining[tail] - remaining[end]) / (end - tail), False
    for _ in range(8):
        noise_db = _decibels(noise)
        line = _late_line(remaining, onset, width, noise_db)
        while line is None and width > max(1, rate / 1000):
            width //= 2
            line = _late_line(remaining, onset, width, noise_db)
        if line is None:
            return None
        slope, intercept, _ = line
        cross = (noise_db - intercept) / slope
        if cross >= FLOOR_SHARE * length:
            cross, noise = length, 0.0
            break
        if settled:
            break
        width = max(1, round(min(max(2.5 / -slope, shortest), length / 20)))
        tail = onset + int(min(max(cross, 0) + 8 / -slope, 0.9 * length))
        before, noise = noise_db, (remaining[tail] - remaining[end]) / (end - tail)
        settled = abs(_decibels(noise) - before) < 0.1
    cut = onset + min(length, max(1, int(cross)))
    per_sample = -slope * math.log(10) / 10
    return cut, noise, 10 ** ((intercept + slope * (cut - onset)) / 10) / per_sample


def _decay_curve(signal, onset, rate, shortest):
    """(energy left at each sample up to the truncation, whether there is a noise floor), or (None, False)."""
    remaining = [0.0] * (len(signal) + 1)
    total = 0.0
    for index in range(len(signal) - 1, -1, -1):
        total += signal[index] * signal[index]
        remaining[index] = total
    found = _truncation(remaining, onset, rate, shortest)
    if found is None:
        return None, False
    cut, noise, beyond = found
    rest = remaining[cut]
    # Where the signal is briefly below the mean noise, subtracting the noise lets the curve rise by a hair.
    return [remaining[index] - rest - noise * (cut - index) + beyond for index in range(cut + 1)], noise > 0


def _decay_metrics(signal, onset, delay, rate, shortest):
    """Unrounded decay and clarity of a signal whose direct sound starts at ``onset``, or None.

    ``delay`` is how many samples the band filter smeared the sound towards the start. Time zero is that much
    before the onset, and the smeared part counts as energy but not as decay.
    """
    curve, noisy = _decay_curve(signal, onset, rate, shortest)
    if curve is None or curve[0] <= 0:
        return None
    full, zero = curve[0], onset - delay
    dynamic_range = _decibels(full / curve[-1])
    step, points = max(1, (len(curve) - onset) // MAX_FIT_POINTS), []
    for index in range(onset, len(curve), step):
        level = _decibels(curve[index] / full)
        points.append(((index - zero) / rate, level))
        if level < -36:
            break
    margin = NOISE_MARGIN_DB if noisy else CLEAN_MARGIN_DB
    result, quality = {}, {}
    for name, (high, low) in FIT_RANGES.items():
        result[name] = quality[name] = None
        chosen = [point for point in points if low - 1e-9 <= point[1] <= high + 1e-9]
        if dynamic_range < margin - low or len(chosen) < 3 or chosen[0][1] - chosen[-1][1] < (high - low) / 2:
            continue
        slope, _, r_squared = _fit(chosen) or (0, 0, 0)
        if slope < 0:
            result[name], quality[name] = -60 / slope, r_squared

    def later(milliseconds):
        """The energy from this time on."""
        at = round(zero + milliseconds * rate / 1000)
        if at < len(curve):
            return max(curve[max(at, 0)], 0.0)
        # Past the noise: go on with the slope of the decay.
        time = result['t30_s'] or result['t20_s'] or result['edt_s']
        return curve[-1] * 10 ** (-6 * (at - len(curve) + 1) / rate / time) if time else 0.0

    def clarity(milliseconds):
        late = later(milliseconds)
        return 10 * math.log10((full - late) / late) if 1e-10 * full < late < full else None

    result.update(c50_db=clarity(50), c80_db=clarity(80), d50_pct=100 * (1 - min(1, later(50) / full)))
    result['dynamic_range_db'] = dynamic_range
    return result, quality


def _select(metrics, quality):
    """The rounded metrics with the best available RT60, how good it is, and how bent the decay is."""
    metric = next((name for name in ('t30_s', 't20_s', 'edt_s') if metrics[name] is not None), None)
    r_squared = quality[metric] if metric else None
    bend = 100 * (metrics['t30_s'] / metrics['t20_s'] - 1) if metrics['t30_s'] and metrics['t20_s'] else None
    if metric is None:
        confidence = None
    elif metric == 't30_s' and r_squared >= 0.995 and abs(bend or 0) <= 10:
        confidence = 'high'
    elif metric != 'edt_s' and r_squared >= 0.98:
        confidence = 'medium'
    else:
        confidence = 'low'
    return {**{name: _tidy(metrics[name], 4) for name in FIT_RANGES}, 'rt60_s': _tidy(metrics[metric], 4)
            if metric else None, 'rt60_metric': metric[:-2] if metric else None,
            'r_squared': _tidy(r_squared, 5), 'r_squared_by_metric': {
                name[:-2]: _tidy(value, 5) for name, value in quality.items()},
            'curvature_pct': _tidy(bend, 1), 'dynamic_range_db': _tidy(metrics['dynamic_range_db'], 1),
            'confidence': confidence, **{name: _tidy(metrics[name]) for name in CLARITY_FIELDS},
            'clarity_source': 'measured'}


def _broadband(signal, rate):
    found = _decay_metrics(signal, 0, 0, rate, 0.005 * rate)
    if found is None:
        raise RoomDecayError('samples: no decay found after the direct sound; the recording may be too short, or only '
                             'noise', 'no_decay')
    result = _select(*found)
    if result['rt60_s'] is None:
        raise RoomDecayError(f"samples: only {result['dynamic_range_db']:g} dB of usable decay, too little for an "
                             'RT60; measure louder, longer or with less background noise', 'insufficient_decay')
    return result


def energy_decay_curve(samples, sample_rate_hz, *, points=200):
    """The Schroeder curve as at most ``points`` (time in seconds, level in dB) pairs, for a graph."""
    count = int(_number(points, 'points', 2, 10_000))
    signal, rate = _samples(samples, sample_rate_hz)
    curve, _ = _decay_curve(_from_onset(signal)[1], 0, rate, 0.005 * rate)
    if curve is None:
        raise RoomDecayError('samples: no decay found after the direct sound', 'no_decay')
    step = max(1, math.ceil(len(curve) / count))
    return [{'time_s': _tidy(index / rate, 5), 'level_db': _tidy(_decibels(curve[index] / curve[0]))}
            for index in range(0, len(curve), step)]


def analyze_impulse_response(samples, sample_rate_hz):
    """Broadband EDT, T20, T30, RT60, C50, C80 and D50 of an impulse response."""
    signal, rate = _samples(samples, sample_rate_hz)
    return _broadband(_from_onset(signal)[1], rate)


# ---- echoes --------------------------------------------------------------------------------------
def _reflection_spikes(signal, rate):
    """(delay in ms, dB relative to the direct sound, whether clear by itself) of the peaks above the decay."""
    near = signal[:max(1, round(0.0025 * rate))]
    direct = max(range(len(near)), key=lambda index: abs(near[index]))
    level, block = abs(near[direct]), max(1, round(rate / 1000))
    peaks, at = [], []
    for start in range(direct, min(len(signal), direct + round((ECHO_MS[1] + 15) * rate / 1000)), block):
        best = max(range(start, min(start + block, len(signal))), key=lambda index: abs(signal[index]))
        at.append(best)
        peaks.append(max(20 * math.log10(max(abs(signal[best]) / level, 1e-10)), -60.0))
    found = []
    for index in range(int(ECHO_MS[0]), min(len(peaks), int(ECHO_MS[1]) + 1)):
        value = peaks[index]
        if value < ECHO_FLOOR_DB or value < max(peaks[index - 1:index + 2]) or value == peaks[index - 1]:
            continue
        around = sorted(peaks[max(2, index - 12):index] + peaks[index + 1:index + 13])
        if len(around) < 8:
            continue
        middle = statistics.median(around)
        spread = around[3 * len(around) // 4] - middle  # noise and low tones have peaks of their own
        if value - middle >= REPEAT_DB + 2 * spread:
            found.append((1000 * (at[index] - direct) / rate, value, value - middle >= SPIKE_DB + 2 * spread))
    return found


def _flutter(spikes):
    """The best row of evenly spaced spikes as (period in ms, spikes), or None.

    At least three must be clear by themselves. One in a row may be missing, hidden by the reverberation.
    """
    best, best_score = None, None
    times = [0.0] + [spike[0] for spike in spikes if spike[2]]
    for index, start in enumerate(times):
        for second in times[index + 1:]:
            period = second - start
            if not FLUTTER_MS[0] <= period <= FLUTTER_MS[1]:
                continue
            row, last, steps, missed = [], start, 0, 0
            while True:
                for skip in (1, 2):
                    expected = last + skip * period
                    near = min(spikes, key=lambda spike: abs(spike[0] - expected))
                    if abs(near[0] - expected) <= max(0.5, 0.03 * period):
                        break
                else:
                    break
                row.append(near)
                last, steps, missed = near[0], steps + skip, missed + skip - 1
            clear = sum(spike[2] for spike in row)
            score = (clear, -missed, len(row))
            if clear >= 3 and missed < clear and (best is None or score > best_score):
                best, best_score = ((last - start) / steps, row), score
    return best


def _echo_report(spikes):
    flutter = _flutter(spikes)
    row = flutter[1] if flutter else []
    slaps = [spike for spike in spikes if spike[2] and spike[0] >= SLAP_MS and spike not in row]
    slap = max(slaps, key=lambda spike: spike[1], default=None)
    report = {
        'slap_echo_risk': 'none' if slap is None else
        'high' if slap[1] >= -10 else 'medium' if slap[1] >= -20 else 'low',
        'flutter_echo_risk': 'none', 'slap': None, 'flutter': None,
        'reflections': [{'delay_ms': _tidy(delay, 2), 'relative_db': _tidy(level, 1),
                         'extra_path_m': _tidy(delay * SPEED_OF_SOUND_MPS / 1000, 2)}
                        for delay, level, clear in spikes if clear or (delay, level, clear) in row][:MAX_REFLECTIONS]}
    if slap:
        report['slap'] = {'delay_ms': _tidy(slap[0], 2), 'relative_db': _tidy(slap[1], 1),
                          'surface_distance_m': _tidy(slap[0] * SPEED_OF_SOUND_MPS / 2000, 2)}
    if flutter:
        period = flutter[0]
        loudest = max(spike[1] for spike in row)
        report['flutter_echo_risk'] = 'high' if len(row) >= 4 and loudest >= -15 else 'medium'
        report['flutter'] = {'period_ms': _tidy(period, 2), 'frequency_hz': _tidy(1000 / period, 1),
                             'surface_distance_m': _tidy(period * SPEED_OF_SOUND_MPS / 2000, 2),
                             'repeat_count': len(row), 'relative_db': _tidy(loudest, 1)}
    return report


def detect_echoes(samples, sample_rate_hz):
    """Isolated reflections 3 to 200 ms after the direct sound, and the risk of a slap or flutter echo.

    A flutter is at least three evenly spaced reflections. Its distance is that between the two facing surfaces;
    the distance of a slap echo is that of the surface, if sound source and microphone are close together.
    """
    signal, rate = _samples(samples, sample_rate_hz)
    return _echo_report(_reflection_spikes(_from_onset(signal)[1], rate))


# ---- octave bands of an impulse response ---------------------------------------------------------
def _pass_section(kind, freq, q, rate):
    """RBJ second-order high-pass or low-pass, normalized."""
    omega = 2 * math.pi * freq / rate
    cosine, alpha = math.cos(omega), math.sin(omega) / (2 * q)
    a0, sign = 1 + alpha, 1 if kind == 'lowpass' else -1
    b0 = (1 - sign * cosine) / 2 / a0
    return b0, sign * 2 * b0, b0, -2 * cosine / a0, (1 - alpha) / a0


def _band_sections(center, rate):
    """Fourth-order Butterworth edges half an octave to each side."""
    qs = [1 / (2 * math.cos(math.pi * (2 * index + 1) / 8)) for index in range(2)]
    sections = [_pass_section('highpass', center / math.sqrt(2), q, rate) for q in qs]
    if center * math.sqrt(2) < 0.98 * rate / 2:  # otherwise the band ends with the recording
        sections += [_pass_section('lowpass', center * math.sqrt(2), q, rate) for q in qs]
    return sections


def _filtered(signal, sections):
    for b0, b1, b2, a1, a2 in sections:
        first = second = 0.0
        output = []
        append = output.append
        for value in signal:
            result = b0 * value + first
            first = b1 * value - a1 * result + second
            second = b2 * value - a2 * result
            append(result)
        signal = output
    return signal


def _band_from_signal(signal, center, rate):
    """One band. The filter runs backwards in time, so that its own ringing does not lengthen the decay."""
    sections, bandwidth = _band_sections(center, rate), center / math.sqrt(2)
    ringing = max(8, round(10 * rate / bandwidth))
    response = [value * value for value in _filtered([1.0] + [0.0] * ringing, sections)]
    delay = sum(index * value for index, value in enumerate(response)) / sum(response)
    padded = _filtered(signal[::-1] + [0.0] * ringing, sections)[::-1]
    peak = max(map(abs, padded))
    found = None
    if peak > 0:
        found = _decay_metrics([value / peak for value in padded], ringing, delay, rate,
                               max(0.002, 0.5 / bandwidth) * rate)
    if found is None:
        return _empty_band(center, 'no_decay')
    result = {'center_hz': center, **_select(*found), 'note': None}
    if result['rt60_s'] is None:
        return _empty_band(center, 'insufficient_decay', result['dynamic_range_db'])
    if result['rt60_s'] * bandwidth < MIN_BANDWIDTH_TIME:
        return _empty_band(center, 'shorter_than_filter_resolves', result['dynamic_range_db'])
    return result


def _empty_band(center, note, dynamic_range=None):
    return {'center_hz': center, **dict.fromkeys(BAND_FIELDS), 'rt60_metric': None, 'r_squared': None,
            'dynamic_range_db': dynamic_range, 'confidence': None, **dict.fromkeys(CLARITY_FIELDS),
            'clarity_source': None, 'note': note}


def _octave_bands(signal, rate):
    bands, skipped = [], []
    for center in OCTAVE_BANDS_HZ:
        if center >= BAND_NYQUIST_SHARE * rate / 2:
            skipped.append({'center_hz': center, 'reason': 'too_close_to_nyquist'})
        else:
            bands.append(_band_from_signal(signal, center, rate))
    return bands, skipped


def analyze_octave_bands(samples, sample_rate_hz):
    """{'bands', 'skipped_bands'}: decay and clarity per octave band. Bands near half the sample rate are skipped."""
    signal, rate = _samples(samples, sample_rate_hz)
    bands, skipped = _octave_bands(_from_onset(signal)[1], rate)
    return {'bands': bands, 'skipped_bands': skipped}


# ---- targets and the profile ---------------------------------------------------------------------
def theoretical_clarity(rt60_s):
    """C50, C80 and D50 of a perfectly even exponential decay."""
    time = _number(rt60_s, 'rt60_s', *RT60_S, ' s')
    c50, c80 = (10 * math.log10(math.expm1(6 * math.log(10) * split / time)) if split / time < 40 else None
                for split in (0.05, 0.08))
    return {'c50_db': _tidy(c50), 'c80_db': _tidy(c80), 'd50_pct': _tidy(100 * (1 - 10 ** (-6 * 0.05 / time)))}


def target_envelope(room_type=DEFAULT_ROOM_TYPE):
    """The RT60 limits of a room type, broadband and per octave band, and its lowest C50, C80 and D50."""
    kind = ROOM_TYPES[_room_type(room_type)]
    low, high = kind['rt60_s']
    return {'room_type': room_type, 'rt60_min_s': low, 'rt60_max_s': high,
            'c50_min_db': kind['c50_min_db'], 'c80_min_db': kind['c80_min_db'],
            'd50_min_pct': _tidy(100 / (1 + 10 ** (-kind['c50_min_db'] / 10)), 1),
            'bands': [{'center_hz': center, 'rt60_min_s': _tidy(low * BAND_LIMITS[center][0]),
                       'rt60_max_s': _tidy(high * BAND_LIMITS[center][1])} for center in OCTAVE_BANDS_HZ]}


def _judge(rt60, low, high):
    """(status, credit from 0 to 1)."""
    value = round(rt60, 3)
    if value > high:
        return 'too_live', high / value
    return ('too_dead', value / low) if value < low else ('within_target', 1.0)


def _evaluate(broadband, bands, room_type):
    target = target_envelope(room_type)
    limits = {item['center_hz']: item for item in target['bands']}
    judged = []
    for band in bands:
        if band['rt60_s'] is not None:
            limit = limits[band['center_hz']]
            status, credit = _judge(band['rt60_s'], limit['rt60_min_s'], limit['rt60_max_s'])
            judged.append({**limit, 'rt60_s': band['rt60_s'], 'status': status, 'credit': _tidy(credit)})
    status, credit = _judge(broadband['rt60_s'], target['rt60_min_s'], target['rt60_max_s'])
    clarity = {name: None if broadband[name] is None else broadband[name] >= target[limit] for name, limit in (
        ('c50_db', 'c50_min_db'), ('c80_db', 'c80_min_db'), ('d50_pct', 'd50_min_pct'))}
    score = 100 * statistics.fmean([item['credit'] for item in judged] or [credit])
    return {**target, 'bands': judged, 'broadband_status': status, 'clarity_met': clarity,
            'compliance_score': _tidy(score, 1),
            'compliant': status == 'within_target' and False not in clarity.values()
            and all(item['status'] == 'within_target' for item in judged)}


def _summary(bands):
    times = {band['center_hz']: band['rt60_s'] for band in bands if band['rt60_s'] is not None}
    low, mid, high = (statistics.fmean(found) if (found := [times[hz] for hz in group if hz in times]) else None
                      for group in (LOW_BANDS_HZ, MID_BANDS_HZ, HIGH_BANDS_HZ))
    return {'low_rt60_s': _tidy(low, 4), 'mid_rt60_s': _tidy(mid, 4), 'high_rt60_s': _tidy(high, 4),
            'bass_ratio': _tidy(low / mid) if low and mid else None,
            'treble_ratio': _tidy(high / mid) if high and mid else None}


def _profile(source, room_type, broadband, bands, *, skipped=(), echoes=None, room=None, notes=()):
    notes = list(notes)
    unresolved = [f"{band['center_hz']} Hz" for band in bands if band['rt60_s'] is None]
    if unresolved:
        notes.append(f"No RT60 could be found for {', '.join(unresolved)}; see the note of each band.")
    if broadband['clarity_source'] == 'estimated_from_rt60':
        notes.append('Clarity was not measured. It is calculated from the RT60 for a perfectly even decay.')
    return {'source': source, 'room_type': room_type, 'broadband': broadband, 'bands': bands,
            'skipped_bands': list(skipped), 'summary': _summary(bands),
            'target': _evaluate(broadband, bands, room_type), 'echoes': echoes, 'room': room, 'notes': notes,
            'safety_rule': SAFETY_RULE}


def analyze_decay(samples, sample_rate_hz, *, room_type=DEFAULT_ROOM_TYPE):
    """The decay profile of an impulse response: broadband, per octave band, echoes, and how it fits the target."""
    _room_type(room_type)
    signal, rate = _samples(samples, sample_rate_hz)
    start, signal = _from_onset(signal)
    broadband = _broadband(signal, rate)
    bands, skipped = _octave_bands(signal, rate)
    notes = []
    if broadband['curvature_pct'] is not None and abs(broadband['curvature_pct']) > 10:
        notes.append('The decay is not straight: T20 and T30 differ by more than 10%. A coupled space, such as an open '
                     'door, a strong single reflection or noise can cause that.')
    if broadband['confidence'] == 'low':
        notes.append('The broadband RT60 is uncertain. Measure again, louder or with less background noise.')
    return _profile('impulse_response', room_type, {**broadband, 'onset_ms': _tidy(1000 * start / rate, 2)}, bands,
                    skipped=skipped, echoes=_echo_report(_reflection_spikes(signal, rate)), notes=notes)


# ---- given values per band -----------------------------------------------------------------------
def _band_key(key):
    """The octave band of 125, '125', '125 Hz' or '1k'."""
    text = str(key).strip().lower().removesuffix('hz').strip()
    try:
        value = float(text[:-1]) * 1000 if text.endswith('k') else float(text)
    except ValueError:
        value = None
    if isinstance(key, bool) or value not in OCTAVE_BANDS_HZ:
        raise RoomDecayError(f"bands: the bands are {', '.join(map(str, OCTAVE_BANDS_HZ))} Hz", 'invalid_profile')
    return int(value)


def _given_metrics(data, where):
    """Checked decay and clarity values of a band or of the whole range; missing clarity is calculated."""
    if type(data) in (int, float):
        data = {'rt60_s': data}
    if not isinstance(data, dict):
        raise RoomDecayError(f'{where}: must be RT60 seconds or an object with rt60_s', 'invalid_profile')
    result = {name: _tidy(_optional(data, name, RT60_S, ' s', f'{where}: '), 4) for name in BAND_FIELDS}
    metric = data.get('rt60_metric')
    if metric is not None and metric not in ('t30', 't20', 'edt', 'given', 'eyring', 'mid_band_mean'):
        raise RoomDecayError(f'{where}: rt60_metric is not known', 'invalid_profile')
    if result['rt60_s'] is None:
        name = next((name for name in ('t30_s', 't20_s', 'edt_s') if result[name] is not None), None)
        if name:
            result['rt60_s'], metric = result[name], name[:-2]
    confidence = data.get('confidence')
    if confidence not in (None, 'high', 'medium', 'low'):
        raise RoomDecayError(f'{where}: confidence must be high, medium or low', 'invalid_profile')
    result.update(rt60_metric=(metric or 'given') if result['rt60_s'] is not None else None,
                  r_squared=_optional(data, 'r_squared', (0.0, 1.0), '', f'{where}: '),
                  dynamic_range_db=_optional(data, 'dynamic_range_db', (0.0, 400.0), ' dB', f'{where}: '),
                  confidence=confidence)
    clarity = {name: _optional(data, name, PERCENT if name == 'd50_pct' else CLARITY_DB, '', f'{where}: ')
               for name in CLARITY_FIELDS}
    source = None
    if any(value is not None for value in clarity.values()):
        source = 'estimated_from_rt60' if data.get('clarity_source') == 'estimated_from_rt60' else 'measured'
    elif result['rt60_s'] is not None:
        clarity, source = theoretical_clarity(result['rt60_s']), 'estimated_from_rt60'
    return {**result, **clarity, 'clarity_source': source}


def _given_echoes(data):
    """The echo report of an earlier analysis, worked out again from its list of reflections."""
    if data is None:
        return None
    if not isinstance(data, dict) or not isinstance(data.get('reflections'), list) \
            or len(data['reflections']) > MAX_REFLECTIONS:
        raise RoomDecayError('echoes: must be the echoes of an earlier analysis', 'invalid_profile')
    spikes = []
    for item in data['reflections']:
        if not isinstance(item, dict):
            raise RoomDecayError('echoes: every reflection must be an object', 'invalid_profile')
        spikes.append((_number(item.get('delay_ms'), 'delay_ms', 0, 1000, ' ms', 'invalid_profile'),
                       _number(item.get('relative_db'), 'relative_db', -200, 200, ' dB', 'invalid_profile'), True))
    return _echo_report(sorted(spikes))


def analyze_band_rt60(bands, *, broadband=None, room_type=DEFAULT_ROOM_TYPE):
    """The decay profile of given values: {125: 0.6, ...} or {125: {'rt60_s': 0.6, 'c50_db': 4.0}, ...}.

    ``broadband`` is an RT60 or an object like that of a band. Without it the mid bands stand for the whole range.
    """
    return _given_profile(bands, broadband, _room_type(room_type))


def _given_profile(bands, broadband, room_type, *, source='octave_band_map', echoes=None, room=None):
    if not isinstance(bands, dict) or not bands or len(bands) > len(OCTAVE_BANDS_HZ):
        raise RoomDecayError('bands: must be an object with an RT60 per octave band', 'invalid_profile')
    checked = {}
    for key, value in bands.items():
        center = _band_key(key)
        if center in checked:
            raise RoomDecayError(f'bands: {center} Hz is given twice', 'invalid_profile')
        note = value.get('note') if isinstance(value, dict) else None
        checked[center] = {'center_hz': center, **_given_metrics(value, f'{center} Hz'),
                           'note': note[:80] if isinstance(note, str) else None}
    rows = [checked[center] for center in sorted(checked)]
    if all(row['rt60_s'] is None for row in rows):
        raise RoomDecayError('bands: no band has an RT60', 'invalid_profile')
    whole = None if broadband is None else _given_metrics(broadband, 'broadband')
    if whole is None or whole['rt60_s'] is None:
        summary = _summary(rows)
        rt60 = summary['mid_rt60_s'] or _tidy(statistics.fmean(
            row['rt60_s'] for row in rows if row['rt60_s'] is not None), 4)
        given = {name: value for name, value in (whole or {}).items() if value is not None}
        whole = _given_metrics({**given, 'rt60_s': rt60, 'rt60_metric': 'mid_band_mean'}, 'broadband')
    return _profile(source, room_type, whole, rows, echoes=echoes, room=room)


# ---- estimate from the room ----------------------------------------------------------------------
def _room_facts(room):
    length, width, height = room
    return length * width * height, 2 * (length * width + length * height + width * height)


def _surface(surface, room_type):
    """(name, absorption of floor, walls and ceiling per band)."""
    if surface is None:
        surface = ROOM_TYPES[room_type]['surface']
    if type(surface) in (int, float):
        value = _number(surface, 'surface', *UNIFORM_ABSORPTION)
        return 'uniform', ((value,) * len(OCTAVE_BANDS_HZ),) * 3
    if not isinstance(surface, str) or surface not in SURFACES:
        raise RoomDecayError(f"surface: must be one of {', '.join(SURFACES)}", 'unknown_surface')
    return surface, SURFACES[surface]


def estimate_room_decay(length_m, width_m, height_m, *, surface=None, room_type=DEFAULT_ROOM_TYPE):
    """A baseline profile from the dimensions, with the Sabine and Eyring RT60 of every band.

    ``surface`` is a preset, or one absorption coefficient for every surface and band, then without the absorption of
    the air. The Eyring value is used as the RT60; both agree in a room that absorbs little.
    """
    _room_type(room_type)
    room = _dimensions(length_m, width_m, height_m)
    if room is None:
        raise RoomDecayError('length, width and height are required')
    name, (floor, walls, ceiling) = _surface(surface, room_type)
    length, width, height = room
    volume, area = _room_facts(room)
    base, wall_area = length * width, 2 * (length + width) * height
    bands = {}
    details = []
    for index, center in enumerate(OCTAVE_BANDS_HZ):
        absorption = (base * (floor[index] + ceiling[index]) + wall_area * walls[index]) / area
        air = 0.0 if name == 'uniform' else 4 * AIR_PER_M[index] * volume
        sabine = SABINE * volume / (area * absorption + air)
        eyring = SABINE * volume / (-area * math.log1p(-absorption) + air)
        rt60 = min(max(eyring, RT60_S[0]), RT60_S[1])
        bands[center] = {'rt60_s': rt60, 'rt60_metric': 'eyring', 'confidence': 'low'}
        details.append({'center_hz': center, 'mean_absorption': _tidy(absorption, 4),
                        'sabine_rt60_s': _tidy(sabine, 4), 'eyring_rt60_s': _tidy(eyring, 4)})
    facts = {'dimensions_m': {key: _tidy(value, 4) for key, value in zip(DIMENSIONS, room)},
             'volume_m3': _tidy(volume), 'surface_area_m2': _tidy(area), 'surface': name, 'bands': details}
    profile = _given_profile(bands, None, room_type, source='room_estimate', room=facts)
    profile['notes'].append('This is an estimate from typical surfaces, without furniture, openings or resonances. '
                            'Below the Schroeder frequency it is only a rough guide. Measure before you buy.')
    return profile


# ---- any kind of input ---------------------------------------------------------------------------
def load_profile(data, *, room_type=None):
    """A decay profile from parsed JSON, judged for ``room_type`` (default: its own, otherwise a garage).

    Accepts {'samples', 'sample_rate_hz'}; {'bands': {'125': 0.6, ...}, 'broadband': ...}; just {'125': 0.6, ...};
    and a profile of this module, with or without the wrapper that ``garage-audio decay analyze --json`` prints.
    """
    if not isinstance(data, dict):
        raise RoomDecayError('input: must be an object with samples and sample_rate_hz, or with bands',
                             'invalid_profile')
    if isinstance(data.get('profile'), dict):
        data = data['profile']
    kind = _room_type(next((value for value in (room_type, data.get('room_type')) if value is not None),
                           DEFAULT_ROOM_TYPE))
    if 'samples' in data:
        if 'sample_rate_hz' not in data:
            raise RoomDecayError('input: samples need a sample_rate_hz', 'invalid_samples')
        return analyze_decay(data['samples'], data['sample_rate_hz'], room_type=kind)
    if 'bands' not in data:
        bands = {key: value for key, value in data.items() if key != 'room_type'}
        if not bands or not all(str(key)[:1].isdigit() for key in bands):
            raise RoomDecayError('input: needs samples and sample_rate_hz, or bands', 'invalid_profile')
        return _given_profile(bands, None, kind)
    bands = data['bands']
    if isinstance(bands, list):
        rows = {}
        for row in bands:
            if not isinstance(row, dict) or 'center_hz' not in row:
                raise RoomDecayError('bands: every item of the list needs a center_hz', 'invalid_profile')
            center = _band_key(row['center_hz'])
            if center in rows:
                raise RoomDecayError(f'bands: {center} Hz is given twice', 'invalid_profile')
            rows[center] = row
        bands = rows
    source = data.get('source')
    if source not in ('impulse_response', 'room_estimate'):
        source = 'octave_band_map'
    return _given_profile(bands, data.get('broadband'), kind, source=source, echoes=_given_echoes(data.get('echoes')))


# ---- diagnosis -----------------------------------------------------------------------------------
def _above(value, limit):
    """How serious it is to exceed a limit by this much."""
    return 'high' if value > 1.5 * limit else 'medium'


def _group_limits(target, group):
    """Mean (lowest, highest) RT60 of the judged bands in the group, or None."""
    rows = [band for band in target['bands'] if band['center_hz'] in group]
    return tuple(statistics.fmean(row[name] for row in rows) for name in ('rt60_min_s', 'rt60_max_s')) if rows \
        else None


def _facing_surfaces(room, surface, room_type):
    """Pairs of facing surfaces that both absorb little at 1 kHz."""
    _, (floor, walls, ceiling) = _surface(surface, room_type)
    at = OCTAVE_BANDS_HZ.index(1000)
    pairs = (('front and rear wall', room[0], walls, walls), ('side walls', room[1], walls, walls),
             ('floor and ceiling', room[2], floor, ceiling))
    return [{'surfaces': name, 'distance_m': _tidy(distance, 2),
             'frequency_hz': _tidy(SPEED_OF_SOUND_MPS / 2 / distance, 1)}
            for name, distance, first, second in pairs if first[at] < REFLECTIVE and second[at] < REFLECTIVE]


def _diagnose(profile, room, surface):
    summary, target, broadband, echoes = (profile[key] for key in ('summary', 'target', 'broadband', 'echoes'))
    low, mid, high = (summary[f'{name}_rt60_s'] for name in ('low', 'mid', 'high'))
    limits = {name: _group_limits(target, group) for name, group in (
        ('low', LOW_BANDS_HZ), ('mid', MID_BANDS_HZ), ('high', HIGH_BANDS_HZ))}
    found = []

    def add(name, severity, message, **evidence):
        found.append({'id': name, 'severity': severity, 'message': message, 'evidence': evidence})

    live = [(value / limits[name][1], value, limits[name][1], name) for name, value in (('mid', mid), ('high', high))
            if value is not None and value > limits[name][1] + 0.0005]
    if not live and mid is None and high is None and target['broadband_status'] == 'too_live':
        live = [(broadband['rt60_s'] / target['rt60_max_s'], broadband['rt60_s'], target['rt60_max_s'], 'broadband')]
    if live:
        _, value, limit, name = max(live)
        add('reflective_liveliness', _above(value, limit),
            f'The {name} RT60 is {value:.2f} s, above {limit:.2f} s. Bare concrete, drywall and metal reflect nearly '
            'everything here.', range=name, rt60_s=value, target_max_s=_tidy(limit))

    if echoes and echoes['flutter']:
        flutter = echoes['flutter']
        add('flutter_echo', echoes['flutter_echo_risk'],
            f"Reflections repeat every {flutter['period_ms']:g} ms ({flutter['frequency_hz']:g} Hz): sound bounces "
            f"between two facing surfaces about {flutter['surface_distance_m']:g} m apart.", measured=True, **flutter)
    if echoes and echoes['slap']:
        slap = echoes['slap']
        add('slap_echo', echoes['slap_echo_risk'],
            f"A single reflection arrives {slap['delay_ms']:g} ms after the direct sound, {slap['relative_db']:+.1f} dB "
            'relative to it.', measured=True, **slap)
    if echoes is None and room and (live or profile['source'] == 'room_estimate'):
        pairs = _facing_surfaces(room, surface, profile['room_type'])
        if pairs:
            add('flutter_echo_risk', 'medium' if live else 'low',
                f"The {', the '.join(pair['surfaces'] for pair in pairs)} are parallel and probably reflective, so a "
                'flutter echo is likely. Clap once and listen for a metallic zing.', measured=False, pairs=pairs)

    ratio = summary['bass_ratio']
    bass_live = low is not None and low > 1.1 * limits['low'][1]
    if bass_live or (ratio is not None and ratio > BASS_RATIO_MAX):
        above = f', {ratio:.2f} times the mid RT60' if ratio else ''
        add('bass_overhang', _above(low, limits['low'][1]) if bass_live else 'low',
            f'The bass rings on: its RT60 is {low:.2f} s{above}.', low_rt60_s=low, bass_ratio=ratio,
            target_max_s=_tidy(limits['low'][1]))

    treble = summary['treble_ratio']
    if high is not None and high <= limits['high'][1] and (
            high < limits['high'][0] - 0.0005 or (treble is not None and treble < TREBLE_RATIO_MIN)):
        dead = high < limits['high'][0]
        add('over_damped_highs', 'medium' if dead else 'low',
            f'The treble dies away quickly: its RT60 is {high:.2f} s'
            + (f', {treble:.2f} times the mid RT60' if treble else '') + '. Thin foam, carpet or curtains absorb only '
            'the highs.', high_rt60_s=high, treble_ratio=treble, target_min_s=_tidy(limits['high'][0]))
    if target['broadband_status'] == 'too_dead':
        add('over_damped_room', 'low', f"The RT60 is {broadband['rt60_s']:.2f} s, below {target['rt60_min_s']:.2f} s: "
            'the room absorbs more than this kind of room needs.', rt60_s=broadband['rt60_s'],
            target_min_s=target['rt60_min_s'])

    met = target['clarity_met']
    if met['c50_db'] is False or met['d50_pct'] is False:
        add('poor_speech_clarity', 'medium', 'Too much sound arrives after 50 ms, so speech and vocals blur.',
            c50_db=broadband['c50_db'], c50_min_db=target['c50_min_db'], d50_pct=broadband['d50_pct'],
            d50_min_pct=target['d50_min_pct'], source=broadband['clarity_source'])
    if met['c80_db'] is False:
        add('muddy_music_clarity', 'medium', 'Too much sound arrives after 80 ms, so fast music sounds muddy.',
            c80_db=broadband['c80_db'], c80_min_db=target['c80_min_db'], source=broadband['clarity_source'])
    return sorted(found, key=lambda item: SEVERITIES[item['severity']])  # stable


# ---- treatment -----------------------------------------------------------------------------------
class _RoomModel:
    """Absorption per band, inferred from the RT60 of the profile, to which treatments are added."""

    def __init__(self, room, bands):
        self.volume, self.area = _room_facts(room)
        self.sabine, self.eyring = {}, {}
        for band in bands:
            if band['rt60_s'] is not None:
                needed = SABINE * self.volume / band['rt60_s']
                self.sabine[band['center_hz']] = needed
                self.eyring[band['center_hz']] = min(0.99, -math.expm1(-needed / self.area))  # as in add()
        self.bare = dict(self.eyring)

    def added(self, center, area, absorption):
        """What the treatment absorbs more than the surface it covers."""
        return area * max(0.0, absorption[OCTAVE_BANDS_HZ.index(center)] - min(self.bare[center], 1.0))

    def add(self, area, absorption):
        for center in self.sabine:
            more = self.added(center, area, absorption)
            self.sabine[center] += more
            self.eyring[center] = min(0.99, self.eyring[center] + more / self.area)

    def times(self):
        return [{'center_hz': center, 'sabine_rt60_s': _tidy(SABINE * self.volume / self.sabine[center], 4),
                 'eyring_rt60_s': _tidy(SABINE * self.volume / (-self.area * math.log1p(-self.eyring[center])), 4)}
                for center in self.sabine]


def _means(times):
    """Low, mid and high mean of each formula, and the broadband value: the mid bands, or else all of them."""
    result = {}
    for formula in ('sabine', 'eyring'):
        rows = [{'center_hz': row['center_hz'], 'rt60_s': row[f'{formula}_rt60_s']} for row in times]
        summary = _summary(rows)
        result[formula] = {name: summary[name] for name in ('low_rt60_s', 'mid_rt60_s', 'high_rt60_s')}
        result[formula]['broadband_rt60_s'] = summary['mid_rt60_s'] or _tidy(
            statistics.fmean(row['rt60_s'] for row in rows), 4)
    return result


def _broadband_area(model, room, target, trap_area, trap):
    """Panel area that brings the bands from 500 Hz up to 85% of their upper limit, within practical coverage."""
    length, width, height = room
    limits = {band['center_hz']: band['rt60_max_s'] for band in target['bands']}
    centers = [hz for hz in model.sabine if hz >= 500] or list(model.sabine)
    areas = [3.0]
    for center in centers:
        missing = SABINE * model.volume / (0.85 * limits[center]) - model.sabine[center] \
            - model.added(center, trap_area, trap)
        gain = model.added(center, 1.0, PANEL_ABSORPTION)
        if missing > 0 and gain > 0:
            areas.append(missing / gain)
    return min(max(areas), 0.3 * (2 * (length + width) * height + length * width))


def _treatments(diagnoses, profile, room):
    """(treatments in order of priority, estimated effect or None)."""
    severity = {item['id']: item['severity'] for item in diagnoses}

    def worst(*names):
        return min((severity[name] for name in names if name in severity), key=SEVERITIES.get, default=None)

    bass = worst('bass_overhang')
    live = worst('reflective_liveliness', 'poor_speech_clarity', 'muddy_music_clarity')
    echo = worst('flutter_echo', 'flutter_echo_risk', 'slap_echo')
    dead = worst('over_damped_highs', 'over_damped_room')
    if 'reflective_liveliness' not in severity and dead:
        live = None  # more absorption would make a dead room worse

    model = _RoomModel(room, profile['bands']) if room else None
    trap = FACED_TRAP_ABSORPTION if dead else TRAP_ABSORPTION
    trap_area = 4 * 0.85 * room[2] if room and bass else 0.0  # a 0.6 m trap across each of the four vertical corners
    panels = _broadband_area(model, room, profile['target'], trap_area, trap) if room and (live or echo) else 0.0
    # With echoes alone, a few panels where the echo is; the ceiling only when the whole room is too live.
    cloud = min(0.35 * panels, 0.4 * room[0] * room[1]) if room and live else 0.0
    if room and not live:
        panels = min(panels, 6.0)
    chosen = []

    def add(kind, title, need, addresses, thickness, placement, detail, area, absorption):
        chosen.append((need, {
            'type': kind, 'title': title, 'severity': need, 'addresses': [name for name in addresses if name in severity],
            'thickness_mm': thickness, 'placement': placement, 'detail': detail,
            'area_m2': _tidy(area, 1) if room else None}, area, absorption))

    if bass:
        add('bass_trap', 'Corner bass traps' + (' with a reflective face' if dead else ''), bass, ['bass_overhang'],
            [150, 300], 'Floor to ceiling in the vertical corners, front corners first; then the wall-ceiling edges.',
            'Porous mineral wool or fibreglass, at least 150 mm deep and better 300 mm, with an air gap behind. '
            + ('Cover the front with kraft paper or thin foil, so that the treble is not absorbed too. ' if dead else '')
            + 'Thin foam does nothing in the bass. Below about 80 Hz only very deep or tuned (membrane) traps work.',
            trap_area, trap)
    if live or echo:
        need = min((need for need in (live, echo) if need), key=SEVERITIES.get)
        add('broadband_absorption', 'Broadband panels at the first reflection points', need,
            ['reflective_liveliness', 'flutter_echo', 'flutter_echo_risk', 'slap_echo', 'poor_speech_clarity',
             'muddy_music_clarity'], [100, 150],
            'Side walls where a mirror shows the speaker from the listening seat; for an echo, on one of the two '
            'facing surfaces, so that no bare spot faces another.',
            'Panels of 100 mm or more with an air gap of 50 to 100 mm. Several spread-out panels work better than one '
            'large one.', panels - cloud, PANEL_ABSORPTION)
    if live:
        add('ceiling_cloud', 'Ceiling cloud', live,
            ['reflective_liveliness', 'poor_speech_clarity', 'muddy_music_clarity', 'flutter_echo_risk'], [100, 150],
            'Above the area between the speakers and the listener, 100 mm or more below the ceiling.',
            'Also stops the echo between a hard floor and the ceiling. Fix it to the structure and keep it clear of '
            'lamps, heaters and the garage door.', cloud, PANEL_ABSORPTION)
    if dead:
        add('restore_reflections', 'Swap some thin absorption for wood slats or scatterers', dead,
            ['over_damped_highs', 'over_damped_room'], None,
            'Where thin foam, carpet or curtains cover most of a wall, away from the first reflection points.',
            'Uncover or cover part of the absorption with slats, plywood strips or shelves. Do not raise the treble '
            'instead: the direct sound would become too bright.', 0.0, DIFFUSER_ABSORPTION)
    if (echo or live) and not (room and room[0] < 3.0):
        need = echo or 'low'
        add('diffusion', 'Scatter the rear wall', 'low' if need == 'low' else 'medium',
            ['flutter_echo', 'flutter_echo_risk', 'slap_echo', 'reflective_liveliness'], [100, 200],
            'Rear wall, at ear height, at least 1 m behind the listener. Closer than that, absorb instead.',
            'Diffusers, or filled shelves of uneven depth. They break up an echo without making the room dull; they '
            'hardly shorten the RT60.', 0.15 * 2 * (room[0] + room[1]) * room[2] / 4 if room else 0.0,
            DIFFUSER_ABSORPTION)

    chosen.sort(key=lambda item: SEVERITIES[item[0]])  # stable
    treatments = []
    before = _means(model.times()) if model else None
    start = model.times() if model else None
    now = before
    for number, (_, item, area, absorption) in enumerate(chosen, 1):
        impact = None
        if model:
            model.add(area, absorption)
            after = _means(model.times())
            impact = {formula: {name: {'before_s': now[formula][name], 'after_s': after[formula][name],
                                       'change_s': _difference(now[formula][name], after[formula][name])}
                                for name in now[formula]} for formula in now}
            now = after
        treatments.append({'priority': number, **item, 'estimated_impact': impact})
    if not model or not treatments:
        return treatments, None
    limits = {band['center_hz']: band['rt60_max_s'] for band in profile['target']['bands']}
    after = model.times()
    return treatments, {
        'before': before, 'after': now,
        'bands': [{'center_hz': new['center_hz'], 'before_rt60_s': old['eyring_rt60_s'],
                   'sabine_rt60_s': new['sabine_rt60_s'], 'eyring_rt60_s': new['eyring_rt60_s']}
                  for old, new in zip(start, after)],
        'bands_still_above_target_hz': [row['center_hz'] for row in after
                                        if row['eyring_rt60_s'] > limits[row['center_hz']] + 0.0005],
        'note': 'Statistical estimates for evenly spread sound; in the bass of a small room they are only a rough '
                'guide. Treat in steps and measure after each.'}


def _split_eq_and_room(diagnoses, profile, room):
    """(what a cut may ease, what needs work in the room)."""
    limits = {band['center_hz']: band for band in profile['target']['bands']}
    ringing = [center for center in LOW_BANDS_HZ if center in limits and limits[center]['status'] == 'too_live']
    modes = []
    if ringing and room:
        rt60 = min(max(profile['broadband']['rt60_s'], 0.05), 10.0)
        try:
            report = analyze_room_modes(*room, max_freq_hz=LOW_BANDS_HZ[-1] * math.sqrt(2), rt60_s=rt60)
            modes = [mode for mode in report['modes'] if mode['kind'] == 'axial'
                     and mode['frequency_hz'] <= report['schroeder']['frequency_hz']]
        except RoomAcousticsError:  # a very large room has too many modes to list; the advice works without them
            modes = []
    cuts = [{'band_hz': center, 'rt60_s': limits[center]['rt60_s'], 'filter': 'narrow peaking cut',
             'max_gain_db': MAX_RECOMMENDED_EQ_GAIN_DB, 'suggested_gain_db': [DEEPEST_SUGGESTED_CUT_DB, 0.0],
             'likely_modes_hz': sorted({mode['frequency_hz'] for mode in modes if center / math.sqrt(2)
                                        <= mode['frequency_hz'] < center * math.sqrt(2)}),
             'condition': 'Only on a narrow peak that a measurement at the seat shows here, for example with '
                          '`garage-audio room-modes classify`. Without such a peak, do nothing.',
             'limits': 'Makes the ringing quieter at one seat. It does not shorten the RT60 of the room.'}
            for center in ringing]
    reasons = {
        'reflective_liveliness': 'A long decay comes from the surfaces. EQ would change the direct sound with it.',
        'flutter_echo': 'An echo is a matter of time, not of level at a frequency.',
        'flutter_echo_risk': 'An echo is a matter of time, not of level at a frequency.',
        'slap_echo': 'An echo is a matter of time, not of level at a frequency.',
        'bass_overhang': 'Bass traps and placement shorten the decay. A cut only makes a single peak quieter.',
        'over_damped_highs': 'A treble boost brightens the direct sound but does not bring reflections back.',
        'over_damped_room': 'Only less absorption makes the decay longer.',
        'poor_speech_clarity': 'EQ changes early and late sound alike, so their ratio stays the same.',
        'muddy_music_clarity': 'EQ changes early and late sound alike, so their ratio stays the same.'}
    physical = [{'issue': item['id'], 'detected': True, 'eq_can_fix': False, 'reason': reasons[item['id']]}
                for item in diagnoses]
    # A decay profile cannot show a null, but this is where people reach for a boost.
    physical.append({'issue': 'acoustic_null', 'detected': None, 'eq_can_fix': False,
                     'reason': 'Not visible in a decay profile. If a frequency response shows a deep dip, move the '
                               'speaker, sub or listener. Never boost it.'})
    return cuts, physical


def _as_profile(data, room_type):
    if isinstance(data, dict):
        return load_profile(data, room_type=room_type)
    raise RoomDecayError('profile: must be a decay profile, an impulse response or RT60 values per band',
                         'invalid_profile')


def recommend_treatments(profile=None, *, length_m=None, width_m=None, height_m=None, surface=None, room_type=None):
    """What is wrong with the decay and what to change in the room, the most serious first.

    ``profile`` is anything ``load_profile`` accepts. Without it, the decay is estimated from the dimensions. With
    dimensions, every treatment gets an area and an estimated effect on the RT60, each on top of the ones before it.
    """
    room = _dimensions(length_m, width_m, height_m)
    if room is None and (profile is None or surface is not None):
        raise RoomDecayError('length, width and height are required ' + (
            'without a decay profile' if profile is None else 'with surface'))
    if profile is None:
        profile = estimate_room_decay(*room, surface=surface, room_type=room_type or DEFAULT_ROOM_TYPE)
    else:
        profile = _as_profile(profile, room_type)
        if surface is not None:
            _surface(surface, profile['room_type'])
    diagnoses = _diagnose(profile, room, surface)
    treatments, estimate = _treatments(diagnoses, profile, room)
    cuts, physical = _split_eq_and_room(diagnoses, profile, room)
    notes = list(profile['notes'])
    if room is None:
        notes.append('Without room dimensions there are no areas and no estimated effect.')
    if estimate and estimate['bands_still_above_target_hz']:
        notes.append('The estimate stays above the target at '
                     + ', '.join(f'{hz} Hz' for hz in estimate['bands_still_above_target_hz'])
                     + ': more or deeper treatment would be needed there.')
    return {'room_type': profile['room_type'], 'source': profile['source'], 'summary': profile['summary'],
            'broadband': profile['broadband'], 'target': profile['target'], 'diagnoses': diagnoses,
            'treatments': treatments, 'estimated_result': estimate, 'dsp_cut_only_candidates': cuts,
            'physical_treatment_required': physical, 'max_recommended_eq_gain_db': MAX_RECOMMENDED_EQ_GAIN_DB,
            'notes': notes, 'safety_rule': SAFETY_RULE}


# ---- before and after ----------------------------------------------------------------------------
def _difference(before, after, digits=4):
    return None if before is None or after is None else _tidy(after - before, digits)


def _change(before, after):
    change = _difference(before, after)
    return {'before_s': before, 'after_s': after, 'change_s': change,
            'change_pct': None if change is None else _tidy(100 * change / before, 1)}


def compare_decay_profiles(before, after, *, room_type=None):
    """What changed between two profiles, both judged for the same room type (default: that of ``before``).

    Each is anything ``load_profile`` accepts. Only bands with an RT60 in both are compared.
    """
    old = _as_profile(before, room_type)
    room_type = old['room_type']
    new = _as_profile(after, room_type)
    first, second = ({band['center_hz']: band for band in item['target']['bands']} for item in (old, new))
    bands, compliant, regressed, closer, further = [], [], [], [], []
    for center in OCTAVE_BANDS_HZ:
        if center not in first or center not in second:
            continue
        was, now = first[center], second[center]
        bands.append({'center_hz': center, **_change(was['rt60_s'], now['rt60_s']), 'status_before': was['status'],
                      'status_after': now['status']})
        if was['status'] != now['status'] and 'within_target' in (was['status'], now['status']):
            (compliant if now['status'] == 'within_target' else regressed).append(center)
        gain = now['credit'] - was['credit']
        if abs(gain) >= 0.02:
            (closer if gain > 0 else further).append(center)
    if not bands:
        raise RoomDecayError('before and after have no octave band in common', 'no_common_bands')

    # Scored over the common bands, so that a band missing on one side changes nothing.
    scores = [_tidy(100 * statistics.fmean(side[band['center_hz']]['credit'] for band in bands), 1)
              for side in (first, second)]
    if (closer or compliant) and (further or regressed):
        verdict = 'mixed'
    elif closer or compliant:
        verdict = 'improved'
    else:
        verdict = 'regressed' if further or regressed else 'unchanged'
    clarity = {name: {'before': old['broadband'][name], 'after': new['broadband'][name],
                      'change': _difference(old['broadband'][name], new['broadband'][name], 3)}
               for name in CLARITY_FIELDS}
    clarity['measured'] = all(item['broadband']['clarity_source'] == 'measured' for item in (old, new))
    ratios = {name: {'before': old['summary'][name], 'after': new['summary'][name],
                     'change': _difference(old['summary'][name], new['summary'][name], 3)}
              for name in ('bass_ratio', 'treble_ratio')}
    notes = []
    if old['source'] != new['source']:
        notes.append(f"Before is from {old['source'].replace('_', ' ')} and after from "
                     f"{new['source'].replace('_', ' ')}; part of the difference may come from that.")
    if old['broadband']['rt60_metric'] != new['broadband']['rt60_metric']:
        notes.append(f"The broadband RT60 is {old['broadband']['rt60_metric']} before and "
                     f"{new['broadband']['rt60_metric']} after, so the two are not quite comparable.")
    if not clarity['measured']:
        notes.append('At least one clarity value is calculated from the RT60, not measured.')
    return {'room_type': room_type, 'verdict': verdict,
            'broadband': _change(old['broadband']['rt60_s'], new['broadband']['rt60_s']), 'bands': bands,
            **ratios, 'clarity': clarity,
            'compliance': {'score_before': scores[0], 'score_after': scores[1],
                           'score_change': _tidy(scores[1] - scores[0], 1),
                           'compliant_before': old['target']['compliant'],
                           'compliant_after': new['target']['compliant'], 'bands_newly_compliant_hz': compliant,
                           'bands_regressed_hz': regressed, 'bands_closer_hz': closer, 'bands_further_hz': further},
            'notes': notes, 'safety_rule': SAFETY_RULE}


# ---- command line --------------------------------------------------------------------------------
def error_payload(error):
    """{'code', 'message'} of a RoomDecayError."""
    return {'code': error.code, 'message': str(error)}


def _read(path, option):
    try:
        return read_json_file(path, option, MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise RoomDecayError(str(error), error.code) from None


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio decay`` action, or RoomDecayError."""
    if action == 'compare':
        return {'ok': True, 'comparison': compare_decay_profiles(
            _read(args.before, '--before'), _read(args.after, '--after'), room_type=args.room_type)}
    room = [getattr(args, name) for name in DIMENSIONS]
    given = any(value is not None for value in room)
    if given and None in room:
        raise RoomDecayError('--length, --width and --height must be given together')
    if args.input is None and not given:
        raise RoomDecayError('give --input, or --length, --width and --height')
    if args.surface is not None and not given:
        raise RoomDecayError('--surface needs --length, --width and --height')
    if args.units == 'ft' and given:
        try:
            room = [feet_to_meters(value) for value in room]
        except RoomAcousticsError as error:
            raise RoomDecayError(str(error), error.code) from None
    if action == 'analyze':
        if args.input is None:
            return {'ok': True, 'profile': estimate_room_decay(
                *room, surface=args.surface, room_type=args.room_type or DEFAULT_ROOM_TYPE)}
        if given:
            raise RoomDecayError('give either --input or the room dimensions, not both')
        return {'ok': True, 'profile': load_profile(_read(args.input, '--input'), room_type=args.room_type)}
    return {'ok': True, 'advice': recommend_treatments(
        None if args.input is None else _read(args.input, '--input'), length_m=room[0], width_m=room[1],
        height_m=room[2], surface=args.surface, room_type=args.room_type)}


def _show(value, digits=2, unit=''):
    return '-' if value is None else f'{value:.{digits}f}{unit}'


def _words(name):
    return name.replace('_', ' ')


def _format_profile(profile):
    whole, summary, target = profile['broadband'], profile['summary'], profile['target']
    status = {band['center_hz']: band for band in target['bands']}
    lines = [f"Decay profile from {_words(profile['source'])}, judged as {_words(profile['room_type'])}"]
    if profile['room']:
        size = [profile['room']['dimensions_m'][name] for name in DIMENSIONS]
        lines.append(f"Room {' x '.join(f'{value:.2f} m ({value / METERS_PER_FOOT:.1f} ft)' for value in size)}, "
                     f"{profile['room']['volume_m3']:.1f} m3, surfaces: {profile['room']['surface']}")
    quality = [_words(whole['rt60_metric'])]
    if whole['r_squared'] is not None:
        quality.append(f"r2 {whole['r_squared']:.4f}")
    if whole['dynamic_range_db'] is not None:
        quality.append(f"{whole['dynamic_range_db']:.0f} dB usable")
    if whole['confidence']:
        quality.append(f"{whole['confidence']} confidence")
    lines += [f"RT60: {whole['rt60_s']:.2f} s ({', '.join(quality)}), target {target['rt60_min_s']:.2f} to "
              f"{target['rt60_max_s']:.2f} s: {_words(target['broadband_status'])}",
              f"EDT {_show(whole['edt_s'], 2, ' s')}, T20 {_show(whole['t20_s'], 2, ' s')}, "
              f"T30 {_show(whole['t30_s'], 2, ' s')}",
              f"Clarity{'' if whole['clarity_source'] == 'measured' else ' (calculated)'}: "
              f"C50 {_show(whole['c50_db'], 1, ' dB')}, C80 {_show(whole['c80_db'], 1, ' dB')}, "
              f"D50 {_show(whole['d50_pct'], 0, '%')}",
              f"Bass ratio {_show(summary['bass_ratio'])}, treble ratio {_show(summary['treble_ratio'])}",
              '      Band     RT60  target         C50     status']
    for band in profile['bands']:
        limit = status.get(band['center_hz'])
        goal = f"{limit['rt60_min_s']:.2f}-{limit['rt60_max_s']:.2f} s" if limit else '-'
        lines.append(f"  {band['center_hz']:>5} Hz  {_show(band['rt60_s'], 2, ' s'):>7}  {goal:<11}  "
                     f"{_show(band['c50_db'], 1, ' dB'):>8}  {_words(limit['status'] if limit else band['note'] or '-')}")
    if profile['skipped_bands']:
        lines.append('  Skipped, too close to half the sample rate: '
                     + ', '.join(f"{band['center_hz']} Hz" for band in profile['skipped_bands']))
    lines.append(f"Target score: {target['compliance_score']:.0f} of 100")
    echoes = profile['echoes']
    if echoes:
        lines.append(f"Slap echo risk: {echoes['slap_echo_risk']}. Flutter echo risk: {echoes['flutter_echo_risk']}.")
        if echoes['slap']:
            lines.append(f"  Slap: {echoes['slap']['delay_ms']:g} ms, {echoes['slap']['relative_db']:+.1f} dB")
        if echoes['flutter']:
            flutter = echoes['flutter']
            lines.append(f"  Flutter: every {flutter['period_ms']:g} ms ({flutter['frequency_hz']:g} Hz), surfaces "
                         f"about {flutter['surface_distance_m']:g} m apart")
    return lines + [f'Note: {note}' for note in profile['notes']]


def _format_advice(advice):
    lines = [f"Treatment advice, judged as {_words(advice['room_type'])}. Nothing was applied.",
             f"RT60 {advice['broadband']['rt60_s']:.2f} s, target {advice['target']['rt60_min_s']:.2f} to "
             f"{advice['target']['rt60_max_s']:.2f} s, score {advice['target']['compliance_score']:.0f} of 100"]
    lines += ['Diagnosis:'] if advice['diagnoses'] else ['Nothing stands out; no treatment is needed.']
    lines += [f"  - [{item['severity']}] {_words(item['id'])}: {item['message']}" for item in advice['diagnoses']]
    if advice['treatments']:
        lines.append('In the room:')
    for item in advice['treatments']:
        depth = f", {item['thickness_mm'][0]} to {item['thickness_mm'][1]} mm" if item['thickness_mm'] else ''
        area = f", about {item['area_m2']:g} m2" if item['area_m2'] else ''
        lines += [f"  {item['priority']}. {item['title']}{depth}{area}", f"     Where: {item['placement']}",
                  f"     {item['detail']}"]
        impact = item['estimated_impact']
        if impact:
            parts = [f"{name} {row['before_s']:.2f} -> {row['after_s']:.2f} s" for name in ('low', 'mid', 'high')
                     if (row := impact['eyring'][f'{name}_rt60_s'])['before_s'] is not None]
            lines.append(f"     Estimated RT60 (Eyring): {', '.join(parts)}")
    result = advice['estimated_result']
    if result:
        lines.append(f"All together, broadband: {result['before']['eyring']['broadband_rt60_s']:.2f} s -> "
                     f"{result['after']['eyring']['broadband_rt60_s']:.2f} s (Eyring), "
                     f"{result['after']['sabine']['broadband_rt60_s']:.2f} s (Sabine)")
    if advice['dsp_cut_only_candidates']:
        lines.append('With EQ, cuts only:')
        for item in advice['dsp_cut_only_candidates']:
            modes = ', '.join(f'{freq:g}' for freq in item['likely_modes_hz'])
            lines.append(f"  - {item['band_hz']} Hz band{f' (modes near {modes} Hz)' if modes else ''}: "
                         f"{item['suggested_gain_db'][0]:g} to 0 dB. {item['condition']} {item['limits']}")
    lines.append('Not with EQ:')
    lines += [f"  - {_words(item['issue'])}: {item['reason']}" for item in advice['physical_treatment_required']]
    return lines + [f'Note: {note}' for note in advice['notes']]


def _format_comparison(result):
    whole, compliance = result['broadband'], result['compliance']
    lines = [f"Before and after, judged as {_words(result['room_type'])}: {result['verdict']}",
             f"RT60: {whole['before_s']:.2f} s -> {whole['after_s']:.2f} s ({whole['change_s']:+.2f} s, "
             f"{whole['change_pct']:+.0f}%)"]
    lines += [f"  {band['center_hz']:>5} Hz  {band['before_s']:.2f} s -> {band['after_s']:.2f} s  "
              f"{band['change_s']:+.2f} s ({band['change_pct']:+.0f}%)  {_words(band['status_before'])} -> "
              f"{_words(band['status_after'])}" for band in result['bands']]
    for label, row, digits, unit in (
            ('Bass ratio', result['bass_ratio'], 2, ''), ('Treble ratio', result['treble_ratio'], 2, ''),
            ('C50', result['clarity']['c50_db'], 1, ' dB'), ('C80', result['clarity']['c80_db'], 1, ' dB'),
            ('D50', result['clarity']['d50_pct'], 0, '%')):
        if row['change'] is not None:
            lines.append(f"{label}: {_show(row['before'], digits, unit)} -> {_show(row['after'], digits, unit)} "
                         f"({row['change']:+.{digits}f}{unit})")
    lines.append(f"Target score, common bands: {compliance['score_before']:.0f} -> {compliance['score_after']:.0f} "
                 'of 100')
    for label, name in (('Now within target', 'bands_newly_compliant_hz'), ('No longer within target',
                                                                            'bands_regressed_hz')):
        if compliance[name]:
            lines.append(f"{label}: {', '.join(f'{hz} Hz' for hz in compliance[name])}")
    return lines + [f'Note: {note}' for note in result['notes']]


def format_report(action, result):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'analyze':
        lines = _format_profile(result['profile'])
    elif action == 'compare':
        lines = _format_comparison(result['comparison'])
    else:
        lines = _format_advice(result['advice'])
    return '\n'.join([*lines, SAFETY_RULE])
