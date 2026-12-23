"""Room-correction helpers: REW import, target comparison, cut-biased PEQ proposals, alignment, YAML preview, apply.

The math is deliberately conservative: correction is fitted on a smoothed,
log-spaced grid inside a bounded frequency range (room modes by default), peaks
are cut before dips are considered, boosts are capped (default 0 dB = cut-only)
and never fill more than half of a dip, and the filter count is bounded. Every
proposal is re-validated against the speaker-protection policy when applied.

Worker mode (``worker.url`` set): ``room_apply_correction`` does not touch a websocket. It builds a
new worker configuration (the accepted one with this channel's correction replaced), proposes and
validates it on the device worker and applies it with ``audio.config.apply_direct``. The worker refuses
if the owner policy file switches agent changes off. With ``require_approval`` the reviewed
``audio.config.apply`` is used instead: it needs a human approval record for exactly that proposal and
starts a trial that reverts by itself unless ``room_confirm_correction`` is called in time.
"""
import cmath
import json
import math
import re
import statistics

from .. import audio_config, calibration, dsp_model
from . import approval, dsp, safety
from .backups import Journal
from .config import CHANNELS
from .errors import OpsError, SafetyError

GRID_PER_OCTAVE = 48
RC_PREFIX = 'ops_rc_'
PROPOSAL_DIR = 'room-proposals'
MAX_AVERAGE_DEPTH = 3   # averages of averages followed back to their sweeps
# Speaker roles of the worker's role-based layouts, accepted next to CHANNELS in worker mode.
ROLES = tuple(dict.fromkeys(role for roles in audio_config.LAYOUTS.values() for role in roles))


def proposals(ctx):
    return Journal(ctx.config.state_dir, PROPOSAL_DIR, ctx.config.room['history_retention'], ctx.clock)


# ---- math ----------------------------------------------------------------------------
def log_grid(f_lo, f_hi, per_octave=GRID_PER_OCTAVE):
    count = max(2, int(math.ceil(math.log2(f_hi / f_lo) * per_octave)) + 1)
    step = math.log2(f_hi / f_lo) / (count - 1)
    grid = [f_lo * 2 ** (i * step) for i in range(count)]
    grid[0], grid[-1] = f_lo, f_hi  # exact endpoints: no float drift outside the measured range
    return grid


def _toward_zero(value, places=1):
    """Round toward zero so a rounded gain never exceeds the cap it was clamped to."""
    scale = 10 ** places
    return math.trunc(value * scale) / scale


def interpolate(points, grid):
    """Linear interpolation of dB in log-frequency. ``points`` are (freq, dB) ascending."""
    freqs = [p[0] for p in points]
    out = []
    j = 0
    for f in grid:
        if f < freqs[0] or f > freqs[-1]:
            raise OpsError('measurement_range', f'measurement does not cover {f:.1f} Hz')
        while j < len(freqs) - 2 and freqs[j + 1] < f:
            j += 1
        f0, d0 = points[j]
        f1, d1 = points[j + 1]
        t = 0.0 if f1 == f0 else (math.log(f) - math.log(f0)) / (math.log(f1) - math.log(f0))
        out.append(d0 + (d1 - d0) * min(1.0, max(0.0, t)))
    return out


def smooth(values, octaves, per_octave=GRID_PER_OCTAVE):
    half = int(round(octaves * per_octave / 2))
    if half <= 0:
        return list(values)
    out = []
    for i in range(len(values)):
        window = values[max(0, i - half):i + half + 1]
        out.append(sum(window) / len(window))
    return out


def target_db(f, tilt_db_per_octave=0.0, bass_shelf_db=0.0, bass_shelf_hz=100.0):
    """Flat target (0 dB) with optional tilt around 1 kHz and a smooth bass shelf (half gain at shelf_hz)."""
    value = tilt_db_per_octave * math.log2(f / 1000.0)
    if bass_shelf_db:
        value += bass_shelf_db / (1.0 + (f / bass_shelf_hz) ** 2)
    return value


def peaking_db(f, f0, q, gain, fs):
    """Magnitude (dB) of an RBJ-cookbook peaking biquad (as CamillaDSP Biquad Peaking) at frequency f."""
    a = 10 ** (gain / 40.0)
    w0 = 2 * math.pi * f0 / fs
    alpha = math.sin(w0) / (2 * q)
    b = (1 + alpha * a, -2 * math.cos(w0), 1 - alpha * a)
    den = (1 + alpha / a, -2 * math.cos(w0), 1 - alpha / a)
    z1 = cmath.exp(-1j * 2 * math.pi * f / fs)
    h = (b[0] + b[1] * z1 + b[2] * z1 * z1) / (den[0] + den[1] * z1 + den[2] * z1 * z1)
    return 20 * math.log10(max(abs(h), 1e-12))


def q_from_bandwidth(octaves):
    return 1.0 / (2.0 * math.sinh(math.log(2) / 2.0 * octaves))


def rms(values):
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else 0.0


PASSBAND_LO_HZ, PASSBAND_HI_HZ = 200.0, 2000.0   # level band for full-range speakers
PLATEAU_WINDOW_DB = 3.0     # plateau = within this of the broad maximum
PASSBAND_DROP_DB = 6.0      # the usable range ends where the broad response is this far below the level
PASSBAND_GAP_POINTS = GRID_PER_OCTAVE   # a sub-floor stretch up to this wide is a null, not the band edge
EDGE_GUARD_OCTAVES = 1 / 6          # no filter centre this close to a clipped range edge
EDGE_BOOST_GUARD_OCTAVES = 1 / 2    # no boost this close to a clipped range edge (roll-off, not a dip)
NO_EDGE_GUARD = {'low': False, 'high': False}


def _broad(points, target):
    """(grid, deviation, 1-octave-smoothed deviation) of the whole measurement on the 48/oct grid."""
    grid = log_grid(points[0][0], points[-1][0])
    deviation = [m - target_db(f, **target) for m, f in zip(interpolate(points, grid), grid)]
    return grid, deviation, smooth(deviation, 1.0)


def _reference(points, target, kind):
    """Level reference plus the anchor grid index and the broad curve (shared with passband_limits)."""
    grid, deviation, broad = _broad(points, target)
    if kind != 'sub' and grid[0] <= PASSBAND_LO_HZ and grid[-1] >= PASSBAND_HI_HZ:
        band = [i for i, f in enumerate(grid) if PASSBAND_LO_HZ <= f <= PASSBAND_HI_HZ]
        method = 'passband_200_2000'
    else:
        top = max(broad)
        band = [i for i, b in enumerate(broad) if b >= top - PLATEAU_WINDOW_DB]
        method = 'plateau'
    level = statistics.median(deviation[i] for i in band)
    anchor = max(band, key=lambda i: broad[i])
    return {'level_db': level, 'method': method, 'band_hz': [round(grid[band[0]], 1), round(grid[band[-1]], 1)],
            'grid': grid, 'broad': broad, 'anchor': anchor}


