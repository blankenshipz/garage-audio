"""In-room tonality: spectral tilt, smoothness, a 0 to 100 score, A/B ranking and cut-only shelves. Read-only.

The input is one or more named in-room curves (frequencies in Hz, levels in dB SPL). For each curve this gives

* ``slope_db_per_oct``  ordinary least squares slope of dB against log2(Hz), over the points from 100 Hz to 10 kHz;
* ``smoothness_r2``     squared Pearson correlation of those points, 1.0 for a curve without any variation;
* ``nbd_db``            narrowband deviation: the mean, over the points from 100 Hz to 12 kHz, of the distance between
                        the point and the plain mean of all points within 1/4 octave of it, itself included;
* ``lfx_hz``            low-frequency extension: going down from 300 Hz, where the curve first falls more than 6 dB
                        below its 300 to 1000 Hz mean, or the lowest measured frequency if it never does;
* ``bass_balance_db``   mean level from 40 to 120 Hz minus that from 300 to 1200 Hz.

Band means are taken over log frequency of the curve, interpolated linearly in dB against log2(Hz), so they do not
depend on how the points are spaced. The score is ``100 * sum(weight * part)`` with every part from 0 to 1; see
``score_parts``. It is a documented rule of thumb for comparing curves of one room, not a listening-test model.

A bright curve gets a negative high shelf, a curve with too much bass a negative low shelf, and a dark curve is never
boosted. Every configuration ends with a limiter and passes ``dsp_linter`` without a violation or a warning, or it is
not returned. Nothing is played or applied. Standard library only.

    python3 -m garage_audio.preference_tonality_score_engine --preset bright_bare_concrete_glare_tilt

Exit status: 0 for a report, 2 for a refused request or unusable arguments.
"""
import argparse
import bisect
import dataclasses
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
DEFAULT_SAMPLE_RATE_HZ = 48000
SAMPLE_RATES_HZ = (32000, 44100, 48000, 88200, 96000, 176400, 192000)

# ---- hard safety limits; no option relaxes them, and the ends are allowed
MIN_POINTS = 8
MAX_GAIN_DB = 0.0
SHELF_Q_MAX = 0.7071
SHELF_Q_MIN = 0.3
LIMITER_DBFS = (-12.0, -0.1)
MAX_CUT_DB = 9.0
MAX_POINTS, MAX_CURVES, MAX_NAME = 20000, 16, 64
SPL_DB = (-200.0, 200.0)

# ---- metrics
COVERAGE_HZ = (40.0, 12000.0)
SLOPE_BAND_HZ = (100.0, 10000.0)
NBD_BAND_HZ = (100.0, 12000.0)
NBD_HALF_WINDOW_OCT = 0.25
LFX_REFERENCE_HZ = (300.0, 1000.0)
LFX_DROP_DB = 6.0
BASS_BAND_HZ = (40.0, 120.0)
MID_BAND_HZ = (300.0, 1200.0)

# ---- score: each part falls in a straight line from 1 at its target to 0 at its limit
PREFERRED_SLOPE_DB_PER_OCT = (-1.2, -0.7)
TARGET_SLOPE = -0.95
SLOPE_SPAN = 1.25               # dB per octave away from the target that gives 0
NBD_ZERO_DB = 3.0
TARGET_BASS_DB = 3.0
BASS_SPAN_DB = 9.0
LFX_FULL_HZ, LFX_ZERO_HZ = 30.0, 120.0
WEIGHTS = {'slope': 0.35, 'smoothness': 0.15, 'nbd': 0.20, 'bass_balance': 0.15, 'lfx': 0.15}

