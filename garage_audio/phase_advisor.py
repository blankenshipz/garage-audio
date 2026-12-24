"""Phase, polarity and crossover group-delay diagnostics: read-only advice inside fixed safety bounds.

Standard library only, and pure: nothing here reads a file, opens a device, plays or applies anything.
Everything is computed from analog prototypes of ideal drivers, so a result is a starting point for a
measurement, never a replacement for one. All three functions take one dict and never raise on bad input.

``evaluate_polarity_and_summation(payload)``: how two channels, ``a`` and ``b``, add up.
    pair                 'stereo' (a left, b right), 'sub_main' (a sub, b main) or 'biamp' (a woofer, b tweeter)
    crossover_topology   'LR2', 'LR4', 'BW2', 'BW4' or 'none'; a gets the low-pass, b the high-pass. Optional and
                         without effect for 'stereo'
    crossover_hz         needed with a crossover; otherwise an optional reference frequency
    delay_ms             how much later b arrives than a, 0 or more (default 0)
    polarity_a/_b        'normal' (default) or 'inverted'
    level_a_db/_b_db     cut-only trims, 0 (default) or less
    tweeter_hpf_hz       'biamp' only, 800 Hz or more: the corner of the tweeter high-pass (default crossover_hz)
    measured_phase_difference  [{freq_hz, phase_deg}], ascending: phase of b minus phase of a, measured with the
                         filters, delay and polarity above in place. It replaces the modelled phase inside its range;
                         outside it the difference from the model at the nearest end is kept

``analyze_group_delay(payload)``: group delay of a cascade against audibility, and the nature of measured dips.
    sections             [{type: 'highpass' | 'lowpass', topology, freq_hz}, {type: 'sealed', fc_hz, qtc},
                          {type: 'ported', fb_hz, ql (optional)}, {type: 'allpass', order: 1 | 2, freq_hz,
                          q (order 2 only)}]
    freq_min_hz, freq_max_hz, points   the logarithmic grid (default 20, 20000, 121)
    measured             [{freq_hz, magnitude_db, phase_deg}] or [{freq_hz, magnitude_db, excess_phase_deg}], ascending
    At least one of ``sections`` and ``measured`` is needed.

A value of None means not given. Both functions return a report: ``schema_version``, ``kind``, ``ok``, ``applied`` and
``live_sound_changed`` (always False), ``verdict``, ``inputs`` (the checked input with its defaults), the results,
``warnings`` and ``recommendations``. Bad input gives ``ok`` False with ``errors`` and no results.

``audit_phase_plan(plan)`` accepts three shapes and computes everything again from ``inputs``:
    * a complete report of either function (it has ``kind``): every field must be there and must match;
    * ``{'inputs': {...}, ...}`` with any of the report fields as claims: the claims that are there must match;
    * ``{'summation': ..., 'group_delay': ..., 'eq': [{freq_hz, gain_db, q}], 'applied': False,
      'live_sound_changed': False}`` with at least one of the first two, each in one of the shapes above.
A cancellation is judged in the ``recommended`` configuration if there is one, otherwise in the inputs themselves.

Physics
    A Linkwitz-Riley filter is a Butterworth filter of half the order, squared. High-pass over low-pass is s^2
    (order 2) or s^4 (order 4) divided by 1, so second-order bands are 180 degrees apart at every frequency and
    fourth-order bands are in phase, for Butterworth as for Linkwitz-Riley. LR2 and BW2 therefore need one band inverted
    and LR4 and BW4 do not. Aligned, LR sums to 0 dB and BW to +3 dB at the crossover.

    Group delay is exact: for a polynomial P, d arg P(jw)/dw = Re(P'(jw)/P(jw)). The zeros of these filters are at the
    origin and add a constant phase only; an all-pass has mirrored zeros and counts twice. It is never negative for
    these sections (it can be for other minimum-phase filters, such as a parametric cut).

    Ported box: Small's fourth-order model with the driver and box of the lossless B4 alignment (fs = fb,
    Qts = 0.383, compliance ratio 1.414). ``ql`` adds leakage losses to that same box; without it the box is lossless.

    Audibility: threshold_ms = max(1.6, 1000 / f), one cycle in the bass and 1.6 ms from 625 Hz up. This is a
    simplification: published thresholds (Blauert and Laws) are about 1 to 3 ms from 500 Hz to 8 kHz, and 1 to 1.5
    cycles is a rule of thumb for deep bass.

Measured dips
    The minimum phase follows from the magnitude through Bode's gain-phase integral, solved exactly for straight lines
    between the measured points. The rest is excess phase. A delay, taken from the points around the dip, is
    removed; if the remaining excess phase turns by 90 degrees or more between the half-depth points, the dip is
    not minimum-phase, and up to 45 degrees it is. A phase flip of 120 degrees or more in one step of a dip of at
    least 12 dB also counts as a cancellation: such a zero is too close to the axis to resolve or to equalise.
    Limits: the magnitude is taken as flat outside the measured range, so dips near its ends are uncertain; noise,
    smoothing and a coarse grid blur the result; time of flight should be removed first, because the phase must not turn
    by more than 180 degrees between two points. A reflection weaker than the direct sound gives a dip that truly is
    minimum-phase and still changes with position. So no classification ever justifies a boost.
"""
import cmath
import math

SCHEMA_VERSION = 1
PAIRS = {'stereo': ('left', 'right'), 'sub_main': ('sub', 'main'), 'biamp': ('woofer', 'tweeter')}
REFERENCE_HZ = {'stereo': 1000.0, 'sub_main': 80.0, 'biamp': 2000.0}  # without a crossover_hz
TOPOLOGIES = ('LR2', 'LR4', 'BW2', 'BW4', 'none')
POLARITIES = ('normal', 'inverted')
TWEETER_HPF_FLOOR_HZ = 800.0  # crossover_advisor.TWEETER_HPF_FLOOR_HZ

