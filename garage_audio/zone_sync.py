"""Line up the playback of 2 to 16 zones, so that all of them are heard at the same time (stdlib only).

``compute_zone_latency_ms`` adds up the latency of one zone, ``plan_zone_sync`` delays every zone to match the slowest
one, ``calibrate_zone_offsets`` does the same from measured arrival times, and ``audit_zone_sync_plan`` checks any
plan, also a hand-made one, and never raises.

The safety rule: a zone is only ever delayed, by 0 to 1000 ms, and no gain is above 0 dB. Nothing here plays sound,
reads a device or applies a setting: a plan holds CamillaDSP and Snapcast settings as a preview.

A zone is a dict. Everything is optional except ``zone_id`` in a plan; None counts as not given::

    {'zone_id': 'kitchen', 'preset': 'snapcast_local', 'sample_rate_hz': 48000,
     'network_jitter_ms': 5, 'snapcast_buffer_ms': 400, 'chunksize': 1024, 'fir_taps': 4097, 'dac_latency_ms': 5,
     'acoustic_distance_m': 3, 'adjacent_to': [{'zone_id': 'garage', 'doorway_distance_m': 2.5}]}

A given field wins over the preset; without a preset, a missing latency is 0. ``camilladsp_chunk_ms`` may be given
instead of ``chunksize``; if a zone has both, both must be valid and ``camilladsp_chunk_ms`` is used.
"""
import copy
import json
import math
import re
import statistics

from .target_curves import TargetCurveError, read_json_file

MAX_DELAY_MS = 1000.0
MIN_ZONES, MAX_ZONES = 2, 16
DEFAULT_SAMPLE_RATE_HZ, SAMPLE_RATE_HZ = 48000, (8000, 384000)
SPEED_OF_SOUND_M_PER_MS = 0.343

# Starting points for planning, not measurements: buffers differ between devices and versions. ``snapcast_buffer_ms`` is
# the playout buffer of the transport, whatever its name is there.
TRANSPORT_PRESETS = {
    'snapcast_local': {
        'description': 'Snapcast on a wired or good wireless LAN, with the buffer lowered to 400 ms',
        'network_jitter_ms': 5.0, 'snapcast_buffer_ms': 400.0, 'chunksize': 1024, 'fir_taps': 0,
        'dac_latency_ms': 5.0},
    'airplay2': {
        'description': 'AirPlay 2 receiver with a 500 ms buffer; some streams use about 2000 ms',
        'network_jitter_ms': 10.0, 'snapcast_buffer_ms': 500.0, 'chunksize': 1024, 'fir_taps': 0,
        'dac_latency_ms': 5.0},
    'spotify_connect': {
        'description': 'Spotify Connect receiver with its own output buffer',
        'network_jitter_ms': 15.0, 'snapcast_buffer_ms': 300.0, 'chunksize': 1024, 'fir_taps': 0,
        'dac_latency_ms': 5.0},
    'usb_dac_direct': {
        'description': 'local source straight into a USB DAC, without a network',
        'network_jitter_ms': 0.0, 'snapcast_buffer_ms': 0.0, 'chunksize': 1024, 'fir_taps': 0,
        'dac_latency_ms': 3.0},
    'bluetooth_sbc': {
        'description': 'Bluetooth speaker or receiver with the SBC codec',
        'network_jitter_ms': 30.0, 'snapcast_buffer_ms': 150.0, 'chunksize': 1024, 'fir_taps': 0,
        'dac_latency_ms': 10.0},
}
# The group latency above which a mode gets a warning.
GROUP_LATENCY_LIMIT_MS = {'music': 500.0, 'video_lipsync': 150.0, 'open_doorway': 500.0}
SYNC_MODES = tuple(GROUP_LATENCY_LIMIT_MS)
COMB_FILTER_MS = (1.0, 30.0)                # a second arrival in this range colours the sound, a later one is an echo

LATENCY_MS, DISTANCE_M, MAX_SAMPLES = (0.0, 60_000.0), (0.0, 1000.0), 1 << 20
OFFSET_MS, MAX_TRIALS, UNITS = (-60_000.0, 60_000.0), 10_000, ('ms', 'samples')
MAX_NAME, MAX_INPUT_BYTES = 64, 4 * 1024 * 1024
OUTLIER_MADS, MAD_TO_SIGMA = 3.5, 1.4826
DRIFT_MAD_MS, STEADY_MAD_MS, MIN_TRIALS = 3.0, 1.0, 3

ZONE_KEYS = ('zone_id', 'name', 'description', 'preset', 'sample_rate_hz', 'network_jitter_ms', 'snapcast_buffer_ms',
             'camilladsp_chunk_ms', 'chunksize', 'fir_taps', 'dac_latency_ms', 'acoustic_distance_m', 'adjacent_to')
