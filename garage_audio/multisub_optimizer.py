"""Align 2 to 4 subwoofers so that the bass is the same at every seat (stdlib only).

``simulate_multisub_response`` sums the subs at 1 to 6 seats from 20 to 120 Hz, ``optimize_multisub`` searches the
delay, polarity and trim of every sub, and ``audit_multisub_plan`` checks any plan, also a hand-made one, and never
raises. The input is one complex curve per sub and seat, or a rectangular room that
``generate_synthetic_room_responses`` turns into such curves for planning without a measurement.

The safety rule: delays are 0 to 25 ms, trims and EQ only cut, and a ported sub always gets a subsonic high-pass.
Nothing here plays sound, reads a device or applies a filter: a plan holds CamillaDSP filters as a preview.

Input, as a dict (or as JSON in a file), in one of three forms::

    {'freqs_hz': [...], 'responses': [[curve per seat] per sub], 'sub_names': [...], 'seat_names': [...]}
    {'preset': name, 'dimensions_m': [length, width, height]}                   the dimensions are optional
    {'dimensions_m': [...], 'subs_m': [[x, y, z], ...], 'seats_m': [[x, y, z], ...], 'rt60_s': 0.5}

A curve is ``{'mag_db': [...], 'phase_deg': [...]}`` or ``{'re': [...], 'im': [...]}``. Phase must keep the arrival
time (one shared timing reference), otherwise the sum of two subs cannot be calculated.
"""
import cmath
import copy
import itertools
import math
import statistics

from .room_acoustics import DEFAULT_RT60_S, RT60_S, SPEED_OF_SOUND_MPS
from .target_curves import TargetCurveError, read_json_file

SUB_COUNT, SEAT_COUNT, BAND_HZ = (2, 4), (1, 6), (20.0, 120.0)
DELAY_MS, TRIM_DB, PEQ_GAIN_DB, PEQ_Q = (0.0, 25.0), (-12.0, 0.0), (-12.0, 0.0), (0.5, 10.0)
POLARITIES, ENCLOSURES = ('normal', 'inverted'), ('ported', 'sealed', 'unspecified')
MAX_PEQ, PEQ_FREQ_HZ = 6, (10.0, 500.0)
SUBSONIC_FACTOR, SUBSONIC_MIN_HZ, SUBSONIC_MAX_HZ, SUBSONIC_TOLERANCE = 0.7, 15.0, 120.0, 0.95
PORT_TUNING_HZ = (10.0, 80.0)
# Q of the biquads that make up each allowed high-pass; LR2 is one section, not two, so its Q is 0.5.
HIGHPASS_Q = {('ButterworthHighpass', 2): (math.sqrt(.5),),
              ('ButterworthHighpass', 4): (1 / (2 * math.cos(math.pi / 8)), 1 / (2 * math.sin(math.pi / 8))),
              ('LinkwitzRileyHighpass', 2): (0.5,),
              ('LinkwitzRileyHighpass', 4): (math.sqrt(.5), math.sqrt(.5))}
STORED_DELAY_MS = 20.0                      # audio_config.ALIGNMENT_LIMITS['delay_ms']

DEFAULT_SAMPLE_RATE_HZ, SAMPLE_RATE_HZ = 48000, (8000, 384000)
MIN_POINTS, MAX_POINTS, SEARCH_POINTS, POINTS_PER_OCTAVE = 3, 4096, 96, 24
MAX_INPUT_BYTES, MAX_NAME = 32 * 1024 * 1024, 64
LEVEL_DB, PHASE_DEG, LINEAR, SILENCE = (-200.0, 200.0), (-1e7, 1e7), (-1e10, 1e10), 1e-20

# The search works on whole steps, so that no rounding is needed afterwards.
DELAY_STEP_MS, TRIM_STEP_DB = 0.05, 0.25
DELAY_SPAN, TRIM_SPAN = 500, 48             # 25 ms and 12 dB in steps
MAX_ROUNDS, KEPT_STARTS = 6, {2: 8, 3: 3, 4: 3}
# What the search minimizes, all in dB: the first three are goals, the others keep it from buying them with level,
# long delays or, for the flatness, with more difference between the seats than there was.
# The level loss counts from all subs at full gain and in phase: measured from subs that cancel, turning one of them
# down would look free.
WEIGHTS = {'seat_std_db': 1.0, 'flatness_std_db': 0.2, 'spread_db': 0.03, 'seat_std_above_before_db': 5.0,
           'level_loss_db': 0.1, 'level_loss_above_9_db': 1.0, 'delay_ms': 0.001}
PEQ_QS, PEQ_COST, PEQ_MIN_GAIN = (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0), 0.15, 0.05

ROOM_M = ((1.5, 20.0), (1.5, 20.0), (1.5, 8.0))
MODE_CEILING_HZ, MIN_DISTANCE_M = 240.0, 0.1
AXES = ('length', 'width', 'height')
# Positions are shares of (length, width, height), so that a preset also fits a room of another size.
ROOM_PRESETS = {
    'garage_dual_corners': {
        'title': 'two subs in the front corners of a garage', 'dimensions_m': (6.0, 5.4, 2.6),
        'subs': ((.05, .06, .12), (.05, .94, .12)),
        'seats': ((.55, .30, .42), (.60, .50, .42), (.72, .72, .42))},
    'living_room_opposing': {
        'title': 'two subs halfway along opposite walls of a living room', 'dimensions_m': (5.4, 4.2, 2.5),
        'subs': ((.05, .50, .12), (.95, .50, .12)),
        'seats': ((.62, .25, .42), (.62, .50, .42), (.62, .75, .42), (.35, .85, .42))},
    'theater_quad_midpoints': {
        'title': 'four subs halfway along the walls of a home theater', 'dimensions_m': (7.0, 5.0, 2.7),
        'subs': ((.04, .50, .11), (.96, .50, .11), (.50, .05, .11), (.50, .95, .11)),
        'seats': ((.50, .30, .40), (.50, .50, .40), (.50, .70, .40), (.75, .30, .50), (.75, .50, .50),
                  (.75, .70, .50))},
}
DEFAULT_PRESET = 'garage_dual_corners'

METRICS = ('seat_std_db', 'flatness_std_db', 'spread_db', 'headroom_delta_db')
SAFETY_RULE = ('Cuts only: no trim or EQ gain above 0 dB, no delay outside 0 to 25 ms, and a ported sub never without '
               'its subsonic high-pass. A null is not boosted: move a sub or a seat.')

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class MultisubError(ValueError):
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


def _number(value, field, limits, unit='', code='invalid_argument'):
    if not _within(value, limits):
        raise MultisubError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}', code)
    return float(value)


def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


def _sequence(value, field, limits, code='invalid_responses'):
    low, high = limits
    if not isinstance(value, (list, tuple)) or not low <= len(value) <= high:
        size = f'{low}' if low == high else f'{low} to {high}'
        raise MultisubError(f'{field}: must be a list of {size} items', code)
    return value


def _known_keys(data, allowed, field, code):
    if any(not isinstance(key, str) or key not in allowed for key in data):
        raise MultisubError(f"{field}: has an unknown key; allowed: {', '.join(allowed)}", code)


def _good_name(value):
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME and value.isprintable() and bool(value.strip())


def _names(value, count, prefix, field):
    if value is None:
        return [f'{prefix}_{index + 1}' for index in range(count)]
    names = list(_sequence(value, field, (count, count)))
    if not all(map(_good_name, names)) or len(set(names)) != count:
        raise MultisubError(f'{field}: must be different names of 1 to {MAX_NAME} printable characters',
                            'invalid_responses')
    return names


