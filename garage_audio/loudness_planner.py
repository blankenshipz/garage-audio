"""Cut-only loudness compensation (ISO 226:2003) and a safe SPL and headroom budget (stdlib only).

``compute_cut_only_loudness_curve`` works out how much bass and treble the ear loses at a low listening level, and
gives it back by lowering everything else. ``compute_spl_budget`` works out whether the amplifier and the speakers can
reach a level. ``plan_safe_listening`` puts both into one plan, and ``audit_loudness_plan`` checks any plan, also a
hand-made one, and never raises.

The safety rule: no gain is ever above 0 dB. Nothing here plays sound, reads a device or applies a filter: a plan holds
CamillaDSP filters as a preview.
"""
import cmath
import functools
import itertools
import math
import re

PHON, FREQ_HZ = (20.0, 90.0), (20.0, 12500.0)
# ISO 226:2003, Table 1: frequency in Hz, exponent alpha_f, transfer L_U in dB, hearing threshold T_f in dB SPL.
ISO226_TABLE = (
    (20.0, 0.532, -31.6, 78.5), (25.0, 0.506, -27.2, 68.7), (31.5, 0.480, -23.0, 59.5), (40.0, 0.455, -19.1, 51.1),
    (50.0, 0.432, -15.9, 44.0), (63.0, 0.409, -13.0, 37.5), (80.0, 0.387, -10.3, 31.5), (100.0, 0.367, -8.1, 26.5),
    (125.0, 0.349, -6.2, 22.1), (160.0, 0.330, -4.5, 17.9), (200.0, 0.315, -3.1, 14.4), (250.0, 0.301, -2.0, 11.4),
    (315.0, 0.288, -1.1, 8.6), (400.0, 0.276, -0.4, 6.2), (500.0, 0.267, 0.0, 4.4), (630.0, 0.259, 0.3, 3.0),
    (800.0, 0.253, 0.5, 2.2), (1000.0, 0.250, 0.0, 2.4), (1250.0, 0.246, -2.7, 3.5), (1600.0, 0.244, -4.1, 1.7),
    (2000.0, 0.243, -1.0, -1.3), (2500.0, 0.243, 1.7, -4.2), (3150.0, 0.243, 2.5, -6.0), (4000.0, 0.242, 1.2, -5.4),
    (5000.0, 0.242, -2.1, -1.5), (6300.0, 0.245, -7.1, 6.0), (8000.0, 0.254, -11.2, 12.6),
    (10000.0, 0.271, -10.7, 13.9), (12500.0, 0.301, -3.1, 12.3))
ISO226_FREQS_HZ = tuple(row[0] for row in ISO226_TABLE)
REFERENCE_INDEX = ISO226_FREQS_HZ.index(1000.0)
HIGH_FREQ_PHON = 80.0                       # above 4 kHz the standard covers the contours only up to here

LISTENING_SPL_DB, REFERENCE_SPL_DB, STRENGTH = (45.0, 85.0), (70.0, 85.0), (0.0, 1.0)
MAX_CUT_DB, DEFAULT_LISTENING_SPL_DB = (-24.0, 0.0), 65.0
DEFAULT_SAMPLE_RATE_HZ, SAMPLE_RATE_HZ = 48000, (44100, 192000)
FILTER_TYPES, FILTER_FREQ_HZ, FILTER_Q = ('Peaking', 'Highshelf', 'Lowshelf'), (20.0, 20000.0), (0.5, 10.0)
FILTER_KEYS = ('type', 'freq_hz', 'gain_db', 'q')
SHELF_MAX_Q = 0.707                         # a steeper shelf overshoots, which is a boost next to its corner
PEAKING_MAX_Q = 4.0                         # of the fitted filters; the contours have nothing narrower
MIN_FILTER_DB, RESPONSE_TOLERANCE_DB = 0.05, 0.01
# Where the fit starts: type, frequency, gain as a share of the deepest cut, Q.
FIT_START = (('Highshelf', 50.0, 0.4, 0.5), ('Highshelf', 200.0, 0.3, 0.5), ('Peaking', 1000.0, 0.1, 0.7),
             ('Peaking', 4000.0, 0.1, 0.7))
FIT_STEPS = (('freq_hz', 0.5), ('gain_db', 2.0), ('q', 0.4))  # largest step: logarithmic, dB, logarithmic
FIT_MIN_STEP, FIT_MAX_TRIALS, FIT_POOR_DB = 0.01, 6000, 1.0

SENSITIVITY_DB, AMP_WATTS, DISTANCE_M = (70.0, 115.0), 100_000.0, 1000.0
SPEAKER_COUNTS, BOUNDARY_GAINS_DB = (1, 2), (0.0, 3.0, 6.0)
CREST_FACTOR_DB, TARGET_SPL_DB, PRE_ATTENUATION_DB = (6.0, 20.0), (40.0, 120.0), (-60.0, 0.0)
# The limiter gets stricter as the headroom margin shrinks: (at least this margin, threshold in dBFS).
LIMITER_STEPS, LIMITER_FLOOR_DBFS = ((6.0, -1.0), (3.0, -2.0), (0.0, -3.0)), -12.0
LEVEL_DBFS = (-200.0, 0.0)
TIGHT_MARGIN_DB, LEVEL_MISMATCH_DB, LOUD_SPL_DB = 3.0, 3.0, 85.0

