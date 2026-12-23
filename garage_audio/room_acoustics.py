"""Room modes, boundary interference (SBIR), and what a measured peak or dip probably is (stdlib only).

``analyze_room_modes`` and ``analyze_sbir`` predict from distances, ``classify_measurement_features`` compares a
measurement with those predictions, and ``recommend_placement`` suggests where to put things. The predictions
are estimates for a rigid, empty, rectangular room. Nothing here plays sound, reads a device or applies a filter.

The safety rule: a null is never boosted. Every dip gets an action that moves something or looks further, and
``do_not_boost``. A peak caused by a room mode may be cut; nothing here ever suggests a gain above 0 dB.
"""
import bisect
import math
import statistics

from .target_curves import MAX_MEASUREMENT_BYTES, TargetCurveError, load_measurement, read_json_file

SPEED_OF_SOUND_MPS, METERS_PER_FOOT = 343.0, 0.3048
ROOM_M, BOUNDARY_M = (1.0, 50.0), (0.05, 50.0)
MAX_FREQ_HZ, SPEED_MPS, RT60_S = (20.0, 1000.0), (300.0, 400.0), (0.05, 10.0)
DEFAULT_RT60_S = 0.5                        # a sparsely furnished garage; used when no RT60 is given
MAX_COUNTED_MODES, MAX_LISTED_MODES = 500_000, 5000
CLOSE = 0.05                                # modes, nulls and dimension ratios this near each other coincide
STAGGER = 1.25                              # two boundary distances should differ by at least this factor
MAX_SUBS = 4

# (middle / smallest, largest / smallest). A simplified outline drawn around the well-known good ratios, not a
# digitized copy of the figure Bolt published in 1946.
BOLT_POLYGON = ((1.10, 1.20), (1.30, 1.45), (1.55, 1.85), (1.70, 2.25), (1.65, 2.60), (1.45, 2.60), (1.25, 2.05),
                (1.10, 1.50))

ANALYSED_HZ = (10.0, 2000.0)                # features outside have nothing to do with modes or boundaries
BASELINE_OCTAVES, GRID_PER_OCTAVE = 1.0, 24
PEAK_DB, DIP_DB = (0.5, 40.0), (-60.0, -0.5)
# How far from a prediction a feature may be, and how much an exact hit counts. At the tolerance it counts half.
MATCHING = {'axial': (0.06, 1.0), 'tangential': (0.04, 0.7), 'oblique': (0.025, 0.5), 'sbir': (0.06, 1.0)}
MAX_OTHER_MATCHES = 4

SAFETY_RULE = ('Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or listener. '
               'Correct peaks with cuts only.')
# classification: (action, do_not_boost)
CLASSES = {
    'room_mode_peak': ('cut_only_peq_candidate', False),
    'sbir_null': ('reposition_only', True),
    'modal_null': ('reposition_only', True),
    'unexplained_peak': ('inspect', False),
    'unexplained_dip': ('investigate_or_reposition', True),
}
KINDS = {1: 'axial', 2: 'tangential', 3: 'oblique'}
DIMENSIONS = ('length', 'width', 'height')

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class RoomAcousticsError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.code = code


# ---- validation and units ------------------------------------------------------------------------
def _number(value, field, low, high, unit=''):
    """A float within the limits. NaN and infinity fail the comparison too."""
    if type(value) not in (int, float) or not low <= value <= high:
        raise RoomAcousticsError(f'{field}: must be a number from {low:g} to {high:g}{unit}')
    return float(value)


def _distance(value, field, limits):
    low, high = limits
    return _number(value, field, low, high, f' m ({low / METERS_PER_FOOT:.3g} to {high / METERS_PER_FOOT:.4g} ft)')


def feet_to_meters(feet):
    return _number(feet, 'feet', -1e9, 1e9) * METERS_PER_FOOT


def meters_to_feet(meters):
    return _number(meters, 'meters', -1e9, 1e9) / METERS_PER_FOOT


def _tidy(value, digits=2):
    return round(value, digits) + 0.0  # no -0.0


def _both(meters):
    return f'{meters:.2f} m ({meters / METERS_PER_FOOT:.1f} ft)'


def _apart(first, second):
    """Relative difference, as a share of the smaller value."""
    return abs(first - second) / min(first, second)


def _is_close(first, second):
    return _apart(first, second) <= CLOSE + 1e-9


def _room(length_m, width_m, height_m):
    return tuple(_distance(value, f'{name}_m', ROOM_M)
                 for name, value in zip(DIMENSIONS, (length_m, width_m, height_m)))


# ---- room modes ----------------------------------------------------------------------------------
def _modes(room, max_freq_hz, speed):
    """Every mode (exact frequency, indices) up to the limit, not sorted."""
    limit = (2 * max_freq_hz / speed) ** 2 * (1 + 1e-12)
    length, width, height = room
    found = []
    nx = 0
    while (x := (nx / length) ** 2) <= limit:
        ny = 0
        while (xy := x + (ny / width) ** 2) <= limit:
            nz = 0
            while (total := xy + (nz / height) ** 2) <= limit:
                if total:
                    found.append((speed / 2 * math.sqrt(total), (nx, ny, nz)))
                nz += 1
            ny += 1
        nx += 1
    return found