def _sample_rate(value):
    if type(value) is not int or not _within(value, SAMPLE_RATE_HZ):
        raise MultisubError('sample_rate_hz: must be a whole number from {} to {}'.format(*SAMPLE_RATE_HZ))
    return value


# ---- filters -------------------------------------------------------------------------------------
def _biquad(b, a, z):
    """H(z) of one section; ``z`` is e^(-jw), one sample of delay."""
    return (b[0] + z * (b[1] + z * b[2])) / (a[0] + z * (a[1] + z * a[2]))


def _section(freq_hz, q, rate):
    omega = 2 * math.pi * freq_hz / rate
    return math.cos(omega), math.sin(omega) / (2 * q)


def peaking_response(freq_hz, gain_db, q, at_hz, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The complex response at ``at_hz`` of the digital RBJ peaking biquad that CamillaDSP calls Peaking."""
    cosine, alpha = _section(freq_hz, q, sample_rate_hz)
    size = 10 ** (gain_db / 40)
    return _biquad((1 + alpha * size, -2 * cosine, 1 - alpha * size), (1 + alpha / size, -2 * cosine, 1 - alpha / size),
                   cmath.exp(-2j * math.pi * at_hz / sample_rate_hz))


def highpass_response(kind, order, freq_hz, at_hz, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The complex response at ``at_hz`` of a Butterworth or Linkwitz-Riley high-pass of order 2 or 4."""
    z, result = cmath.exp(-2j * math.pi * at_hz / sample_rate_hz), complex(1.0)
    for q in HIGHPASS_Q[kind, order]:
        cosine, alpha = _section(freq_hz, q, sample_rate_hz)
        half = (1 + cosine) / 2
        result *= _biquad((half, -2 * half, half), (1 + alpha, -2 * cosine, 1 - alpha), z)
    return result


def _bands_response(bands, freq, rate):
    result = complex(1.0)
    for band in bands:
        result *= peaking_response(band['freq_hz'], band['gain_db'], band['q'], freq, rate)
    return result


def _protection_response(highpass, freq, rate):
    return highpass_response(highpass['type'], highpass['order'], highpass['freq_hz'], freq, rate) if highpass else 1.0


def _sub_response(sub, freq, rate):
    """Everything one sub gets of its own at one frequency: protection, EQ, trim, polarity and delay."""
    value = _protection_response(sub['subsonic_hpf'], freq, rate) * _bands_response(sub['peq'] or (), freq, rate)
    value *= 10 ** (sub['trim_db'] / 20) * (-1 if sub['polarity'] == 'inverted' else 1)
    return value * cmath.exp(-2j * math.pi * freq * sub['delay_ms'] / 1000)


def _subsonic_floor(tuning_hz):
    """The lowest corner the audit accepts for this port tuning (None if it is not known)."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_TOLERANCE * SUBSONIC_FACTOR * (tuning_hz or 0.0))


def subsonic_highpass(port_tuning_hz):
    """The mandatory protection of a ported sub: 24 dB/octave at about 0.7 times the port tuning."""
    tuning = _number(port_tuning_hz, 'port_tuning_hz', PORT_TUNING_HZ, ' Hz')
    return {'type': 'ButterworthHighpass', 'freq_hz': max(SUBSONIC_MIN_HZ, _tidy(SUBSONIC_FACTOR * tuning, 1)),
            'order': 4}


# ---- synthetic room ------------------------------------------------------------------------------
def _grid(points_per_octave=POINTS_PER_OCTAVE):
    low, high = BAND_HZ
    count = math.ceil(math.log2(high / low) * points_per_octave)
    return [round(low * (high / low) ** (index / count), 4) for index in range(count + 1)]


def _frequencies(value):
    values = [_number(freq, 'freqs_hz', (0.0, 1e6), ' Hz', 'invalid_responses')
              for freq in _sequence(value, 'freqs_hz', (MIN_POINTS, MAX_POINTS))]
    if any(first >= second for first, second in zip(values, values[1:])):
        raise MultisubError('freqs_hz: must be in increasing order', 'invalid_responses')
    return values


def _positions(value, field, counts, room):
    points = []
    for index, point in enumerate(_sequence(value, field, counts, 'invalid_room')):
        where = f'{field}[{index}]'
        points.append(tuple(_number(item, where, (0.0, size), ' m', 'invalid_room')
                            for item, size in zip(_sequence(point, where, (3, 3), 'invalid_room'), room)))
    return points


def _mode_counts(room):
    return [int(2 * MODE_CEILING_HZ * size / SPEED_OF_SOUND_MPS) + 1 for size in room]


def _room_modes(room):
    """(frequency, indices) up to the ceiling. (0,0,0) is the even pressure below the first mode (room gain)."""
    half = SPEED_OF_SOUND_MPS / 2
    found = []
    for indices in itertools.product(*map(range, _mode_counts(room))):
        freq = half * math.sqrt(sum((index / size) ** 2 for index, size in zip(indices, room)))
        if freq <= MODE_CEILING_HZ:
            found.append((freq, indices))
    return found


def _mode_shapes(modes, room, point):
    tables = [[math.cos(index * math.pi * at / size) for index in range(count)]
              for at, size, count in zip(point, room, _mode_counts(room))]
    return [tables[0][x] * tables[1][y] * tables[2][z] for _, (x, y, z) in modes]


def generate_synthetic_room_responses(dimensions_m=None, subs_m=None, seats_m=None, *, preset=None, rt60_s=None,
                                      freqs_hz=None):
    """Complex responses of every sub at every seat of an empty rectangular room, in the form the others accept.

    The sum of the direct sound (1/distance and its travel time) and the standing waves (axial, tangential and
    oblique) of rigid walls, damped to ``rt60_s``. 0 dB is the free-field level at 1 m of a sub that is flat there.
    ``preset`` supplies the positions, and the dimensions unless they are given. An estimate for planning: real walls
    move and leak, so measure before relying on it. Always the same result for the same arguments.
    """
    if preset is None and None in (dimensions_m, subs_m, seats_m):
        raise MultisubError('give a preset, or dimensions_m with subs_m and seats_m', 'invalid_room')
    if preset is not None:
        if not isinstance(preset, str) or preset not in ROOM_PRESETS:
            raise MultisubError(f"preset: must be one of {', '.join(ROOM_PRESETS)}", 'unknown_preset')
        if subs_m is not None or seats_m is not None:
            raise MultisubError('a preset has its own positions; leave out subs_m and seats_m', 'invalid_room')
        dimensions_m = ROOM_PRESETS[preset]['dimensions_m'] if dimensions_m is None else dimensions_m
    room = tuple(_number(value, f'{axis}_m', limits, ' m', 'invalid_room') for value, axis, limits in
                 zip(_sequence(dimensions_m, 'dimensions_m', (3, 3), 'invalid_room'), AXES, ROOM_M))
    if preset is not None:
        subs_m, seats_m = ([[_tidy(share * size, 4) for share, size in zip(point, room)] for point in
                            ROOM_PRESETS[preset][kind]] for kind in ('subs', 'seats'))
    subs = _positions(subs_m, 'subs_m', SUB_COUNT, room)
    seats = _positions(seats_m, 'seats_m', SEAT_COUNT, room)
    rt60 = _number(DEFAULT_RT60_S if rt60_s is None else rt60_s, 'rt60_s', RT60_S, ' s', 'invalid_room')
    freqs = _grid() if freqs_hz is None else _frequencies(freqs_hz)
    if not all(_within(freq, BAND_HZ) for freq in freqs):
        raise MultisubError('freqs_hz: must be from 20 to 120 Hz', 'invalid_room')

    modes, damping = _room_modes(room), 2 * math.log(1000) / rt60
    # Both terms are divided by the free-field pressure at 1 m, which leaves this factor for the modes.
    scale = 4 * math.pi * SPEED_OF_SOUND_MPS ** 2 / math.prod(room)
    gains = [2 ** sum(1 for index in indices if index) for _, indices in modes]
    resonance = []
    for freq in freqs:
        omega = 2 * math.pi * freq
        resonance.append([scale * gain / complex((2 * math.pi * mode) ** 2 - omega ** 2, damping * omega)
                          for (mode, _), gain in zip(modes, gains)])
    sub_shapes, seat_shapes = ([_mode_shapes(modes, room, point) for point in points] for points in (subs, seats))
    responses = []
    for sub, shape in zip(subs, sub_shapes):
        curves = []
        for seat, other in zip(seats, seat_shapes):
            coupling = [first * second for first, second in zip(shape, other)]
            distance = max(MIN_DISTANCE_M, math.dist(sub, seat))
            values = [cmath.exp(-2j * math.pi * freq * distance / SPEED_OF_SOUND_MPS) / distance
                      + sum(map(complex.__mul__, map(complex, coupling), row)) for freq, row in zip(freqs, resonance)]
            curves.append({'re': [_tidy(value.real, 9) for value in values],
                           'im': [_tidy(value.imag, 9) for value in values]})
        responses.append(curves)
    return {'source': 'synthetic', 'freqs_hz': freqs, 'sub_names': _names(None, len(subs), 'sub', ''),
            'seat_names': _names(None, len(seats), 'seat', ''), 'responses': responses,
            'room': {'preset': preset, 'dimensions_m': list(room), 'subs_m': [list(point) for point in subs],
                     'seats_m': [list(point) for point in seats], 'rt60_s': rt60}}


# ---- input ---------------------------------------------------------------------------------------
def _curve(curve, where, count):
    """One curve as a list of complex numbers."""
    code = 'invalid_responses'
    if isinstance(curve, (list, tuple)):  # complex numbers, from Python only
        values = _sequence(curve, where, (count, count))
        if not all(type(value) is complex and _within(value.real, LINEAR) and _within(value.imag, LINEAR)
                   for value in values):
            raise MultisubError(f'{where}: a curve in a list must hold finite complex numbers', code)
        return list(values)
    if isinstance(curve, dict):
        for (first, first_limits), (second, second_limits), convert in (
                (('mag_db', LEVEL_DB), ('phase_deg', PHASE_DEG),
                 lambda level, phase: cmath.rect(10 ** (level / 20), math.radians(phase))),
                (('re', LINEAR), ('im', LINEAR), complex)):
            if set(curve) == {first, second}:
                pairs = zip(*(_sequence(curve[name], f'{where}.{name}', (count, count)) for name in (first, second)))
                return [convert(_number(a, f'{where}.{first}', first_limits, code=code),
                                _number(b, f'{where}.{second}', second_limits, code=code)) for a, b in pairs]
    raise MultisubError(f'{where}: must have mag_db and phase_deg, or re and im. Without phase the sum of two subs '
                        'cannot be calculated', code)


class _System:
    """Validated responses: ``values[sub][seat][point]``."""

    def __init__(self, data):
        if isinstance(data, _System):
            self.__dict__.update(data.__dict__)
            return
        if isinstance(data, str):
            data = {'preset': data}
        if not isinstance(data, dict):
            raise MultisubError('responses: must be a dict or the name of a preset', 'invalid_responses')
        self.room = None
        if 'responses' in data:
            _known_keys(data, ('source', 'freqs_hz', 'sub_names', 'seat_names', 'responses', 'room'), 'responses',
                        'invalid_responses')
            if data.get('source') == 'synthetic' and data.get('room') is not None:
                # Only checks what the file says about its room; three points are enough for that.
                self.room = generate_synthetic_room_responses(**self._room_spec(data['room']),
                                                              freqs_hz=(20, 40, 80))['room']
        else:
            if 'room' in data:
                _known_keys(data, ('room',), 'responses', 'invalid_responses')
                data = data['room']
            data = generate_synthetic_room_responses(**self._room_spec(data))
            self.room = data['room']
        freqs = _frequencies(data.get('freqs_hz'))
        rows = _sequence(data['responses'], 'responses', SUB_COUNT)
        seats = len(_sequence(rows[0], 'responses[0]', SEAT_COUNT))
        self.sub_names = _names(data.get('sub_names'), len(rows), 'sub', 'sub_names')
        self.seat_names = _names(data.get('seat_names'), seats, 'seat', 'seat_names')
        values = [[_curve(curve, f'responses[{sub}][{seat}]', len(freqs)) for seat, curve in
                   enumerate(_sequence(row, f'responses[{sub}]', (seats, seats)))] for sub, row in enumerate(rows)]
        inside = [index for index, freq in enumerate(freqs) if _within(freq, BAND_HZ)]
        if len(inside) < MIN_POINTS:
            raise MultisubError(f'freqs_hz: at least {MIN_POINTS} points must be from 20 to 120 Hz',
                                'invalid_responses')
        if any(not any(curve[index] for index in inside) for row in values for curve in row):
            raise MultisubError('responses: a curve is silent from 20 to 120 Hz', 'invalid_responses')
        self.freqs = [freqs[index] for index in inside]
        self.values = [[[curve[index] for index in inside] for curve in row] for row in values]
        self.notes = []
        if len(inside) < len(freqs):
            self.notes.append(f'{len(freqs) - len(inside)} points outside 20 to 120 Hz were left out.')
        if self.freqs[-1] / self.freqs[0] < 2:
            self.notes.append('The curves cover less than one octave of the bass range.')
        if max(second - first for first, second in zip(self.freqs, self.freqs[1:])) > 10:
            self.notes.append('The points are more than 10 Hz apart: narrow peaks and nulls between them are missed.')

    @staticmethod
    def _room_spec(room):
        if not isinstance(room, dict):
            raise MultisubError('room: must be a dict', 'invalid_room')
        _known_keys(room, ('preset', 'dimensions_m', 'subs_m', 'seats_m', 'rt60_s'), 'room', 'invalid_room')
        # A printed room names its preset and also lists the positions that came from it.
        full = room.get('subs_m') is not None and room.get('seats_m') is not None
        return {key: value for key, value in room.items() if not full or key != 'preset'}


def _tunings(value, names):
    """Port tuning per sub, None for one that is not ported."""
    if value is None:
        return [None] * len(names)
    if isinstance(value, dict):
        if any(key not in names for key in value):
            raise MultisubError(f"ported_tuning_hz: names an unknown sub; known: {', '.join(names)}")
        value = [value.get(name) for name in names]
    elif isinstance(value, (list, tuple)):
        if len(value) != len(names):
            raise MultisubError(f'ported_tuning_hz: must have one value for each of the {len(names)} subs')
    else:
        value = [value] * len(names)
    return [None if item is None else _number(item, 'ported_tuning_hz', PORT_TUNING_HZ, ' Hz') for item in value]


# ---- metrics -------------------------------------------------------------------------------------
def _level(power):
    return 10 * math.log10(power if power > SILENCE else SILENCE)


def _sums(system, factors):
    """The complex sum per seat and point; ``factors[sub][point]``."""
    return [[sum(row[seat][point] * factor[point] for row, factor in zip(system.values, factors))
             for point in range(len(system.freqs))] for seat in range(len(system.seat_names))]


def _energy(sums):
    return statistics.fmean(abs(value) ** 2 for seat in sums for value in seat)


def _measure(system, factors, base):
    """(metrics, level per seat and point, mean level per point) against the unaligned sum ``base``."""
    sums = _sums(system, factors)
    levels = [[_level(abs(value) ** 2) for value in seat] for seat in sums]
    columns = list(zip(*levels))
    mean = [statistics.fmean(column) for column in columns]
    loudest, energy = 0.0, _energy(sums)
    for seat in range(len(levels)):
        for point in range(len(mean)):
            loudest += sum(abs(row[seat][point] * factor[point]) for row, factor in zip(system.values, factors)) ** 2
    loudest /= len(levels) * len(mean)
    return {'seat_std_db': _tidy(statistics.fmean(statistics.pstdev(column) for column in columns)),
            'flatness_std_db': _tidy(statistics.pstdev(mean)),
            'spread_db': _tidy(max(map(max, columns)) - min(map(min, columns))),
            'seat_spread_db': _tidy(statistics.fmean(max(column) - min(column) for column in columns)),
            'headroom_delta_db': _tidy(_level(energy) - _level(_energy(_sums(system, base)))),
            'summation_loss_db': _tidy(min(0.0, _level(energy) - _level(loudest)))}, levels, mean


def _simulate(system, subs, shared_peq, rate):
    shared = [_bands_response(shared_peq, freq, rate) for freq in system.freqs]
    factors = [[_sub_response(sub, freq, rate) * common for freq, common in zip(system.freqs, shared)] for sub in subs]
    base = [[_protection_response(sub['subsonic_hpf'], freq, rate) for freq in system.freqs] for sub in subs]
    return _measure(system, factors, base)


def _neutral(name, tuning=None):
    return {'name': name, 'delay_ms': 0.0, 'polarity': 'normal', 'trim_db': 0.0,
            'enclosure': 'unspecified' if tuning is None else 'ported', 'port_tuning_hz': tuning,
            'subsonic_hpf': None if tuning is None else subsonic_highpass(tuning), 'peq': []}


def _candidate(data):
    """The plan in what ``optimize --json`` prints, or ``data`` itself."""
    if isinstance(data, dict) and 'subwoofers' not in data and isinstance(data.get('plan'), dict):
        return data['plan']
    return data


def simulate_multisub_response(responses, alignment=None, *, shared_peq=None, sample_rate_hz=None):
    """The summed level per seat and how even it is.

    ``alignment`` is None (nothing set), a list with one dict per sub (``delay_ms``, ``polarity``, ``trim_db``,
    ``subsonic_hpf``, ``peq``, ...; what is missing is neutral), or a whole plan. A setting outside the safety limits
    is refused, not simulated.

    ``seat_std_db`` is the standard deviation between the seats, averaged over the points; ``flatness_std_db`` that of
    the mean curve over frequency; ``spread_db`` the highest minus the lowest level of all seats and points;
    ``seat_spread_db`` the average difference between the loudest and quietest seat. ``headroom_delta_db`` compares
    the mean energy with the same subs without delay, trim, polarity and EQ, but with their subsonic protection;
    ``summation_loss_db`` compares it with subs that add up perfectly everywhere.
    """
    system = _System(responses)
    plan = _candidate(alignment)
    if isinstance(plan, dict):
        if shared_peq is not None:
            raise MultisubError('shared_peq: is already part of the plan')
        plan = dict(plan)
    else:
        plan = {'subwoofers': [{} for _ in system.sub_names] if plan is None else plan,
                'shared_peq': [] if shared_peq is None else shared_peq}
    if sample_rate_hz is not None:
        if plan.get('sample_rate_hz', sample_rate_hz) != sample_rate_hz:
            raise MultisubError('sample_rate_hz: differs from the one in the plan')
        plan['sample_rate_hz'] = sample_rate_hz
    if isinstance(plan.get('subwoofers'), (list, tuple)):
        if len(plan['subwoofers']) != len(system.sub_names):
            raise MultisubError(f"the plan has {len(plan['subwoofers'])} subs, the responses have "
                                f'{len(system.sub_names)}', 'plan_mismatch')
        plan['subwoofers'] = [{**_neutral(name), **entry} if isinstance(entry, dict) else entry
                              for name, entry in zip(system.sub_names, plan['subwoofers'])]
    audit = audit_multisub_plan(plan)
    if not audit['safe']:
        raise MultisubError('the plan is not safe: ' + '; '.join(audit['violations'][:3]), 'unsafe_plan')
    names = [sub['name'] for sub in plan['subwoofers']]
    if names != system.sub_names:
        raise MultisubError('the plan and the responses do not name the same subs in the same order', 'plan_mismatch')
    metrics, levels, mean = _simulate(system, plan['subwoofers'], plan.get('shared_peq') or [],
                                      plan.get('sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ))
    return {**metrics, 'sub_names': list(system.sub_names), 'freqs_hz': list(system.freqs),
            'mean_db': [_tidy(value) for value in mean],
            'seats': [{'name': name, 'level_db': [_tidy(value) for value in row]}
                      for name, row in zip(system.seat_names, levels)], 'notes': list(system.notes)}


# ---- search --------------------------------------------------------------------------------------
def _objective(seat, flatness, spread, loss, delay_ms, seat_before):
    return (WEIGHTS['seat_std_db'] * seat + WEIGHTS['flatness_std_db'] * flatness + WEIGHTS['spread_db'] * spread
            + WEIGHTS['seat_std_above_before_db'] * max(0.0, seat - seat_before) + WEIGHTS['level_loss_db'] * loss
            + WEIGHTS['level_loss_above_9_db'] * max(0.0, loss - 9.0) + WEIGHTS['delay_ms'] * delay_ms)


class _Search:
    """Coordinate search over (delay, trim, inverted) per sub, in whole steps relative to each other.

    Only differences between the subs matter, so a step may be negative here; ``settings`` moves them all into range.
    """

    def __init__(self, system, tunings, rate):
        wanted = range(len(system.freqs))
        if len(system.freqs) > SEARCH_POINTS:
            grid = [freq for freq in _grid() if system.freqs[0] <= freq <= system.freqs[-1]]
            if len(grid) >= MIN_POINTS:
                wanted = sorted({min(wanted, key=lambda index: abs(system.freqs[index] - freq)) for freq in grid})
            else:  # a dense band so narrow that the grid (almost) misses it
                wanted = wanted[::math.ceil(len(wanted) / SEARCH_POINTS)]
        self.freqs = [system.freqs[index] for index in wanted]
        protection = [None if tuning is None else subsonic_highpass(tuning) for tuning in tunings]
        # own[sub][point][seat], with the protection filter already in it
        self.own = [[[curve[index] * gain for curve in row] for index in wanted
                     for gain in (_protection_response(highpass, system.freqs[index], rate),)]
                    for row, highpass in zip(system.values, protection)]
        self.turns = [-2j * math.pi * freq * DELAY_STEP_MS / 1000 for freq in self.freqs]
        self.count = len(self.own)
        self.neutral = ((0, 0, False),) * self.count
        self._prepare()

    def _prepare(self):
        self.phases, self.before = {}, None
        self.before = self._shape(self._total(self.neutral))
        rows = list(zip(*self.own))
        self.loudest = _level(statistics.fmean(sum(map(abs, cell)) ** 2 for row in rows for cell in zip(*row)))

    def thinned(self):
        """The same search on every second point, for the first rough pass."""
        other = copy.copy(self)
        other.own, other.turns = [rows[::2] for rows in self.own], self.turns[::2]
        other._prepare()
        return other

    def _factors(self, state):
        delay, trim, inverted = state
        if delay not in self.phases:
            self.phases[delay] = [cmath.exp(turn * delay) for turn in self.turns]
        gain = 10 ** (trim * TRIM_STEP_DB / 20) * (-1 if inverted else 1)
        return [gain * phase for phase in self.phases[delay]]

    def _total(self, state, indices=None):
        """The sum of all subs, or of some."""
        total = [[0j] * len(self.own[0][0]) for _ in self.turns]
        for index in range(self.count) if indices is None else indices:
            total = self._add(total, self.own[index], self._factors(state[index]))
        return total

    @staticmethod
    def _add(total, own, factors):
        return [[a + b * factor for a, b in zip(row, mine)] for row, mine, factor in zip(total, own, factors)]

    @staticmethod
    def _shape(total):
        """(difference between seats, flatness, spread, level), all in dB."""
        energy, deviation, means, low, high, log = 0.0, 0.0, [], math.inf, -math.inf, math.log10
        seats = len(total[0])
        for row in total:
            powers = [value.real * value.real + value.imag * value.imag + SILENCE for value in row]
            energy += sum(powers)
            levels = [10 * log(power) for power in powers]
            mean = sum(levels) / seats
            # Rounding can take this a hair below zero when all seats are the same.
            deviation += max(0.0, sum([level * level for level in levels]) / seats - mean * mean) ** .5
            means.append(mean)
            low, high = min(low, *levels), max(high, *levels)
        average = sum(means) / len(means)
        return (deviation / len(means), math.sqrt(sum((mean - average) ** 2 for mean in means) / len(means)),
                high - low, _level(energy / seats / len(total)))

    def score(self, total, state, strict=False):
        """The weighted sum of ``WEIGHTS``; lower is better.

        ``strict`` adds the penalty for more difference between the seats than before. It ranks finished alignments;
        during the search such a wall would stop it on its way to a better place.
        """
        seat, flatness, spread, level = self._shape(total)
        # The loudest sub ends at 0 dB, which moves the level but none of the differences.
        level -= max(one[1] for one in state) * TRIM_STEP_DB
        return _objective(seat, flatness, spread, self.loudest - level, self._span(state) * DELAY_STEP_MS,
                          self.before[0] if strict else math.inf)

    def evaluate(self, state, strict=False):
        return self.score(self._total(state), state, strict)

    @staticmethod
    def _span(state):
        delays = [one[0] for one in state]
        return max(delays) - min(delays)

    @staticmethod
    def _choices(moved, others, span, reach, step):
        """Changes for ``moved``, the smallest first, that keep all subs within ``span`` of each other."""
        low, high = max(others) - span - min(moved), min(others) + span - max(moved)
        offsets = sorted(range(-reach, reach + 1, step), key=lambda offset: (abs(offset), offset))
        return [offset for offset in offsets if low <= offset <= high]

    def descend(self, state, score, delay_reach, delay_step, trim_reach, trim_step):
        """Change one sub or one pair at a time, first delay with polarity, then trim, until nothing helps."""
        # Moving a group is the same as moving all others the other way, so half of the groups is enough.
        groups = [(index,) for index in range(1 if self.count == 2 else 0, self.count)]
        if self.count == 4:
            groups += [(1, 2), (1, 3), (2, 3)]
        for _ in range(MAX_ROUNDS):
            before = score
            for group in groups:
                rest = self._total(state, [index for index in range(self.count) if index not in group])
                for field in (0, 1):
                    mine = self._total(state, group)
                    values = [[one[field] for index, one in enumerate(state) if (index in group) is inside]
                              for inside in (True, False)]
                    if field:
                        changes = [(0, change, False) for change in
                                   self._choices(*values, TRIM_SPAN, trim_reach, trim_step)]
                    else:
                        changes = [(change, 0, flip) for change in
                                   self._choices(*values, DELAY_SPAN, delay_reach, delay_step)
                                   for flip in ((False, True) if delay_reach == DELAY_SPAN else (False,))]
                    start = state
                    for change in changes:
                        trial = tuple((one[0] + change[0], one[1] + change[1], one[2] is not change[2])
                                      if index in group else one for index, one in enumerate(start))
                        value = self.score(self._add(rest, mine, self._factors(change)), trial)
                        if value < score - 1e-9:
                            state, score = trial, value
            if score >= before - 1e-6:
                break
        return state, score

    def _starts(self):
        """Rough alignments (1 ms, 2 dB), the best first; a stable sort lets ties keep their order."""
        found = []
        if self.count == 2:  # few enough to try them all: the best trim for every delay and polarity
            delays = sorted(range(-DELAY_SPAN, DELAY_SPAN + 1, 20), key=lambda value: (abs(value), value))
            trims = sorted(range(-TRIM_SPAN, TRIM_SPAN + 1, 8), key=lambda value: (abs(value), value))
            for delay, flip in itertools.product(delays, (False, True)):
                states = [((0, 0, False), (delay, trim, flip)) for trim in trims]
                found.append(min(((state, self.evaluate(state)) for state in states), key=lambda item: item[1]))
        else:
            rough = self.thinned()
            for flips in itertools.product((False, True), repeat=self.count - 1):
                state = tuple((0, 0, flip) for flip in (False, *flips))
                found.append(rough.descend(state, rough.evaluate(state), DELAY_SPAN, 20, TRIM_SPAN, 8))
        found.sort(key=lambda item: item[1])
        return [state for state, _ in found[:KEPT_STARTS[self.count]]]

    def run(self):
        best = self.neutral, self.evaluate(self.neutral, strict=True)
        for state in self._starts():
            score = self.evaluate(state)
            for steps in ((20, 5, 8, 4), (5, 1, 4, 1)):  # down to 0.05 ms and 0.25 dB
                state, score = self.descend(state, score, *steps)
            score = self.evaluate(state, strict=True)
            if score < best[1]:
                best = state, score
        return best[0]


def _settings(state, names, tunings):
    """The subs of a plan. The earliest sub gets no delay, the loudest no cut and the first keeps its polarity."""
    first, top, turned = min(one[0] for one in state), max(one[1] for one in state), state[0][2]
    return [{**_neutral(name, tuning), 'delay_ms': _tidy((delay - first) * DELAY_STEP_MS, 2),
             'polarity': POLARITIES[inverted != turned], 'trim_db': _tidy((trim - top) * TRIM_STEP_DB, 2)}
            for name, tuning, (delay, trim, inverted) in zip(names, tunings, state)]


def _fit_peq(freqs, mean, count, rate):
    """Greedy cuts on the mean curve. A cut has to flatten more than ``PEQ_COST`` per dB of level that it takes."""
    curve, bands, taken = list(mean), [], 0.0
    score = statistics.pstdev(curve)
    for _ in range(count):
        average, best = statistics.fmean(curve), None
        peaks = [index for index in range(len(curve)) if curve[index] > average
                 and curve[index] >= max(curve[max(0, index - 1):index + 2])]
        for index in sorted(peaks, key=lambda index: (-curve[index], index))[:4]:
            for q in PEQ_QS:
                for half_db in range(1, 25):
                    gain, freq = -half_db / 2, round(freqs[index], 1)
                    if half_db / 2 > curve[index] - average + 3:
                        break
                    cut = [_level(abs(peaking_response(freq, gain, q, at, rate)) ** 2) for at in freqs]
                    after = [level + change for level, change in zip(curve, cut)]
                    value = statistics.pstdev(after) + PEQ_COST * (taken - statistics.fmean(cut))
                    if value < score - PEQ_MIN_GAIN and (best is None or value < best[0]):
                        best = value, {'type': 'Peaking', 'freq_hz': freq, 'gain_db': gain, 'q': q}, after, cut
        if best is None:
            break
        score, band, curve, cut = best
        taken -= statistics.fmean(cut)
        bands.append(band)
    return bands


def _camilladsp(subs, shared_peq):
    """Filters and pipeline steps; channel 0 is the first sub, and so on. The protection comes first."""
    def peaking(band):
        return {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': band['freq_hz'], 'gain': band['gain_db'],
                                                 'q': band['q']}}
    filters, pipeline = {}, []
    shared = {f'multisub_shared_peq_{index + 1}': peaking(band) for index, band in enumerate(shared_peq)}
    filters.update(shared)
    for index, sub in enumerate(subs):
        prefix, highpass = f'multisub_{index + 1}', sub.get('subsonic_hpf')
        own = {}
        if highpass:
            own[prefix + '_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
                'type': highpass['type'], 'freq': highpass['freq_hz'], 'order': highpass['order']}}
        own.update({f'{prefix}_peq_{number + 1}': peaking(band) for number, band in enumerate(sub.get('peq') or [])})
        own[prefix + '_trim'] = {'type': 'Gain', 'parameters': {
            'gain': sub['trim_db'], 'inverted': sub['polarity'] == 'inverted', 'scale': 'dB'}}
        if sub['delay_ms'] > 0:
            own[prefix + '_delay'] = {'type': 'Delay', 'parameters': {
                'delay': sub['delay_ms'], 'unit': 'ms', 'subsample': True}}
        filters.update(own)
        pipeline.append({'type': 'Filter', 'channels': [index], 'names': [*own, *shared]})
    return {'applied': False, 'filters': filters, 'pipeline': pipeline}


def _subsonic_list(subs):
    return [{'subwoofer': index + 1, **sub['subsonic_hpf']} for index, sub in enumerate(subs)
            if sub.get('subsonic_hpf')]


def optimize_multisub(responses, *, max_peq=0, ported_tuning_hz=None, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """The delay, polarity and trim of every sub that make the bass most even, as a plan. Nothing is applied.

    ``ported_tuning_hz`` is the port tuning of all subs, a list with one value per sub, or a dict by name; None is a
    sub that is not known to be ported. Each ported sub gets its subsonic high-pass, and the search takes the phase of
    that filter into account. ``max_peq`` allows up to that many cuts, the same for all subs.

    A fixed search without random numbers: the same input gives the same plan. It finds a good alignment, not
    provably the best one. ``before`` is the same system unaligned, with the subsonic protection already in place.
    """
    system, rate = _System(responses), _sample_rate(sample_rate_hz)
    if type(max_peq) is not int or not 0 <= max_peq <= MAX_PEQ:
        raise MultisubError(f'max_peq: must be a whole number from 0 to {MAX_PEQ}')
    tunings = _tunings(ported_tuning_hz, system.sub_names)
    search = _Search(system, tunings, rate)
    neutral = _settings(search.neutral, system.sub_names, tunings)
    subs, before = _settings(search.run(), system.sub_names, tunings), _simulate(system, neutral, [], rate)[0]
    after, _, mean = _simulate(system, subs, [], rate)
    scores = [_objective(*(metrics[name] for name in METRICS[:3]),
                         -metrics['headroom_delta_db'] - before['summation_loss_db'],
                         max(sub['delay_ms'] for sub in settings), before['seat_std_db'])
              for metrics, settings in ((after, subs), (before, neutral))]
    if scores[0] >= scores[1]:  # possible if the search used only some of the points
        subs = neutral
        after, _, mean = _simulate(system, subs, [], rate)
    chosen = [min(range(len(system.freqs)), key=lambda index: abs(system.freqs[index] - freq)) for freq in search.freqs]
    peq = _fit_peq(search.freqs, [mean[index] for index in chosen], max_peq, rate)
    while peq:
        result = _simulate(system, subs, peq, rate)[0]
        if result['flatness_std_db'] < after['flatness_std_db']:
            after = result
            break
        peq.pop()

    notes = list(system.notes)
    if system.room:
        notes.append('Calculated for an empty rectangular room, not measured. Measure every sub at every seat, with '
                     'one timing reference, before you use these values.')
    if subs == neutral:
        notes.append('No alignment found that beats the subs as they are.')
    notes += [f'The {label} got worse: {before[name]:.2f} dB before, {after[name]:.2f} dB after.' for name, label in
              zip(METRICS, ('difference between the seats', 'flatness', 'range from lowest to highest level'))
              if after[name] > before[name]]
    if after['headroom_delta_db'] < -3:
        notes.append(f"The bass gets {-after['headroom_delta_db']:.1f} dB quieter. Do not make up for it with a boost; "
                     'lower the main speakers instead.')
    if after['summation_loss_db'] < -6:
        notes.append('The subs still cancel each other a good deal; another position helps more than settings.')
    if None in tunings:
        notes.append('A sub without a port tuning gets no subsonic high-pass. If it is ported, give its tuning: it '
                     'needs that protection.')
    notes += ['The delays are relative to each other. Align the subs as a group with the main speakers afterwards.',
              'Pipeline channels count the subs from 0; map them to the real outputs. Keep the protection limiter as '
              'the last filter of every output.']
    plan = {'applied': False, 'sample_rate_hz': rate,
            'source': {'kind': 'synthetic' if system.room else 'measurement', 'room': system.room,
                       'seat_names': list(system.seat_names), 'points': len(system.freqs)},
            'subwoofers': subs, 'shared_peq': peq, 'subsonic_filters': _subsonic_list(subs),
            'before': before, 'after': after,
            'improvement': {**{f'{name}_reduction': _tidy(before[name] - after[name]) for name in METRICS[:3]},
                            'seat_std_pct': _tidy(100 * (1 - after['seat_std_db'] / before['seat_std_db']), 1)
                            if before['seat_std_db'] else 0.0,
                            'headroom_delta_db': after['headroom_delta_db']},
            'camilladsp': _camilladsp(subs, peq), 'notes': notes, 'safety_rule': SAFETY_RULE}
    plan['safety'] = audit_multisub_plan(plan, ported_tuning_hz=tunings)
    if not plan['safety']['safe']:  # a bug: such a plan must not leave this module
        raise MultisubError('the calculated plan failed its own audit: ' + '; '.join(plan['safety']['violations'][:3]),
                            'unsafe_plan')
    return plan


# ---- audit ---------------------------------------------------------------------------------------
MAX_DEPTH, MAX_FINDINGS = 32, 100
PLAN_KEYS = ('applied', 'sample_rate_hz', 'source', 'subwoofers', 'shared_peq', 'subsonic_filters', 'before', 'after',
             'improvement', 'camilladsp', 'notes', 'safety_rule', 'safety')
SUB_KEYS = ('name', 'delay_ms', 'polarity', 'trim_db', 'enclosure', 'port_tuning_hz', 'subsonic_hpf', 'peq')


def _short(value):
    return repr(value)[:40] if isinstance(value, (str, int, float, bool, type(None))) else type(value).__name__


def _not_finite(value, path='plan', depth=0):
    """The paths of all numbers that are NaN, infinite or too large."""
    if depth > MAX_DEPTH:
        raise ValueError('nested too deeply')
    if isinstance(value, (dict, list, tuple)):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _not_finite(item, f'{path}.{str(key)[:40]}', depth + 1)
    elif type(value) in (int, float) and not _is_number(value):
        yield path


class _Audit:
    def __init__(self):
        self.violations, self.warnings, self.subs, self.bands = [], [], 0, 0

    def limit(self, value, where, limits, unit=''):
        if _within(value, limits):
            return
        reason = ''
        if _is_number(value):
            reason = f', not {value:g}'
            if 'gain_db' in where or 'trim_db' in where:
                reason += ' (a boost)' if value > 0 else ''
        self.violations.append(f'{where}: must be a finite number from {limits[0]:g} to {limits[1]:g}{unit}{reason}')

    def keys(self, entry, allowed, where):
        for key in entry:
            if key not in allowed:
                self.violations.append(f'{where}: {_short(key)} is not a known setting and cannot be checked')

    def peq(self, bands, where):
        if not isinstance(bands, (list, tuple)):
            self.violations.append(f'{where}: must be a list of bands')
            return
        if len(bands) > MAX_PEQ:
            self.violations.append(f'{where}: at most {MAX_PEQ} bands are allowed, not {len(bands)}')
        for index, band in enumerate(bands[:MAX_FINDINGS]):
            at = f'{where}[{index}]'
            self.bands += 1
            if not isinstance(band, dict):
                self.violations.append(f'{at}: must be a dict')
                continue
            self.keys(band, ('type', 'freq_hz', 'gain_db', 'q'), at)
            if band.get('type', 'Peaking') != 'Peaking':
                self.violations.append(f'{at}.type: must be Peaking')
            self.limit(band.get('freq_hz'), f'{at}.freq_hz', PEQ_FREQ_HZ, ' Hz')
            self.limit(band.get('gain_db'), f'{at}.gain_db', PEQ_GAIN_DB, ' dB')
            self.limit(band.get('q'), f'{at}.q', PEQ_Q)

    def subsonic(self, sub, where, declared):
        """A ported sub needs a real high-pass that is high enough for its port."""
        enclosure, tuning, highpass = sub.get('enclosure', 'unspecified'), sub.get('port_tuning_hz'), \
            sub.get('subsonic_hpf')
        if not isinstance(enclosure, str) or enclosure not in ENCLOSURES:
            self.violations.append(f"{where}.enclosure: must be one of {', '.join(ENCLOSURES)}")
        if tuning is not None:
            self.limit(tuning, f'{where}.port_tuning_hz', PORT_TUNING_HZ, ' Hz')
            if enclosure == 'sealed':
                self.violations.append(f'{where}: a sealed sub has no port_tuning_hz')
        ported = enclosure == 'ported' or tuning is not None or declared is not None
        known = [value for value in (tuning, declared) if _is_number(value)]
        if highpass is None:
            if ported:
                self.violations.append(f'{where}: a ported sub without its subsonic high-pass (subsonic_hpf)')
            elif enclosure != 'sealed':
                self.warnings.append(f'{where}: it is not stated whether this sub is ported; a ported one needs a '
                                     'subsonic high-pass.')
            return
        if not isinstance(highpass, dict):
            self.violations.append(f'{where}.subsonic_hpf: must be a dict')
            return
        at = f'{where}.subsonic_hpf'
        self.keys(highpass, ('type', 'freq_hz', 'order'), at)
        kind, order, freq = (highpass.get(key) for key in ('type', 'order', 'freq_hz'))
        if not isinstance(kind, str) or type(order) is not int or (kind, order) not in HIGHPASS_Q:
            self.violations.append(f'{at}: must be a ButterworthHighpass or LinkwitzRileyHighpass of order 2 or 4')
        self.limit(freq, f'{at}.freq_hz', (SUBSONIC_MIN_HZ, SUBSONIC_MAX_HZ), ' Hz')
        if ported and _within(freq, (SUBSONIC_MIN_HZ, SUBSONIC_MAX_HZ)):
            floor = _subsonic_floor(max(known, default=None))
            if not known:
                self.warnings.append(f'{where}: the port tuning is not known; only the {SUBSONIC_MIN_HZ:g} Hz floor '
                                     'was checked.')
            elif freq < floor:
                self.violations.append(f'{at}.freq_hz: {freq:g} Hz is too low for a port tuned to {max(known):g} Hz; '
                                       f'at least {floor:.1f} Hz is needed')
            elif freq > max(known):
                self.warnings.append(f'{at}.freq_hz: {freq:g} Hz is above the port tuning and removes usable bass.')

    def sub(self, sub, where, declared):
        self.subs += 1
        if not isinstance(sub, dict):
            self.violations.append(f'{where}: must be a dict')
            return
        self.keys(sub, SUB_KEYS, where)
        if 'name' in sub and not _good_name(sub['name']):
            self.violations.append(f'{where}.name: must be 1 to {MAX_NAME} printable characters')
        delay = sub.get('delay_ms')
        self.limit(delay, f'{where}.delay_ms', DELAY_MS, ' ms')
        if _is_number(delay) and STORED_DELAY_MS < delay <= DELAY_MS[1]:
            self.warnings.append(f'{where}.delay_ms: a stored configuration accepts at most {STORED_DELAY_MS:g} ms.')
        self.limit(sub.get('trim_db'), f'{where}.trim_db', TRIM_DB, ' dB')
        if not isinstance(sub.get('polarity'), str) or sub['polarity'] not in POLARITIES:
            self.violations.append(f'{where}.polarity: must be normal or inverted')
        self.subsonic(sub, where, declared)
        self.peq([] if sub.get('peq') is None else sub['peq'], f'{where}.peq')

    def preview(self, plan, subs, shared):
        """The parts that repeat the settings must say the same: these filters are what somebody would copy."""
        if 'subsonic_filters' in plan and plan['subsonic_filters'] != _subsonic_list(subs):
            self.violations.append('subsonic_filters: does not match the subwoofers of the plan')
        preview = plan.get('camilladsp')
        if preview is None:
            return
        if not isinstance(preview, dict):
            self.violations.append('camilladsp: must be a dict')
            return
        expected = _camilladsp(subs, shared)
        self.keys(preview, expected, 'camilladsp')
        if preview.get('applied') is not False:
            self.violations.append('camilladsp.applied: must be false')
        if preview.get('pipeline') != expected['pipeline']:
            self.violations.append('camilladsp.pipeline: does not match the settings of the plan')
        filters = preview.get('filters')
        if not isinstance(filters, dict):
            self.violations.append('camilladsp.filters: must be a dict')
            return
        for name in dict.fromkeys([*expected['filters'], *filters]):
            if name not in filters or filters[name] != expected['filters'].get(name):
                self.violations.append(f'camilladsp.filters.{str(name)[:40]}: does not match the settings of the plan')

    def plan(self, plan, declared):
        for path in itertools.islice(_not_finite(plan), MAX_FINDINGS):
            self.violations.append(f'{path}: is not a finite number')
        for key, value in plan.items():
            if key not in PLAN_KEYS:
                message = f'{_short(key)} is not a known part of a plan and was not checked'
                (self.violations if isinstance(value, (dict, list, tuple)) else self.warnings).append(message)
        if plan.get('applied', False) is not False:
            self.violations.append('applied: must be false; a plan is only a preview')
        rate = plan.get('sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ)
        if type(rate) is not int or not _within(rate, SAMPLE_RATE_HZ):
            self.violations.append('sample_rate_hz: must be a whole number from {} to {}'.format(*SAMPLE_RATE_HZ))
        subs, shared = plan.get('subwoofers'), plan.get('shared_peq')
        shared = [] if shared is None else shared
        self.peq(shared, 'shared_peq')
        if not isinstance(subs, (list, tuple)):
            self.violations.append('subwoofers: must be a list with one dict per sub')
            return
        if not SUB_COUNT[0] <= len(subs) <= SUB_COUNT[1]:
            self.violations.append(f'subwoofers: must be {SUB_COUNT[0]} to {SUB_COUNT[1]} subs, not {len(subs)}')
        names = [sub.get('name', f'sub_{index + 1}') if isinstance(sub, dict) else None
                 for index, sub in enumerate(subs)]
        tunings = [None] * len(subs)
        try:
            tunings = _tunings(declared, names)
        except (MultisubError, TypeError) as error:
            self.violations.append(str(error))
        for index, (sub, tuning) in enumerate(zip(subs[:MAX_FINDINGS], tunings)):
            self.sub(sub, f'subwoofers[{index}]', tuning)
        if not self.violations:
            if len(set(names)) != len(names):
                self.violations.append('subwoofers: two subs have the same name')
            self.preview(plan, subs, shared)


def audit_multisub_plan(plan, *, ported_tuning_hz=None):
    """Check a plan against the fixed limits: ``{'ok', 'safe', 'violations', 'warnings', 'checked_...'}``.

    The plan may come from ``optimize_multisub`` or from anywhere else; what it says about its own safety is ignored.
    ``ported_tuning_hz`` (as for ``optimize_multisub``) states which subs are ported whatever the plan says. This never
    raises: what cannot be read is a violation, so a plan is safe only when every check could be made and passed.
    """
    audit, plan = _Audit(), _candidate(plan)
    if isinstance(plan, dict):
        try:
            audit.plan(plan, ported_tuning_hz)
        except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
            audit.violations.append(f'the plan could not be read completely ({type(error).__name__})')
    else:
        audit.violations.append('the plan must be a dict')
    violations = list(dict.fromkeys(audit.violations))
    return {'ok': not violations, 'safe': not violations, 'violations': violations[:MAX_FINDINGS],
            'warnings': list(dict.fromkeys(audit.warnings))[:MAX_FINDINGS], 'checked_subwoofers': audit.subs,
            'checked_peq_bands': audit.bands}


# ---- command line --------------------------------------------------------------------------------
def error_payload(error):
    """{'code', 'message'} of a MultisubError."""
    return {'code': error.code, 'message': str(error)}


def _read(path, option):
    try:
        return read_json_file(path, option, MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise MultisubError(str(error), error.code) from None


def _parse_room(text):
    try:
        values = [float(part) for part in text.lower().split('x')]
    except ValueError:
        values = []
    if len(values) != 3:
        raise MultisubError('--room: must be LENGTHxWIDTHxHEIGHT in metres, for example 6x5.4x2.6')
    return values


def _parse_tunings(text):
    """None, one number, or a list from ``35,none``."""
    if text is None:
        return None
    try:
        values = [None if part.strip().lower() == 'none' else float(part) for part in text.split(',')]
    except ValueError:
        raise MultisubError('--ported-tuning-hz: must be a number, or one per sub such as 35,none') from None
    return values[0] if len(values) == 1 else values


def _cli_system(args):
    """The input that --file, --preset and --room describe, or None."""
    if args.file is not None:
        if args.preset is not None or args.room is not None:
            raise MultisubError('give either --file, or --preset and --room, not both')
        return _read(args.file, '--file')
    if args.preset is None and args.room is None:
        return None
    spec = {'preset': args.preset or DEFAULT_PRESET}
    if args.room is not None:
        spec['dimensions_m'] = _parse_room(args.room)
    return spec


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio multisub`` action, or MultisubError."""
    if action == 'audit':
        return audit_multisub_plan(_read(args.file, '--file'), ported_tuning_hz=_parse_tunings(args.ported_tuning_hz))
    system = _cli_system(args)
    if action == 'optimize':
        if system is None:
            raise MultisubError('give --file, --preset or --room')
        return {'ok': True, 'plan': optimize_multisub(system, max_peq=args.max_peq,
                                                      ported_tuning_hz=_parse_tunings(args.ported_tuning_hz))}
    plan = None if args.plan is None else _candidate(_read(args.plan, '--plan'))
    if args.plan is not None and not isinstance(plan, (dict, list)):
        raise MultisubError('--plan: must be a plan or a list with one object per sub', 'unsafe_plan')
    if system is None:  # a plan for a calculated room says which room that was
        source = plan.get('source') if isinstance(plan, dict) else None
        if not isinstance(source, dict) or not isinstance(source.get('room'), dict):
            raise MultisubError('give --file, --preset or --room; only a plan for a calculated room can do without')
        system = {'room': source['room']}
    return {'ok': True, 'aligned': plan is not None, 'simulation': simulate_multisub_response(system, plan)}


def _format_plan(plan):
    source = plan['source']
    lines = [f"Alignment of {len(plan['subwoofers'])} subs for {len(source['seat_names'])} seats, from "
             f"{'a calculated room' if source['room'] else 'measured responses'}. Nothing was applied."]
    if source['room']:
        lines.append('Room ' + ' x '.join(f'{size:.2f} m' for size in source['room']['dimensions_m'])
                     + (f", placement {source['room']['preset']}" if source['room'].get('preset') else ''))
    for sub in plan['subwoofers']:
        highpass = sub['subsonic_hpf']
        lines.append(f"  {sub['name']}: delay {sub['delay_ms']:.2f} ms, {sub['polarity']} polarity, trim "
                     f"{sub['trim_db']:.2f} dB"
                     + (f", subsonic high-pass {highpass['freq_hz']:g} Hz" if highpass else ''))
    lines += [f"  EQ for all subs: {band['freq_hz']:g} Hz, {band['gain_db']:g} dB, Q {band['q']:g}"
              for band in plan['shared_peq']]
    for label, name in (('Between seats', 'seat_std_db'), ('Flatness', 'flatness_std_db'),
                        ('Highest to lowest', 'spread_db')):
        lines.append(f"{label}: {plan['before'][name]:.2f} dB -> {plan['after'][name]:.2f} dB")
    lines.append(f"Level: {plan['after']['headroom_delta_db']:.2f} dB relative to the unaligned subs")
    lines.append(f"Safety audit: {'passed' if plan['safety']['safe'] else 'FAILED'}")
    return lines + [f'Warning: {text}' for text in plan['safety']['warnings']] \
        + [f'Note: {note}' for note in plan['notes']]


def _format_simulation(report):
    result = report['simulation']
    lines = [f"{len(result['sub_names'])} subs, {'aligned as planned' if report['aligned'] else 'not aligned'}, at "
             f"{len(result['seats'])} seats from {result['freqs_hz'][0]:g} to {result['freqs_hz'][-1]:g} Hz",
             f"Between seats: {result['seat_std_db']:.2f} dB (standard deviation), {result['seat_spread_db']:.2f} dB "
             'from loudest to quietest',
             f"Flatness: {result['flatness_std_db']:.2f} dB. Highest to lowest: {result['spread_db']:.2f} dB",
             f"Level: {result['headroom_delta_db']:.2f} dB relative to the unaligned subs, "
             f"{result['summation_loss_db']:.2f} dB relative to a perfect sum"]
    for seat in result['seats']:
        low, high = min(seat['level_db']), max(seat['level_db'])
        lines.append(f"  {seat['name']}: {low:.1f} dB at {result['freqs_hz'][seat['level_db'].index(low)]:.0f} Hz to "
                     f"{high:.1f} dB at {result['freqs_hz'][seat['level_db'].index(high)]:.0f} Hz")
    return lines + [f'Note: {note}' for note in result['notes']]


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'optimize':
        lines = _format_plan(report['plan'])
    elif action == 'simulate':
        lines = _format_simulation(report)
    else:
        lines = [f"Plan is {'safe' if report['safe'] else 'NOT SAFE'}: checked {report['checked_subwoofers']} subs and "
                 f"{report['checked_peq_bands']} EQ bands"]
        lines += [f'  - {text}' for text in report['violations']]
        lines += [f'Warning: {text}' for text in report['warnings']]
    return '\n'.join([*lines, SAFETY_RULE])