def reference_level(points, target, kind):
    """The 0 dB reference of a measurement against ``target``. Pure function.

    It is taken from the speaker's passband, never from the fit range: a roll-off inside the
    fit range (a high-passed main, a low-passed sub) must not drag the reference down and
    turn the flat part of the response into an apparent peak.

    * ``kind != 'sub'`` and the measurement covers 200-2000 Hz: the median deviation over
      200-2000 Hz (``method: 'passband_200_2000'``).
    * otherwise (``'plateau'``): the median of the unsmoothed deviation over the points whose
      1-octave-smoothed deviation is within 3 dB of its maximum.
    """
    ref = _reference(points, target, kind)
    return {'level_db': ref['level_db'], 'method': ref['method'], 'band_hz': ref['band_hz']}


def passband_limits(points, target, kind):
    """(f_lo, f_hi) of the region around the reference anchor where the 1-octave-smoothed deviation
    stays within 6 dB of the reference level. Outside it the speaker is rolling off.

    The region is contiguous except that a stretch below the floor narrower than one octave is
    bridged when the response recovers behind it: that is a wide null, not the end of the passband.
    """
    ref = _reference(points, target, kind)
    grid, broad, floor = ref['grid'], ref['broad'], ref['level_db'] - PASSBAND_DROP_DB

    def edge(step):
        index = good = ref['anchor']
        while 0 <= index + step < len(grid) and abs(index + step - good) <= PASSBAND_GAP_POINTS:
            index += step
            if broad[index] >= floor:
                good = index
        return good

    return grid[edge(-1)], grid[edge(1)]


def propose(points, *, f_lo, f_hi, target, smoothing, tolerance, max_filters, max_boost, min_gain,
            q_min, q_max, fs, offset, edge_guard=None):
    """Greedy cut-biased PEQ fit. Returns filters and before/after statistics. Pure function.

    ``offset`` is the 0 dB reference (``reference_level(...)['level_db']``); it is never derived from
    the fit range. ``edge_guard`` (``{'low': bool, 'high': bool}``) marks range edges that were clipped
    to the speaker's passband: no filter is centred within 1/6 octave of such an edge, and no boost is
    placed within 1/2 octave of it or on a dip that runs into it (that is roll-off, not a dip).
    """
    # TODO(A2): smoothing and Q accuracy (the fit sees the smoothed curve; Q comes from its half-height width).
    guard = {**NO_EDGE_GUARD, **(edge_guard or {})}
    grid = log_grid(f_lo, f_hi)
    measured = smooth(interpolate(points, grid), smoothing)
    goal = [target_db(f, **target) for f in grid]
    residual = [m - g - offset for m, g in zip(measured, goal)]
    before = list(residual)
    last = len(grid) - 1

    def allowed(octaves):
        low = f_lo * 2 ** octaves if guard['low'] else f_lo
        high = f_hi / 2 ** octaves if guard['high'] else f_hi
        return [i for i, f in enumerate(grid) if low <= f <= high]

    cut_at = allowed(EDGE_GUARD_OCTAVES)
    boost_at = set(allowed(EDGE_BOOST_GUARD_OCTAVES)) if max_boost > 0 else set()
    filters = []
    while len(filters) < max_filters:
        peak_i = max(cut_at, key=lambda i: residual[i], default=None)
        # A boost only fills a dip that was measured: never a hole left by the skirt of one of our own cuts.
        dip_i = min(boost_at, key=lambda i: max(residual[i], before[i]), default=None)
        peak = residual[peak_i] if peak_i is not None else 0.0
        dip = -max(residual[dip_i], before[dip_i]) if dip_i is not None else 0.0
        cut_score = peak if peak >= tolerance else 0.0
        boost_amount = min(dip / 2.0, max_boost) if max_boost > 0 and dip >= tolerance else 0.0
        # Cut bias: a boost must be twice as valuable as the best cut to be chosen.
        boost_score = boost_amount * 0.5
        if cut_score <= 0 and boost_score <= 0:
            break
        if cut_score >= boost_score:
            index, sign, height = peak_i, 1, peak
            gain = -min(peak, -min_gain)
        else:
            index, sign, height = dip_i, -1, dip
            gain = boost_amount
        lo = hi = index
        while lo > 0 and sign * residual[lo - 1] > height / 2:
            lo -= 1
        while hi < last and sign * residual[hi + 1] > height / 2:
            hi += 1
        if sign < 0 and ((guard['low'] and lo == 0) or (guard['high'] and hi == last)):
            # The dip never recovers before a clipped edge: it is the speaker's roll-off. Never boost it.
            boost_at.difference_update(range(lo, hi + 1))
            continue
        bandwidth = max(math.log2(grid[hi] / grid[lo]), 2.0 / GRID_PER_OCTAVE)
        q = min(q_max, max(q_min, q_from_bandwidth(bandwidth)))
        f0 = min(f_hi, max(f_lo, grid[index]))
        candidate = {'freq': min(f_hi, max(f_lo, round(f0, 1))),
                     'q': min(q_max, max(q_min, round(q, 2))), 'gain': _toward_zero(gain)}
        if candidate['gain'] == 0:
            break
        # The filter adds its response to the output, so it adds to the residual (a cut lowers a peak).
        trial = [r + peaking_db(f, candidate['freq'], candidate['q'], candidate['gain'], fs)
                 for r, f in zip(residual, grid)]
        if rms(trial) >= rms(residual):
            break
        residual = trial
        filters.append(candidate)
    return {
        'filters': sorted(filters, key=lambda x: x['freq']),
        'reference_offset_db': round(offset, 2),
        'rms_deviation_before_db': round(rms(before), 2), 'rms_deviation_after_db': round(rms(residual), 2),
        'max_peak_before_db': round(max(before), 2), 'max_peak_after_db': round(max(residual), 2),
        'max_dip_before_db': round(min(before), 2), 'max_dip_after_db': round(min(residual), 2),
        'grid_points': len(grid),
    }


def alignment(distances_m=None, impulse_peaks_ms=None, levels_db=None):
    """Delay (ms, >= 0) and level trims (dB, <= 0) that align every channel to the latest/quietest one."""
    delays, gains, method = {}, {}, None
    if impulse_peaks_ms:
        latest = max(impulse_peaks_ms.values())
        delays = {ch: round(latest - t, 3) for ch, t in impulse_peaks_ms.items()}
        method = 'impulse_peaks'
    elif distances_m:
        far = max(distances_m.values())
        delays = {ch: round((far - d) / safety.SPEED_OF_SOUND_M_S * 1000.0, 3) for ch, d in distances_m.items()}
        method = 'distances'
    if levels_db:
        quiet = min(levels_db.values())
        gains = {ch: round(quiet - level, 2) for ch, level in levels_db.items()}
    return {'delay_ms': delays, 'gain_db': gains, 'delay_method': method}