def _describe_mode(freq, indices):
    kind = KINDS[sum(1 for index in indices if index)]
    axis = next(name for name, index in zip(DIMENSIONS, indices) if index) if kind == 'axial' else None
    return {'label': '({},{},{})'.format(*indices), 'indices': list(indices), 'frequency_hz': _tidy(freq),
            'kind': kind, 'axis': axis}


def _inside(polygon, x, y):
    """Whether the point is within the polygon (even-odd rule)."""
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _ratios(room):
    small, middle, large = sorted(room)
    x, y = middle / small, large / small
    in_bolt = _inside(BOLT_POLYGON, x, y)
    walker = 1.1 * x <= y <= 4.5 * x - 4 and x < 3 and y < 3
    return {'normalized': [1.0, _tidy(x, 3), _tidy(y, 3)], 'middle_to_smallest': _tidy(x, 3),
            'largest_to_smallest': _tidy(y, 3), 'in_bolt_area': in_bolt, 'meets_walker_criterion': walker,
            'message': f'1 : {x:.2f} : {y:.2f} is {"inside" if in_bolt else "outside"} the approximate Bolt area. '
                       'This says how evenly the lowest modes are spread, not whether the room sounds good.'}


def _bonello(frequencies, max_freq_hz):
    """Modes per 1/3-octave band, for the bands from the lowest mode up that lie wholly below the limit."""
    bands, failing = [], []
    if frequencies:
        def edge(index):
            return 1000 * 2 ** ((index - 0.5) / 3)
        index = math.floor(3 * math.log2(frequencies[0] / 1000) + 0.5)
        while edge(index + 1) <= max_freq_hz:
            count = bisect.bisect_left(frequencies, edge(index + 1)) - bisect.bisect_left(frequencies, edge(index))
            band = {'center_hz': _tidy(1000 * 2 ** (index / 3), 1), 'low_hz': _tidy(edge(index)),
                    'high_hz': _tidy(edge(index + 1)), 'mode_count': count}
            if bands and count < bands[-1]['mode_count']:
                failing.append({'center_hz': band['center_hz'], 'mode_count': count,
                                'previous_mode_count': bands[-1]['mode_count']})
            bands.append(band)
            index += 1
    # With fewer than two whole bands there is nothing to compare.
    return {'passes': not failing if len(bands) > 1 else None, 'bands': bands, 'failing_bands': failing}


def _axial_clusters(axial, schroeder_hz):
    """Pairs of axial modes of different axes within 5% of each other. ``axial`` is sorted."""
    pairs = []
    for index, (freq, indices) in enumerate(axial):
        for other, others in axial[index + 1:]:
            if not _is_close(freq, other):
                break
            first, second = _describe_mode(freq, indices), _describe_mode(other, others)
            if first['axis'] != second['axis']:
                pairs.append({'modes': [first['label'], second['label']], 'axes': [first['axis'], second['axis']],
                              'frequencies_hz': [first['frequency_hz'], second['frequency_hz']],
                              'difference_pct': _tidy(100 * _apart(freq, other)),
                              'coincident': first['frequency_hz'] == second['frequency_hz'],
                              'below_schroeder': freq <= schroeder_hz})
    return pairs


def _ratio_warnings(room):
    """Two dimensions with a whole-number ratio, within 5%."""
    named, found = list(zip(DIMENSIONS, room)), []
    for index, first in enumerate(named):
        for second in named[index + 1:]:
            (big_name, big), (small_name, small) = (first, second) if first[1] >= second[1] else (second, first)
            whole = round(big / small)
            if not _is_close(big / small, whole):
                continue
            relation = f'{big_name} is {"" if math.isclose(big / small, whole) else "about "}' + \
                       (f'the same as {small_name}' if whole == 1 else f'{whole} times {small_name}')
            found.append({'dimensions': [big_name, small_name], 'ratio': _tidy(big / small, 3), 'whole_number': whole,
                          'exact': math.isclose(big / small, whole),
                          'message': f'The {relation}: their axial modes pile up at the same frequencies.'})
    return found