FREQ_LIMITS = (1.0, 100000.0)
CROSSOVER_LIMITS = (20.0, 20000.0)
DELAY_LIMITS = (0.0, 200.0)
LEVEL_LIMITS = (-60.0, 0.0)
PHASE_LIMITS = (-1e6, 1e6)
MAGNITUDE_LIMITS = (-200.0, 200.0)
MAX_ADJUST_MS = 20.0  # audio_config.ALIGNMENT_LIMITS['delay_ms']
MAX_SECTIONS, MAX_MEASURED, MIN_MEASURED = 32, 512, 8
POINT_LIMITS = (8, 512)

SILENCE_DB = -120.0  # a perfect null is minus infinity, which JSON cannot hold
SUM_POINTS = 97      # odd: the middle point is the crossover itself
SEARCH_STEPS = 48    # per period
SCORE_CAP_DB = 40.0  # one narrow null must not outweigh the rest of the band
IMPROVEMENT_DB = 0.1  # a change has to be worth at least this much
ALIGNED_DB, SEVERE_NULL_DB = 1.0, 6.0
MIDBAND_THRESHOLD_MS, BASS_THRESHOLD_CYCLES, BASS_HZ = 1.6, 1.0, 200.0

DIP_DB, FLIP_DIP_DB = 3.0, 12.0
FLIP_DEG, NON_MINIMUM_DEG, MINIMUM_DEG = 120.0, 90.0, 45.0
MAX_DIPS = 16

MAX_DEPTH, MAX_NODES, MAX_ITEMS, MAX_TEXT, MAX_VIOLATIONS = 10, 20000, 1024, 2000, 50
TOLERANCE = 0.01  # dB, ms, degrees or Hz between a claim and the recomputed value

SUM_FIELDS = ('pair', 'crossover_topology', 'crossover_hz', 'delay_ms', 'polarity_a', 'polarity_b', 'level_a_db',
              'level_b_db', 'tweeter_hpf_hz', 'measured_phase_difference')
DELAY_FIELDS = ('sections', 'freq_min_hz', 'freq_max_hz', 'points', 'measured')
SECTION_FIELDS = {'highpass': ('topology', 'freq_hz'), 'lowpass': ('topology', 'freq_hz'),
                  'sealed': ('fc_hz', 'qtc'), 'ported': ('fb_hz', 'ql'), 'allpass': ('order', 'freq_hz', 'q')}