# ---- tool handlers ---------------------------------------------------------------------
def _number(value):
    """A finite int or float; not a boolean and not an integer beyond the float range."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _points(record):
    """The (frequency, dB) points of a history record, or a refusal that names the first bad one."""
    ident, points, last = record.get('id'), record.get('points'), 0
    if not isinstance(points, list) or len(points) < 2:
        raise OpsError('unreadable', f'measurement {ident} is damaged: it has no list of at least two points', id=ident)
    for index, p in enumerate(points):
        if not isinstance(p, dict):
            why = 'is not an object'
        elif not _number(p.get('frequency_hz')) or p['frequency_hz'] <= 0:
            why = 'has no finite positive frequency_hz'
        elif not _number(p.get('db')):
            why = 'has no finite db'
        elif p['frequency_hz'] <= last:
            why = 'does not have a higher frequency_hz than the point before it'
        else:
            last = p['frequency_hz']
            continue
        raise OpsError('unreadable', f'measurement {ident} is damaged: point {index} {why}', id=ident, index=index)
    return [(p['frequency_hz'], p['db']) for p in points]


def _proposal_problem(ctx, proposal):
    """What is missing or malformed in a stored proposal, in words, or None. Ranges are checked at apply."""
    kind, names, worker = proposal.get('kind'), CHANNELS + ROLES, ctx.config.worker_mode
    warnings = proposal.get('warnings', [])
    if not isinstance(warnings, list) or not all(isinstance(w, dict) for w in warnings):
        return 'warnings is not a list of objects'
    if kind == 'peq':
        if proposal.get('channel') not in names:
            return 'channel is not a speaker channel'
        if worker and not isinstance(proposal.get('measurement_id'), str):
            return 'measurement_id is missing'
        settings = proposal.get('settings', {})
        if not isinstance(settings, dict) or not _number(settings.get('max_boost', 0.0)):
            return 'settings is not an object with a finite max_boost'
        if not isinstance(proposal.get('filters'), list):
            return 'filters is not a list'
        types = audio_config.FILTER_TYPES if worker else ('Peaking',)     # legacy apply writes only Peaking
        for index, item in enumerate(proposal['filters']):
            if (not isinstance(item, dict) or set(item) - {'type'} != {'freq', 'q', 'gain'}
                    or not all(_number(item[key]) for key in ('freq', 'q', 'gain'))):
                return f'filter {index} is not an object with exactly a finite freq, q and gain'
            if item.get('type', 'Peaking') not in types:
                return f"filter {index} has an unknown type (allowed: {', '.join(types)})"
        return None
    if kind == 'alignment':
        for field in ('delay_ms', 'gain_db'):
            values = proposal.get(field)
            if not isinstance(values, dict) or not all(ch in names and _number(v) for ch, v in values.items()):
                return f'{field} is not an object with a finite number per speaker channel'
        return None if proposal['delay_ms'] or proposal['gain_db'] else 'it has neither a delay nor a level trim'
    return 'kind is not peq or alignment'


def _proposal(ctx, ident):
    """A stored proposal with every field its kind needs, or a refusal that names the damaged field."""
    proposal = proposals(ctx).get(ident)
    problem = _proposal_problem(ctx, proposal)
    if problem:
        raise OpsError('unreadable', f'room proposal {ident} is damaged: {problem}. Propose it again', id=ident)
    return proposal


def import_measurement(ctx, args):
    try:
        parsed = calibration.parse(args['text'], 'rew-response')
    except ValueError as error:
        raise OpsError('measurement_invalid', f'REW export could not be parsed: {error}') from None
    points = parsed['points']
    record = ctx.history.save({
        'kind': 'measurement', 'channel': args['channel'], 'label': args.get('label', ''),
        'distance_m': args.get('distance_m'), 'notes': args.get('notes', ''), 'sha256': parsed['sha256'],
        'headers': parsed['headers'][:20], 'points': points})
    dbs = [p['db'] for p in points]
    return {'measurement_id': record['id'], 'channel': args['channel'], 'points': len(points),
            'freq_range_hz': [points[0]['frequency_hz'], points[-1]['frequency_hz']],
            'level_range_db': [round(min(dbs), 2), round(max(dbs), 2)], 'sha256': parsed['sha256'],
            'note': 'Stored in the measurement history. Microphone calibration is not applied by this import.'}


def list_measurements(ctx, args):
    out = []
    for ident in ctx.history.list(args.get('limit', 50)):
        try:
            rec = ctx.history.get(ident)
            _points(rec)
        except OpsError as error:
            if error.code != 'not_found':       # pruned since the listing: nothing to show
                out.append({'id': ident, 'error': error.payload()})
            continue
        pts = rec['points']
        out.append({'id': ident, 'channel': rec.get('channel'), 'label': rec.get('label'),
                    'saved_at': rec.get('saved_at'), 'points': len(pts), 'distance_m': rec.get('distance_m'),
                    'source': rec.get('source', 'rew_import'), 'quality': rec.get('quality'),
                    'position_id': rec.get('position_id'), 'session_id': rec.get('session_id'),
                    'freq_range_hz': [pts[0]['frequency_hz'], pts[-1]['frequency_hz']]})
    return {'measurements': out, 'directory': str(ctx.history.directory)}


def _settings(ctx, args, points, kind):
    room = ctx.config.room
    policy = ctx.config.policy
    f_lo = args.get('freq_min_hz', room['freq_min_hz'])
    f_hi = args.get('freq_max_hz', room['freq_max_hz'])
    safety.check_freq(policy, f_lo, 'freq_min_hz')
    safety.check_freq(policy, f_hi, 'freq_max_hz')
    f_lo = max(f_lo, points[0][0])
    f_hi = min(f_hi, points[-1][0])
    if f_hi / f_lo < 2 ** (1 / 6):
        raise OpsError('measurement_range', 'the measurement and requested range overlap by less than 1/6 octave')
    target = args.get('target') or {}
    target = {'tilt_db_per_octave': target.get('tilt_db_per_octave', room['tilt_db_per_octave']),
              'bass_shelf_db': target.get('bass_shelf_db', room['bass_shelf_db']),
              'bass_shelf_hz': target.get('bass_shelf_hz', room['bass_shelf_hz'])}
    # Never fit into the speaker's own roll-off: clip the range to where the broad response is in band.
    pass_lo, pass_hi = passband_limits(points, target, kind)
    clipped = {'low': pass_lo > f_lo, 'high': pass_hi < f_hi}
    f_lo, f_hi = max(f_lo, pass_lo), min(f_hi, pass_hi)
    if f_hi / f_lo < 2 ** (1 / 6):
        raise OpsError('measurement_range', "the requested range and the speaker's passband "
                       f'({pass_lo:.1f}-{pass_hi:.1f} Hz in this measurement) overlap by less than 1/6 octave')
    ceiling = min(room['max_boost_db'], policy.max_boost_db)
    cap = room['max_filters']
    if ctx.config.worker_mode:
        # The worker accepts cut-only correction inside audio_config.EQ_LIMITS and nothing else.
        limits = audio_config.EQ_LIMITS
        ceiling, cap = 0.0, min(cap, limits['max_filters'])
        f_lo = max(f_lo, float(limits['freq'][0]))
        f_hi = min(f_hi, float(limits['sub_freq_max'] if kind == 'sub' else limits['freq'][1]))
        if f_hi / f_lo < 2 ** (1 / 6):
            raise OpsError('measurement_range', 'the fit range left inside the worker correction limits '
                           f"({limits['freq'][0]}-{limits['freq'][1]} Hz, sub up to {limits['sub_freq_max']} Hz) "
                           'is narrower than 1/6 octave')
    max_boost = args.get('max_boost_db', ceiling)
    if max_boost > ceiling:
        raise SafetyError(f'max_boost_db={max_boost} exceeds the configured room-correction boost cap {ceiling}',
                          maximum=ceiling)
    max_filters = args.get('max_filters', cap)
    if max_filters > cap:
        raise SafetyError(f'max_filters={max_filters} exceeds the configured cap {cap}', maximum=cap)
    return {'f_lo': f_lo, 'f_hi': f_hi, 'max_boost': max_boost, 'max_filters': max_filters,
            'smoothing': args.get('smoothing_octaves', room['smoothing_octaves']),
            'tolerance': args.get('tolerance_db', room['tolerance_db']),
            'target': target, 'range_clipped': clipped}


def _kind(channel):
    return 'sub' if str(channel).startswith('sub') else 'main'


COMPARE_GRID_PER_OCTAVE = 12


def describe_target(target):
    """(name, description) of a target curve, derived from its parameters."""
    names, parts = [], []
    if target['tilt_db_per_octave']:
        names.append('tilt')
        parts.append(f'{target["tilt_db_per_octave"]:+g} dB/octave tilt around 1 kHz')
    if target['bass_shelf_db']:
        names.append('bass_shelf')
        parts.append(f'{target["bass_shelf_db"]:+g} dB bass shelf, half gain at {target["bass_shelf_hz"]:g} Hz')
    return '+'.join(names) or 'flat', ' and '.join(parts) or 'flat'


def compare_to_target(ctx, args):
    record = ctx.history.get(args['measurement_id'])
    points = _points(record)
    kind = _kind(record.get('channel'))
    s = _settings(ctx, args, points, kind)
    grid = log_grid(s['f_lo'], s['f_hi'], COMPARE_GRID_PER_OCTAVE)
    measured = smooth(interpolate(points, grid), s['smoothing'], COMPARE_GRID_PER_OCTAVE)
    goal = [target_db(f, **s['target']) for f in grid]
    reference = reference_level(points, s['target'], kind)
    offset = reference['level_db']
    deviation = [round(m - g - offset, 2) for m, g in zip(measured, goal)]
    worst = sorted(range(len(grid)), key=lambda i: -abs(deviation[i]))[:5]
    name, description = describe_target(s['target'])
    return {'measurement_id': args['measurement_id'], 'channel': record.get('channel'),
            'range_hz': [round(s['f_lo'], 1), round(s['f_hi'], 1)], 'target': s['target'],
            'range_clipped': s['range_clipped'],
            'reference_offset_db': round(offset, 2), 'reference_method': reference['method'],
            'reference_band_hz': reference['band_hz'], 'rms_deviation_db': round(rms(deviation), 2),
            'largest_deviations': [{'freq_hz': round(grid[i], 1), 'deviation_db': deviation[i]} for i in sorted(worst)],
            'curve': [{'freq_hz': round(f, 1), 'deviation_db': d} for f, d in zip(grid, deviation)],
            # Absolute curves for a plot, in the units of the stored measurement: deviation = measured - target.
            'target_name': name, 'target_description': description,
            'target_curve': [{'freq_hz': round(f, 1), 'target_db': round(offset + g, 2)} for f, g in zip(grid, goal)],
            'measured_curve': [{'freq_hz': round(f, 1), 'measured_db': round(m, 2)} for f, m in zip(grid, measured)],
            'curve_units': record.get('units') or 'dB, relative (level reference of the source)',
            'smoothing_octaves': s['smoothing'], 'grid_points_per_octave': COMPARE_GRID_PER_OCTAVE,
            'note': 'Positive deviation = louder than target (cut candidates); negative = dips (often room nulls '
                    'that EQ cannot fix). 0 dB is the passband level (reference_method), not the median of this '
                    "range; range_clipped marks an edge moved inward to stay out of the speaker's roll-off."}


def basis_quality(ctx, idents):
    """What the quality checks said about the sweeps behind a proposal: (grade, warnings).

    The grade is the worst one: 'redo', 'warn', 'ok' (every sweep passed) or None (not known, e.g. a
    REW import). Averages are followed through their inputs. This only informs; it refuses nothing.
    """
    grades, warnings, seen = [], [], []

    def warn(code, ident, message):
        warnings.append({'code': code, 'measurement_id': ident, 'message': message})

    def visit(ident, depth):
        try:
            record = ctx.history.get(ident)
        except OpsError:
            grades.append(None)
            warn('measurement_input_missing', ident, f'measurement {ident} behind this proposal can no longer be '
                 'read, so its quality is not known')
            return
        if record['id'] in seen:
            return
        seen.append(record['id'])
        inputs = record.get('inputs')
        if isinstance(inputs, list) and inputs:
            if depth >= MAX_AVERAGE_DEPTH:
                grades.append(None)
                warn('measurement_nested_too_deeply', ident, f'average {ident} is nested too deeply to check the '
                     'quality of its inputs')
                return
            for item in inputs:
                visit(item, depth + 1)
            return
        grade = record.get('quality')
        grades.append(grade)
        if grade == 'redo':
            warn('measurement_failed_quality', ident, f'measurement {ident} failed its quality check (redo), so this '
                 'proposal may correct a measurement fault instead of the room. Recommended: measure again first.')
        elif grade == 'warn':
            warn('measurement_quality_warning', ident, f'measurement {ident} passed its quality check with warnings')

    for ident in idents:
        visit(ident, 0)
    worst = next((g for g in ('redo', 'warn') if g in grades), None)
    return worst or ('ok' if grades and all(g == 'ok' for g in grades) else None), warnings


def _failed_first(warnings, text):
    """``text`` for the agent, with the failed measurements said first."""
    return ' '.join([w['message'] for w in warnings if w['code'] == 'measurement_failed_quality'] + [text])


def propose_peq(ctx, args):
    record = ctx.history.get(args['measurement_id'])
    channel = args.get('channel') or record.get('channel')
    if channel not in CHANNELS and not (ctx.config.worker_mode and channel in ROLES):
        if channel == 'sum':
            raise OpsError('invalid_argument', 'this is a "sum" (all speakers) measurement: EQ filters are per '
                           'channel, so pass channel=left, right or sub explicitly if this curve should drive that '
                           "channel's EQ (usually measure each channel separately instead)")
        raise OpsError('invalid_argument', 'channel must be left, right or sub'
                       + ('' if ctx.config.worker_mode else ' (speaker roles need worker mode)'))
    points = _points(record)
    kind = _kind(channel)
    s = _settings(ctx, args, points, kind)
    reference = reference_level(points, s['target'], kind)
    policy = ctx.config.policy
    min_gain, q_min, q_max = policy.min_gain_db, policy.q_min, policy.q_max
    if ctx.config.worker_mode:
        limits = audio_config.EQ_LIMITS
        min_gain = max(min_gain, float(limits['gain'][0]))
        q_min, q_max = max(q_min, float(limits['q'][0])), min(q_max, float(limits['q'][1]))
    result = propose(points, f_lo=s['f_lo'], f_hi=s['f_hi'], target=s['target'], smoothing=s['smoothing'],
                     tolerance=s['tolerance'], max_filters=s['max_filters'], max_boost=s['max_boost'],
                     min_gain=min_gain, q_min=q_min, q_max=q_max,
                     fs=ctx.config.room['sample_rate'], offset=reference['level_db'],
                     edge_guard=s['range_clipped'])
    quality, warnings = basis_quality(ctx, [args['measurement_id']])
    result.update(reference_method=reference['method'], reference_band_hz=reference['band_hz'],
                  basis_quality=quality, warnings=warnings)
    for item in result['filters']:
        _check_filter(ctx, item, s['max_boost'])
    if ctx.config.worker_mode:
        worker_filters(channel, result['filters'])
    saved = proposals(ctx).save({'kind': 'peq', 'channel': channel, 'measurement_id': args['measurement_id'],
                                 'settings': s, **result})
    out = {'proposal_id': saved['id'], 'channel': channel, 'settings': s, **result,
           'next': 'room_preview_yaml, then room_apply_correction (write-gated, backup first).'}
    if ctx.config.worker_mode:
        basis = fitting_basis(ctx, record)
        out['fitting_basis'] = basis
        if not basis['ok']:
            out['next'] = 'This proposal cannot be applied: ' + basis['why']
        elif ctx.config.require_approval:
            out['next'] = ('room_apply_correction: the device worker applies it only after a human approved the '
                           'exact proposal, as a trial that reverts unless room_confirm_correction is called.')
        else:
            out['next'] = ('room_apply_correction: the device worker applies it at once and it stays until '
                           'room_revert_correction undoes it. Applying stops playback; press Play again.')
    out['next'] = _failed_first(warnings, out['next'])
    return out


def _check_filter(ctx, item, max_boost):
    checked = safety.check_peq(ctx.config.policy, item)
    if checked['gain'] > max_boost:
        raise SafetyError(f"proposed gain {checked['gain']} exceeds boost cap {max_boost}")
    return checked


def measured_peaks(ctx, ids):
    """Acoustic arrival per channel from stored ops sweeps, minus the ops delays active while measuring."""
    peaks, sources, refs, positions, confidence = {}, set(), set(), set(), 'high'
    for ident in ids:
        rec = ctx.history.get(ident)
        channel, timing = rec.get('channel'), rec.get('timing')
        timing = timing if isinstance(timing, dict) else {}
        if channel not in ('left', 'right', 'sub'):
            raise OpsError('invalid_argument', f'measurement {ident} is for {channel!r}; alignment needs left/right/sub')
        if channel in peaks:
            raise OpsError('invalid_argument', f'two measurements for {channel}; pass one per channel')
        arrival = timing.get('arrival_ms')
        delays = rec.get('ops_delays_ms')
        if not _number(arrival) or timing.get('timing_source') not in ('loopback', 'acoustic_reference'):
            raise OpsError('invalid_argument', f'measurement {ident} has no usable arrival time (only built-in '
                           'measure_sweep results carry one)')
        if not isinstance(delays, dict) or not _number(delays.get(channel)):
            raise OpsError('invalid_argument', f'measurement {ident} did not record the DSP delay that was active '
                           'while measuring, so an absolute delay cannot be derived; re-measure')
        peaks[channel] = round(float(arrival) - float(delays[channel]), 3)
        sources.add(timing['timing_source'])
        # Only compared with each other, so a damaged (unhashable) value counts as one of its own.
        refs.add(repr(timing.get('reference_channel') or (channel if timing['timing_source'] == 'acoustic_reference'
                                                           else None)))
        positions.add(repr(rec.get('position_id')))
        if timing.get('timing_confidence') != 'high':
            confidence = 'low'
    if len(peaks) < 2:
        raise OpsError('invalid_argument', 'alignment needs measurements of at least two channels')
    if len(sources) != 1:
        raise OpsError('invalid_argument', 'the measurements mix loopback and acoustic timing; use one kind')
    if sources == {'acoustic_reference'} and len(refs) != 1:
        raise OpsError('invalid_argument', 'the measurements use different acoustic reference speakers')
    notes = []
    if len(positions) > 1:
        notes.append('the measurements are from different mic positions; delays are only valid for one position '
                     '(use the main listening position)')
    return peaks, {'timing_source': sources.pop(), 'timing_confidence': confidence, 'notes': notes}


def propose_alignment(ctx, args):
    distances = args.get('distances_m')
    peaks = args.get('impulse_peaks_ms')
    levels = args.get('levels_db')
    timing = None
    if args.get('measurement_ids'):
        if peaks or distances:
            raise OpsError('invalid_argument', 'pass measurement_ids OR impulse_peaks_ms/distances_m, not both')
        peaks, timing = measured_peaks(ctx, args['measurement_ids'])
    if not (distances or peaks or levels):
        raise OpsError('invalid_argument', 'provide measurement_ids, distances_m, impulse_peaks_ms and/or levels_db')
    named = {name for values in (distances, peaks, levels) for name in values or {}}
    if not ctx.config.worker_mode and named - set(CHANNELS):
        raise OpsError('invalid_argument', 'speaker roles need worker mode; use left, right and sub')
    result = alignment(distances, peaks, levels)
    if timing is not None:
        result['timing'] = timing
        result['delay_method'] = f"measured_{timing['timing_source']}"
        low_timing = timing['timing_confidence'] == 'low'      # by the timing itself, whatever the quality
        quality, warnings = basis_quality(ctx, args['measurement_ids'])
        if quality == 'redo':
            timing['timing_confidence'] = 'low'
        result.update(basis_quality=quality, warnings=warnings)
    policy = ctx.config.policy
    for channel, value in result['delay_ms'].items():
        safety.check_delay_ms(policy, value, f'{channel} delay_ms')
    for channel, value in result['gain_db'].items():
        safety.check_channel_gain(policy, value, f'{channel} gain_db')
    saved = proposals(ctx).save({'kind': 'alignment', **result, 'inputs': {'distances_m': distances,
                                 'impulse_peaks_ms': peaks, 'levels_db': levels,
                                 'measurement_ids': args.get('measurement_ids')}})
    note = ('Impulse peaks (from the same loopback-timed REW sweep) include electronic latency and are '
            'preferred over distances. Level trims are cut-only, aligning to the quietest channel.')
    if timing is not None:
        note = ('Delays come from measure_sweep arrival times with the DSP delays that were active while measuring '
                'removed, so they are absolute values for room_apply_correction. ')
        if low_timing:
            note += ('Timing confidence is LOW (acoustic reference, no loopback): electronic latency differences '
                     'between channels (e.g. a sub with its own DSP) are not seen; verify by ear or with a loopback. ')
        elif quality == 'redo':
            note += 'Timing confidence is LOW because of the failed quality check. '
        note = _failed_first(warnings, note)
    return {'proposal_id': saved['id'], **result, 'note': note}


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if value is None:
        return 'null'
    if isinstance(value, (int, float)):
        return repr(value)
    if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*', value) and value not in ('true', 'false', 'null', 'yes', 'no'):
        return value
    return json.dumps(value)


def to_yaml(value, indent=0):
    pad = '  ' * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f'{pad}{_yaml_scalar(key)}:')
                lines.append(to_yaml(item, indent + 1))
            else:
                lines.append(f'{pad}{_yaml_scalar(key)}: {_yaml_scalar(item) if not isinstance(item, (dict, list)) else ("{}" if isinstance(item, dict) else "[]")}')
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item:
                inner = to_yaml(item, indent + 1).splitlines()
                lines.append(f'{pad}- ' + inner[0].lstrip())
                lines.extend(inner[1:])
            elif isinstance(item, list):
                lines.append(f'{pad}- [' + ', '.join(_yaml_scalar(x) for x in item) + ']')
            else:
                lines.append(f'{pad}- {_yaml_scalar(item)}')
    return '\n'.join(lines)


def _fragment(ctx, proposal):
    filters, steps = {}, []
    if proposal['kind'] == 'peq':
        channel = proposal['channel']
        names = []
        for i, item in enumerate(proposal['filters']):
            name = f'{RC_PREFIX}{channel}_{i}'
            filters[name] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', **item}}
            names.append(name)
        if names:
            steps.append({'type': 'Filter', 'channels': [ctx.config.channels.get(channel)], 'names': names})
    else:
        for channel, value in proposal['delay_ms'].items():
            name = f'{dsp.OPS_PREFIX}{channel}_delay'
            filters[name] = {'type': 'Delay', 'parameters': {'delay': value, 'unit': 'ms', 'subsample': False}}
            steps.append({'type': 'Filter', 'channels': [ctx.config.channels.get(channel)], 'names': [name]})
        for channel, value in proposal['gain_db'].items():
            name = f'{dsp.OPS_PREFIX}{channel}_gain'
            filters[name] = {'type': 'Gain', 'parameters': {'gain': value, 'inverted': False, 'scale': 'dB'}}
            steps.append({'type': 'Filter', 'channels': [ctx.config.channels.get(channel)], 'names': [name]})
    return {'filters': filters, 'pipeline': steps}


def preview_yaml(ctx, args):
    proposal = _proposal(ctx, args['proposal_id'])
    if ctx.config.worker_mode:
        # No CamillaDSP fragment in worker mode: the worker compiles the graph from its configuration.
        change = ({'correction': {proposal['channel']: worker_filters(proposal['channel'], proposal['filters'])}}
                  if proposal.get('kind') == 'peq' else
                  {'delay_ms': proposal.get('delay_ms'), 'gain_db': proposal.get('gain_db')})
        return {'proposal_id': args['proposal_id'], 'kind': proposal['kind'], 'yaml': to_yaml(change) + '\n',
                'unmapped_channels': [],
                'note': 'Worker mode: this is the change room_apply_correction folds into the accepted worker '
                        'configuration (correction replaces that channel; alignment becomes a trim and delay per '
                        'speaker). The exact diff is returned by room_apply_correction.'}
    fragment = _fragment(ctx, proposal)
    unmapped = sorted({ch for ch in CHANNELS if ctx.config.channels.get(ch) is None
                       and any(f'_{ch}_' in n for n in fragment['filters'])})
    return {'proposal_id': args['proposal_id'], 'kind': proposal['kind'], 'yaml': to_yaml(fragment) + '\n',
            'unmapped_channels': unmapped,
            'note': 'Fragment to merge into the CamillaDSP config. room_apply_correction replaces earlier ops_rc_* '
                    'filters for the channel and appends pipeline steps at the end (output channel indexes).'}


# ---- worker mode: the device worker is the only writer -----------------------------------
def _compatible(problems):
    """Raise the first incompatibility in words, with all of them (by field) in the details."""
    if not problems:
        return
    message = '; '.join(p['reason'] for p in problems[:3])
    if len(problems) > 3:
        message += f'; and {len(problems) - 3} more'
    if any(p['code'] in (dsp_model.LIMIT, dsp_model.MALFORMED) for p in problems):
        raise SafetyError(message, incompatibilities=problems)
    raise OpsError('invalid_argument', message, incompatibilities=problems)


def worker_filters(channel, filters):
    """Proposal filters as the worker's cut-only correction list, or a refusal. Never clamps."""
    out, problems = dsp_model.check_filters(channel, filters)
    _compatible(problems)
    return out