OFFSET_KEYS = {'offsets_ms': 'ms', 'offsets_samples': 'samples', 'offsets': None}
SAFETY_RULE = ('Delays only: 0 to 1000 ms per zone, the slowest zone at 0, and no gain above 0 dB. Use the CamillaDSP '
               'delay or the Snapcast latency for a zone, never both.')

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class ZoneSyncError(ValueError):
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
        raise ZoneSyncError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value)


def _count(value, field):
    if type(value) is not int or not 0 <= value <= MAX_SAMPLES:
        raise ZoneSyncError(f'{field}: must be a whole number from 0 to {MAX_SAMPLES}')
    return value


def _sample_rate(value, field='sample_rate_hz'):
    if not _within(value, SAMPLE_RATE_HZ):
        raise ZoneSyncError('{}: must be a number from {} to {} Hz'.format(field, *SAMPLE_RATE_HZ))
    return value


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _good_name(value):
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME and value.isprintable() and bool(value.strip())


def _name(value, field):
    if not _good_name(value):
        raise ZoneSyncError(f'{field}: must be a name of 1 to {MAX_NAME} printable characters')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ZoneSyncError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _given(data, allowed, field):
    """The entries that are not None. An unknown key is refused: a misspelled latency would silently count as 0."""
    if not isinstance(data, dict):
        raise ZoneSyncError(f'{field}: must be a dict')
    if any(not isinstance(key, str) or key not in allowed for key in data):
        raise ZoneSyncError(f"{field}: has an unknown key; allowed: {', '.join(allowed)}")
    return {key: value for key, value in data.items() if value is not None}


# ---- latency of one zone -------------------------------------------------------------------------
def compute_zone_latency_ms(zone, *, default_sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """What delays the sound of one zone, in milliseconds, and the total.

    A linear-phase FIR filter delays by half its length, ``(fir_taps - 1) / 2`` samples, and one CamillaDSP chunk by
    ``chunksize`` samples. ``acoustic_distance_m`` is the way from the speakers to the listener. The network jitter
    counts in full, as the time a buffer has to cover.
    """
    default_rate = _sample_rate(default_sample_rate_hz, 'default_sample_rate_hz')
    given = _given(zone, ZONE_KEYS, 'zone')
    result, settings = {}, {}
    if 'zone_id' in zone:
        result['zone_id'] = _name(zone['zone_id'], 'zone_id')
    if 'preset' in given:
        result['preset'] = _choice(given['preset'], 'preset', TRANSPORT_PRESETS)
        settings = TRANSPORT_PRESETS[given['preset']]
    settings = {**settings, **given}
    rate = result['sample_rate_hz'] = _sample_rate(settings.get('sample_rate_hz', default_rate))

    def latency(field):
        return _number(settings.get(field, 0.0), field, LATENCY_MS, ' ms')

    chunk = _count(settings.get('chunksize', 0), 'chunksize') / rate * 1000.0
    if 'camilladsp_chunk_ms' in settings:
        chunk = latency('camilladsp_chunk_ms')
    taps = _count(settings.get('fir_taps', 0), 'fir_taps')
    distance = _number(settings.get('acoustic_distance_m', 0.0), 'acoustic_distance_m', DISTANCE_M, ' m')
    parts = {'network_jitter_ms': latency('network_jitter_ms'), 'snapcast_buffer_ms': latency('snapcast_buffer_ms'),
             'camilladsp_chunk_ms': chunk,
             'fir_group_delay_ms': (taps - 1) / (2.0 * rate) * 1000.0 if taps > 1 else 0.0,
             'dac_latency_ms': latency('dac_latency_ms'), 'acoustic_delay_ms': distance / SPEED_OF_SOUND_M_PER_MS}
    result['breakdown'] = {name: _tidy(value) for name, value in parts.items()}
    result['total_latency_ms'] = _tidy(math.fsum(parts.values()))
    return result


# ---- alignment -----------------------------------------------------------------------------------
def _previews(delay_ms, samples):
    """The same delay as a CamillaDSP filter and as a Snapcast client setting. Nothing is applied.

    The latency of a Snapcast client says how late its output is, and the client plays that much earlier. Playing
    later therefore needs a negative change.
    """
    return {
        'camilladsp_preview': {
            'applied': False, 'max_gain_db': 0.0,
            'filters': {'zone_sync_delay': {'type': 'Delay', 'parameters': {
                'delay': samples, 'unit': 'samples', 'subsample': False}}},
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['zone_sync_delay']}]},
        'snapcast_preview': {
            'applied': False, 'max_gain_db': 0.0, 'added_delay_ms': delay_ms,
            'client_latency_change_ms': -round(delay_ms)}}


def _align(arrivals):
    """The latest zone and the delay every zone needs to match it, from {zone_id: arrival in ms}."""
    anchor = min(arrivals, key=lambda name: (-arrivals[name], name))
    delays = {name: _tidy(arrivals[anchor] - arrival) for name, arrival in arrivals.items()}
    late = [name for name, delay in delays.items() if delay > MAX_DELAY_MS]
    if late:
        raise ZoneSyncError(f"{', '.join(late)}: would need a delay of up to {max(delays.values()):.1f} ms to match "
                            f'{anchor}; at most {MAX_DELAY_MS:g} ms is allowed', 'delay_too_long')
    return anchor, delays