# ---- input ---------------------------------------------------------------------------------------
def _is_number(value):
    """A finite int or float; a bool is not a number, and an int too large for a float is not finite."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _number(value, label, limits):
    if not _is_number(value):
        raise ValueError(f'{label} must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise ValueError(f'{label} must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0  # + 0.0 turns -0.0 into 0.0


def _whole(value, label, limits):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f'{label} must be a whole number')
    if not limits[0] <= value <= limits[1]:
        raise ValueError(f'{label} must be from {limits[0]} to {limits[1]}')
    return value


def _choice(value, label, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f'{label} must be one of: ' + ', '.join(choices))
    return value


def _object(value, label, allowed):
    """A copy without the None values. An unknown key is an error: it may be a misspelled safety value."""
    if not isinstance(value, dict):
        raise ValueError(f'{label} must be an object')
    if any(not isinstance(key, str) or key not in allowed for key in value):
        raise ValueError(f'{label} has an unknown key; allowed: ' + ', '.join(allowed))
    return {key: item for key, item in value.items() if item is not None}


def _list(value, label, low, high):
    if not isinstance(value, (list, tuple)):
        raise ValueError(f'{label} must be a list')
    if not low <= len(value) <= high:
        raise ValueError(f'{label} must have {low} to {high} entries')
    return value


def _points(value, label, low, fields):
    """Measured points with exactly ``fields``, on ascending frequencies."""
    rows = []
    for index, item in enumerate(_list(value, label, low, MAX_MEASURED)):
        name = f'{label}[{index}]'
        given = _object(item, name, tuple(fields))
        rows.append({key: _number(given.get(key), f'{name}.{key}', limits) for key, limits in fields.items()})
        if index and rows[-1]['freq_hz'] <= rows[-2]['freq_hz']:
            raise ValueError(f'{label} must have ascending frequencies without duplicates')
    return rows


# ---- numbers -------------------------------------------------------------------------------------
def _round(value, digits=4):
    return round(value, digits) + 0.0  # + 0.0 turns -0.0 into 0.0


def _db(size):
    return max(SILENCE_DB, 20 * math.log10(size)) if size > 0 else SILENCE_DB


def _wrap(degrees):
    """The same angle above -180 and up to 180; rounding noise at -180 becomes 180."""
    value = math.remainder(degrees, 360.0)
    return 180.0 if value <= -180.0 + 1e-6 else value


def _log_grid(low, high, points):
    grid = [low * (high / low) ** (index / (points - 1)) for index in range(points)]
    grid[0], grid[-1] = low, high
    return grid


def _median(values):
    ordered, middle = sorted(values), len(values) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


# ---- filter prototypes ---------------------------------------------------------------------------
_B2, _B4_A, _B4_B = (math.sqrt(2.0), 2 * math.sin(math.pi / 8), 2 * math.sin(3 * math.pi / 8))
# Denominator polynomials in s = jf/fc, lowest power first.
DENOMINATORS = {'LR2': ((1.0, 1.0),) * 2, 'LR4': ((1.0, _B2, 1.0),) * 2, 'BW2': ((1.0, _B2, 1.0),),
                'BW4': ((1.0, _B4_A, 1.0), (1.0, _B4_B, 1.0))}
ORDERS = {'LR2': 2, 'LR4': 4, 'BW2': 2, 'BW4': 4}


def _poly(coefficients, s):
    """The polynomial and its derivative at ``s``."""
    value = slope = 0j
    for coefficient in reversed(coefficients):
        slope = slope * s + value
        value = value * s + coefficient
    return value, slope


def _response(topology, highpass, corner, freq):
    s = 1j * freq / corner
    value = s ** ORDERS[topology] if highpass else complex(1.0)
    for coefficients in DENOMINATORS[topology]:
        value /= _poly(coefficients, s)[0]
    return value


# ---- report frame --------------------------------------------------------------------------------
def _frame(kind, ok, **parts):
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'ok': ok, 'applied': False, 'live_sound_changed': False,
            **parts}


def _guarded(kind, build, payload):
    try:
        return build(payload)
    except ValueError as error:
        message = str(error)
    except Exception as error:  # an input nobody thought of is an error result, not a crash
        message = f'the input could not be evaluated ({type(error).__name__})'
    return _frame(kind, False, errors=[message])


# ---- summation -----------------------------------------------------------------------------------
def _sum_inputs(payload):
    given = _object(payload, 'payload', SUM_FIELDS)
    pair = _choice(given.get('pair'), 'pair', tuple(PAIRS))
    topology = _choice(given.get('crossover_topology', 'none' if pair == 'stereo' else None), 'crossover_topology',
                       TOPOLOGIES)
    corner = given.get('crossover_hz')
    if corner is not None:
        corner = _number(corner, 'crossover_hz', CROSSOVER_LIMITS)
    elif topology != 'none' and pair != 'stereo':
        raise ValueError('crossover_hz is needed with a crossover')
    result = {'pair': pair, 'crossover_topology': topology, 'crossover_hz': corner,
              'delay_ms': _number(given.get('delay_ms', 0.0), 'delay_ms', DELAY_LIMITS)}
    for name in ('polarity_a', 'polarity_b'):
        result[name] = _choice(given.get(name, 'normal'), name, POLARITIES)
    for name in ('level_a_db', 'level_b_db'):
        result[name] = _number(given.get(name, 0.0), name, LEVEL_LIMITS)
    highpass = given.get('tweeter_hpf_hz')
    if highpass is not None:
        if pair != 'biamp':
            raise ValueError('tweeter_hpf_hz is only for the biamp pair')
        highpass = _number(highpass, 'tweeter_hpf_hz', (TWEETER_HPF_FLOOR_HZ, CROSSOVER_LIMITS[1]))
    elif pair == 'biamp' and topology != 'none' and corner < TWEETER_HPF_FLOOR_HZ:
        raise ValueError(f'the tweeter high-pass (crossover_hz) must be at least {TWEETER_HPF_FLOOR_HZ:g} Hz')
    result['tweeter_hpf_hz'] = highpass
    measured = given.get('measured_phase_difference')
    result['measured_phase_difference'] = None if measured is None else _points(
        measured, 'measured_phase_difference', 1, {'freq_hz': FREQ_LIMITS, 'phase_deg': PHASE_LIMITS})
    return result


def _pair_response(inputs, reference, freq):
    """(a, b) with filters, trims, polarity and delay, from the model alone."""
    a = complex(10 ** (inputs['level_a_db'] / 20))
    b = complex(10 ** (inputs['level_b_db'] / 20))
    if inputs['pair'] != 'stereo' and inputs['crossover_topology'] != 'none':
        a *= _response(inputs['crossover_topology'], False, reference, freq)
        b *= _response(inputs['crossover_topology'], True, inputs['tweeter_hpf_hz'] or reference, freq)
    a *= -1 if inputs['polarity_a'] == 'inverted' else 1
    b *= -1 if inputs['polarity_b'] == 'inverted' else 1
    return a, b * cmath.exp(-2j * math.pi * freq * inputs['delay_ms'] / 1000)


def _measured_correction(inputs, reference):
    """A function of frequency: degrees to add to b so that its phase follows the measurement."""
    points = inputs['measured_phase_difference']
    if not points:
        return lambda freq: 0.0
    logs, offsets = [], []
    for point in points:
        a, b = _pair_response(inputs, reference, point['freq_hz'])
        offset = _wrap(point['phase_deg'] - math.degrees(cmath.phase(b) - cmath.phase(a)))
        if offsets:
            offset = offsets[-1] + _wrap(offset - offsets[-1])
        logs.append(math.log(point['freq_hz']))
        offsets.append(offset)

    def correction(freq):
        x = math.log(freq)
        if x <= logs[0]:
            return offsets[0]
        for index in range(1, len(logs)):
            if x <= logs[index]:
                share = (x - logs[index - 1]) / (logs[index] - logs[index - 1])
                return offsets[index - 1] + share * (offsets[index] - offsets[index - 1])
        return offsets[-1]
    return correction


def _losses(table, extra_ms, flip):
    """Level of the sum and its loss against the in-phase sum, per point, with b ``extra_ms`` later."""
    sign, rows = -1 if flip else 1, []
    for freq, a, b in table:
        level = _db(abs(a + sign * b * cmath.exp(-2j * math.pi * freq * extra_ms / 1000)))
        rows.append((level, min(-SILENCE_DB, max(0.0, _db(abs(a) + abs(b)) - level))))
    return rows


def _score(rows):
    """Loss at the crossover plus the mean loss of the band: 0 is a perfect in-phase sum."""
    return min(SCORE_CAP_DB, rows[SUM_POINTS // 2][1]) + sum(min(SCORE_CAP_DB, row[1]) for row in rows) / len(rows)


def _best_change(table, reference, delay_ms):
    """(delayed channel or None, milliseconds, flip polarity) of the best sum; the smallest change wins a tie."""
    def score(change):
        channel, delay, flip = change
        return _score(_losses(table, -delay if channel == 'a' else delay, flip))

    period = 1000 / reference
    longest = min(period, MAX_ADJUST_MS)
    _, a, b = table[SUM_POINTS // 2]
    phase = math.degrees(cmath.phase(b) - cmath.phase(a))
    changes = {(None, 0.0, False), (None, 0.0, True)}
    for flip in (False, True):
        # Bringing b back in phase at the crossover: delay b by a lead, or delay a by a lag.
        lead = math.fmod(math.remainder(phase + (180 if flip else 0), 360.0) + 360.0, 360.0) / 360 * period
        exact = {'a': (period - lead, delay_ms), 'b': (lead,)}
        for channel, special in exact.items():
            steps = [longest * index / SEARCH_STEPS for index in range(1, SEARCH_STEPS + 1)]
            for delay in (*steps, *special):
                delay = _round(delay)
                if 0 < delay <= MAX_ADJUST_MS:
                    changes.add((channel, delay, flip))

    def rank(change):
        return _round(score(change), 6), change[2], change[1], change[0] or ''

    best = min(changes, key=rank)
    step = longest / SEARCH_STEPS
    if best[0]:  # refine between the steps of the search
        near = {(best[0], _round(best[1] + step * index / 10), best[2]) for index in range(-9, 10)}
        best = min({best} | {change for change in near if 0 < change[1] <= MAX_ADJUST_MS}, key=rank)
    limit = score(best) + IMPROVEMENT_DB
    for simple in ((None, 0.0, False), (None, 0.0, True)):
        if score(simple) <= limit:
            return simple
    return best


def _sum_view(rows):
    levels, middle = [row[0] for row in rows], rows[SUM_POINTS // 2]
    return {'sum_at_crossover_db': _round(middle[0]), 'null_depth_db': _round(middle[1]),
            'summed_ripple_db': _round(max(levels) - min(levels)), 'max_sum_db': _round(max(levels)),
            'min_sum_db': _round(min(levels))}


def _summation(payload):
    inputs = _sum_inputs(payload)
    pair, topology = inputs['pair'], inputs['crossover_topology']
    names = dict(zip('ab', PAIRS[pair]))
    reference = inputs['crossover_hz'] or REFERENCE_HZ[pair]
    crossed = topology != 'none' and pair != 'stereo'
    warnings, advice = [], []
    if pair == 'stereo' and topology != 'none':
        warnings.append('Both stereo channels have the same crossover: crossover_topology does not change their sum.')
    if inputs['crossover_hz'] is None:
        warnings.append(f'No crossover_hz given: {reference:g} Hz is used as the reference frequency.')
    if pair == 'biamp' and not crossed:
        warnings.append('The tweeter has no modelled high-pass. ' + (
            'Confirm that the stated one is really in place.' if inputs['tweeter_hpf_hz'] else
            f'Never play it without one of at least {TWEETER_HPF_FLOOR_HZ:g} Hz.'))
    measured = inputs['measured_phase_difference']
    if measured and not measured[0]['freq_hz'] <= reference <= measured[-1]['freq_hz']:
        warnings.append('The measured phase does not include the crossover, so the result there is an extrapolation.')

    grid = _log_grid(reference / 4, reference * 4, SUM_POINTS)
    grid[SUM_POINTS // 2] = reference
    correction, table = _measured_correction(inputs, reference), []
    for freq in grid:
        a, b = _pair_response(inputs, reference, freq)
        table.append((freq, a, b * cmath.exp(1j * math.radians(correction(freq)))))
    rows = _losses(table, 0.0, False)
    current = _sum_view(rows)
    _, a, b = table[SUM_POINTS // 2]
    phase = _round(_wrap(math.degrees(cmath.phase(b) - cmath.phase(a))))

    channel, delay, flip = _best_change(table, reference, inputs['delay_ms'])
    polarity = {name: inputs['polarity_' + name] for name in 'ab'}
    flipped = None
    if flip:  # turn an inverted channel back to normal rather than inverting both
        flipped = 'a' if polarity == {'a': 'inverted', 'b': 'normal'} else 'b'
        polarity[flipped] = 'normal' if polarity[flipped] == 'inverted' else 'inverted'
    best = _sum_view(_losses(table, -delay if channel == 'a' else delay, flip))
    changed = bool(channel or flip)
    recommended = {'change_needed': changed, 'delay_channel': channel, 'delay_adjust_ms': delay,
                   'flip_channel': flipped, 'polarity_a': polarity['a'], 'polarity_b': polarity['b'],
                   'max_eq_gain_db': 0.0, **best}

    depth = current['null_depth_db']
    verdict = 'cancellation' if depth > SEVERE_NULL_DB else 'partial_loss' if depth > ALIGNED_DB else 'aligned'
    if verdict != 'aligned':
        warnings.append(f"{names['a']} and {names['b']} lose {depth:.1f} dB at {reference:g} Hz against an "
                        'in-phase sum.')
    if flipped:
        advice.append(f'Set the {names[flipped]} polarity to {polarity[flipped]}.')
    if channel:
        advice.append(f'Add {delay:g} ms of delay to the {names[channel]} channel.')
    if changed:
        advice.append(f"Expected at {reference:g} Hz: {best['sum_at_crossover_db'] + 0.0:.1f} dB instead of "
                      f"{current['sum_at_crossover_db'] + 0.0:.1f} dB. Measure again before keeping the change.")
    else:
        advice.append('Keep the polarity and delay as they are.')
    if verdict != 'aligned':
        advice.append('Never fill a cancellation with an EQ boost: it costs headroom and the null remains.')
    if crossed and topology.startswith('BW') and best['max_sum_db'] > ALIGNED_DB:
        advice.append(f"Aligned Butterworth bands add up to {best['max_sum_db']:+.1f} dB near the crossover: use a "
                      'Linkwitz-Riley crossover or a cut there.')
    if best['null_depth_db'] > ALIGNED_DB:
        warnings.append('No delay or polarity in the allowed range aligns these channels completely.')
    return _frame(
        'summation', True, verdict=verdict, inputs=inputs, channels=names, reference_hz=reference, **current,
        phase_difference_deg=phase, polarity_inversion_present=inputs['polarity_a'] != inputs['polarity_b'],
        out_of_phase_at_crossover=abs(phase) > 90.0, recommended=recommended,
        curve=[{'freq_hz': _round(freq), 'sum_db': _round(row[0])} for freq, row in list(zip(grid, rows))[::2]],
        warnings=warnings, recommendations=advice)


def evaluate_polarity_and_summation(payload):
    """How two channels add up around a crossover, and the best delay (never negative) and polarity.

    Levels are in dB relative to one driver alone at full level. ``null_depth_db`` is how far the sum at the
    crossover is below the in-phase sum of the same two channels, 0 or more. Delay may be added to either channel,
    because only delaying the earlier one can undo a late arrival. See the module docstring for the payload.
    """
    return _guarded('summation', _summation, payload)


# ---- group delay ---------------------------------------------------------------------------------
def _section(value, label):
    if not isinstance(value, dict):
        raise ValueError(f'{label} must be an object')
    kind = _choice(value.get('type'), f'{label}.type', tuple(SECTION_FIELDS))
    given = _object(value, label, ('type', *SECTION_FIELDS[kind]))

    def number(name, limits):
        return _number(given.get(name), f'{label}.{name}', limits)

    if kind in ('highpass', 'lowpass'):
        return {'type': kind, 'topology': _choice(given.get('topology'), f'{label}.topology', TOPOLOGIES[:-1]),
                'freq_hz': number('freq_hz', FREQ_LIMITS)}
    if kind == 'sealed':
        return {'type': kind, 'fc_hz': number('fc_hz', (5.0, 500.0)), 'qtc': number('qtc', (0.1, 5.0))}
    if kind == 'ported':
        return {'type': kind, 'fb_hz': number('fb_hz', (5.0, 500.0)),
                'ql': number('ql', (1.0, 1000.0)) if 'ql' in given else None}
    order = _whole(given.get('order'), f'{label}.order', (1, 2))
    if order == 1 and 'q' in given:
        raise ValueError(f'{label}.q is only for a second-order all-pass')
    return {'type': kind, 'order': order, 'freq_hz': number('freq_hz', FREQ_LIMITS),
            'q': number('q', (0.1, 20.0)) if order == 2 else None}


def _poles(section):
    """(corner in Hz, denominators, weight) of a section; an all-pass counts twice."""
    kind = section['type']
    if kind in ('highpass', 'lowpass'):
        return section['freq_hz'], DENOMINATORS[section['topology']], 1
    if kind == 'sealed':
        return section['fc_hz'], ((1.0, 1 / section['qtc'], 1.0),), 1
    if kind == 'ported':  # Small, fs = fb: a1 = a3 = 1/QT + 1/QL and a2 = 2 + alpha + 1/(QL QT)
        leak, damping = 1 / section['ql'] if section['ql'] else 0.0, _B4_A + _B4_B
        outer = damping + leak
        return section['fb_hz'], ((1.0, outer, 2 + math.sqrt(2.0) + leak * damping, outer, 1.0),), 1
    if section['order'] == 1:
        return section['freq_hz'], ((1.0, 1.0),), 2
    return section['freq_hz'], ((1.0, 1 / section['q'], 1.0),), 2


def _section_delay_ms(section, freq):
    """Exact group delay at ``freq``; 0 gives the limit at DC."""
    corner, denominators, weight = _poles(section)
    total = 0.0
    for coefficients in denominators:
        value, slope = _poly(coefficients, 1j * freq / corner)
        total += (slope / value).real
    return 1000 * weight * total / (2 * math.pi * corner)


def _threshold_ms(freq):
    return max(MIDBAND_THRESHOLD_MS, 1000 * BASS_THRESHOLD_CYCLES / freq)


def _delay_inputs(payload):
    given = _object(payload, 'payload', DELAY_FIELDS)
    if 'sections' not in given and 'measured' not in given:
        raise ValueError('sections or measured is needed')
    sections = [_section(item, f'sections[{index}]')
                for index, item in enumerate(_list(given.get('sections', []), 'sections', 0, MAX_SECTIONS))]
    if not sections and 'measured' not in given:
        raise ValueError('sections must have at least 1 entry')
    low = _number(given.get('freq_min_hz', 20.0), 'freq_min_hz', FREQ_LIMITS)
    high = _number(given.get('freq_max_hz', 20000.0), 'freq_max_hz', FREQ_LIMITS)
    if low >= high:
        raise ValueError('freq_min_hz must be below freq_max_hz')
    points = _whole(given.get('points', 121), 'points', POINT_LIMITS)
    measured = given.get('measured')
    if measured is not None:
        first = _list(measured, 'measured', MIN_MEASURED, MAX_MEASURED)[0]
        phase = 'excess_phase_deg' if isinstance(first, dict) and 'excess_phase_deg' in first else 'phase_deg'
        measured = _points(measured, 'measured', MIN_MEASURED,
                           {'freq_hz': FREQ_LIMITS, 'magnitude_db': MAGNITUDE_LIMITS, phase: PHASE_LIMITS})
    return {'sections': sections, 'freq_min_hz': low, 'freq_max_hz': high, 'points': points, 'measured': measured}


def _delay_result(inputs):
    sections = inputs['sections']
    corners = {_poles(section)[0] for section in sections}
    grid = sorted(set(_log_grid(inputs['freq_min_hz'], inputs['freq_max_hz'], inputs['points']))
                  | {freq for freq in corners if inputs['freq_min_hz'] <= freq <= inputs['freq_max_hz']})
    curve, ranges, previous = [], [], False
    for freq in grid:
        delay, limit = sum(_section_delay_ms(section, freq) for section in sections), _threshold_ms(freq)
        audible = delay > limit
        curve.append({'freq_hz': _round(freq), 'group_delay_ms': _round(delay, 6),
                      'cycles': _round(freq * delay / 1000, 6), 'threshold_ms': _round(limit, 6), 'audible': audible})
        if audible and not previous:
            ranges.append({'from_hz': _round(freq), 'to_hz': _round(freq)})
        elif audible:
            ranges[-1]['to_hz'] = _round(freq)
        previous = audible
    peak = max(curve, key=lambda row: row['group_delay_ms'])
    worst = max(curve, key=lambda row: row['group_delay_ms'] / row['threshold_ms'])
    return {'dc_group_delay_ms': _round(sum(_section_delay_ms(section, 0.0) for section in sections), 6),
            'section_dc_group_delay_ms': [_round(_section_delay_ms(section, 0.0), 6) for section in sections],
            'peak': dict(peak), 'worst': {**worst, 'threshold_ratio': _round(
                worst['group_delay_ms'] / worst['threshold_ms'], 6)},
            'audible_ranges': ranges, 'curve': curve}


# ---- measured dips -------------------------------------------------------------------------------
def _kernel_integral(u):
    """The integral of ln coth(|t| / 2) from 0 to ``u``: an odd function that ends at pi^2 / 4."""
    size = abs(u)
    if size == 0:
        return 0.0
    if size < 1:
        value = size * (1 - math.log(size / 2)) + size ** 3 / 36 - 7 * size ** 5 / 7200
    else:
        value = math.pi ** 2 / 4 - 2 * sum(math.exp(-k * size) / k ** 2 for k in range(1, 16, 2))
    return math.copysign(value, u)


def _minimum_phase(logs, levels, index):
    """Bode's gain-phase integral in degrees at one point, for straight lines between the points."""
    edges = [_kernel_integral(value - logs[index]) for value in logs]
    total = sum((levels[k + 1] - levels[k]) / (logs[k + 1] - logs[k]) * (edges[k + 1] - edges[k])
                for k in range(len(logs) - 1))
    return math.degrees(total * math.log(10) / 20 / math.pi)