def _source_records(ctx, record, depth=0):
    """The measured sweeps behind a history record (averages list their inputs)."""
    inputs = record.get('inputs')
    if not isinstance(inputs, list) or not inputs:
        return [record]
    if depth >= MAX_AVERAGE_DEPTH:
        raise OpsError('unreadable', 'measurement average is nested too deeply')
    out = []
    for ident in inputs:
        out.extend(_source_records(ctx, ctx.history.get(ident), depth + 1))
    return out


def fitting_basis(ctx, record, current=None):
    """May this measurement be the basis of a NEW correction? ({'ok': bool, 'why': text}).

    A correction replaces the channel's filters, so it must be fitted on the response WITHOUT
    them. A sweep taken with the correction active shows only the residual; fitting that and
    replacing the filters would throw the first correction away (and oscillate from run to run).
    Accepted: worker-run sweeps with correction 'bypassed' or 'none' whose configuration is still
    the accepted one: the same revision, or the same configuration apart from correction and
    alignment (so the other channels can be applied one after another).
    """
    from . import measure  # late import: measure imports this package's dsp/health
    if current is None:
        current = approval.call(ctx, 'audio.config.get')
    spec, revision = current.get('configuration'), current.get('revision')
    if not isinstance(spec, dict):
        return {'ok': False, 'why': 'the device worker did not report its accepted configuration'}
    basis = measure.worker_basis(spec)
    try:
        sources = _source_records(ctx, record)
    except OpsError as error:
        return {'ok': False, 'why': f"the measurements behind {record.get('id')} cannot all be read ({error.message}), "
                'so it is unknown whether the correction was active. Measure again'}
    for source in sources:
        info = source.get('worker')
        ident = source.get('id')
        if not isinstance(info, dict):
            return {'ok': False, 'why': f'measurement {ident} was not played by the device worker (an import, an '
                    'average of imports or a legacy measurement), so it is unknown whether the correction was '
                    'active; measure with measure_sweep in worker mode'}
        if info.get('correction') not in ('bypassed', 'none'):
            return {'ok': False, 'why': f'measurement {ident} was taken with the correction filters active: it is '
                    'a verification measurement. Measure again with bypass_correction=true (the default) and '
                    'propose from that'}
        if info.get('config_revision') != revision and info.get('basis_sha256') != basis:
            return {'ok': False, 'why': f'measurement {ident} was taken at worker configuration revision '
                    f"{info.get('config_revision')}; the accepted configuration is now revision {revision} with a "
                    'different layout, crossover or headroom. Measure again'}
    return {'ok': True, 'why': 'measured without correction filters on the accepted configuration'}