def _compensation(delay_ms, rate):
    """The delay in whole samples, what is left over by that, and the previews."""
    samples = round(delay_ms * rate / 1000.0)
    effective = samples / rate * 1000.0
    return {'compensation_delay_ms': delay_ms, 'compensation_samples': samples,
            'effective_delay_ms': _tidy(effective), 'residual_error_ms': _tidy(effective - delay_ms),
            'abs_residual_error_ms': _tidy(abs(effective - delay_ms)), **_previews(delay_ms, samples)}


def _summary(anchor, zones):
    delays = [zone['compensation_delay_ms'] for zone in zones]
    return {'anchor_zone_id': anchor, 'min_compensation_delay_ms': min(delays),
            'max_compensation_delay_ms': max(delays),
            'max_residual_error_ms': max(zone['abs_residual_error_ms'] for zone in zones), 'max_gain_db': 0.0}


# ---- plan ----------------------------------------------------------------------------------------
def _pairs(zones, adjacent_pairs):
    """{(zone_id, zone_id): doorway distance}, each pair once and sorted, and warnings.

    Of two different distances for a pair, the shorter one counts: that way the sound arrives first.
    """
    found = []
    for zone in zones:
        entries = zone.get('adjacent_to')
        where = f"{zone['zone_id']}.adjacent_to"
        if entries is None:
            continue
        if not isinstance(entries, (list, tuple)):
            raise ZoneSyncError(f'{where}: must be a list')
        for index, entry in enumerate(entries):
            entry = _given(entry, ('zone_id', 'doorway_distance_m'), f'{where}[{index}]')
            found.append((f'{where}[{index}]', zone['zone_id'], entry.get('zone_id'), entry.get('doorway_distance_m')))
    if adjacent_pairs is not None and not isinstance(adjacent_pairs, (list, tuple)):
        raise ZoneSyncError('adjacent_pairs: must be a list')
    for index, entry in enumerate(adjacent_pairs or ()):
        where = f'adjacent_pairs[{index}]'
        entry = _given(entry, ('zone_a', 'zone_b', 'doorway_distance_m'), where)
        found.append((where, entry.get('zone_a'), entry.get('zone_b'), entry.get('doorway_distance_m')))

    known, pairs, warnings = {zone['zone_id'] for zone in zones}, {}, []
    for where, first, second, distance in found:
        for name in (first, second):
            if not isinstance(name, str) or name not in known:
                raise ZoneSyncError(f'{where}: must name zones of this plan')
        if first == second:
            raise ZoneSyncError(f'{where}: a zone cannot be adjacent to itself')
        distance = _number(distance, f'{where}.doorway_distance_m', DISTANCE_M, ' m')
        pair = tuple(sorted((first, second)))
        if pairs.setdefault(pair, distance) != distance:
            pairs[pair] = min(pairs[pair], distance)
            warnings.append(f'{pair[0]} and {pair[1]}: more than one doorway distance is given; the shortest counts.')
    return dict(sorted(pairs.items())), warnings


def _assess_bleed(pair, distance_m, errors_ms, mode):
    """How far apart a listener hears the own zone and the one next door, and what that sounds like.

    ``errors_ms`` says how late each zone still is after the alignment. The sound through the doorway comes later by
    the way it travels, in both rooms, so no delay can remove it for both.
    """
    first, second = pair
    doorway, difference = distance_m / SPEED_OF_SOUND_M_PER_MS, errors_ms[second] - errors_ms[first]
    worst = _tidy(doorway + abs(difference))
    issue = 'haas_echo' if worst > COMB_FILTER_MS[1] else 'comb_filtering' if worst >= COMB_FILTER_MS[0] else 'none'
    return {'zone_a': first, 'zone_b': second, 'doorway_distance_m': distance_m,
            'doorway_delay_ms': _tidy(doorway), 'residual_difference_ms': _tidy(abs(difference)),
            'mismatch_in_zone_a_ms': _tidy(doorway + difference), 'mismatch_in_zone_b_ms': _tidy(doorway - difference),
            'arrival_mismatch_ms': worst, 'issue': issue, 'comb_filtering_risk': issue == 'comb_filtering',
            'haas_echo_risk': issue == 'haas_echo', 'bleed_sensitivity': 'high' if mode == 'open_doorway' else 'normal'}


def _bleed_warning(bleed):
    if bleed['issue'] == 'none':
        return None
    what = 'as a separate echo' if bleed['haas_echo_risk'] else 'close enough to colour the sound (comb filtering)'
    text = (f"{bleed['zone_a']} and {bleed['zone_b']}: sound through the doorway arrives "
            f"{bleed['arrival_mismatch_ms']:.1f} ms apart, {what}.")
    if bleed['bleed_sensitivity'] == 'high':
        text += ' With the door open this is easy to hear: lower one of the zones or turn its speakers away.'
    return text