def _find_dips(levels):
    """(index, depth, left, right) of the local minima, with the half-depth points; the deepest ones first."""
    dips, last = [], len(levels) - 1
    for index in range(1, last):
        low = levels[index]
        if levels[index - 1] < low or levels[index + 1] <= low:
            continue
        shoulders = []
        for step in (-1, 1):
            place, top = index + step, low
            while 0 <= place <= last and (levels[place] >= low if step < 0 else levels[place] > low):
                top = max(top, levels[place])
                place += step
            shoulders.append(top)
        depth = min(shoulders) - low
        if depth < DIP_DB:
            continue
        left = right = index
        while levels[left] < low + depth / 2:
            left -= 1
        while levels[right] < low + depth / 2:
            right += 1
        dips.append((index, depth, left, right))
    return sorted(dips, key=lambda dip: (-dip[1], dip[0]))[:MAX_DIPS]


def _classify_dips(measured):
    freqs = [row['freq_hz'] for row in measured]
    levels = [row['magnitude_db'] for row in measured]
    logs, is_excess = [math.log(freq) for freq in freqs], 'excess_phase_deg' in measured[0]
    phases = [row['excess_phase_deg' if is_excess else 'phase_deg'] for row in measured]
    cache = {}

    def excess(index):
        if index not in cache:
            cache[index] = phases[index] - (0.0 if is_excess else _minimum_phase(logs, levels, index))
        return cache[index]

    dips = _find_dips(levels)
    inside = {step for _, _, left, right in dips for step in range(left, right)}
    results = []
    for index, depth, left, right in sorted(dips):
        # The slope of the excess phase next to the dip is a delay, not a property of the dip.
        slopes = [_wrap(excess(k + 1) - excess(k)) / (freqs[k + 1] - freqs[k]) for k in range(len(freqs) - 1)
                  if k not in inside and freqs[k] >= freqs[index] / 2 and freqs[k + 1] <= freqs[index] * 2]
        slope = _median(slopes) if len(slopes) >= 4 else 0.0
        turn = flip = 0.0
        for k in range(left, right):
            delay = slope * (freqs[k + 1] - freqs[k])
            turn += _wrap(excess(k + 1) - excess(k) - delay)
            flip = max(flip, abs(_wrap(phases[k + 1] - phases[k] - delay)))
        if abs(turn) >= NON_MINIMUM_DEG:
            kind, reason = 'non_minimum_phase', 'the phase turns in a way that the magnitude does not predict'
        elif flip >= FLIP_DEG and depth >= FLIP_DIP_DB:
            kind, reason = 'non_minimum_phase', 'the phase flips within one step of a deep null'
        elif right - left < 4:
            kind, reason = 'inconclusive', 'too few measured points inside the dip'
        elif abs(turn) <= MINIMUM_DEG:
            kind, reason = 'minimum_phase', 'the phase follows from the magnitude'
        else:
            kind, reason = 'inconclusive', 'the excess phase is between the two limits'
        results.append({'freq_hz': _round(freqs[index]), 'depth_db': _round(depth), 'classification': kind,
                        'reason': reason, 'excess_phase_turn_deg': _round(turn), 'largest_phase_step_deg': _round(flip),
                        'near_edge': freqs[index] < freqs[0] * 2 ** (1 / 3)
                        or freqs[index] > freqs[-1] / 2 ** (1 / 3)})
    return results