LISTENING_PRESETS = {
    'late_night': {
        'description': 'quiet listening while others sleep', 'listening_spl_db': 55.0, 'reference_spl_db': 80.0,
        'strength': 0.75, 'target_avg_spl_db': 55.0, 'crest_factor_db': 14.0},
    'garage_background': {
        'description': 'background music that leaves room for a conversation', 'listening_spl_db': 65.0,
        'reference_spl_db': 80.0, 'strength': 0.6, 'target_avg_spl_db': 65.0, 'crest_factor_db': 12.0},
    'focused_listening': {
        'description': 'sitting down to listen to dynamic recordings', 'listening_spl_db': 75.0,
        'reference_spl_db': 83.0, 'strength': 0.75, 'target_avg_spl_db': 75.0, 'crest_factor_db': 15.0},
    'workshop_moderate': {
        'description': 'music over light work, without power tools', 'listening_spl_db': 78.0,
        'reference_spl_db': 83.0, 'strength': 0.5, 'target_avg_spl_db': 78.0, 'crest_factor_db': 10.0},
}
CONTOUR_FIELDS = ('listening_spl_db', 'reference_spl_db', 'strength', 'max_cut_db', 'sample_rate_hz')
BUDGET_FIELDS = ('sensitivity_db_1w1m', 'amp_power_watts', 'distance_m', 'speaker_count', 'boundary_gain_db',
                 'crest_factor_db', 'target_avg_spl_db', 'thermal_power_limit_watts', 'pre_attenuation_db')
SAFETY_RULE = ('Cuts only: no filter, limiter or volume above 0 dB. If the level is not reached, listen at a lower one'
               '; do not add gain.')


class LoudnessError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _is_number(value):
    """A finite int or float; a bool is not a number, and an int too large for a float is not finite."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _within(value, limits):
    return _is_number(value) and limits[0] <= value <= limits[1]


def _number(value, field, limits, unit=''):
    if not _within(value, limits):
        raise LoudnessError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value)


def _positive(value, field, high, unit):
    if not _is_number(value) or not 0 < value <= high:
        raise LoudnessError(f'{field}: must be a number above 0 and at most {high:g}{unit}')
    return float(value)


def _sample_rate(value):
    if type(value) is not int or not _within(value, SAMPLE_RATE_HZ):
        raise LoudnessError('sample_rate_hz: must be a whole number from {} to {}'.format(*SAMPLE_RATE_HZ))
    return value


def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


def _round_down(value):
    return math.floor(value * 100) / 100 + 0.0


def _clamp(value, low, high):
    return min(max(value, low), high)


# ---- ISO 226:2003 --------------------------------------------------------------------------------
def _table_spl(index, phon):
    if index == REFERENCE_INDEX:  # the definition of the phon; the rounded constants would be 0.01 dB off
        return phon
    _, alpha, transfer, threshold = ISO226_TABLE[index]
    loudness = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** ((threshold + transfer) / 10 - 9)) ** alpha
    return 10 / alpha * math.log10(loudness) - transfer + 94


def iso226_spl_at_phon(freq_hz, phon):
    """The level in dB SPL at which a pure tone sounds as loud as ``phon`` dB SPL at 1 kHz.

    The formula of ISO 226:2003 at its 29 frequencies, and linear in log frequency between them. From 20 to 90 phon;
    above 4 kHz the standard itself stops at 80.
    """
    freq, phon = _number(freq_hz, 'freq_hz', FREQ_HZ, ' Hz'), _number(phon, 'phon', PHON)
    if freq in ISO226_FREQS_HZ:
        return _table_spl(ISO226_FREQS_HZ.index(freq), phon)
    above = next(index for index, known in enumerate(ISO226_FREQS_HZ) if known > freq)
    low, high = ISO226_FREQS_HZ[above - 1], ISO226_FREQS_HZ[above]
    share = math.log(freq / low) / math.log(high / low)
    return (1 - share) * _table_spl(above - 1, phon) + share * _table_spl(above, phon)


# ---- filters -------------------------------------------------------------------------------------
def _delays(freqs_hz, rate):
    return [cmath.exp(-2j * math.pi * freq / rate) for freq in freqs_hz]


def _response_db(band, delays, rate):
    """Magnitude in dB of one RBJ biquad, as CamillaDSP builds it from ``freq``, ``gain`` and ``q``."""
    size, omega = 10 ** (band['gain_db'] / 40), 2 * math.pi * band['freq_hz'] / rate
    cosine, alpha = math.cos(omega), math.sin(omega) / (2 * band['q'])
    if band['type'] == 'Peaking':
        b = 1 + alpha * size, -2 * cosine, 1 - alpha * size
        a = 1 + alpha / size, -2 * cosine, 1 - alpha / size
    else:  # the low shelf is the high shelf with the cosine mirrored
        side = 1 if band['type'] == 'Highshelf' else -1
        up, down, root = size + 1, (size - 1) * side, 2 * math.sqrt(size) * alpha
        b = size * (up + down * cosine + root), -2 * size * (down + up * cosine), size * (up + down * cosine - root)
        a = up - down * cosine + root, 2 * (down - up * cosine), up - down * cosine - root
    return [20 * math.log10(abs((b[0] + z * (b[1] + z * b[2])) / (a[0] + z * (a[1] + z * a[2])))) for z in delays]


def filters_response_db(filters, freqs_hz, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The summed magnitude in dB of ``{'type', 'freq_hz', 'gain_db', 'q'}`` filters at some frequencies."""
    delays, total = _delays(freqs_hz, sample_rate_hz), [0.0] * len(freqs_hz)
    for band in filters:
        total = [value + change for value, change in zip(total, _response_db(band, delays, sample_rate_hz))]
    return total