def analyze_room_modes(length_m, width_m, height_m, *, max_freq_hz=300.0, speed_of_sound_mps=SPEED_OF_SOUND_MPS,
                       rt60_s=None):
    """The modes of a rectangular room and how well they are spread. JSON-ready; same input, same result.

    At most 5000 modes are listed, the lowest ones; every count includes all of them.
    """
    room = length, width, height = _room(length_m, width_m, height_m)
    max_freq = _number(max_freq_hz, 'max_freq_hz', *MAX_FREQ_HZ, ' Hz')
    speed = _number(speed_of_sound_mps, 'speed_of_sound_mps', *SPEED_MPS, ' m/s')
    rt60 = DEFAULT_RT60_S if rt60_s is None else _number(rt60_s, 'rt60_s', *RT60_S, ' s')
    volume, surface = length * width * height, 2 * (length * width + length * height + width * height)
    waves = max_freq / speed
    if 4 * math.pi / 3 * volume * waves ** 3 + math.pi / 4 * surface * waves ** 2 + sum(room) / 2 * waves \
            > MAX_COUNTED_MODES:
        raise RoomAcousticsError(f'max_freq_hz: this room has more than {MAX_COUNTED_MODES} modes up to {max_freq:g} '
                                 'Hz; choose a lower limit')
    # Rounded before sorting, so that rounding errors do not decide the order of modes that coincide.
    found = sorted(_modes(room, max_freq, speed), key=lambda mode: (_tidy(mode[0]), mode[1]))
    listed = [_describe_mode(*mode) for mode in found[:MAX_LISTED_MODES]]
    schroeder = 2000 * math.sqrt(rt60 / volume)

    counts = dict.fromkeys(KINDS.values(), 0)
    for _, indices in found:
        counts[KINDS[sum(1 for index in indices if index)]] += 1
    same = {}
    for mode in listed:
        same.setdefault(mode['frequency_hz'], []).append(mode['label'])
    degenerate = [{'frequency_hz': freq, 'modes': labels} for freq, labels in same.items() if len(labels) > 1]
    clusters = _axial_clusters([mode for mode in found if mode[1].count(0) == 2], schroeder)
    ratio_warnings = _ratio_warnings(room)
    ratios, bonello = _ratios(room), _bonello(sorted(freq for freq, _ in found), max_freq)

    warnings = [item['message'] for item in ratio_warnings]
    warnings += [f"Axial modes {pair['modes'][0]} and {pair['modes'][1]} "
                 f"{'coincide' if pair['coincident'] else 'are close'} at {pair['frequencies_hz'][0]:g} Hz"
                 f"{'' if pair['coincident'] else ' and {:g} Hz'.format(pair['frequencies_hz'][1])}."
                 for pair in clusters if pair['below_schroeder']]
    if bonello['failing_bands']:
        warnings.append('The mode count falls from one 1/3-octave band to the next at '
                        + ', '.join(f"{band['center_hz']:g} Hz" for band in bonello['failing_bands'])
                        + ' (Bonello check).')
    if not ratios['in_bolt_area']:
        warnings.append('The room proportions are outside the approximate Bolt area.')
    return {
        'dimensions_m': {name: _tidy(value, 4) for name, value in zip(DIMENSIONS, room)},
        'volume_m3': _tidy(volume, 3), 'max_freq_hz': max_freq, 'speed_of_sound_mps': speed,
        'lowest_mode_hz': _tidy(speed / 2 / max(room)),
        'mode_count': len(found), 'mode_counts': counts, 'modes_truncated': len(found) > len(listed), 'modes': listed,
        'ratios': ratios, 'bonello': bonello,
        'schroeder': {'frequency_hz': _tidy(schroeder), 'rt60_s': rt60,
                      'rt60_source': 'default_estimate' if rt60_s is None else 'given'},
        'axial_clusters': clusters, 'degenerate_modes': degenerate, 'ratio_warnings': ratio_warnings,
        'warnings': warnings, 'safety_rule': SAFETY_RULE}


# ---- speaker-boundary interference ---------------------------------------------------------------
def _sbir(distances, speed):
    """The report for (boundary, distance) pairs."""
    boundaries = [{'boundary': name, 'distance_m': _tidy(distance, 4), 'null_hz': _tidy(speed / (4 * distance)),
                   'reinforcement_hz': _tidy(speed / (2 * distance))} for name, distance in distances]
    coincidences = []
    for index, (name, distance) in enumerate(distances):
        for other, second in distances[index + 1:]:
            if _is_close(distance, second):
                coincidences.append({
                    'boundaries': [name, other], 'difference_pct': _tidy(100 * _apart(distance, second)),
                    'null_hz': [_tidy(speed / (4 * distance)), _tidy(speed / (4 * second))],
                    'recommendation': f'The {name.replace("_", " ")} and the {other.replace("_", " ")} are almost '
                                      'equally far away, so their nulls add up to one deeper dip. Use asymmetric '
                                      f'offsets: make one distance at least {STAGGER:g} times the other. '
                                      'Do not boost the dip.'})
    return {'speed_of_sound_mps': speed, 'boundaries': boundaries, 'coincidences': coincidences,
            'warnings': [item['recommendation'] for item in coincidences], 'safety_rule': SAFETY_RULE}