_DIP_ADVICE = {
    'minimum_phase': 'the dip behaves like a resonance or a weak reflection. Cut the peaks around it if needed; do not '
                     'boost the dip.',
    'non_minimum_phase': 'this is a cancellation. Change placement, delay, polarity or treatment; EQ cannot repair it.',
    'inconclusive': 'measure again with more points and without smoothing before deciding; do not boost.'}


def _group_delay(payload):
    inputs = _delay_inputs(payload)
    warnings, advice = [], []
    result, verdict = None, 'not_evaluated'
    if inputs['sections']:
        result = _delay_result(inputs)
        audible = [row['freq_hz'] for row in result['curve'] if row['audible']]
        bass, smear = any(freq < BASS_HZ for freq in audible), any(freq >= BASS_HZ for freq in audible)
        verdict = ('bass_overhang_and_transient_smear' if bass and smear else 'bass_overhang' if bass else
                   'transient_smear' if smear else 'below_threshold')
        if audible:
            worst = result['worst']
            warnings.append(f"Group delay is {worst['group_delay_ms']:.2f} ms ({worst['cycles']:.2f} cycles) at "
                            f"{worst['freq_hz']:g} Hz, above the threshold of {worst['threshold_ms']:.2f} ms.")
        if bass:
            advice.append('Audible bass overhang is likely: use gentler or fewer high-pass sections, a lower tuning '
                          'or a lower Q.')
        if smear:
            advice.append('Crossover transients may sound smeared: use lower-order filters or fewer sections.')
        if not audible:
            advice.append('No change is needed for group delay.')
        if any(section['type'] == 'ported' and section['ql'] is None for section in inputs['sections']):
            warnings.append('No ql given for a ported section: a lossless B4 alignment is assumed.')
    dips = None
    if inputs['measured']:
        dips = _classify_dips(inputs['measured'])
        advice.extend(f"{dip['freq_hz']:g} Hz: " + _DIP_ADVICE[dip['classification']] for dip in dips)
        if any(dip['near_edge'] for dip in dips):
            warnings.append('A dip close to an end of the measured range is classified with less certainty.')
        if not dips:
            advice.append(f'The measurement has no dip of {DIP_DB:g} dB or more.')
    return _frame('group_delay', True, verdict=verdict, inputs=inputs, group_delay=result, measured_dips=dips,
                  max_eq_gain_db=0.0, warnings=warnings, recommendations=advice)