def _latency_warning(latency_ms, mode):
    limit = GROUP_LATENCY_LIMIT_MS[mode]
    if latency_ms <= limit:
        return None
    return (f'The group latency of {latency_ms:.1f} ms is above {limit:g} ms for {mode}: '
            + ('the picture will be ahead of the sound.' if mode == 'video_lipsync'
               else 'play, pause and volume will feel slow.'))


def plan_zone_sync(zones, *, mode='music', adjacent_pairs=None, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """Delay every zone so that it matches the slowest one. Nothing is applied.

    ``sample_rate_hz`` is for the zones that do not state their own. Zones next to each other are given with
    ``adjacent_to`` in a zone or with ``adjacent_pairs``, a list of
    ``{'zone_a': ..., 'zone_b': ..., 'doorway_distance_m': ...}``; a pair that is given twice counts once.
    """
    _choice(mode, 'mode', SYNC_MODES)
    _sample_rate(sample_rate_hz)
    if not isinstance(zones, (list, tuple)) or not MIN_ZONES <= len(zones) <= MAX_ZONES:
        raise ZoneSyncError(f'zones: must be a list of {MIN_ZONES} to {MAX_ZONES} zones')
    latencies = {}
    for index, zone in enumerate(zones):
        try:
            if not isinstance(zone, dict) or 'zone_id' not in zone:
                raise ZoneSyncError('must be a dict with a zone_id')
            latency = compute_zone_latency_ms(zone, default_sample_rate_hz=sample_rate_hz)
        except ZoneSyncError as error:
            raise ZoneSyncError(f'zones[{index}]: {error}', error.code) from None
        if latency['zone_id'] in latencies:
            raise ZoneSyncError(f"zones[{index}]: the zone_id {latency['zone_id']} is used twice")
        latencies[latency['zone_id']] = latency
    pairs, warnings = _pairs(zones, adjacent_pairs)

    anchor, delays = _align({name: latency['total_latency_ms'] for name, latency in latencies.items()})
    planned = [{**latency, 'is_anchor': name == anchor, **_compensation(delays[name], latency['sample_rate_hz'])}
               for name, latency in latencies.items()]
    errors = {zone['zone_id']: zone['residual_error_ms'] for zone in planned}
    bleeds = [_assess_bleed(pair, distance, errors, mode) for pair, distance in pairs.items()]
    anchor_latency = latencies[anchor]['total_latency_ms']
    warnings += filter(None, [_latency_warning(anchor_latency, mode), *map(_bleed_warning, bleeds)])
    if mode == 'open_doorway' and not bleeds:
        warnings.append('No adjacent zones are given, so the sound through open doorways was not checked.')
    notes = ['The latencies are added up from settings, not measured. Measure the zones and calibrate them.',
             'Pipeline channels 0 and 1 are the left and right channel of the zone; map them to your own system.']
    if mode == 'video_lipsync':
        notes.append(f'Delay the picture by the group latency of {anchor_latency:.1f} ms to keep lips and voice '
                     'together.')
    plan = {'applied': False, 'mode': mode, 'sample_rate_hz': sample_rate_hz, 'zone_count': len(planned),
            **_summary(anchor, planned), 'anchor_latency_ms': anchor_latency,
            'group_latency_limit_ms': GROUP_LATENCY_LIMIT_MS[mode],
            'excessive_group_latency': anchor_latency > GROUP_LATENCY_LIMIT_MS[mode],
            'zones': planned, 'bleed_assessments': bleeds, 'warnings': warnings, 'notes': notes,
            'safety_rule': SAFETY_RULE}
    plan['safety'] = audit_zone_sync_plan(plan)
    return plan


def demo_zone_sync_zones():
    """Three zones of an imagined home, to try the planner without any setup. A new copy on every call."""
    return copy.deepcopy([
        {'zone_id': 'garage', 'preset': 'snapcast_local', 'fir_taps': 4097, 'acoustic_distance_m': 3.0,
         'adjacent_to': [{'zone_id': 'kitchen', 'doorway_distance_m': 2.5}]},
        {'zone_id': 'kitchen', 'preset': 'snapcast_local', 'acoustic_distance_m': 2.0},
        {'zone_id': 'patio', 'preset': 'bluetooth_sbc', 'acoustic_distance_m': 4.0}])


# ---- calibration ---------------------------------------------------------------------------------
def _trials(measurements, unit):
    """[(zone_id, offsets, unit)] from either form of the measurements."""
    if isinstance(measurements, dict):
        rows = [(name, offsets, unit) for name, offsets in measurements.items()]
    elif isinstance(measurements, (list, tuple)):
        rows = []
        for index, entry in enumerate(measurements):
            where = f'measurements[{index}]'
            entry = _given(entry, ('zone_id', *OFFSET_KEYS), where)
            keys = [key for key in OFFSET_KEYS if key in entry]
            if len(keys) != 1:
                raise ZoneSyncError(f"{where}: must have exactly one of {', '.join(OFFSET_KEYS)}")
            rows.append((entry.get('zone_id'), entry[keys[0]], OFFSET_KEYS[keys[0]] or unit))
    else:
        raise ZoneSyncError('measurements: must be a dict or a list')
    if not MIN_ZONES - 1 <= len(rows) <= MAX_ZONES - 1:
        raise ZoneSyncError(f'measurements: must have {MIN_ZONES - 1} to {MAX_ZONES - 1} zones besides the reference')
    return rows


def _robust(trials):
    """The median without outliers, and how repeatable the trials are."""
    median = statistics.median(trials)
    limit = OUTLIER_MADS * MAD_TO_SIGMA * statistics.median(abs(trial - median) for trial in trials)
    # At least half of the trials are within one MAD of the median, so something is always left.
    kept = [trial for trial in trials if abs(trial - median) <= limit] if limit > 0 else trials
    median = statistics.median(kept)
    away = [abs(trial - median) for trial in kept]
    mad, outliers = statistics.median(away), len(trials) - len(kept)
    low, _, high = statistics.quantiles(kept, n=4, method='inclusive') if len(kept) > 1 else (median,) * 3
    if len(trials) < MIN_TRIALS or mad > DRIFT_MAD_MS:
        confidence = 'low'
    elif len(kept) >= MIN_TRIALS and mad <= STEADY_MAD_MS and max(away) <= DRIFT_MAD_MS \
            and outliers * 4 <= len(trials):
        confidence = 'high'
    else:
        confidence = 'medium'
    return {'median_offset_ms': _tidy(median), 'mad_ms': _tidy(mad), 'iqr_ms': _tidy(high - low),
            'trial_count': len(trials), 'inlier_count': len(kept), 'outlier_count': outliers,
            'confidence': confidence, 'excessive_drift': mad > DRIFT_MAD_MS}


def calibrate_zone_offsets(reference_zone, measurements, *, unit='ms', sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """Delay every zone so that it matches the one measured as the latest. Nothing is applied.

    An offset says how much later than ``reference_zone`` a zone is heard; negative is earlier. The measurements are
    ``{zone_id: [offset, ...]}`` or a list of ``{'zone_id': ..., 'offsets_ms': [...]}``, where ``offsets_samples`` or
    ``offsets`` (in ``unit``) may stand instead of ``offsets_ms``. The reference zone itself is not in them.

    The spread (``mad_ms``, ``iqr_ms``) is that of the trials left after removing outliers.
    """
    _name(reference_zone, 'reference_zone')
    _choice(unit, 'unit', UNITS)
    rate, results = _sample_rate(sample_rate_hz), {
        reference_zone: {'median_offset_ms': 0.0, 'mad_ms': 0.0, 'iqr_ms': 0.0, 'trial_count': 0, 'inlier_count': 0,
                         'outlier_count': 0, 'confidence': 'reference', 'excessive_drift': False}}
    warnings = []
    for name, offsets, given_unit in _trials(measurements, unit):
        _name(name, 'measurements: zone_id')
        if name in results:
            raise ZoneSyncError(f'measurements: {name} is the reference zone' if name == reference_zone
                                else f'measurements: {name} is given twice')
        if not isinstance(offsets, (list, tuple)) or not 1 <= len(offsets) <= MAX_TRIALS:
            raise ZoneSyncError(f'{name}: must have a list of 1 to {MAX_TRIALS} offsets')
        trials = []
        for index, offset in enumerate(offsets):
            if given_unit == 'samples' and _is_number(offset):
                offset = offset / rate * 1000.0
            trials.append(_number(offset, f'{name}: offset {index + 1}', OFFSET_MS, ' ms'))
        result = results[name] = _robust(trials)
        if result['excessive_drift']:
            warnings.append(f"{name}: the trials vary by {result['mad_ms']:.1f} ms (MAD), more than {DRIFT_MAD_MS:g} "
                            'ms: clock drift or jitter. A fixed delay will not hold; fix that first.')
        if len(trials) < MIN_TRIALS:
            warnings.append(f'{name}: only {len(trials)} trial{"s" if len(trials) > 1 else ""}; measure at least '
                            f'{MIN_TRIALS} times to recognize outliers.')
    anchor, delays = _align({name: result['median_offset_ms'] for name, result in results.items()})
    zones = [{'zone_id': name, 'sample_rate_hz': rate, 'is_reference': name == reference_zone,
              'is_anchor': name == anchor, **result, **_compensation(delays[name], rate)}
             for name, result in results.items()]
    calibration = {'applied': False, 'reference_zone': reference_zone, 'unit': unit, 'sample_rate_hz': rate,
                   'zone_count': len(zones), **_summary(anchor, zones), 'zones': zones, 'warnings': warnings,
                   'notes': ['The delays come on top of those that were active during the measurement.'],
                   'safety_rule': SAFETY_RULE}
    calibration['safety'] = audit_zone_sync_plan(calibration)
    return calibration


# ---- audit ---------------------------------------------------------------------------------------
MAX_DEPTH, MAX_NODES, MAX_FINDINGS = 32, 100_000, 100
MAX_PATH, SAFE_KEY = 160, re.compile(r'[A-Za-z0-9_]{1,40}')  # what a message may repeat of a plan
ANCHOR_TOLERANCE_MS, ARRIVAL_TOLERANCE_MS = 1e-6, 0.01
CHECKS = ('structure', 'finite_numbers', 'not_applied', 'zone_ids', 'sample_rates', 'delay_bounds', 'anchoring',
          'zero_gain', 'preview')
GAIN_KEYS = ('gain', 'gain_db', 'max_gain_db', 'trim_db', 'volume_db')
# Settings somebody could copy into CamillaDSP or Snapcast. They may stand only in the previews of a zone, which are
# compared with its delay.
PREVIEWS = ('camilladsp_preview', 'snapcast_preview')
BLOCK_KEYS = (*PREVIEWS, 'filters', 'mixers', 'pipeline', 'processors', 'parameters', 'delay', 'added_delay_ms',
              'client_latency_change_ms')
WRAPPERS = ('plan', 'calibration')          # as printed with --json


def _at(where, key):
    """The place of ``key`` for a message. The plan may come from a stranger: a key that is not a plain name is not
    repeated, and a long path is cut."""
    at = f'{where}.{key}' if where else key
    if not isinstance(key, str) or not SAFE_KEY.fullmatch(key):
        at = f'{where}.<key>' if where else '<key>'
    return at if len(at) <= MAX_PATH else f'{at[:MAX_PATH - 3]}...'


class _Audit:
    def __init__(self):
        self.errors, self.warnings, self.failed, self.nodes = [], [], set(), 0

    def fail(self, check, message):
        self.failed.add(check)
        if len(self.errors) < MAX_FINDINGS and message not in self.errors:
            self.errors.append(message)

    def warn(self, message):
        if message and len(self.warnings) < MAX_FINDINGS and message not in self.warnings:
            self.warnings.append(message)

    def sweep(self, value, where='', path=()):
        """Check every gain, every ``applied`` and every number, wherever it is: somebody may copy it."""
        self.nodes += 1
        if len(path) > MAX_DEPTH or self.nodes > MAX_NODES:
            raise ValueError('too deep or too large')
        if isinstance(value, dict):
            for key, item in value.items():
                at, here = _at(where, key), (*path, key)
                if key in BLOCK_KEYS and not (here[0] == 'zones' and len(here) > 2 and here[2] in PREVIEWS):
                    self.fail('preview', f'{at}: only the previews of a zone may hold DSP or player settings')
                if key in GAIN_KEYS and not (_is_number(item) and item <= 0):
                    self.fail('zero_gain', f'{at}: must be a finite number of at most 0 dB')
                elif key == 'scale' and item not in (None, 'dB'):
                    self.fail('zero_gain', f'{at}: must be dB; a linear gain cannot be compared with 0 dB')
                elif key == 'applied' and item is not False:
                    self.fail('not_applied', f'{at}: must be false; a plan is only a preview')
                self.sweep(item, at, here)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                self.sweep(item, f'{where}[{index}]', (*path, index))
        elif type(value) in (int, float) and not _is_number(value):
            self.fail('finite_numbers', f'{where}: is not a finite number')

    def zone(self, zone, at):
        """Whether the rate and the delay can be used for the checks of the whole plan."""
        rate, delay = zone.get('sample_rate_hz'), zone.get('compensation_delay_ms')
        if not _within(rate, SAMPLE_RATE_HZ):
            self.fail('sample_rates', '{}.sample_rate_hz: must be a number from {} to {} Hz'.format(
                at, *SAMPLE_RATE_HZ))
        if not _within(delay, (0.0, MAX_DELAY_MS)):
            self.fail('delay_bounds', f'{at}.compensation_delay_ms: must be a finite number from 0 to '
                                      f'{MAX_DELAY_MS:g} ms')
        if not _within(rate, SAMPLE_RATE_HZ) or not _within(delay, (0.0, MAX_DELAY_MS)):
            return False
        exact, most = delay * rate / 1000.0, round(MAX_DELAY_MS * rate / 1000.0)
        samples = zone.get('compensation_samples', round(exact))
        if type(samples) is not int or not 0 <= samples <= most or abs(samples - exact) > 0.5:
            self.fail('delay_bounds', f'{at}.compensation_samples: does not match compensation_delay_ms')
            return False
        for name, expected in _previews(delay, samples).items():  # these settings are what somebody would copy
            if zone.get(name) is not None and zone[name] != expected:
                self.fail('preview', f'{at}.{name}: does not match the delay of the zone')
        return True

    def anchoring(self, plan, zones):
        delays = [zone['compensation_delay_ms'] for zone in zones]
        if min(delays) > ANCHOR_TOLERANCE_MS:
            self.fail('anchoring', f'zones: the slowest zone must have no delay, not {min(delays):g} ms')
        for key in ('total_latency_ms', 'median_offset_ms'):
            if any(key in zone for zone in zones):
                if not all(_is_number(zone.get(key)) for zone in zones):
                    self.fail('structure', f'zones: {key} must be a number in every zone')
                    continue
                arrivals = [zone[key] + zone['compensation_delay_ms'] for zone in zones]
                if max(arrivals) - min(arrivals) > ARRIVAL_TOLERANCE_MS:
                    self.fail('anchoring', f'zones: with these delays the zones are {max(arrivals) - min(arrivals):g} '
                                           f'ms apart, going by {key}')
        if 'anchor_zone_id' in plan and not any(
                zone['zone_id'] == plan['anchor_zone_id'] and zone['compensation_delay_ms'] <= ANCHOR_TOLERANCE_MS
                for zone in zones):
            self.fail('anchoring', 'anchor_zone_id: must name a zone without a delay')

    def advice(self, plan, mode, zones):
        """What is allowed but needs attention, worked out again from the zones."""
        totals = [zone['total_latency_ms'] for zone in zones if _is_number(zone.get('total_latency_ms'))]
        latency = max(totals) if totals else plan.get('anchor_latency_ms')
        if _is_number(latency):
            self.warn(_latency_warning(latency, mode))
        errors = {zone['zone_id']: zone.get('compensation_samples', zone['compensation_delay_ms'] *
                                            zone['sample_rate_hz'] / 1000.0) / zone['sample_rate_hz'] * 1000.0
                  - zone['compensation_delay_ms'] for zone in zones}
        shown = {zone['zone_id']: zone['zone_id'] if SAFE_KEY.fullmatch(zone['zone_id']) else f'zones[{index}]'
                 for index, zone in enumerate(zones)}
        bleeds = plan.get('bleed_assessments')
        for index, bleed in enumerate([] if bleeds is None else bleeds if isinstance(bleeds, (list, tuple)) else [0]):
            pair = (bleed.get('zone_a'), bleed.get('zone_b')) if isinstance(bleed, dict) else (None, None)
            if not all(isinstance(name, str) and name in errors for name in pair) or pair[0] == pair[1] \
                    or not _within(bleed.get('doorway_distance_m'), DISTANCE_M):
                self.warn(f'bleed_assessments[{index}]: could not be read, so this doorway was not checked.')
                continue
            found = _assess_bleed(pair, bleed['doorway_distance_m'], errors, mode)
            self.warn(_bleed_warning({**found, 'zone_a': shown[pair[0]], 'zone_b': shown[pair[1]]}))

    def plan(self, plan):
        self.sweep(plan)
        if 'applied' not in plan:
            self.fail('not_applied', 'applied: is missing; it must be false')
        if 'max_gain_db' not in plan:
            self.fail('zero_gain', 'max_gain_db: is missing')
        mode = plan.get('mode', 'music')
        if not isinstance(mode, str) or mode not in SYNC_MODES:
            self.fail('structure', f"mode: must be one of {', '.join(SYNC_MODES)}")
            mode = 'music'
        zones = plan.get('zones')
        if not isinstance(zones, (list, tuple)) or not MIN_ZONES <= len(zones) <= MAX_ZONES:
            for check in ('structure', 'zone_ids', 'sample_rates', 'delay_bounds', 'anchoring'):
                self.failed.add(check)
            self.errors.append(f'zones: must be a list of {MIN_ZONES} to {MAX_ZONES} zones')
            return
        names, good = set(), True
        for index, zone in enumerate(zones):
            at = f'zones[{index}]'
            if not isinstance(zone, dict):
                self.fail('structure', f'{at}: must be a dict')
                good = False
                continue
            name = zone.get('zone_id')
            if not _good_name(name) or name in names:
                self.fail('zone_ids', f'{at}.zone_id: ' + ('is used twice' if _good_name(name) else
                                                           f'must be a name of 1 to {MAX_NAME} printable characters'))
                good = False
            else:
                names.add(name)
            good = self.zone(zone, at) and good
        if good:
            self.anchoring(plan, zones)
            self.advice(plan, mode, zones)
        else:
            self.fail('anchoring', 'zones: the alignment could not be checked, because a zone is not valid')


def audit_zone_sync_plan(plan):
    """Check a plan against the fixed limits: ``{'ok', 'passed', 'errors', 'warnings', 'checks', 'applied'}``.

    The plan may come from ``plan_zone_sync`` or ``calibrate_zone_offsets``, also as printed with ``--json``, or from
    anywhere else. What it says about its own safety is ignored. This never raises: what cannot be read is an error.
    ``checks`` says for each group of limits whether it passed; latency and bleed only give warnings.
    """
    audit = _Audit()
    try:
        if isinstance(plan, dict):
            for name in WRAPPERS:
                if isinstance(plan.get(name), dict) and set(plan) <= {'ok', name}:
                    plan = plan[name]
                    break
            audit.plan(plan)
        else:
            audit.failed.update(CHECKS)
            audit.errors.append('the plan must be a dict')
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        audit.failed.update(CHECKS)
        audit.errors.append(f'the plan could not be read completely ({type(error).__name__})')
    passed = not audit.errors
    return {'ok': passed, 'passed': passed, 'errors': list(dict.fromkeys(audit.errors))[:MAX_FINDINGS],
            'warnings': audit.warnings,
            'checks': {name: name not in audit.failed for name in CHECKS}, 'applied': False}


# ---- command line --------------------------------------------------------------------------------
def error_payload(error):
    """{'code', 'message'} of a ZoneSyncError."""
    return {'code': error.code, 'message': str(error)}


def _read(text, option):
    """The JSON value of an option: the text itself if it starts like an object or a list, otherwise a file."""
    if text.lstrip().startswith(('{', '[')):
        try:
            return json.loads(text)
        except (ValueError, RecursionError):
            raise ZoneSyncError(f'{option}: not valid JSON', 'invalid_json') from None
    try:
        return read_json_file(text, option, MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise ZoneSyncError(str(error), error.code) from None


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio sync`` action, or ZoneSyncError. Options win over the input."""
    if action == 'audit':
        return audit_zone_sync_plan(_read(args.plan_json, '--plan-json'))
    options = {'sample_rate_hz': args.sample_rate}
    if action == 'calibrate':
        options['unit'] = args.unit
        data = _given(_read(args.measurements_json, '--measurements-json'),
                      ('reference_zone', 'measurements', 'unit', 'sample_rate_hz'), '--measurements-json')
        if 'reference_zone' not in data or 'measurements' not in data:
            raise ZoneSyncError('--measurements-json: must have reference_zone and measurements')
    else:
        options['mode'] = args.mode
        data = demo_zone_sync_zones() if args.preset_demo else _read(args.zones_json, '--zones-json')
        data = _given({'zones': data} if isinstance(data, list) else data,
                      ('zones', 'adjacent_pairs', 'mode', 'sample_rate_hz'), '--zones-json')
        if 'zones' not in data:
            raise ZoneSyncError('--zones-json: must be a list of zones, or an object with zones')
    data.update((key, value) for key, value in options.items() if value is not None)
    if action == 'calibrate':
        report = calibrate_zone_offsets(data.pop('reference_zone'), data.pop('measurements'), **data)
        return {'ok': report['safety']['ok'], 'calibration': report}
    report = plan_zone_sync(data.pop('zones'), **data)
    return {'ok': report['safety']['ok'], 'plan': report}


def _format_zones(report):
    width = max(len(zone['zone_id']) for zone in report['zones'])
    for zone in report['zones']:
        if 'total_latency_ms' in zone:
            source = f"latency {zone['total_latency_ms']:8.2f} ms"
        elif zone['is_reference']:
            source = 'reference zone'
        else:
            source = (f"offset {zone['median_offset_ms']:+.2f} ms (MAD {zone['mad_ms']:.2f} ms, {zone['inlier_count']} "
                      f"of {zone['trial_count']} trials, {zone['confidence']} confidence)")
        yield (f"  {zone['zone_id']:<{width}}  {source}, delay {zone['compensation_delay_ms']:.2f} ms "
               f"({zone['compensation_samples']} samples at {zone['sample_rate_hz']:g} Hz)"
               + (', slowest' if zone['is_anchor'] else ''))


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'audit':
        lines = [f"Safety audit: {'passed' if report['ok'] else 'FAILED'}",
                 *(f'  - {text}' for text in report['errors']), *(f'Warning: {text}' for text in report['warnings'])]
        return '\n'.join([*lines, SAFETY_RULE])
    if action == 'plan':
        report = report['plan']
        lines = [f"Zone sync plan for {report['zone_count']} zones, mode {report['mode']}. Nothing was applied.",
                 *_format_zones(report),
                 f"Group latency: {report['anchor_latency_ms']:.2f} ms, set by {report['anchor_zone_id']}"]
        lines += [f"Doorway {bleed['zone_a']} - {bleed['zone_b']}: {bleed['doorway_distance_m']:g} m, sound arrives "
                  f"{bleed['arrival_mismatch_ms']:.2f} ms apart" for bleed in report['bleed_assessments']]
    else:
        report = report['calibration']
        lines = [f"Zone calibration against {report['reference_zone']}. Nothing was applied.", *_format_zones(report)]
    lines += [f"Left over by whole samples: at most {report['max_residual_error_ms']:.4f} ms",
              f"Safety audit: {'passed' if report['safety']['ok'] else 'FAILED'}",
              *(f'  - {text}' for text in report['safety']['errors']),
              *(f'Warning: {text}' for text in report['warnings']), *(f'Note: {note}' for note in report['notes'])]
    return '\n'.join([*lines, SAFETY_RULE])