def analyze_sbir(front_wall_m, side_wall_m=None, floor_m=None, ceiling_m=None, *,
                 speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """First null c/(4d) and first reinforcement c/(2d) for every distance from the driver's acoustic centre."""
    distances = [('front_wall', _distance(front_wall_m, 'front_wall_m', BOUNDARY_M))]
    distances += [(name, _distance(value, f'{name}_m', BOUNDARY_M)) for name, value in (
        ('side_wall', side_wall_m), ('floor', floor_m), ('ceiling', ceiling_m)) if value is not None]
    return _sbir(distances, _number(speed_of_sound_mps, 'speed_of_sound_mps', *SPEED_MPS, ' m/s'))


# ---- classification of a measurement -------------------------------------------------------------
def _measured(freqs_hz, db):
    if db is not None:
        if isinstance(freqs_hz, dict):
            raise RoomAcousticsError('measurement: give an object or two lists, not both', 'invalid_measurement')
        freqs_hz = {'freqs_hz': freqs_hz, 'db': db}
    try:
        return load_measurement(freqs_hz)
    except TargetCurveError as error:
        raise RoomAcousticsError(str(error), error.code) from None


def _interpolate(xs, ys, x):
    index = bisect.bisect_left(xs, x)
    if index == 0 or index == len(xs):
        return ys[0] if index == 0 else ys[-1]
    share = (x - xs[index - 1]) / (xs[index] - xs[index - 1])
    return ys[index - 1] + share * (ys[index] - ys[index - 1])


def _baseline(octaves, levels):
    """The running median over one octave to each side, on an even grid in log frequency.

    Near an end the window shrinks on both sides alike, so that a slope there does not look like a feature.
    """
    count = max(2, math.ceil((octaves[-1] - octaves[0]) * GRID_PER_OCTAVE) + 1)
    step = (octaves[-1] - octaves[0]) / (count - 1)
    grid = [octaves[0] + step * index for index in range(count)]
    even = [_interpolate(octaves, levels, x) for x in grid]
    reach = round(BASELINE_OCTAVES * GRID_PER_OCTAVE)
    smooth = []
    for index in range(count):
        side = min(reach, index, count - 1 - index)
        smooth.append(statistics.median(even[index - side:index + side + 1]))
    return [_interpolate(grid, smooth, x) for x in octaves]


def _turning_points(values, swing):
    """Indices of alternating highs and lows that differ by at least ``swing``, with both ends of the list."""
    points, low, high, rising = [0], 0, 0, None
    for index, value in enumerate(values):
        if value > values[high]:
            high = index
        if value < values[low]:
            low = index
        if rising is not False and values[high] - value >= swing:  # the high before this fall is final
            points.append(high)
            rising, low = False, index
        elif rising is not True and value - values[low] >= swing:
            points.append(low)
            rising, high = True, index
        if rising is True:
            low = index
        elif rising is False:
            high = index
    points += [high if rising else low, len(values) - 1]
    return sorted(set(points))


def _predictions(room_analysis, sbir_analysis):
    """(modes, boundaries) from the two reports; modes only up to the Schroeder frequency."""
    try:
        modes = [] if room_analysis is None else [
            {'type': 'room_mode', 'label': mode['label'], 'kind': mode['kind'], 'axis': mode['axis'],
             'predicted_hz': _number(mode['frequency_hz'], 'frequency_hz', 0.1, 1e5)}
            for mode in room_analysis['modes'] if mode['frequency_hz'] <= room_analysis['schroeder']['frequency_hz']]
        if any(mode['kind'] not in KINDS.values() for mode in modes):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise RoomAcousticsError('room_analysis: must be a result of analyze_room_modes') from None
    try:
        boundaries = [] if sbir_analysis is None else [
            {'type': 'sbir', 'boundary': item['boundary'], 'distance_m': item['distance_m'],
             'null_hz': _number(item['null_hz'], 'null_hz', 0.1, 1e5),
             'reinforcement_hz': _number(item['reinforcement_hz'], 'reinforcement_hz', 0.1, 1e5)}
            for item in sbir_analysis['boundaries']]
    except (KeyError, TypeError, ValueError):
        raise RoomAcousticsError('sbir_analysis: must be a result of analyze_sbir') from None
    return modes, boundaries


def _matches(freq, peak, modes, boundaries):
    """What was predicted near this frequency, the best match first."""
    candidates = [(mode, mode['kind']) for mode in modes]
    candidates += [({'type': 'sbir_reinforcement' if peak else 'sbir_null', 'boundary': item['boundary'],
                     'distance_m': item['distance_m'],
                     'predicted_hz': item['reinforcement_hz' if peak else 'null_hz']}, 'sbir') for item in boundaries]
    found = []
    for candidate, kind in candidates:
        tolerance, weight = MATCHING[kind]
        off = freq / candidate['predicted_hz'] - 1
        if abs(off) <= tolerance:
            found.append({**candidate, 'difference_pct': _tidy(100 * off),
                          'score': _tidy(weight * (1 - abs(off) / tolerance / 2), 3)})
    # A boundary wins a draw; then the lower frequency.
    return sorted(found, key=lambda item: (-item['score'], item['type'] == 'room_mode', item['predicted_hz'],
                                           item.get('label', item.get('boundary'))))


def _guidance(classification, match):
    if classification == 'room_mode_peak':
        return (f"The {match['kind']} mode {match['label']}, predicted at {match['predicted_hz']:g} Hz, probably "
                'stores energy here. Try moving the listener or sub first; what remains may be lowered with a narrow '
                'cut. Cuts only.')
    if classification == 'sbir_null':
        return (f"The reflection from the {match['boundary'].replace('_', ' ')} at {match['distance_m']:g} m probably "
                f"cancels the direct sound (predicted at {match['predicted_hz']:g} Hz). Change that distance. Do not "
                'boost: the reflection rises with the direct sound, so only heat, excursion and distortion increase.')
    if classification == 'modal_null':
        return (f"The listener or the speaker probably sits in a null of the {match['kind']} mode {match['label']}, "
                f"predicted at {match['predicted_hz']:g} Hz. Move the listener, speaker or sub. Do not boost: the null "
                'stays, and other places in the room get louder.')
    if classification == 'unexplained_peak':
        near = f" It is near the reinforcement of the {match['boundary'].replace('_', ' ')}." if match else ''
        return ('No predicted room mode fits this peak.' + near + ' It may come from the speaker, a crossover, a '
                'resonating object or an unmodelled surface. Repeat the measurement at a few positions before any '
                'correction, and then only cut.')
    return ('No prediction fits this dip. It may be a reflection from an object, a crossover or phase cancellation, or '
            'the end of what the speaker can do. Move the microphone, speaker or listener and measure again. '
            'Do not boost it.')


def classify_measurement_features(freqs_hz, db=None, *, room_analysis=None, sbir_analysis=None, peak_threshold_db=3.0,
                                  dip_threshold_db=-4.0):
    """The clear peaks and dips of a measurement from 10 Hz to 2 kHz, each with a probable cause and an action.

    ``freqs_hz`` and ``db`` are two lists, or ``freqs_hz`` alone is an object with ``freqs_hz`` and ``db`` or with
    ``bands``. Levels are judged against a running median, so slopes and shelves are not features. The first and
    last measured point never count, because the curve may go on rising or falling beyond them.
    """
    peak_threshold = _number(peak_threshold_db, 'peak_threshold_db', *PEAK_DB, ' dB')
    dip_threshold = _number(dip_threshold_db, 'dip_threshold_db', *DIP_DB, ' dB')
    modes, boundaries = _predictions(room_analysis, sbir_analysis)
    freqs, levels = _measured(freqs_hz, db)
    # More than the octave to each side that the baseline needs; points beyond have no influence.
    first = bisect.bisect_left(freqs, ANALYSED_HZ[0] / 3)
    last = bisect.bisect_right(freqs, ANALYSED_HZ[1] * 3)
    freqs, levels = freqs[first:last], levels[first:last]
    if sum(ANALYSED_HZ[0] <= freq <= ANALYSED_HZ[1] for freq in freqs) < 3:
        raise RoomAcousticsError(f'measurement: fewer than 3 points from {ANALYSED_HZ[0]:g} to {ANALYSED_HZ[1]:g} Hz',
                                 'invalid_measurement')
    octaves = [math.log2(freq) for freq in freqs]
    baseline = _baseline(octaves, levels)
    relative = [level - base for level, base in zip(levels, baseline)]

    features = []
    swing = min(peak_threshold, -dip_threshold) / 2
    turns = _turning_points(relative, swing)
    for before, index, after in zip(turns, turns[1:], turns[2:]):
        value = relative[index]
        peak = value > 0
        if not ANALYSED_HZ[0] <= freqs[index] <= ANALYSED_HZ[1] \
                or not (value >= peak_threshold or value <= dip_threshold):
            continue
        sides = [(value - relative[other]) * (1 if peak else -1) for other in (before, after)]
        if min(sides) < swing:  # hardly stands out, such as a point just before the end
            continue
        end = index
        while end + 1 < len(relative) and relative[end + 1] == value:
            end += 1
        index = (index + end) // 2  # the middle of a flat top
        found = _matches(freqs[index], peak, modes, boundaries)
        best = found[0] if found else None
        if peak:
            best = next((match for match in found if match['type'] == 'room_mode'), best)
            classification = 'room_mode_peak' if best and best['type'] == 'room_mode' else 'unexplained_peak'
        else:
            classification = {'sbir_null': 'sbir_null', 'room_mode': 'modal_null'}[best['type']] if best \
                else 'unexplained_dip'
        action, do_not_boost = CLASSES[classification]
        explained = not classification.startswith('unexplained')
        features.append({
            'frequency_hz': _tidy(freqs[index]), 'kind': 'peak' if peak else 'dip', 'classification': classification,
            'action': action, 'do_not_boost': do_not_boost, 'level_db': _tidy(levels[index]),
            'baseline_db': _tidy(baseline[index]), 'relative_db': _tidy(value), 'prominence_db': _tidy(min(sides)),
            'confidence': ('high' if best['score'] >= 0.75 else 'medium' if best['score'] >= 0.5 else 'low')
            if explained else 'none',
            'match': best, 'other_matches': [match for match in found if match is not best][:MAX_OTHER_MATCHES],
            'guidance': _guidance(classification, best)})

    notes = []
    if room_analysis is None:
        notes.append('No room dimensions were given, so no feature could be matched with a room mode.')
    else:
        notes.append('Room modes were matched only up to the Schroeder frequency, '
                     f"{room_analysis['schroeder']['frequency_hz']:g} Hz; above it they overlap.")
    if sbir_analysis is None:
        notes.append('No boundary distances were given, so no dip could be matched with an SBIR null.')
    spacing = statistics.median(high - low for low, high in zip(octaves, octaves[1:]))
    if spacing > 1 / 6 + 0.01:
        notes.append('The points are more than 1/6 octave apart, so the frequency of a feature is uncertain and '
                     'matches can be missed. Use 1/12 octave or finer.')
    counts = dict.fromkeys(CLASSES, 0)
    for feature in features:
        counts[feature['classification']] += 1
    return {'analysed_range_hz': list(ANALYSED_HZ), 'peak_threshold_db': peak_threshold,
            'dip_threshold_db': dip_threshold, 'feature_count': len(features), 'counts': counts, 'features': features,
            'notes': notes, 'safety_rule': SAFETY_RULE}


# ---- placement -----------------------------------------------------------------------------------
def _staggered(distance, width):
    """A side wall distance clearly unlike ``distance`` that leaves room for two speakers, or None."""
    return next((distance * factor for factor in (1.6, 1 / 1.6, 1.3, 1 / 1.3)
                 if 0.3 <= distance * factor <= 0.35 * width), None)


def _listener_advice(length, listener):
    ideal, rear = 0.38 * length, 0.62 * length
    detail = (f'Start with the ears about 38% of the room length from the front wall, {_both(ideal)}, or the same '
              f'distance from the rear wall, {_both(rear)} from the front. These are starting points: measure within '
              '0.3 m around them. Avoid 50% of the length, a null of the first and every other odd length mode, and '
              '25% and 75%, nulls of the second one.')
    problem = None
    if listener is not None:
        share = listener / length
        name = next((name for at, name in ((0.5, 'middle'), (0.25, 'quarter point'), (0.75, 'three-quarter point'))
                     if abs(share - at) <= 0.04), None)
        if name:
            problem = f'The listener at {_both(listener)}, {share:.0%} of the length, is near the {name}, a modal null.'
        elif min(share, 1 - share) < 0.1:
            problem = (f'The listener at {_both(listener)}, {share:.0%} of the length, is close to a wall, where every '
                       'length mode is loudest.')
        else:
            detail = f'The listener at {_both(listener)}, {share:.0%} of the length, avoids the main nulls. ' + detail
    return {'topic': 'listening_position', 'title': 'Move the listening position' if problem else
            'Listen from about 38% of the room length', 'problem': problem, 'detail': detail,
            'values_m': {'from_front_wall': _tidy(ideal), 'alternative_from_front_wall': _tidy(rear)}}


def _boundary_advice(width, front, side, speed):
    base, problem = front, None
    if front is not None and side is not None:
        apart = max(front, side) / min(front, side)
        if apart < STAGGER:
            problem = (f'Front wall {_both(front)} and side wall {_both(side)} are too alike: their nulls at '
                       f'{speed / 4 / front:.0f} Hz and {speed / 4 / side:.0f} Hz '
                       f"{'coincide' if _is_close(front, side) else 'nearly overlap'}.")
        else:
            return {'topic': 'boundary_offsets', 'title': 'Keep the different wall distances', 'problem': None,
                    'detail': f'Front wall {_both(front)} and side wall {_both(side)} differ enough to stagger their '
                              'nulls. Keep the height of the driver above the floor different from both.',
                    'values_m': {'front_wall': _tidy(front), 'side_wall': _tidy(side)}}
    if base is None:
        # Fits the given side distance, or a common starting point.
        base = 0.6 if side is None else side / 1.6 if side / 1.6 >= 0.3 else side * 1.6
        new = side if side is not None else _staggered(base, width)
    else:
        new = _staggered(base, width)
    detail = 'Use a side wall distance clearly unlike the front wall distance, so that the SBIR nulls are staggered. '
    values = {'front_wall': _tidy(base)}
    if new is None:
        detail += (f'This room is too narrow for a good side distance with the front wall at {_both(base)}: change the '
                   f'front distance instead until the two differ by a factor of {STAGGER:g} or more.')
    else:
        values['side_wall'] = _tidy(new)
        detail += (f'For example {_both(base)} to the front wall and {_both(new)} to the side wall: nulls near '
                   f'{speed / 4 / base:.0f} Hz and {speed / 4 / new:.0f} Hz.')
    detail += ' Keep the height of the driver above the floor different from both.'
    return {'topic': 'boundary_offsets', 'title': 'Use asymmetric wall distances', 'problem': problem,
            'detail': detail, 'values_m': values}


def _speaker_advice(length, width, front, side, listener):
    detail = ('Place left and right at the same distance from their side walls. Start with an equilateral triangle: as '
              'far from each other as each is from the listener, 50 to 60 degrees apart. Toe them in to aim at or '
              'just behind the head, then less if the treble is too strong.')
    problem, values = None, {}
    ears = listener if listener is not None else 0.38 * length
    if front is not None and side is not None and side < width / 2 and front < ears:
        spacing = width - 2 * side
        angle = math.degrees(2 * math.atan(spacing / 2 / (ears - front)))
        values = {'speaker_spacing': _tidy(spacing), 'listener_to_speaker_line': _tidy(ears - front)}
        detail += f' With the given distances the speakers are {_both(spacing)} and {angle:.0f} degrees apart.'
        if not 40 <= angle <= 75:
            problem = f"The speakers are too {'close together' if angle < 40 else 'far apart'}: {angle:.0f} degrees."
    return {'topic': 'speaker_spacing', 'title': 'Speaker spacing and toe-in', 'problem': problem, 'detail': detail,
            'values_m': values}


def _sub_advice(length, width, count):
    """Positions are (across from the left wall, from the front wall)."""
    def spots(*pairs):
        return [{'from_left_wall_m': _tidy(x), 'from_front_wall_m': _tidy(y)} for x, y in pairs]
    if count == 1:
        title = 'One sub: front corner first, near-field as the alternative'
        detail = ('A front corner excites every mode and gives the most output, so its peaks can be cut. If the seats '
                  'are uneven, try near-field, within about 1 m of the listener, at a lower level. Or do a sub crawl: '
                  'put the sub at the listening position, and place it where the bass sounds or measures most even. '
                  'A second sub evens out the seats more than any EQ.')
        options = [('front corner', spots((0, 0)))]
    elif count == 2:
        title = 'Two subs: midpoints of opposite walls'
        detail = ('Midpoints of opposite walls, playing the same signal, cancel the odd modes between those walls and '
                  'do not excite the odd modes across them. If they do not fit, use both front corners for output, or '
                  'diagonal corners. Match level and delay, then measure both together.')
        options = [('midpoints of the side walls', spots((0, length / 2), (width, length / 2))),
                   ('midpoints of the front and rear walls', spots((width / 2, 0), (width / 2, length))),
                   ('front corners', spots((0, 0), (width, 0))),
                   ('diagonal corners', spots((0, 0), (width, length)))]
    else:
        title = f'{count} subs: spread them over the walls'
        detail = ('Four subs work best at the midpoints of all four walls or in the four corners. With three, use two '
                  'opposite midpoints and the middle of a third wall. Match level and delay, then measure all '
                  'together.')
        middles = [(0, length / 2), (width, length / 2), (width / 2, 0), (width / 2, length)]
        options = [('wall midpoints', spots(*middles[:count]))]
        if count == 4:
            options.append(('all corners', spots((0, 0), (width, 0), (0, length), (width, length))))
    return {'topic': 'subwoofer', 'title': title, 'problem': None, 'detail': detail,
            'options': [{'name': name, 'positions': positions} for name, positions in options]}


def recommend_placement(length_m, width_m, height_m, *, front_wall_m=None, side_wall_m=None, listener_from_front_m=None,
                        sub_count=1, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """Placement suggestions, the ones with a found problem first, and a Markdown summary.

    The front wall is the one behind the speakers; ``length_m`` runs from it to the rear wall.
    """
    length, width, height = _room(length_m, width_m, height_m)
    speed = _number(speed_of_sound_mps, 'speed_of_sound_mps', *SPEED_MPS, ' m/s')
    given = {}
    for name, value, limit, across in (('front_wall_m', front_wall_m, length, 'length'),
                                       ('side_wall_m', side_wall_m, width, 'width'),
                                       ('listener_from_front_m', listener_from_front_m, length, 'length')):
        given[name] = None if value is None else _distance(value, name, BOUNDARY_M)
        if value is not None and value >= limit:
            raise RoomAcousticsError(f'{name}: must be less than the room {across}')
    front, side, listener = given.values()
    if front is not None and listener is not None and listener <= front:
        raise RoomAcousticsError('listener_from_front_m: must be more than front_wall_m; the listener sits in front of '
                                 'the speakers')
    if type(sub_count) is not int or not 1 <= sub_count <= MAX_SUBS:
        raise RoomAcousticsError(f'sub_count: must be a whole number from 1 to {MAX_SUBS}')

    suggestions = [_listener_advice(length, listener), _boundary_advice(width, front, side, speed),
                   _sub_advice(length, width, sub_count), _speaker_advice(length, width, front, side, listener)]
    suggestions.sort(key=lambda item: item['problem'] is None)  # stable
    suggestions = [{'priority': number, **item} for number, item in enumerate(suggestions, 1)]
    distances = [(name, value) for name, value in (('front_wall', front), ('side_wall', side)) if value is not None]
    sbir = _sbir(distances, speed) if distances else None

    lines = [f'### Placement for a {length:.2f} x {width:.2f} x {height:.2f} m room', '']
    for item in suggestions:
        problem = f"{item['problem']} " if item['problem'] else ''
        lines.append(f"{item['priority']}. **{item['title']}.** {problem}{item['detail']}")
    if sbir:
        lines += ['', 'Predicted SBIR nulls: ' + ', '.join(
            f"{item['null_hz']:.0f} Hz ({item['boundary'].replace('_', ' ')}, {_both(item['distance_m'])})"
            for item in sbir['boundaries']) + '.']
    lines += ['', '**Nulls must not be boosted.** Fix them by moving the speaker, sub or listener; correct peaks with '
              'cuts only. These are estimates: measure after every move.']
    return {'dimensions_m': {'length': _tidy(length, 4), 'width': _tidy(width, 4), 'height': _tidy(height, 4)},
            'sub_count': sub_count, 'suggestions': suggestions, 'predicted_sbir': sbir,
            'summary_markdown': '\n'.join(lines), 'safety_rule': SAFETY_RULE}


# ---- command line --------------------------------------------------------------------------------
def error_payload(error):
    """{'code', 'message'} of a RoomAcousticsError."""
    return {'code': error.code, 'message': str(error)}


def _read_measurement(path):
    try:
        return read_json_file(path, '--measurement', MAX_MEASUREMENT_BYTES)
    except TargetCurveError as error:
        raise RoomAcousticsError(str(error), error.code) from None


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio room-modes`` action, or RoomAcousticsError."""
    def meters(name):
        value = getattr(args, name)
        return feet_to_meters(value) if value is not None and args.units == 'ft' else value

    speed = {} if args.speed_of_sound is None else {'speed_of_sound_mps': args.speed_of_sound}
    if action == 'sbir':
        walls = map(meters, ('front_wall', 'side_wall', 'floor', 'ceiling'))
        return {'ok': True, 'sbir': analyze_sbir(*walls, **speed)}

    room = [meters(name) for name in DIMENSIONS]
    options = {**speed, 'rt60_s': args.rt60}
    if args.max_freq is not None:
        options['max_freq_hz'] = args.max_freq
    if action == 'analyze':
        return {'ok': True, 'room': analyze_room_modes(*room, **options), 'placement': recommend_placement(
            *room, front_wall_m=meters('front_wall'), side_wall_m=meters('side_wall'),
            listener_from_front_m=meters('listener'), sub_count=args.subs, **speed)}

    room_analysis = sbir_analysis = None
    if None not in room:
        room_analysis = analyze_room_modes(*room, **options)
    elif any(value is not None for value in (*room, args.rt60, args.max_freq)):
        raise RoomAcousticsError('--length, --width and --height must be given together, also for --rt60 and '
                                 '--max-freq')
    walls = [meters(name) for name in ('front_wall', 'side_wall', 'floor', 'ceiling')]
    if walls[0] is not None:
        sbir_analysis = analyze_sbir(*walls, **speed)
    elif any(value is not None for value in walls):
        raise RoomAcousticsError('--side-wall, --floor and --ceiling need --front-wall')
    result = classify_measurement_features(
        _read_measurement(args.measurement), room_analysis=room_analysis, sbir_analysis=sbir_analysis,
        peak_threshold_db=args.peak_threshold, dip_threshold_db=args.dip_threshold)
    return {'ok': True, 'classification': result}


def _format_room(room, shown=20):
    size, ratios, schroeder, bonello = (room[key] for key in ('dimensions_m', 'ratios', 'schroeder', 'bonello'))
    counts = ', '.join(f'{count} {kind}' for kind, count in room['mode_counts'].items())
    source = 'assumed' if schroeder['rt60_source'] == 'default_estimate' else 'given'
    verdict = {True: 'passes', False: 'fails', None: 'not enough whole bands'}[bonello['passes']]
    lines = [f"Room {_both(size['length'])} x {_both(size['width'])} x {_both(size['height'])}, "
             f"{room['volume_m3']:.1f} m3",
             f"Schroeder frequency: {schroeder['frequency_hz']:.0f} Hz (RT60 {schroeder['rt60_s']:g} s, {source})",
             f"Proportions: {ratios['message']}",
             f"Walker criterion: {'met' if ratios['meets_walker_criterion'] else 'not met'}. "
             f"Bonello check: {verdict}.",
             f"Modes up to {room['max_freq_hz']:g} Hz: {room['mode_count']} ({counts})"]
    lines += [f"  {mode['frequency_hz']:>8.2f} Hz  {mode['label']:<9} {mode['kind']}"
              f"{' ' + mode['axis'] if mode['axis'] else ''}" for mode in room['modes'][:shown]]
    if room['mode_count'] > shown:
        lines.append(f"  ... and {room['mode_count'] - shown} more, listed with --json")
    if room['warnings']:
        lines += ['Warnings:', *(f'  - {warning}' for warning in room['warnings'][:shown])]
        if len(room['warnings']) > shown:
            lines.append(f"  ... and {len(room['warnings']) - shown} more, listed with --json")
    return lines


def _format_sbir(sbir):
    lines = ['Speaker-boundary interference (SBIR), first null and first reinforcement:']
    lines += [f"  {item['boundary'].replace('_', ' '):<10}  {_both(item['distance_m']):<18}  null "
              f"{item['null_hz']:>7.1f} Hz  reinforcement {item['reinforcement_hz']:>7.1f} Hz"
              for item in sbir['boundaries']]
    return lines + [f'  Warning: {warning}' for warning in sbir['warnings']]


def _format_classification(result):
    count = result['feature_count']
    lines = [f"{count or 'No'} clear peak{'' if count == 1 else 's'} or dip{'' if count == 1 else 's'} found. "
             'Nothing was applied.']
    for item in result['features']:
        lines += [f"  {item['frequency_hz']:>8.1f} Hz  {item['relative_db']:+6.1f} dB  {item['classification']}  -> "
                  f"{item['action']}{' (do not boost)' if item['do_not_boost'] else ''}", f"      {item['guidance']}"]
    return lines + [f'Note: {note}' for note in result['notes']]


def format_report(action, result):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'analyze':
        lines = [*_format_room(result['room']), '', result['placement']['summary_markdown'], '']
    elif action == 'sbir':
        lines = _format_sbir(result['sbir'])
    else:
        lines = _format_classification(result['classification'])
    return '\n'.join([*lines, SAFETY_RULE])