def analyze_group_delay(payload):
    """Exact group delay of a filter cascade against audibility thresholds, and the nature of measured dips.

    See the module docstring for the payload, the models and the limits of the classification.
    """
    return _guarded('group_delay', _group_delay, payload)


# ---- audit ---------------------------------------------------------------------------------------
PLAN_FIELDS = ('schema_version', 'applied', 'live_sound_changed', 'summation', 'group_delay', 'eq')
EQ_FIELDS = {'freq_hz': FREQ_LIMITS, 'gain_db': (-60.0, 0.0), 'q': (0.1, 100.0)}
GAIN_WORDS = frozenset({'gain', 'gains', 'trim', 'trims', 'boost', 'boosts', 'eq'})


def _walk(value, path, violations, gain=False, delay=False, depth=0, count=None):
    """Limits that hold for every value of a plan, wherever it is. Returns False if the plan is too large."""
    count = [0] if count is None else count
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES:
        violations.append('the plan is too large or nested too deeply')
        return False
    if isinstance(value, dict):
        if len(value) > MAX_ITEMS:
            violations.append(f'{path} has too many keys')
            return False
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 64:
                violations.append(f'{path} has a key that is not a short text')
                return False
            name = f'{path}.{key}'
            if key in ('applied', 'live_sound_changed') and item is not False:
                violations.append(f'{name} must be false: this advice is read-only')
            words = set(key.lower().split('_'))
            # Frequency and Q next to a gain are not gains themselves; a level per channel under "gains" is.
            is_gain = bool(words & GAIN_WORDS) or key in ('level_a_db', 'level_b_db') or (
                gain and not words & {'freq', 'frequency', 'hz', 'q', 'type'})
            is_delay = 'delay' in words or (delay and key == 'ms')
            if not _walk(item, name, violations, is_gain, is_delay, depth + 1, count):
                return False
    elif isinstance(value, (list, tuple)):
        if len(value) > MAX_ITEMS:
            violations.append(f'{path} is too long')
            return False
        for index, item in enumerate(value):
            if not _walk(item, f'{path}[{index}]', violations, gain, delay, depth + 1, count):
                return False
    elif isinstance(value, str):
        if len(value) > MAX_TEXT:
            violations.append(f'{path} is too long')
            return False
    elif isinstance(value, bool):
        if gain or delay:
            violations.append(f'{path} must be a number')
    elif isinstance(value, (int, float)):
        if not _is_number(value):
            violations.append(f'{path} must be a finite number')
        elif gain and value > 0:
            violations.append(f'{path} is a boost of {value:g} dB; only cuts are allowed')
        elif delay and value < 0:
            violations.append(f'{path} is a negative delay')
    elif value is not None:
        violations.append(f'{path} is not a JSON value')
    return True