def _worker_spec(ctx, proposal, current):
    """The accepted worker configuration with this proposal folded in. Returns (spec, notes)."""
    base, protection = current['configuration'], current.get('protection')
    if proposal.get('kind') == 'peq':
        result = dsp_model.peq_to_worker_spec(proposal['channel'], proposal['filters'], base, protection)
    elif proposal.get('kind') == 'alignment':
        result = dsp_model.alignment_to_worker_spec(proposal.get('delay_ms'), proposal.get('gain_db'), base, protection)
    else:
        raise OpsError('unreadable', 'unknown proposal kind')
    _compatible(result['incompatibilities'])
    return result['spec'], result['notes']


POLICY_HELP = (f'The owner tuning policy on the audio host ({approval.POLICY_FILE}) decides this: without the '
               'file, direct changes and measurements are allowed; "hardware_apply": false or "measurement": false '
               'switches them off; an invalid file blocks them. scripts/check-host-config --tuning checks it.')


def _trial_reply(result):
    trial = result.get('trial')
    return None if not isinstance(trial, dict) else trial.get('seconds_remaining')


def _apply_worker(ctx, args):
    proposal = _proposal(ctx, args['proposal_id'])
    if proposal.get('kind') == 'peq':
        worker_filters(proposal['channel'], proposal['filters'])   # 1. cut-only, inside the worker limits
    warnings = proposal.get('warnings') or []
    with ctx.exclusive():
        current = approval.call(ctx, 'audio.config.get')
        if not isinstance(current.get('configuration'), dict):
            raise OpsError('worker_unavailable', 'the device worker did not report its accepted configuration')
        if current.get('trial') is not None:
            raise OpsError('trial_pending', 'a configuration trial is pending on the worker: confirm it '
                           '(room_confirm_correction) or revert it (room_revert_correction) first',
                           worker_proposal_id=current['trial'].get('proposal_id'),
                           seconds_remaining=current['trial'].get('seconds_remaining'))
        if proposal.get('kind') == 'peq':                           # 2. never fit on a corrected response
            basis = fitting_basis(ctx, ctx.history.get(proposal['measurement_id']), current)
            if not basis['ok']:
                raise OpsError('verification_only_measurement', 'this proposal cannot be applied: ' + basis['why'],
                               measurement_id=proposal['measurement_id'])
        spec, notes = _worker_spec(ctx, proposal, current)          # 3. accepted configuration + this change
        if spec == current['configuration']:
            return {'ok': True, 'status': 'unchanged', 'proposal_id': args['proposal_id'], 'notes': notes,
                    'warnings': warnings,
                    'note': 'the accepted worker configuration already equals this proposal'}
        try:                                                        # 4. propose, validate, apply
            proposed = approval.call(ctx, 'audio.config.propose', {'configuration': spec})
            identity = proposed['proposal_id']
            approval.call(ctx, 'audio.config.validate', {'proposal_id': identity})
        except OpsError as error:
            raise _worker_refusal(error) from None
        common = {'proposal_id': args['proposal_id'], 'worker_proposal_id': identity,
                  'diff': proposed.get('diff'), 'notes': notes, 'warnings': warnings}
        try:
            result = approval.call(ctx, 'audio.config.apply' if ctx.config.require_approval
                                   else 'audio.config.apply_direct', {'proposal_id': identity})
        except OpsError as error:
            if error.code == 'worker_rejected' and error.details.get('reason') == 'approval_required':
                line = approval.command('apply', identity)          # 5. the human decides, on the host
                return {'ok': False, 'status': 'awaiting_human_approval', **common, 'command': line,
                        'where': approval.WHERE,
                        'next': 'Show the user the diff and the command. After they ran it, call '
                                'room_apply_correction again with the same proposal_id. The dashboard Tuning panel '
                                'shows the same proposal id and diff.'}
            if error.code == 'worker_rejected':
                raise _worker_refusal(error) from None
            result = _read_back(ctx, error, identity, spec, current.get('revision'))
            notes.append('The reply to the apply was lost; the worker configuration was read back and it is this '
                         'change.')
    seconds = _trial_reply(result)                                  # 6. applied: a trial only when reviewed
    out = {'ok': True, 'status': 'applied', **common, 'config_revision': result.get('revision'),
           'takes_effect': 'at the next Play (the worker halts playback on apply and compiles the new graph then)',
           'trial_expires_in_seconds': seconds}
    if seconds is None:
        out['next'] = ('Applied and kept. Press Play, then listen or measure a verification sweep (measure_sweep '
                       'bypass_correction=false). room_revert_correction with worker_proposal_id undoes it.')
    else:
        out['next'] = (f'This is a trial: within {seconds:g} s listen / measure a verification sweep '
                       '(measure_sweep bypass_correction=false), then room_confirm_correction with '
                       'worker_proposal_id to keep it or room_revert_correction to undo it. Without a confirm '
                       'the worker reverts by itself.')
    return out