# ---- flags; each threshold itself is not flagged
BRIGHT_SLOPE, DARK_SLOPE, BLOOM_DB, JAGGED_NBD_DB = -0.3, -1.8, 6.0, 2.5
BRIGHT, DARK = 'BRIGHT_HARSH_TILT', 'DARK_MUFFLED_TILT'
BLOOM, JAGGED = 'EXCESSIVE_BASS_BLOOM', 'JAGGED_RESPONSE_HIGH_NBD'
BALANCED = 'BALANCED_IN_ROOM_TONALITY'
FLAGS = (BRIGHT, DARK, BLOOM, JAGGED, BALANCED)

# ---- shelves
HIGHSHELF_HZ, LOWSHELF_HZ = 1500.0, 80.0
DEFAULT_SHELF_Q = 0.5           # broad, so that a shelf acts like a tilt
GAIN_STEP_DB = 0.5
DEFAULT_LIMITER_DBFS = -1.0

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
_VERDICTS = {
    BRIGHT: 'Bright and probably harsh: the treble does not fall enough towards the top.',
    DARK: 'Dark and muffled: the treble falls too steeply.',
    BLOOM: 'Boomy: the bass is far above the midrange.',
    JAGGED: 'Uneven: narrow peaks and dips color the sound.',
    BALANCED: 'Balanced: no tilt, bass or narrowband problem was found.',
}