def _compare(claim, truth, path, violations, partial=False):
    """Every claimed value must equal the recomputed one; ``partial`` allows missing keys at this level."""
    if isinstance(truth, dict) and isinstance(claim, dict):
        for key in claim:
            if key not in truth:
                violations.append(f'{path} has an unknown key: {key}')
        for key, item in truth.items():
            if key in claim:
                _compare(claim[key], item, f'{path}.{key}', violations)
            elif not partial:
                violations.append(f'{path}.{key} is missing')
    elif isinstance(truth, list) and isinstance(claim, (list, tuple)):
        if len(claim) != len(truth):
            violations.append(f'{path} does not match the recomputed result')
        else:
            for index, item in enumerate(truth):
                _compare(claim[index], item, f'{path}[{index}]', violations)
    elif _is_number(truth) and _is_number(claim):
        if abs(claim - truth) > TOLERANCE + 1e-6 * abs(truth):
            violations.append(f'{path} is {claim:g}, but the recomputed value is {truth:g}')
    elif type(claim) is not type(truth) or claim != truth:
        violations.append(f'{path} does not match the recomputed result')


def _audit_result(value, kind, path, violations, warnings):
    """Recompute one result from its inputs and check the claims and the safety limits."""
    if not isinstance(value, dict) or not isinstance(value.get('inputs'), dict):
        violations.append(f'{path} needs an inputs object')
        return
    stated = value.get('kind')
    if stated is not None and stated != kind:
        violations.append(f'{path}.kind must be {kind}')
        return
    truth = (evaluate_polarity_and_summation if kind == 'summation' else analyze_group_delay)(value['inputs'])
    if not truth['ok']:
        violations.extend(f'{path}.inputs: {message}' for message in truth['errors'])
        return
    # The inputs were checked by the calculation itself; they may leave out defaults.
    claims = {key: item for key, item in value.items() if key != 'inputs'}
    _compare(claims, {key: item for key, item in truth.items() if key != 'inputs'}, path, violations,
             partial=stated is None)
    if kind == 'group_delay':
        warnings.extend(truth['warnings'])
        return
    given, current = truth['inputs'], truth['null_depth_db']
    if given['pair'] == 'biamp' and given['crossover_topology'] == 'none' and given['tweeter_hpf_hz'] is None:
        violations.append(f'{path}: the tweeter has no high-pass of at least {TWEETER_HPF_FLOOR_HZ:g} Hz')
    final = truth['recommended']['null_depth_db'] if 'recommended' in value else current
    if final > SEVERE_NULL_DB:
        violations.append(f"{path}: cancellation of {final:.1f} dB at {truth['reference_hz']:g} Hz in the "
                          + ('recommended' if 'recommended' in value else 'planned') + ' configuration')
    warnings.extend(truth['warnings'])