def _read_back(ctx, error, identity, spec, before):
    """The worker state after an apply whose reply was lost, or the error that says the outcome is unknown.

    Reads once and never repeats the apply: the worker may still be working on it.
    """
    try:
        state = approval.call(ctx, 'audio.config.get')
    except OpsError:
        state = {}
    if state.get('proposal_id') == identity and state.get('configuration') == spec:
        return state
    raise OpsError(error.code, f'the reply to the apply was lost and its outcome is unknown ({error.message}). '
                   f'tuning_status shows it: a config_revision above {before} means the configuration changed. '
                   'room_revert_correction with worker_proposal_id undoes the change if it was applied',
                   **{**error.details, 'outcome': 'unknown', 'worker_proposal_id': identity,
                      'config_revision_before': before}) from None


def _worker_refusal(error):
    """A worker refusal of a configuration operation as the error the agent should act on."""
    reason = error.details.get('reason') if error.code == 'worker_rejected' else None
    if reason in ('hardware_apply_disabled', 'tuning_policy_invalid'):
        return OpsError('hardware_apply_disabled', 'the device worker does not allow this hardware change. '
                        + POLICY_HELP, reason=reason)
    if reason == 'trial_pending':
        return OpsError('trial_pending', 'a configuration trial is pending on the worker: confirm or revert it '
                        'first (tuning_status shows it)', reason=reason)
    if reason in ('no_trial_pending', 'nothing_to_revert', 'trial_expired', 'stale_proposal', 'unknown_proposal'):
        return OpsError(reason, {'no_trial_pending': 'no trial is pending for this proposal id; a change applied '
                                                     'without a trial already stays',
                                 'nothing_to_revert': 'there is nothing to revert for this proposal id',
                                 'trial_expired': 'the trial window had passed; the worker reverted to the '
                                                  'earlier configuration',
                                 'stale_proposal': 'the worker configuration changed since this proposal was made; '
                                                   'call room_apply_correction again',
                                 'unknown_proposal': 'the worker does not know this proposal (it restarted or the '
                                                     'id is wrong); call room_apply_correction again'}[reason],
                        reason=reason)
    if reason in ('validation_failed', 'outputs_differ_from_policy', 'layout_differs_from_policy', 'invalid_arguments'):
        return OpsError('config_invalid_for_worker', 'the device worker rejected the proposed configuration',
                        reason=reason)
    return error


