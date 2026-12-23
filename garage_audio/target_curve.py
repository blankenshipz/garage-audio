"""Target curves for the offline fit: a band and one straight tilt. Standard library only.

A target is {'low_hz', 'high_hz', 'tilt_db'}. tilt_db is the TOTAL change across the band, not
a slope per octave: 0 dB at low_hz, tilt_db at high_hz, straight in log frequency between them.
Negative values tilt down towards high frequencies (a "house" curve).

Pure functions. Apart from validate(), they expect a validated target or FLAT.
"""
import math
import statistics

FLAT = None  # No target: aim at flat over the whole analysed range, without re-centring.
KEYS = {'low_hz', 'high_hz', 'tilt_db'}
MIN_HZ, MAX_HZ = 20, 20000  # The bounds of room_profiles.TARGET.
MAX_TILT_DB = 12
LEVELS = ('db', 'minimum_db', 'maximum_db')


class TargetError(ValueError):
    """The target itself is invalid, or it cannot be used with this analysis."""


def validate(target):
    """A new dict of floats, or TargetError. FLAT is not a target dict and is refused here."""
    if not isinstance(target, dict) or set(target) != KEYS:
        raise TargetError('target needs exactly low_hz, high_hz and tilt_db')
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in target.values()):
        raise TargetError('target values must be numbers')
    # NaN and infinity fail these comparisons too.
    if not MIN_HZ <= target['low_hz'] < target['high_hz'] <= MAX_HZ:
        raise TargetError(f'target band must satisfy {MIN_HZ} <= low_hz < high_hz <= {MAX_HZ}')
    if not -MAX_TILT_DB <= target['tilt_db'] <= MAX_TILT_DB:
        raise TargetError(f'target tilt_db must be from -{MAX_TILT_DB} to {MAX_TILT_DB}')
    return {key: float(target[key]) for key in ('low_hz', 'high_hz', 'tilt_db')}


def level_db(target, hz):
    """The target level at hz: 0 at low_hz, tilt_db (the total change) at high_hz.

    Outside the band the level stays at the value of the nearer edge. FLAT is 0 everywhere.
    """
    if target is FLAT or hz <= target['low_hz']: return 0.0
    if hz >= target['high_hz']: return target['tilt_db']
    return target['tilt_db']*math.log2(hz/target['low_hz'])/math.log2(target['high_hz']/target['low_hz'])


def band(target, lo, hi):
    """The part of [lo, hi] inside the target band; TargetError if it is under one octave."""
    if target is FLAT: return lo, hi
    low, high = max(lo, target['low_hz']), min(hi, target['high_hz'])
    if high/low < 2:
        raise TargetError('target band covers less than one octave of the analysed range')
    return low, high


def centre_db(points, target):
    """The median distance of the in-band points from the target."""
    inside = [p['db']-level_db(target, p['frequency_hz']) for p in points
              if target['low_hz'] <= p['frequency_hz'] <= target['high_hz']]
    if not inside: raise TargetError('no points inside the target band')
    return statistics.median(inside)


def subtract(points, target, offset):
    """New points with the target and one offset removed from every level; other keys are kept."""
    result = []
    for point in points:
        reference = level_db(target, point['frequency_hz'])
        result.append({key: value-reference-offset if key in LEVELS else value
                       for key, value in point.items()})
    return result


def residual(points, target):
    """Points relative to the target, re-centred so that the in-band median of db is 0.

    minimum_db and maximum_db, when present, move with db, so spread_db stays valid. Points
    outside the band are kept. FLAT returns unchanged copies: analyze() already normalized them.
    """
    if target is FLAT: return [dict(p) for p in points]
    return subtract(points, target, centre_db(points, target))


def residual_curve(curve, target):
    """A whole analysis channel relative to the target; the input is not changed.

    The aggregate and every position (grid and native import points) share ONE offset, the in-band
    median of the aggregate, so positions keep their levels relative to it and to each other.
    """
    offset = 0.0 if target is FLAT else centre_db(curve['points'], target)
    return {**curve, 'points': subtract(curve['points'], target, offset),
            'position_curves': [
                {**position, **{key: subtract(position[key], target, offset)
                                for key in ('points', 'import_points') if key in position}}
                for position in curve['position_curves']]}