def _audit(plan, violations, warnings):
    if not isinstance(plan, dict):
        violations.append('the plan must be an object')
        return
    if not _walk(plan, 'plan', violations):
        return
    if 'kind' in plan or 'inputs' in plan:
        kind = plan.get('kind')
        if kind is None:
            inputs = plan.get('inputs')
            kind = 'summation' if isinstance(inputs, dict) and 'pair' in inputs else 'group_delay'
        if kind not in ('summation', 'group_delay'):
            violations.append('plan.kind must be summation or group_delay')
            return
        _audit_result(plan, kind, 'plan', violations, warnings)
        return
    for key in plan:
        if key not in PLAN_FIELDS:
            violations.append(f'plan has an unknown key: {key}')
    if 'schema_version' in plan and (type(plan['schema_version']) is not int
                                     or plan['schema_version'] != SCHEMA_VERSION):
        violations.append(f'plan.schema_version must be {SCHEMA_VERSION}')
    parts = [kind for kind in ('summation', 'group_delay') if kind in plan]
    if not parts:
        violations.append('the plan has no summation or group_delay to check')
    for kind in parts:
        _audit_result(plan[kind], kind, f'plan.{kind}', violations, warnings)
    if 'eq' in plan:
        for index, item in enumerate(_list(plan['eq'], 'plan.eq', 0, 64)):
            name = f'plan.eq[{index}]'
            band = _object(item, name, tuple(EQ_FIELDS))
            for key, limits in EQ_FIELDS.items():
                _number(band.get(key), f'{name}.{key}', limits)


def audit_phase_plan(plan):
    """Check a report or plan: ``{'ok', 'safe', 'applied', 'live_sound_changed', 'violations', 'warnings'}``.

    ``ok`` and ``safe`` are the same: True only when every check could be made and passed. This never raises; what
    cannot be read is a violation. See the module docstring for the accepted shapes.
    """
    violations, warnings = [], []
    try:
        _audit(plan, violations, warnings)
    except ValueError as error:
        violations.append(str(error))
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        violations.append(f'the plan could not be read completely ({type(error).__name__})')
    violations = list(dict.fromkeys(violations))
    safe = not violations
    return {'ok': safe, 'safe': safe, 'applied': False, 'live_sound_changed': False,
            'violations': violations[:MAX_VIOLATIONS], 'warnings': list(dict.fromkeys(warnings))}