def confirm_correction(ctx, args):
    """Keep the trial configuration (``audio.config.confirm``); only ``require_approval`` starts trials."""
    try:
        result = approval.call(ctx, 'audio.config.confirm', {'proposal_id': args['proposal_id']})
    except OpsError as error:
        raise _worker_refusal(error) from None
    return {'ok': True, 'status': 'confirmed', 'worker_proposal_id': args['proposal_id'],
            'config_revision': result.get('revision'),
            'note': 'The correction is now the accepted configuration. room_revert_correction with the same id '
                    'still returns to the configuration before it (once).'}


def revert_correction(ctx, args):
    """Return to the configuration before the last apply (``audio.config.revert``). Needs no approval."""
    try:
        result = approval.call(ctx, 'audio.config.revert', {'proposal_id': args['proposal_id']})
    except OpsError as error:
        raise _worker_refusal(error) from None
    return {'ok': True, 'status': 'reverted', 'worker_proposal_id': args['proposal_id'],
            'config_revision': result.get('revision'),
            'note': 'The worker is back on the earlier configuration (playback was halted; it loads at the next '
                    'Play).' + (' Applying the reverted correction again needs a new human approval.'
                                if ctx.config.require_approval else '')}


def _try_measurement(ctx):
    try:
        return approval.call(ctx, 'audio.measure.status')
    except OpsError as error:
        return {'error': error.payload()}