def _rms(values):
    return math.sqrt(math.fsum(value * value for value in values) / len(values))


def _moved(band, field, step, max_cut_db):
    """The band with one parameter changed, inside the limits of the fit."""
    value = band[field] + step if field == 'gain_db' else band[field] * math.exp(step)
    limits = {'freq_hz': (FILTER_FREQ_HZ[0], 16000.0), 'gain_db': (max_cut_db, 0.0),
              'q': (FILTER_Q[0], PEAKING_MAX_Q if band['type'] == 'Peaking' else SHELF_MAX_Q)}[field]
    return {**band, field: _clamp(value, *limits)}


@functools.lru_cache(maxsize=64)
def _fit(curve, max_cut_db, rate):
    """Two high shelves and two wide cuts, moved step by step until they follow the curve. Same input, same filters.

    Takes and returns tuples, so that nobody can change a remembered result.
    """
    deepest = min(curve)
    if deepest > -MIN_FILTER_DB:
        return ()
    delays = _delays(ISO226_FREQS_HZ, rate)
    bands = [{'type': kind, 'freq_hz': freq, 'gain_db': share * deepest, 'q': q} for kind, freq, share, q in FIT_START]
    responses = [_response_db(band, delays, rate) for band in bands]

    best, scale, trials = math.inf, 1.0, 0
    while scale > FIT_MIN_STEP and trials < FIT_MAX_TRIALS:
        improved = False
        for index in range(len(bands)):
            others = [math.fsum(levels) for levels in zip(*responses[:index], *responses[index + 1:])]
            left = [aim - level for aim, level in zip(curve, others)]  # what this filter has to do
            for (field, step), sign in itertools.product(FIT_STEPS, (1, -1)):
                band = _moved(bands[index], field, sign * step * scale, max_cut_db)
                if band == bands[index]:  # already at a limit
                    continue
                response, trials = _response_db(band, delays, rate), trials + 1
                score = sum((level - aim) ** 2 for level, aim in zip(response, left))
                if score < best - 1e-7:
                    best, bands[index], responses[index], improved = score, band, response, True
        if not improved:
            scale /= 2
    # Rounded here, so that the prediction uses the numbers that are shown.
    rounded = [(band['type'], _tidy(band['freq_hz'], 1), _tidy(band['gain_db'], 2), _tidy(band['q'])) for band in bands]
    return tuple(sorted((band for band in rounded if band[2] <= -MIN_FILTER_DB), key=lambda band: band[1]))


def _preview(filters):
    """CamillaDSP filters and one pipeline step for the left and right channel. Nothing is applied."""
    named = {f'loudness_{index + 1}': {'type': 'Biquad', 'parameters': {
        'type': band['type'], 'freq': band['freq_hz'], 'gain': band['gain_db'], 'q': band['q']}}
        for index, band in enumerate(filters)}
    return {'applied': False, 'filters': named,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(named)}] if named else []}