class TonalityError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeTonalityRequest(TonalityError):
    """The request would break a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Curve:
    name: str
    frequencies_hz: tuple
    spl_db: tuple


@dataclasses.dataclass(frozen=True)
class Shelf:
    kind: str                   # 'Highshelf' or 'Lowshelf'
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class Options:
    sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ
    shelf_q: float = DEFAULT_SHELF_Q
    shelf_gain_db: float | None = None      # None: calculated
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    allow_positive_tilt_boost: bool = False


# ---- input ---------------------------------------------------------------------------------------
def _finite(value, field):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:
        pass
    raise TonalityError(f'{field}: must be a finite number')


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES_HZ:
        raise TonalityError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    return value


def _numbers(value, field):
    if not isinstance(value, (list, tuple)):
        raise TonalityError(f'{field}: must be a list')
    if len(value) > MAX_POINTS:
        raise TonalityError(f'{field}: at most {MAX_POINTS} points')
    return tuple(_finite(item, f'{field}[{index}]') for index, item in enumerate(value))


def _mapping(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise TonalityError(f'{field}: must be an object')
    if any(key not in allowed for key in value):
        raise TonalityError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    for key in required:
        if key not in value:
            raise TonalityError(f'{field}.{key}: is missing', 'missing_field')
    return value


def parse_curve(value, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """A checked Curve from a dict with ``name``, ``frequencies_hz`` and ``spl_db``, or from a Curve."""
    rate = _sample_rate(sample_rate_hz)
    if isinstance(value, Curve):
        value = {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
    fields = ('name', 'frequencies_hz', 'spl_db')
    value = _mapping(value, 'curve', fields, fields)
    name = value['name']
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or not name.isprintable():
        raise TonalityError(f'curve.name: must be 1 to {MAX_NAME} printable characters')
    freqs = _numbers(value['frequencies_hz'], f'{name}: frequencies_hz')
    levels = _numbers(value['spl_db'], f'{name}: spl_db')
    if len(freqs) != len(levels):
        raise TonalityError(f'{name}: frequencies_hz has {len(freqs)} values and spl_db has {len(levels)}')
    if len(freqs) < MIN_POINTS:
        raise TonalityError(f'{name}: at least {MIN_POINTS} frequency points are needed, not {len(freqs)}')
    if any(not 0 < freq < rate / 2 for freq in freqs):
        raise TonalityError(f'{name}: frequencies_hz must be above 0 and below {rate / 2:g} Hz (half the sample rate)')
    if any(low >= high for low, high in zip(freqs, freqs[1:])):
        raise TonalityError(f'{name}: frequencies_hz must be strictly increasing')
    if any(not SPL_DB[0] <= level <= SPL_DB[1] for level in levels):
        raise TonalityError(f'{name}: spl_db must be from {SPL_DB[0]:g} to {SPL_DB[1]:g}')
    if freqs[0] > COVERAGE_HZ[0] or freqs[-1] < COVERAGE_HZ[1]:
        raise TonalityError(f'{name}: the curve must cover {COVERAGE_HZ[0]:g} Hz to {COVERAGE_HZ[1]:g} Hz')
    if sum(SLOPE_BAND_HZ[0] <= freq <= SLOPE_BAND_HZ[1] for freq in freqs) < 3:
        raise TonalityError(f'{name}: at least 3 points from {SLOPE_BAND_HZ[0]:g} to {SLOPE_BAND_HZ[1]:g} Hz are needed')
    return Curve(name, freqs, levels)


def _check_shelf(gain_db, q):
    if gain_db > MAX_GAIN_DB:
        raise UnsafeTonalityRequest(f'shelf gain {gain_db:+g} dB: only cuts are allowed (at most 0.0 dB)')
    if gain_db < -MAX_CUT_DB:
        raise UnsafeTonalityRequest(f'shelf gain {gain_db:+g} dB: the deepest cut is -{MAX_CUT_DB:g} dB')
    if q > SHELF_Q_MAX:
        raise UnsafeTonalityRequest(f'shelf Q {q:g}: must be at most {SHELF_Q_MAX:g}, a steeper shelf overshoots')
    if q < SHELF_Q_MIN:
        raise UnsafeTonalityRequest(f'shelf Q {q:g}: must be at least {SHELF_Q_MIN:g}')


def parse_options(value=None):
    """Checked Options from a dict, from Options or from None."""
    if isinstance(value, Options):
        value = dataclasses.asdict(value)
    names = tuple(field.name for field in dataclasses.fields(Options))
    given = {**dataclasses.asdict(Options()), **_mapping({} if value is None else value, 'options', names)}
    if given['allow_positive_tilt_boost'] is not False:
        raise UnsafeTonalityRequest('allow_positive_tilt_boost: must be false; this engine never boosts')
    q = _finite(given['shelf_q'], 'shelf_q')
    gain = given['shelf_gain_db']
    if gain is not None:
        gain = _finite(gain, 'shelf_gain_db')
    _check_shelf(gain or 0.0, q)
    limiter = _finite(given['limiter_dbfs'], 'limiter_dbfs')
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        raise UnsafeTonalityRequest(f'limiter_dbfs {limiter:g}: must be from {LIMITER_DBFS[0]:g} to '
                                    f'{LIMITER_DBFS[1]:g} dBFS')
    return Options(_sample_rate(given['sample_rate_hz']), q, gain, limiter, False)


def parse_request(value):
    """(curves, Options) from ``{'curves': [...], 'options': {...}}``."""
    value = _mapping(value, 'request', ('curves', 'options'), ('curves',))
    options = parse_options(value.get('options'))
    if not isinstance(value['curves'], (list, tuple)) or not 1 <= len(value['curves']) <= MAX_CURVES:
        raise TonalityError(f'curves: must be a list of 1 to {MAX_CURVES} curves')
    curves = tuple(parse_curve(item, options.sample_rate_hz) for item in value['curves'])
    if len({curve.name for curve in curves}) != len(curves):
        raise TonalityError('curves: every name must be different')
    return curves, options


# ---- metrics -------------------------------------------------------------------------------------
def _band(curve, band):
    return [(math.log2(freq), level) for freq, level in zip(curve.frequencies_hz, curve.spl_db)
            if band[0] <= freq <= band[1]]


def linear_fit(xs, ys):
    """(slope, r squared) of the ordinary least squares line. Without variation in ``ys``, r squared is 1."""
    mean_x, mean_y = math.fsum(xs) / len(xs), math.fsum(ys) / len(ys)
    sxx = math.fsum((x - mean_x) ** 2 for x in xs)
    syy = math.fsum((y - mean_y) ** 2 for y in ys)
    sxy = math.fsum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    if sxx == 0:
        raise TonalityError('a slope needs at least two different frequencies')
    if syy == 0:
        return 0.0, 1.0
    return sxy / sxx, min(1.0, max(0.0, sxy * sxy / (sxx * syy)))


def spectral_slope(curve):
    """(dB per octave, r squared) from 100 Hz to 10 kHz."""
    return linear_fit(*zip(*_band(curve, SLOPE_BAND_HZ)))


def level_at(curve, freq_hz):
    """The level at a frequency, linear in dB against log2(Hz). The ends hold outside the curve."""
    freqs, levels = curve.frequencies_hz, curve.spl_db
    if freq_hz <= freqs[0]:
        return levels[0]
    if freq_hz >= freqs[-1]:
        return levels[-1]
    high = bisect.bisect_left(freqs, freq_hz)
    if freqs[high] == freq_hz:
        return levels[high]
    share = math.log2(freq_hz / freqs[high - 1]) / math.log2(freqs[high] / freqs[high - 1])
    return levels[high - 1] + share * (levels[high] - levels[high - 1])


def band_mean(curve, band):
    """The mean dB of the interpolated curve over log frequency (trapezoids, with both band edges)."""
    points = [(math.log2(band[0]), level_at(curve, band[0]))]
    points += [(math.log2(freq), level) for freq, level in zip(curve.frequencies_hz, curve.spl_db)
               if band[0] < freq < band[1]]
    points.append((math.log2(band[1]), level_at(curve, band[1])))
    area = math.fsum((x2 - x1) * (y1 + y2) / 2 for (x1, y1), (x2, y2) in zip(points, points[1:]))
    return area / (points[-1][0] - points[0][0])


def _nbd(curve):
    """(narrowband deviation in dB, mean number of points per window)."""
    xs = [math.log2(freq) for freq in curve.frequencies_hz]
    reach = NBD_HALF_WINDOW_OCT + 1e-9
    found, sizes = [], []
    for x, freq, level in zip(xs, curve.frequencies_hz, curve.spl_db):
        if NBD_BAND_HZ[0] <= freq <= NBD_BAND_HZ[1]:
            near = curve.spl_db[bisect.bisect_left(xs, x - reach):bisect.bisect_right(xs, x + reach)]
            found.append(abs(level - math.fsum(near) / len(near)))
            sizes.append(len(near))
    return math.fsum(found) / len(found), sum(sizes) / len(sizes)


def narrowband_deviation(curve):
    return _nbd(curve)[0]


def low_frequency_extension(curve):
    """Hz where the curve, going down from 300 Hz, first falls more than 6 dB below its 300 to 1000 Hz mean."""
    floor = band_mean(curve, LFX_REFERENCE_HZ) - LFX_DROP_DB
    freq, level = LFX_REFERENCE_HZ[0], level_at(curve, LFX_REFERENCE_HZ[0])
    if level < floor:
        return freq
    for index in reversed(range(bisect.bisect_left(curve.frequencies_hz, freq))):
        low, below = curve.frequencies_hz[index], curve.spl_db[index]
        if below < floor:
            return freq * (low / freq) ** ((level - floor) / (level - below))
        freq, level = low, below
    return curve.frequencies_hz[0]


def bass_balance(curve):
    return band_mean(curve, BASS_BAND_HZ) - band_mean(curve, MID_BAND_HZ)


def _part(value):
    return min(1.0, max(0.0, value))


def score_parts(metrics):
    """The five parts of the score, each from 0 to 1, from a dict of the five metrics."""
    return {
        'slope': _part(1 - abs(metrics['slope_db_per_oct'] - TARGET_SLOPE) / SLOPE_SPAN),
        'smoothness': _part(metrics['smoothness_r2']),
        'nbd': _part(1 - metrics['nbd_db'] / NBD_ZERO_DB),
        'bass_balance': _part(1 - abs(metrics['bass_balance_db'] - TARGET_BASS_DB) / BASS_SPAN_DB),
        'lfx': _part(math.log(LFX_ZERO_HZ / metrics['lfx_hz']) / math.log(LFX_ZERO_HZ / LFX_FULL_HZ)),
    }


def tonality_score(metrics):
    """The composite score from 0 to 100."""
    return min(100.0, max(0.0, 100 * math.fsum(
        WEIGHTS[name] * part for name, part in score_parts(metrics).items())))


def classify(slope, nbd, bass):
    """The flags, in a fixed order. BALANCED_IN_ROOM_TONALITY stands alone."""
    found = [flag for flag, hit in ((BRIGHT, slope > BRIGHT_SLOPE), (DARK, slope < DARK_SLOPE),
                                    (BLOOM, bass > BLOOM_DB), (JAGGED, nbd > JAGGED_NBD_DB)) if hit]
    return found or [BALANCED]


def _measure(curve):
    slope, r2 = spectral_slope(curve)
    nbd, window = _nbd(curve)
    return {'slope_db_per_oct': slope, 'smoothness_r2': r2, 'nbd_db': nbd, 'lfx_hz': low_frequency_extension(curve),
            'bass_balance_db': bass_balance(curve)}, window


def _flags(metrics):
    return classify(metrics['slope_db_per_oct'], metrics['nbd_db'], metrics['bass_balance_db'])


def _tidy(value, digits=4):
    return round(value, digits) + 0.0


def _rounded(metrics):
    return {name: _tidy(value) for name, value in metrics.items()}


# ---- cut-only shelves ----------------------------------------------------------------------------
def shelf_response_db(shelf, freq_hz, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The gain in dB of a CamillaDSP Highshelf or Lowshelf (RBJ cookbook) at a frequency."""
    omega = 2 * math.pi * shelf.freq_hz / sample_rate_hz
    size, cosine = 10 ** (shelf.gain_db / 40), math.cos(omega)
    root = math.sqrt(size) * math.sin(omega) / shelf.q
    side = 1 if shelf.kind == 'Highshelf' else -1
    up, down = size + 1, (size - 1) * side
    top = (size * (up + down * cosine + root), -2 * size * (down + up * cosine), size * (up + down * cosine - root))
    bottom = (up - down * cosine + root, 2 * (down - up * cosine), up - down * cosine - root)
    angle = 2 * math.pi * freq_hz / sample_rate_hz
    z1, z2 = complex(math.cos(angle), -math.sin(angle)), complex(math.cos(2 * angle), -math.sin(2 * angle))
    return 20 * math.log10(abs(top[0] + top[1] * z1 + top[2] * z2) / abs(bottom[0] + bottom[1] * z1 + bottom[2] * z2))