def tuning_status(ctx, _args=None):
    """What an agent may change now, what is on trial and what waits for a human."""
    reviewed = ctx.config.require_approval
    try:
        granted = approval.grants(ctx) if reviewed else []
    except Exception:  # noqa: BLE001 - display only
        granted = []
    if not reviewed:
        out = {'mode': 'worker' if ctx.config.worker_mode else 'legacy', 'approval_requirement': 'none',
               'note': 'Changes apply at once and stay. The speaker-safety limits always apply (get_ops_config).'}
        if not ctx.config.worker_mode:
            return {**out, 'dsp_write_allowed': ctx.config.allow_write,
                    'measurement_allowed': ctx.config.allow_write and ctx.config.allow_measure,
                    'trial': dsp.trial_view(ctx)}
        current = approval.call(ctx, 'audio.config.get')
        policy = current.get('tuning_policy_status')

        def allowed(switch):
            return policy in ('absent', 'not_applicable') or (policy != 'invalid' and bool(current.get(switch)))
        return {**out, 'config_revision': current.get('revision'), 'tuning_policy_status': policy,
                'dsp_write_allowed': ctx.config.allow_write and allowed('hardware_apply_available'),
                'measurement_allowed': (ctx.config.allow_write and ctx.config.allow_measure
                                        and allowed('measurement_available')),
                'protection': current.get('protection'), 'trial': current.get('trial'),
                'measurement': _try_measurement(ctx), 'policy_help': POLICY_HELP}
    if not ctx.config.worker_mode:
        return {'mode': 'legacy', 'approval_requirement': 'root-held-record',
                'grants': granted, 'dsp_write_allowed': any(g['action'] == 'dsp' for g in granted),
                'measurement_allowed': any(g['action'] == 'measure' for g in granted),
                'trial': dsp.trial_view(ctx),
                'commands': {'dsp': approval.command('dsp'), 'measure': approval.command('measure')},
                'where': approval.WHERE,
                'note': 'Legacy mode: this server checks the approval records itself before any CamillaDSP '
                        'websocket write or audible measurement.'}
    current = approval.call(ctx, 'audio.config.get')
    pending = [{'worker_proposal_id': item.get('proposal_id'), 'diff': item.get('diff'),
                'approved': any(g['action'] == 'apply' and g.get('proposal_id') == item.get('proposal_id')
                                for g in granted),
                'command': approval.command('apply', str(item.get('proposal_id')))}
               for item in current.get('pending') or [] if isinstance(item, dict)]
    return {'mode': 'worker', 'config_revision': current.get('revision'),
            'hardware_apply_available': bool(current.get('hardware_apply_available')),
            'measurement_available': bool(current.get('measurement_available')),
            'tuning_policy_status': current.get('tuning_policy_status'),
            'approval_requirement': current.get('approval_requirement'),
            # The protection the next Play compiles with (root policy; null = policy unusable).
            'protection': current.get('protection'),
            'trial': current.get('trial'), 'pending_approvals': pending,
            'measurement': _try_measurement(ctx),
            # Read from the host approvals directory for display. The worker decides from its own
            # read-only mount and its use ledger; a record listed here may already be used up.
            'grants': granted,
            'commands': {'measure': approval.command('measure')}, 'where': approval.WHERE,
            'policy_help': POLICY_HELP,
            'note': 'The device worker enforces all of this; nothing here can be changed by a tool argument. '
                    'room_confirm_correction is not an approval: it only keeps a change a human already approved.'}


def apply(ctx, args):
    if ctx.config.worker_mode:
        return _apply_worker(ctx, args)
    proposal = _proposal(ctx, args['proposal_id'])
    policy, replaced = ctx.config.policy, []
    if proposal.get('kind') == 'peq':
        channel = proposal['channel']
        boost = min(proposal.get('settings', {}).get('max_boost', 0.0), policy.max_boost_db,
                    ctx.config.room['max_boost_db'])
        items = [_check_filter(ctx, item, boost) for item in proposal['filters']]
        if len(items) > min(policy.max_filters_per_channel, ctx.config.room['max_filters']):
            raise SafetyError('proposal has more filters than allowed')

        def mutate(config):
            index = dsp.channel_index(ctx, channel, config)
            old = [n for n in (config.get('filters') or {}) if n.startswith(f'{RC_PREFIX}{channel}_')]
            replaced[:] = [{'name': n, 'parameters': (config['filters'][n] or {}).get('parameters')} for n in old]
            dsp.remove_filters(config, old)
            names = []
            for i, item in enumerate(items):
                name = f'{RC_PREFIX}{channel}_{i}'
                config.setdefault('filters', {})[name] = {'type': 'Biquad', 'parameters': item}
                dsp.ensure_in_pipeline(config, name, index)
                names.append(name)
            return names + old
    else:
        delays = {ch: safety.check_delay_ms(policy, v, f'{ch} delay_ms') for ch, v in proposal['delay_ms'].items()}
        gains = {ch: safety.check_channel_gain(policy, v, f'{ch} gain_db') for ch, v in proposal['gain_db'].items()}

        def mutate(config):
            names = []
            filters = config.setdefault('filters', {})
            for ch, value in delays.items():
                name = f'{dsp.OPS_PREFIX}{ch}_delay'
                filters[name] = {'type': 'Delay', 'parameters': {'delay': value, 'unit': 'ms', 'subsample': False}}
                dsp.ensure_in_pipeline(config, name, dsp.channel_index(ctx, ch, config))
                names.append(name)
            for ch, value in gains.items():
                name = f'{dsp.OPS_PREFIX}{ch}_gain'
                filters[name] = {'type': 'Gain', 'parameters': {'gain': value, 'inverted': False, 'scale': 'dB'}}
                dsp.ensure_in_pipeline(config, name, dsp.channel_index(ctx, ch, config))
                names.append(name)
            return names
    result = dsp.apply_config(ctx, 'room_apply_correction', f"room correction {args['proposal_id']}", mutate)
    result.update(proposal_id=args['proposal_id'], warnings=proposal.get('warnings') or [], replaced_filters=replaced)
    if replaced:
        result['note'] = ('This removed the earlier correction filters in replaced_filters. A sweep taken through them '
                          'shows only what they left over; if this proposal came from such a sweep, the earlier '
                          f"correction is now missing: dsp_restore_backup with backup_id={result['backup_id']} "
                          'brings it back.')
    result['next'] = ('Re-measure the same positions; if worse, dsp_restore_backup with backup_id.'
                      + (' dsp_confirm_change keeps it; otherwise the trial expires.' if result['trial'] else ''))
    return result