def compute_cut_only_loudness_curve(listening_spl_db, reference_spl_db=80.0, strength=0.75, max_cut_db=-12.0,
                                    sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The cuts that keep the tonal balance of ``reference_spl_db`` at the lower ``listening_spl_db``.

    The difference between the two ISO 226 contours, both relative to 1 kHz, times ``strength``. The curve is then
    moved down until its highest point is 0 dB, so the midrange gets quieter instead of the bass louder, and it is
    limited at ``max_cut_db``. At or above the reference level, there is nothing to compensate and the curve is flat.
    """
    listening = _number(listening_spl_db, 'listening_spl_db', LISTENING_SPL_DB, ' dB')
    reference = _number(reference_spl_db, 'reference_spl_db', REFERENCE_SPL_DB, ' dB')
    strength = _number(strength, 'strength', STRENGTH)
    max_cut = _number(max_cut_db, 'max_cut_db', MAX_CUT_DB, ' dB') + 0.0
    rate, notes = _sample_rate(sample_rate_hz), []
    curve, limited = [0.0] * len(ISO226_TABLE), False
    if listening >= reference:
        notes.append('The listening level is not below the reference level, so there is nothing to compensate.')
    elif strength == 0 or max_cut == 0:
        notes.append(f"{'strength' if strength == 0 else 'max_cut_db'} is 0, so nothing is compensated.")
    else:
        delta = [strength * ((_table_spl(index, listening) - listening) - (_table_spl(index, reference) - reference))
                 for index in range(len(ISO226_TABLE))]
        highest = max(delta)
        limited = min(delta) - highest < max_cut
        curve = [_clamp(_tidy(value - highest), max_cut, 0.0) for value in delta]
    filters = [dict(zip(FILTER_KEYS, band)) for band in _fit(tuple(curve), max_cut, rate)]
    predicted = filters_response_db(filters, ISO226_FREQS_HZ, rate)
    fit = _tidy(_rms([value - aim for value, aim in zip(predicted, curve)]))
    if min(curve) < 0:
        notes.append(f'The midrange gets {-curve[REFERENCE_INDEX]:.1f} dB quieter at 1 kHz. Turning the volume up by '
                     'as much sends that much more bass to the amplifier and the woofers.')
        if limited:
            notes.append(f'The full compensation is deeper than max_cut_db ({max_cut:g} dB), so the upper bass gets '
                         'less of it than the lowest.')
        if reference > HIGH_FREQ_PHON:
            notes.append(f'Above 4 kHz, ISO 226 covers the contours only up to {HIGH_FREQ_PHON:g} phon; the treble '
                         f'for a reference of {reference:g} dB is extrapolated.')
        if fit > FIT_POOR_DB:
            notes.append(f'The filters follow the curve only roughly ({fit:.1f} dB RMS).')
    if filters:
        notes.append('Pipeline channels 0 and 1 are the left and right input; map them to your own system. Keep the '
                     'protection limiter as the last filter of every output.')
    return {'applied': False, 'listening_spl_db': listening, 'reference_spl_db': reference, 'strength': strength,
            'max_cut_db': max_cut, 'sample_rate_hz': rate, 'frequencies_hz': list(ISO226_FREQS_HZ), 'curve_db': curve,
            'max_gain_db': max(curve), 'min_gain_db': min(curve), 'level_change_1khz_db': curve[REFERENCE_INDEX],
            'filters': filters, 'predicted_db': [min(0.0, _tidy(value)) for value in predicted], 'fit_rms_db': fit,
            'camilladsp_preview': _preview(filters), 'notes': notes}


# ---- SPL and headroom budget ---------------------------------------------------------------------
def _power_db(watts):
    return 10 * math.log10(watts)


def _watts(level_db):
    return float(f'{10 ** (level_db / 10):.4g}')


def compute_spl_budget(sensitivity_db_1w1m=88.0, amp_power_watts=100.0, distance_m=3.0, speaker_count=2,
                       boundary_gain_db=0.0, crest_factor_db=12.0, target_avg_spl_db=78.0,
                       thermal_power_limit_watts=None, pre_attenuation_db=0.0):
    """Whether the system reaches a level at the seat, and with how much headroom.

    Powers are per speaker, and all speakers play. The rated power is taken as the limit for peaks, without counting on
    short-term reserves. ``thermal_power_limit_watts`` is what one speaker takes continuously. ``pre_attenuation_db`` is
    digital level given up before the amplifier: full scale then no longer reaches the rated power, so it costs margin.
    """
    sensitivity = _number(sensitivity_db_1w1m, 'sensitivity_db_1w1m', SENSITIVITY_DB, ' dB')
    amp = _positive(amp_power_watts, 'amp_power_watts', AMP_WATTS, ' W')
    distance = _positive(distance_m, 'distance_m', DISTANCE_M, ' m')
    if type(speaker_count) is not int or speaker_count not in SPEAKER_COUNTS:
        raise LoudnessError('speaker_count: must be 1 or 2')
    if not _is_number(boundary_gain_db) or boundary_gain_db not in BOUNDARY_GAINS_DB:
        raise LoudnessError('boundary_gain_db: must be 0, 3 or 6 dB')
    crest = _number(crest_factor_db, 'crest_factor_db', CREST_FACTOR_DB, ' dB')
    target = _number(target_avg_spl_db, 'target_avg_spl_db', TARGET_SPL_DB, ' dB')
    thermal = thermal_power_limit_watts
    if thermal is not None:
        thermal = _positive(thermal, 'thermal_power_limit_watts', AMP_WATTS, ' W')
    attenuation = _number(pre_attenuation_db, 'pre_attenuation_db', PRE_ATTENUATION_DB, ' dB') + 0.0

    distance_loss, summing = -20 * math.log10(distance), 10 * math.log10(speaker_count)
    one_watt = sensitivity + distance_loss + summing + boundary_gain_db
    continuous = amp if thermal is None else min(amp, thermal)
    max_continuous, max_peak = one_watt + _power_db(continuous), one_watt + _power_db(amp)
    reachable, target_peak = max_peak + attenuation, target + crest
    # Compared in dB and rounded, so that a target exactly at the limit is not a deficit by floating-point noise.
    margin, amp_margin = round(reachable - target_peak, 9), round(max_peak - target_peak, 9)
    thermal_margin = None if thermal is None else round(one_watt + _power_db(thermal) - target, 9)
    clipping, overload = amp_margin < 0 or margin < 0, thermal_margin is not None and thermal_margin < 0
    needed = min(0.0, margin, 0.0 if thermal_margin is None else thermal_margin)

    limiter = next((level for least, level in LIMITER_STEPS if margin >= least), None)
    if limiter is None:
        limiter = _round_down(max(LIMITER_FLOOR_DBFS, LIMITER_STEPS[-1][1] + margin))
    trim = limiter - attenuation
    if thermal is not None:  # a full-scale programme with this crest factor stays within the thermal limit
        trim = min(trim, _power_db(thermal) - _power_db(amp) + crest - attenuation)
    trim = min(0.0, _round_down(trim))

    guidance = []
    if clipping:
        guidance.append(f'Clipping: the peaks are {-margin:.1f} dB above what the system reaches. Lower the target by '
                        f'at least {-margin:.1f} dB, sit closer, or use more sensitive speakers. Do not add gain.')
        if amp_margin >= 0:
            guidance.append('The amplifier has the power; the digital attenuation before it uses up the margin.')
    elif margin < TIGHT_MARGIN_DB:
        guidance.append(f'Only {margin:.1f} dB of headroom. More dynamic music than planned will reach the limiter.')
    if overload:
        guidance.append(f'Thermal overload: the average power is {-thermal_margin:.1f} dB above the thermal limit of '
                        f'the speakers. Lower the target by at least {-thermal_margin:.1f} dB.')
    if needed < 0:
        guidance.append(f'Attenuate by {-needed:.1f} dB in total: an average of at most '
                        f'{math.floor((target + needed) * 10) / 10:.1f} dB SPL.')
    if target >= LOUD_SPL_DB:
        guidance.append(f'An average of {target:g} dB SPL can harm hearing within hours. Limit the time or the level.')
    return {
        'inputs': {'sensitivity_db_1w1m': sensitivity, 'amp_power_watts': amp, 'distance_m': distance,
                   'speaker_count': speaker_count, 'boundary_gain_db': float(boundary_gain_db),
                   'crest_factor_db': crest, 'target_avg_spl_db': target, 'thermal_power_limit_watts': thermal,
                   'pre_attenuation_db': attenuation},
        'distance_loss_db': _tidy(distance_loss), 'speaker_summing_db': _tidy(summing),
        'spl_1w_at_seat_db': _tidy(one_watt), 'continuous_power_limit_watts': continuous,
        'max_continuous_spl_db': _tidy(max_continuous), 'max_peak_spl_db': _tidy(max_peak),
        'reachable_peak_spl_db': _tidy(reachable), 'target_peak_spl_db': _tidy(target_peak),
        'required_avg_watts': _watts(target - one_watt), 'required_peak_watts': _watts(target_peak - one_watt),
        'headroom_margin_db': _tidy(margin),
        'thermal_margin_db': None if thermal_margin is None else _tidy(thermal_margin),
        'clipping_risk': clipping, 'thermal_overload_risk': overload, 'required_attenuation_db': _tidy(needed),
        'limiter_threshold_dbfs': limiter, 'safe_volume_trim_dbfs': trim, 'guidance': guidance}


# ---- audit ---------------------------------------------------------------------------------------
MAX_DEPTH, MAX_NODES, MAX_FINDINGS, MAX_FILTERS = 32, 100_000, 100, 16
MAX_PATH, SAFE_KEY = 160, re.compile(r'[A-Za-z0-9_]{1,40}')  # what a message may repeat of a plan
RESPONSE_LOW_HZ, RESPONSE_HIGH_SHARE, RESPONSE_POINTS = 1.0, 0.49, 401  # the grid: up to this share of the rate
CHECKS = ('structure', 'finite_numbers', 'cut_only', 'filter_parameters', 'not_applied', 'limiter', 'volume_trim',
          'headroom', 'clipping', 'thermal')
# Names whose value is checked wherever they stand in a plan: {name: (check, limits, unit)}.
LIMITED = {**{name: ('cut_only', MAX_CUT_DB, ' dB') for name in ('gain_db', 'gain', 'max_gain_db', 'min_gain_db')},
           'q': ('filter_parameters', FILTER_Q, ''),
           'limiter_threshold_dbfs': ('limiter', LEVEL_DBFS, ' dBFS'),
           'safe_volume_trim_dbfs': ('volume_trim', LEVEL_DBFS, ' dBFS'),
           'headroom_margin_db': ('headroom', (0.0, 1e6), ' dB')}
SHELVES = ('Highshelf', 'Lowshelf')
# Settings somebody could copy into CamillaDSP. They may stand only where they are compared with the filters.
BLOCK_KEYS = ('camilladsp_preview', 'filters', 'mixers', 'pipeline', 'processors', 'parameters', 'delay')
BLOCK_PLACES = (('loudness', 'filters'), ('loudness', 'camilladsp_preview'))
CURVES = ('curve_db', 'predicted_db')
RISKS = {'clipping_risk': ('clipping', 'the peaks of the target are above what the system reaches'),
         'thermal_overload_risk': ('thermal', 'the average power is above the thermal limit')}
BUDGET_RESULTS = {'limiter_threshold_dbfs': 'limiter', 'safe_volume_trim_dbfs': 'volume_trim',
                  'headroom_margin_db': 'headroom', 'clipping_risk': 'clipping', 'thermal_overload_risk': 'thermal'}


def _at(where, key):
    """The place of ``key`` for a message. The plan may come from a stranger: a key that is not a plain name is not
    repeated, and a long path is cut."""
    at = f'{where}.{key}' if where else key
    if not isinstance(key, str) or not SAFE_KEY.fullmatch(key):
        at = f'{where}.<key>' if where else '<key>'
    return at if len(at) <= MAX_PATH else f'{at[:MAX_PATH - 3]}...'


class _Audit:
    def __init__(self):
        self.violations, self.warnings, self.failed, self.nodes = [], [], set(), 0

    def fail(self, check, message):
        self.failed.add(check)
        if len(self.violations) < MAX_FINDINGS and message not in self.violations:
            self.violations.append(message)

    def limit(self, value, where, check, limits, unit=''):
        if not _within(value, limits):
            reason = f', not {value:g}' if _is_number(value) else ''
            if check == 'headroom' and reason:
                self.fail(check, f'{where}: must not be negative{reason}')
                return
            if check == 'cut_only' and reason and value > 0:
                reason += ' (a boost)'
            self.fail(check, f'{where}: must be a finite number from {limits[0]:g} to {limits[1]:g}{unit}{reason}')

    def sweep(self, value, where='', path=()):
        """Check every value with a known name, wherever it is: these numbers are what somebody would copy."""
        self.nodes += 1
        if len(path) > MAX_DEPTH or self.nodes > MAX_NODES:
            raise ValueError('too deep or too large')
        if isinstance(value, dict):
            if value.get('type') in SHELVES and _is_number(value.get('q')) and value['q'] > SHELF_MAX_Q:
                self.fail('cut_only', f"{_at(where, 'q')}: a shelf needs a Q of at most {SHELF_MAX_Q:g}; a steeper one "
                                      'boosts next to its corner')
            for key, item in value.items():
                at, here = _at(where, key), (*path, key)
                if key in BLOCK_KEYS and here[:2] not in BLOCK_PLACES:
                    self.fail('filter_parameters', f'{at}: only loudness.filters and loudness.camilladsp_preview may '
                                                   'hold filters or other DSP settings')
                if key in LIMITED:
                    self.limit(item, at, *LIMITED[key])
                elif key in CURVES:
                    for index, level in enumerate(item if isinstance(item, (list, tuple)) else [item]):
                        self.limit(level, f'{at}[{index}]', 'cut_only', LEVEL_DBFS, ' dB')
                elif key in RISKS and item is not False:
                    check, meaning = RISKS[key]
                    self.fail(check, f'{at}: {meaning if item is True else "must be false"}')
                elif key == 'scale' and item not in (None, 'dB'):
                    self.fail('cut_only', f'{at}: must be dB; a linear gain cannot be compared with 0 dB')
                elif key == 'applied' and item is not False:
                    self.fail('not_applied', f'{at}: must be false; a plan is only a preview')
                self.sweep(item, at, here)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                self.sweep(item, f'{where}[{index}]', (*path, index))
        elif type(value) in (int, float) and not _is_number(value):
            self.fail('finite_numbers', f'{where}: is not a finite number')

    def filters(self, filters, rate):
        """The parts of the filters that the sweep cannot see, and what they do together."""
        if not isinstance(filters, (list, tuple)) or len(filters) > MAX_FILTERS:
            self.fail('filter_parameters', f'loudness.filters: must be a list of at most {MAX_FILTERS} filters')
            return False
        good = True
        for index, band in enumerate(filters):
            at = f'loudness.filters[{index}]'
            if not isinstance(band, dict) or set(band) != set(FILTER_KEYS):
                self.fail('filter_parameters', f"{at}: must have exactly {', '.join(FILTER_KEYS)}")
                good = False
                continue
            if not isinstance(band['type'], str) or band['type'] not in FILTER_TYPES:
                self.fail('filter_parameters', f"{at}.type: must be one of {', '.join(FILTER_TYPES)}")
                good = False
            self.limit(band['freq_hz'], f'{at}.freq_hz', 'filter_parameters', FILTER_FREQ_HZ, ' Hz')
            good = good and all(_within(band[key], limits) for key, limits in (
                ('freq_hz', FILTER_FREQ_HZ), ('gain_db', MAX_CUT_DB), ('q', FILTER_Q)))
        if good:  # a steep shelf overshoots above 0 dB although its gain is negative
            # Also outside 20 Hz to 20 kHz: that is where a shelf with its corner at the edge overshoots.
            span, last = RESPONSE_HIGH_SHARE * rate / RESPONSE_LOW_HZ, RESPONSE_POINTS - 1
            freqs = [RESPONSE_LOW_HZ * span ** (index / last) for index in range(RESPONSE_POINTS)]
            highest = max(filters_response_db(filters, freqs, rate))
            if highest > RESPONSE_TOLERANCE_DB:
                self.fail('cut_only', f'loudness.filters: together they boost by up to {highest:.2f} dB; a shelf needs '
                                      f'a Q of at most {SHELF_MAX_Q:g}')
        return good

    def loudness(self, loudness):
        freqs, curve = loudness.get('frequencies_hz'), loudness.get('curve_db')
        if not isinstance(curve, (list, tuple)) or not curve or not isinstance(freqs, (list, tuple)) \
                or len(freqs) != len(curve):
            self.fail('structure', 'loudness: frequencies_hz and curve_db must be lists of the same length')
        rate = loudness.get('sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ)
        try:
            _sample_rate(rate)
        except LoudnessError as error:
            self.fail('filter_parameters', f'loudness.{error}')
            rate = DEFAULT_SAMPLE_RATE_HZ
        good, preview = self.filters(loudness.get('filters'), rate), loudness.get('camilladsp_preview')
        if preview is None:  # a contour calculated in the dashboard has no preview; its filters are checked above
            return
        if not isinstance(preview, dict):
            self.fail('structure', 'loudness.camilladsp_preview: must be a dict')
            return
        if 'applied' not in preview:
            self.fail('not_applied', 'loudness.camilladsp_preview.applied: must be false')
        if good and {**preview, 'applied': False} != _preview(loudness['filters']):
            self.fail('filter_parameters', 'loudness.camilladsp_preview: does not match loudness.filters')

    def budget(self, budget):
        for key, check in BUDGET_RESULTS.items():
            if key not in budget:
                self.fail(check, f'budget.{key}: is missing')
        inputs = budget.get('inputs')
        if inputs is None:
            for check in BUDGET_RESULTS.values():  # what the budget says about itself does not count
                self.fail(check, 'budget.inputs: is missing, so the budget could not be calculated again')
            return None
        if not isinstance(inputs, dict) or set(inputs) != set(BUDGET_FIELDS):
            self.fail('structure', f"budget.inputs: must have exactly {', '.join(BUDGET_FIELDS)}")
            return None
        try:
            expected = compute_spl_budget(**inputs)
        except LoudnessError as error:
            self.fail('structure', f'budget.inputs.{error}')
            return None
        for key, check in BUDGET_RESULTS.items():
            stated, right = budget.get(key), expected[key]
            if key in RISKS:
                if right:
                    self.fail(check, f'budget.{key}: {RISKS[key][1]}')
            elif _is_number(stated) and stated > right + RESPONSE_TOLERANCE_DB:  # stricter is fine
                self.fail(check, f'budget.{key}: {stated:g} is more than the inputs allow ({right:g})')
        return expected

    def advice(self, loudness, budget):
        """What is allowed but needs attention."""
        margin, target = budget['headroom_margin_db'], budget['inputs']['target_avg_spl_db']
        level, change = loudness.get('listening_spl_db'), loudness.get('level_change_1khz_db')
        if 0 <= margin < TIGHT_MARGIN_DB:
            self.warnings.append(f'Only {margin:.1f} dB of headroom is left.')
        if _is_number(change) and change < 0 <= margin and margin + change < 0:
            self.warnings.append(f'The loudness cuts take {-change:.1f} dB at 1 kHz, more than the headroom of '
                                 f'{margin:.1f} dB: the target level is not reached cleanly with them.')
        if _is_number(level) and abs(level - target) > LEVEL_MISMATCH_DB:
            self.warnings.append(f'The loudness curve is for {level:g} dB, but the target is {target:g} dB.')
        if target >= LOUD_SPL_DB:
            self.warnings.append(f'An average of {target:g} dB SPL can harm hearing within hours.')

    def plan(self, plan):
        self.sweep(plan)
        parts = [plan.get(name) for name in ('loudness', 'budget')]
        for name, part in zip(('loudness', 'budget'), parts):
            if not isinstance(part, dict):
                self.fail('structure', f'{name}: is missing or not a dict')
        loudness, budget = (part if isinstance(part, dict) else {} for part in parts)
        if 'applied' not in plan and 'applied' not in loudness:  # a contour next to a budget states it itself
            self.fail('not_applied', 'applied: is missing; it must be false')
        self.loudness(loudness)
        expected = self.budget(budget)
        if expected:
            self.advice(loudness, expected)


def audit_loudness_plan(plan):
    """Check a plan against the fixed limits: ``{'safe', 'violations', 'warnings', 'checks'}``.

    The plan may come from ``plan_safe_listening``, also as printed with ``--json``, or from anywhere else. What it says
    about its own safety is ignored, and the budget is calculated again from its inputs. This never raises: what cannot
    be read is a violation. ``checks`` says for each group of limits whether it passed.
    """
    audit = _Audit()
    try:
        if isinstance(plan, dict) and isinstance(plan.get('plan'), dict) and set(plan) <= {'ok', 'plan'}:
            plan = plan['plan']
        if isinstance(plan, dict):
            audit.plan(plan)
        else:
            audit.failed.update(CHECKS)
            audit.violations.append('the plan must be a dict')
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        audit.failed.update(CHECKS)
        audit.violations.append(f'the plan could not be read completely ({type(error).__name__})')
    return {'safe': not audit.violations, 'violations': list(dict.fromkeys(audit.violations))[:MAX_FINDINGS],
            'warnings': list(dict.fromkeys(audit.warnings))[:MAX_FINDINGS],
            'checks': {name: name not in audit.failed for name in CHECKS}}


# ---- plan ----------------------------------------------------------------------------------------
def plan_safe_listening(preset=None, **kwargs):
    """Loudness cuts, headroom budget and safety audit in one plan. Nothing is applied.

    ``kwargs`` are the parameters of the two calculations. They win over the preset; None counts as not given. Without
    a preset, the target level is the listening level unless it is given. A plan that the system cannot play safely is
    still returned, with ``safety['safe']`` false and what to change in ``budget['guidance']``.
    """
    if preset is not None and (not isinstance(preset, str) or preset not in LISTENING_PRESETS):
        raise LoudnessError(f"preset: must be one of {', '.join(LISTENING_PRESETS)}", 'unknown_preset')
    unknown = sorted(set(kwargs) - {*CONTOUR_FIELDS, *BUDGET_FIELDS})
    if unknown:
        raise LoudnessError(f"unknown setting: {', '.join(unknown)}")
    settings = {'listening_spl_db': DEFAULT_LISTENING_SPL_DB, **LISTENING_PRESETS.get(preset, {}),
                **{key: value for key, value in kwargs.items() if value is not None}}
    description = settings.pop('description', None)
    settings.setdefault('target_avg_spl_db', settings['listening_spl_db'])
    budget = compute_spl_budget(**{key: settings[key] for key in BUDGET_FIELDS if key in settings})
    loudness = compute_cut_only_loudness_curve(**{key: settings[key] for key in CONTOUR_FIELDS if key in settings})
    plan = {'applied': False, 'preset': preset, 'description': description, 'loudness': loudness, 'budget': budget,
            'headroom_with_loudness_db': _tidy(budget['headroom_margin_db'] + loudness['level_change_1khz_db']),
            'notes': ['The levels are calculated, not measured. Check them with a sound level meter, starting at a low '
                      'volume.'],
            'safety_rule': SAFETY_RULE}
    plan['safety'] = audit_loudness_plan(plan)
    return plan


# ---- command line --------------------------------------------------------------------------------
# The option (as argparse stores it) of every parameter.
OPTIONS = {'listening_spl_db': 'listening_spl', 'reference_spl_db': 'reference_spl', 'strength': 'strength',
           'max_cut_db': 'max_cut_db', 'sensitivity_db_1w1m': 'sensitivity', 'amp_power_watts': 'amp_watts',
           'distance_m': 'distance_m', 'speaker_count': 'speaker_count', 'boundary_gain_db': 'boundary_db',
           'crest_factor_db': 'crest_db', 'target_avg_spl_db': 'target_spl',
           'thermal_power_limit_watts': 'thermal_watts', 'pre_attenuation_db': 'pre_attenuation_db'}
SHOWN_HZ = (20.0, 31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 12500.0)


def error_payload(error):
    """{'code', 'message'} of a LoudnessError."""
    return {'code': error.code, 'message': str(error)}


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio loudness`` action, or LoudnessError."""
    given = {field: getattr(args, option, None) for field, option in OPTIONS.items()}
    given = {field: value for field, value in given.items() if value is not None}
    if action == 'contour':
        return {'ok': True, 'contour': compute_cut_only_loudness_curve(
            **{'listening_spl_db': DEFAULT_LISTENING_SPL_DB, **given})}
    if action == 'budget':
        return {'ok': True, 'budget': compute_spl_budget(**given)}
    plan = plan_safe_listening(args.preset, **given)
    return {'ok': plan['safety']['safe'], 'plan': plan}


def _format_contour(contour):
    lines = [f"Loudness compensation for {contour['listening_spl_db']:g} dB, balanced as at "
             f"{contour['reference_spl_db']:g} dB, strength {contour['strength']:g}. Nothing was applied."]
    if contour['min_gain_db'] < 0:
        curve = dict(zip(contour['frequencies_hz'], contour['curve_db']))
        lines += [f'  {freq:>7g} Hz  {curve[freq]:6.1f} dB' for freq in SHOWN_HZ]
    else:
        lines.append('  Flat: 0 dB at every frequency')
    lines += [f"  Filter: {band['type']}, {band['freq_hz']:g} Hz, {band['gain_db']:g} dB, Q {band['q']:g}"
              for band in contour['filters']]
    if contour['filters']:
        lines.append(f"The filters follow the curve within {contour['fit_rms_db']:.2f} dB RMS")
    return lines + [f'Note: {note}' for note in contour['notes']]


def _format_budget(budget):
    inputs, thermal = budget['inputs'], budget['inputs']['thermal_power_limit_watts']
    count = inputs['speaker_count']
    lines = [f"SPL budget for {count} speaker{'s' if count > 1 else ''} at {inputs['distance_m']:g} m: "
             f"{inputs['sensitivity_db_1w1m']:g} dB (1 W, 1 m), {inputs['amp_power_watts']:g} W each",
             f"  1 W at the seat: {budget['spl_1w_at_seat_db']:.1f} dB (distance {budget['distance_loss_db']:+.1f}, "
             f"speakers {budget['speaker_summing_db']:+.1f}, boundary {inputs['boundary_gain_db']:+.1f})",
             f"  Maximum: {budget['max_continuous_spl_db']:.1f} dB continuous, {budget['reachable_peak_spl_db']:.1f} "
             'dB peak' + (f" after {inputs['pre_attenuation_db']:g} dB digital attenuation"
                       if inputs['pre_attenuation_db'] else ''),
             f"  Target: {inputs['target_avg_spl_db']:g} dB average, {budget['target_peak_spl_db']:g} dB peak",
             f"  Power needed per speaker: {budget['required_avg_watts']:.3g} W average, "
             f"{budget['required_peak_watts']:.3g} W peak",
             f"  Headroom margin: {budget['headroom_margin_db']:.1f} dB",
             f"  Clipping risk: {'YES' if budget['clipping_risk'] else 'no'}. Thermal overload risk: "
             + ('not checked, no limit given' if thermal is None
                else 'YES' if budget['thermal_overload_risk'] else 'no'),
             f"  Limiter threshold: {budget['limiter_threshold_dbfs']:g} dBFS. Highest digital volume: "
             f"{budget['safe_volume_trim_dbfs']:g} dBFS"]
    return lines + [f'Advice: {text}' for text in budget['guidance']]


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'contour':
        lines = _format_contour(report['contour'])
    elif action == 'budget':
        lines = _format_budget(report['budget'])
    else:
        plan = report['plan']
        lines = [f"Listening plan: {plan['preset'] or 'custom'}"
                 + (f" ({plan['description']})" if plan['description'] else ''),
                 *_format_contour(plan['loudness']), *_format_budget(plan['budget']),
                 f"Headroom left after the loudness cuts: {plan['headroom_with_loudness_db']:.1f} dB",
                 f"Safety audit: {'passed' if plan['safety']['safe'] else 'FAILED'}",
                 *(f'  - {text}' for text in plan['safety']['violations']),
                 *(f'Warning: {text}' for text in plan['safety']['warnings']),
                 *(f'Note: {note}' for note in plan['notes'])]
    return '\n'.join([*lines, SAFETY_RULE])