def apply_shelves(curve, shelves, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The curve that the shelves are expected to give."""
    return Curve(curve.name, curve.frequencies_hz, tuple(
        level + math.fsum(shelf_response_db(shelf, freq, sample_rate_hz) for shelf in shelves)
        for freq, level in zip(curve.frequencies_hz, curve.spl_db)))


def _best_shelf(curve, kind, freq, options, flag):
    """The shelf that clears its flag, if one can, with the best predicted score; of equals, the smallest cut."""
    if options.shelf_gain_db is not None:
        return Shelf(kind, freq, options.shelf_q, options.shelf_gain_db) if options.shelf_gain_db else None

    def rating(item):
        metrics = _measure(apply_shelves(curve, [item], options.sample_rate_hz))[0]
        return flag in _flags(metrics), -round(tonality_score(metrics), 6), -item.gain_db

    return min((Shelf(kind, freq, options.shelf_q, -GAIN_STEP_DB * step)
                for step in range(1, round(MAX_CUT_DB / GAIN_STEP_DB) + 1)), key=rating)


def design_shelves(curve, options=None):
    """The cut-only shelves for a curve: a tuple of none, one or two. A dark curve is never boosted."""
    options = parse_options(options)
    curve = parse_curve(curve, options.sample_rate_hz)
    flags = _flags(_measure(curve)[0])
    shelves = []
    if BLOOM in flags:
        shelves.append(_best_shelf(curve, 'Lowshelf', LOWSHELF_HZ, options, BLOOM))
    if BRIGHT in flags:
        base = apply_shelves(curve, [item for item in shelves if item], options.sample_rate_hz)
        shelves.append(_best_shelf(base, 'Highshelf', HIGHSHELF_HZ, options, BRIGHT))
    shelves = tuple(item for item in shelves if item)
    for item in shelves:
        _check_shelf(item.gain_db, item.q)
    return shelves


def build_camilladsp_config(shelves=(), options=None):
    """A stereo CamillaDSP configuration with the shelves and, last on both outputs, the limiter."""
    options = parse_options(options)
    filters = {}
    for item in shelves:
        if item.kind not in ('Highshelf', 'Lowshelf'):
            raise TonalityError(f'shelf type {item.kind!r}: must be Highshelf or Lowshelf')
        _check_shelf(_finite(item.gain_db, 'shelf gain'), _finite(item.q, 'shelf Q'))
        if not 0 < _finite(item.freq_hz, 'shelf frequency') < options.sample_rate_hz / 2:
            raise TonalityError('shelf frequency: must be above 0 and below half the sample rate')
        name = f'tonality_{item.kind.lower()}'
        if name in filters:
            raise TonalityError(f'only one {item.kind} is allowed')
        filters[name] = {'type': 'Biquad', 'parameters': {'type': item.kind, 'freq': item.freq_hz, 'q': item.q,
                                                          'gain': item.gain_db}}
    names = [*filters, 'limiter']
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': options.limiter_dbfs, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 2, 'format': 'S32_LE'}
    return {'devices': {'samplerate': options.sample_rate_hz, 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': names} for index in (0, 1)]}


def lint_config(config):
    report = lint_dsp_config(config, speaker_mode='stereo')
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def emit_camilladsp_yaml(name, shelves=(), options=None):
    """The YAML text. The text itself is read back and linted; anything but a clean pass is refused."""
    config = build_camilladsp_config(shelves, options)
    notes = [f'Cut-only tonality shaping for: {name}',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Full-range stereo only. Keep every crossover, tweeter high-pass and subsonic high-pass you already have.',
             'Never boost, and keep the limiter last.']
    if not shelves:
        notes.append('No shelf is recommended for this curve: limiter only.')
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])
    parsed = parse_emitted_yaml(text)
    lint = lint_config(parsed)
    if parsed != config or lint != {'verdict': 'pass', 'violations': [], 'warnings': []}:
        raise UnsafeTonalityRequest('the configuration did not pass the DSP linter: '
                                    + ' '.join(lint['violations'] + lint['warnings']))
    return text


# ---- reports -------------------------------------------------------------------------------------
def _advice(flags, shelves, options, window, before, predicted):
    found = []
    if shelves:
        found.append('Apply ' + ' and '.join(f'a {item.kind} of {item.gain_db:g} dB at {item.freq_hz:g} Hz, Q {item.q:g}'
                                            for item in shelves) + ', then measure again.')
    elif options.shelf_gain_db == 0 and (BRIGHT in flags or BLOOM in flags):
        found.append('A shelf gain of 0 dB was asked for, so there is no filter.')
    else:
        found.append('No shelf is needed.' if flags == [BALANCED] else 'No cut-only shelf fits this curve.')
    if DARK in flags:
        found.append('Do not boost the treble. Aim the tweeters at the seat, or remove some thin absorption.')
    if BRIGHT in flags:
        found.append('Bare concrete reflects treble. If the room is bare, rugs, moving blankets and panels treat the cause.')
    if JAGGED in flags:
        found.append('A broad shelf does not remove narrow peaks and dips. Look at placement and reflections first.')
    if shelves:
        left = _flags(predicted)
        if left != [BALANCED]:
            found.append(f"After the shelf these flags are still expected: {', '.join(left)}.")
        if tonality_score(predicted) <= tonality_score(before):
            found.append('The predicted score is not higher: the shelf helps one problem and costs elsewhere.')
    if window < 3:
        found.append('The points are more than about 1/4 octave apart, so NBD cannot see narrow peaks and is too low.')
    return found


def analyze_curve(curve, options=None):
    """Metrics, score, flags, verdict, shelves and the predicted result for one curve."""
    options = parse_options(options)
    curve = parse_curve(curve, options.sample_rate_hz)
    metrics, window = _measure(curve)
    flags = _flags(metrics)
    shelves = design_shelves(curve, options)
    after = _measure(apply_shelves(curve, shelves, options.sample_rate_hz))[0] if shelves else metrics
    return {
        'name': curve.name, 'score': _tidy(tonality_score(metrics), 2), 'metrics': _rounded(metrics),
        'score_parts': _rounded(score_parts(metrics)),
        'slope_in_preferred_range':
            PREFERRED_SLOPE_DB_PER_OCT[0] <= metrics['slope_db_per_oct'] <= PREFERRED_SLOPE_DB_PER_OCT[1],
        'flags': flags, 'verdict': ' '.join(_VERDICTS[flag] for flag in flags),
        'shelves': [dataclasses.asdict(item) for item in shelves],
        'predicted': {'score': _tidy(tonality_score(after), 2), 'metrics': _rounded(after)} if shelves else None,
        'advice': _advice(flags, shelves, options, window, metrics, after)}


def rank_curves(curves, options=None):
    """The analyses from best to worst score; equal scores (to 0.01) go by name."""
    curves, options = parse_request({'curves': curves, 'options': {} if options is None else (
        dataclasses.asdict(options) if isinstance(options, Options) else options)})
    rows = sorted((analyze_curve(curve, options) for curve in curves), key=lambda row: (-row['score'], row['name']))
    return [{'rank': index, **row} for index, row in enumerate(rows, 1)]


def evaluate(request):
    """The whole report for a request. The configuration is that of the best-ranked curve."""
    curves, options = parse_request(request)
    rows = rank_curves(curves, options)
    for row in rows:                        # every curve's configuration must pass, not only the one that is shown
        text = emit_camilladsp_yaml(row['name'], [Shelf(**item) for item in row['shelves']], options)
        row['camilladsp_yaml'] = text
        row['lint'] = lint_config(parse_emitted_yaml(text))
    return {'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False,
            'options': dataclasses.asdict(options), 'best': rows[0]['name'], 'curves': rows, 'note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
def _grid():
    """1/12 octave from 20 Hz, and 20 kHz."""
    return tuple(round(20 * 2 ** (step / 12), 2) for step in range(120)) + (20000.0,)


def _synthetic(name, tilt, ripple=0.8, corner_hz=28.0, bumps=()):
    """A made-up curve: 80 dB at 1 kHz, a tilt, a ripple, a bass roll-off and (Hz, dB, octaves) bumps."""
    freqs, levels = _grid(), []
    for freq in freqs:
        x = math.log2(freq / 1000)
        level = 80 + tilt * x + ripple * (0.6 * math.sin(2 * math.pi * 1.7 * x) + 0.4 * math.sin(2 * math.pi * 3.1 * x))
        level -= 10 * math.log10(1 + (corner_hz / freq) ** 8)
        level += sum(gain * math.exp(-0.5 * (math.log2(freq / center) / width) ** 2) for center, gain, width in bumps)
        levels.append(round(level, 3))
    return {'name': name, 'frequencies_hz': list(freqs), 'spl_db': levels}


def _warm(name='harman_warm'):
    return _synthetic(name, -0.9)


def _bright(name='bare_concrete'):
    return _synthetic(name, -0.05, ripple=1.4, corner_hz=38.0, bumps=((3800, 3.0, 0.7),))


PRESETS = {
    'harman_warm_balanced_2car_garage': (
        'Treated two-car garage with a smooth downward tilt', lambda: {'curves': [_warm()]}),
    'bright_bare_concrete_glare_tilt': (
        'Bare concrete and a steel door: no treble fall, glare near 4 kHz', lambda: {'curves': [_bright()]}),
    'boomy_corner_sub_bass_heavy': (
        'Subwoofer in a corner: far too much bass below 100 Hz',
        lambda: {'curves': [_synthetic('corner_sub', -0.8, corner_hz=24.0, bumps=((52, 8.5, 0.8),))]}),
    'ab_compare_flat_vs_warm_vs_bright': (
        'Three profiles of one garage, ranked',
        lambda: {'curves': [_synthetic('flat', 0.0), _warm('warm'), _bright('bright')]}),
    'unsafe_positive_tilt_boost': (
        'Asks for a treble boost', lambda: {'curves': [_warm()], 'options': {'allow_positive_tilt_boost': True}}),
    'unsafe_shelf_q_1_2': (
        'Asks for a shelf with Q 1.2', lambda: {'curves': [_bright()], 'options': {'shelf_q': 1.2}}),
}
DEFAULT_PRESET = 'harman_warm_balanced_2car_garage'


def preset_request(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise TonalityError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return PRESETS[name][1]()


def list_presets():
    return [{'name': name, 'expected': 'refused' if name.startswith('unsafe_') else 'ok', 'description': text}
            for name, (text, _) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    lines = []
    for row in report['curves']:
        metrics = row['metrics']
        lines += [f"{row['rank']}. {row['name']}: {row['score']:.1f} / 100  [{', '.join(row['flags'])}]",
                  f"   {row['verdict']}",
                  f"   slope {metrics['slope_db_per_oct']:+.2f} dB/oct, r2 {metrics['smoothness_r2']:.3f}, "
                  f"NBD {metrics['nbd_db']:.2f} dB, LFX {metrics['lfx_hz']:.1f} Hz, "
                  f"bass balance {metrics['bass_balance_db']:+.2f} dB"]
        if row['predicted']:
            after = row['predicted']['metrics']
            lines.append(f"   predicted with shelf: {row['predicted']['score']:.1f} / 100, slope "
                         f"{after['slope_db_per_oct']:+.2f} dB/oct, bass balance {after['bass_balance_db']:+.2f} dB")
        lines += [f'   - {text}' for text in row['advice']]
        lint = row['lint']
        lines.append(f"   DSP linter: {lint['verdict']}, {len(lint['violations'])} violations, "
                     f"{len(lint['warnings'])} warnings")
    return '\n'.join([*lines, report['note']])


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.preference_tonality_score_engine', allow_abbrev=False,
        description='Score and rank in-room curves, and design cut-only shelves. Read-only.',
        epilog='Exit status: 0 for a report, 2 for a refused request or unusable arguments.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET, help=f'default: {DEFAULT_PRESET}')
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true',
                        help='print the CamillaDSP configuration for the best-ranked curve')
    return parser


def main(argv=None):
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.emit_yaml:
            parser.error('--emit-yaml does not go with --list-presets')
        found = list_presets()
        print(_json({'schema_version': SCHEMA_VERSION, 'presets': found}) if options.json else '\n'.join(
            f"{item['name']:<34} {item['expected']:<8} {item['description']}" for item in found))
        return 0
    try:
        report = evaluate(preset_request(options.preset))
    except TonalityError as error:
        if options.json:
            print(_json({'schema_version': SCHEMA_VERSION, 'ok': False,
                         'error': {'code': error.code, 'message': error.message}}))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['curves'][0]['camilladsp_yaml'], end='')
    else:
        print(_json(report) if options.json else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
