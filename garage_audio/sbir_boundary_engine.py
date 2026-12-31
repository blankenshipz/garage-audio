"""SBIR speaker-boundary placement and cut-only peak trim (stdlib only).

``evaluate_sbir(...)`` takes the distances from the woofer's acoustic center to four boundaries (front wall, sidewall,
floor, ceiling), an optional ``preset``, and returns a frozen ``SbirReport``; ``to_dict()`` is plain JSON.

For a distance d and the speed of sound c = 331.3 + 0.606 * T (m/s, T in C):

* first quarter-wave null f = c / (4 d), third quarter-wave null 3 c / (4 d), first half-wave peak c / (2 d).
* ``MIDBASS_SBIR_NULL_HAZARD``: a FIRST quarter-wave null within [crossover_hz, 250] Hz. Third quarter-wave nulls in that
  band are reported as information only, so a placement without a hazard still has some in-band cancellation.
* ``COINCIDENT_BOUNDARY_DEEP_NULL``: two distances within 15 % of each other, so their reflections cancel together.

A null is a cancellation of the direct sound by its own reflection: more power feeds both alike, so it is never
boosted. Fix it by moving. Every move the report names was re-checked on the whole layout: front wall and sidewall move
freely, floor height plus ceiling clearance stays the room height, and the woofer stays 0.25 m or more from both.
Several layouts in one report are alternatives: choose one. The automatic trim cuts at most 6 dB, all filters together.
The trim only cuts, and every CamillaDSP chain ends in a limiter of -12.0 to -0.1 dBFS.
Boosts, a Q of a shelf above 0.7071 and limiters outside that range raise ``SbirBoundaryEngineError`` (CLI exit 2).

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
from collections import abc
import copy
import dataclasses
import json
import math
import os
import sys
from typing import Optional

SCHEMA_VERSION = 1
KIND = 'sbir_boundary_report'

BOUNDARIES = ('front_wall_m', 'sidewall_m', 'floor_height_m', 'ceiling_clearance_m')
STAGGERED = BOUNDARIES[:3]
# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'front_wall_m': (0.05, 10.0, 'm'), 'sidewall_m': (0.05, 10.0, 'm'), 'floor_height_m': (0.05, 10.0, 'm'),
    'ceiling_clearance_m': (0.05, 10.0, 'm'), 'crossover_hz': (40.0, 200.0, 'Hz'), 'temp_c': (-20.0, 50.0, 'C'),
    'fb_hz': (10.0, 100.0, 'Hz'), 'subsonic_hz': (18.0, 150.0, 'Hz'), 'boundary_peak_db': (0.0, 12.0, 'dB'),
    'gain_db': (-12.0, 0.0, 'dB'), 'shelf_q': (0.1, 0.7071, ''), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'freq_hz': (20.0, 1000.0, 'Hz'), 'peaking_q': (0.5, 10.0, '')}

HAZARD_TOP_HZ = 250.0
COINCIDENT_RATIO = 1.15
STAGGER_RATIO = 1.25
PEAK_TOP_HZ = 300.0                 # half-wave peaks above this are left alone
NULL_GUARD_RATIO = 1.26             # about a third of an octave: no cut this close to a hazard null
MERGE_RATIO = 1.122                 # about a sixth of an octave: peaks this close share one filter
MAX_AUTO_CUT_DB = 6.0
PEAK_Q = 2.0
SHELF_HZ = 200.0
MIN_SUBSONIC_HZ, SUBSONIC_RATIO = 18.0, 0.75
TOLERANCE = 1e-9
MIN_TARGET_M = 0.10                 # no recommended move goes closer to the front wall or a sidewall than this
MIN_VERTICAL_TARGET_M = 0.25        # floor and ceiling in a recommended layout: room for a real cabinet and its stand
TARGET_MARGIN = 0.001               # a recommended layout is this far from counting as coincident
SPREAD = (1.0, 1.2, 1.45, 1.75)     # steps away from the two null limits that a recommendation tries
LABELS = {'front_wall_m': 'front wall', 'sidewall_m': 'sidewall', 'floor_height_m': 'floor height',
          'ceiling_clearance_m': 'ceiling clearance'}

DEFAULTS = {'crossover_hz': 80.0, 'temp_c': 20.0, 'fb_hz': None, 'subsonic_hz': None, 'boundary_peak_db': 3.0,
            'gain_db': None, 'shelf_q': 0.7071, 'limiter_dbfs': -1.0, 'allow_sbir_null_boost': False,
            'allow_positive_eq': False}


def _room(front, side, floor, ceiling):
    return dict(zip(BOUNDARIES, (front, side, floor, ceiling)))


PRESETS = {
    'flush_front_wall_025m_clean': {
        'description': 'woofer 0.25 m from the front wall, sidewall and floor far enough to clear the band',
        **_room(0.25, 1.10, 1.35, 1.80)},
    'midbass_hole_080m_concrete_wall_advisory': {
        'description': 'woofer 0.80 m from a concrete front wall: a midbass hole near 107 Hz',
        **_room(0.80, 1.30, 1.70, 2.20)},
    'coincident_corner_equal_distances_warning': {
        'description': 'nearly equal distances to front wall, sidewall and floor in a corner',
        **_room(0.90, 0.92, 0.95, 1.90)},
    'freestanding_bay_160m_crossover_cleared': {
        'description': 'speaker out in the bay, first nulls below the 80 Hz crossover',
        **_room(1.60, 1.15, 1.35, 2.10)},
    'unsafe_boost_sbir_null': {
        'description': 'UNSAFE, refused: asks to boost the quarter-wave null',
        **_room(0.80, 1.30, 1.70, 2.20), 'allow_sbir_null_boost': True},
    'unsafe_positive_boundary_eq': {
        'description': 'UNSAFE, refused: asks for positive boundary EQ',
        **_room(0.80, 1.30, 1.70, 2.20), 'allow_positive_eq': True, 'gain_db': 6.0},
    'unsafe_limiter_bypass': {
        'description': 'UNSAFE, refused: limiter at 0 dBFS',
        **_room(0.25, 1.10, 1.35, 1.80), 'limiter_dbfs': 0.0},
}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))

ASSUMPTIONS = (
    'Each boundary is taken as a flat, rigid mirror at normal incidence, with a path difference of twice the distance. '
    'Real angles, clutter, doors and the listening position move and soften the notches.',
    'Distances are from the acoustic center of the woofer, not from the back of the cabinet.',
    'The size of the half-wave peak is a stated estimate (boundary_peak_db) and not a measurement.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated distances. Measure before and after, '
               'and check any snippet before you load it. EQ cannot fill an SBIR null.')


class SbirBoundaryEngineError(ValueError):
    """A refusal with a stable ``code``: ``invalid_argument``, ``missing_field`` or ``unsafe_request``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SbirBoundaryEngineError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, label=None, code='invalid_argument'):
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise SbirBoundaryEngineError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip(), code)
    return float(value) + 0.0               # no -0.0


def _gain(value, label='gain_db'):
    return _number(value, 'gain_db', label, 'unsafe_request')


def _limiter(value):
    return _number(value, 'limiter_dbfs', code='unsafe_request')


def _refuse_boosts(allow_sbir_null_boost, allow_positive_eq):
    for name, value, reason in (
            ('allow_sbir_null_boost', allow_sbir_null_boost,
             'an SBIR quarter-wave null cannot be equalized; boosting it only wastes headroom and drives the cone'),
            ('allow_positive_eq', allow_positive_eq, 'boundary trim only cuts')):
        if type(value) is not bool:
            raise SbirBoundaryEngineError(f'{name}: must be true or false')
        if value:
            raise SbirBoundaryEngineError(f'{name}: refused, {reason}', 'unsafe_request')


def _floor1(value):
    """Down to 0.1: a rounded level is never louder than the exact one."""
    return math.floor(round(value * 10, 6)) / 10 + 0.0


# ---- acoustics -----------------------------------------------------------------------------------
def speed_of_sound(temp_c=20.0):
    """c = 331.3 + 0.606 * T in m/s."""
    return 331.3 + 0.606 * _number(temp_c, 'temp_c')


def quarter_wave_null_hz(distance_m, temp_c=20.0, order=1):
    """(2 * order - 1) * c / (4 d): order 1 is the first quarter-wave null, order 2 the third quarter wave."""
    if type(order) is not int or order not in (1, 2):
        raise SbirBoundaryEngineError('order: must be 1 or 2')
    return (2 * order - 1) * speed_of_sound(temp_c) / (4 * _number(distance_m, 'front_wall_m', 'distance_m'))


def half_wave_peak_hz(distance_m, temp_c=20.0):
    """c / (2 d), the first reinforcement."""
    return speed_of_sound(temp_c) / (2 * _number(distance_m, 'front_wall_m', 'distance_m'))


def _in_band(freq, crossover_hz):
    return crossover_hz - TOLERANCE <= freq <= HAZARD_TOP_HZ + TOLERANCE


def placement_targets(crossover_hz=80.0, temp_c=20.0):
    """(flush_max_m, far_min_m): the largest whole cm whose null is above 250 Hz, and the smallest below the crossover."""
    crossover = _number(crossover_hz, 'crossover_hz')
    speed = speed_of_sound(temp_c)
    flush = math.floor(speed / (4 * HAZARD_TOP_HZ) * 100)
    while speed / (4 * flush / 100) <= HAZARD_TOP_HZ + TOLERANCE:
        flush -= 1
    far = math.ceil(speed / (4 * crossover) * 100)
    while speed / (4 * far / 100) >= crossover - TOLERANCE:
        far += 1
    return flush / 100, far / 100


def _ratio(first, second):
    return max(first, second) / min(first, second)


def coincident_pairs(distances):
    """Pairs of boundary names, in the order of ``BOUNDARIES``, whose distances are within 15 % of each other."""
    if not isinstance(distances, abc.Mapping):
        raise SbirBoundaryEngineError('distances: must map each boundary name to a distance')
    for name in BOUNDARIES:
        if name not in distances:
            raise SbirBoundaryEngineError(f'{name}: is required', 'missing_field')
    values = {name: _number(distances[name], name) for name in BOUNDARIES}
    return tuple((first, second) for index, first in enumerate(BOUNDARIES) for second in BOUNDARIES[index + 1:]
                 if _ratio(values[first], values[second]) <= COINCIDENT_RATIO + TOLERANCE)


def verified_layout(distances, crossover_hz=80.0, temp_c=20.0, boundary=None, option=None):
    """A layout with no hazard and no coincidence, as the four distances, or None if none of those tried passes.

    Front wall and sidewall move freely; the floor height moves in whole cm and the ceiling clearance takes the rest of
    the room height, both at least ``MIN_VERTICAL_TARGET_M``, also where the speaker is closer now. A layout with the
    25 % stagger comes first, then the fewest and the smallest moves. ``boundary`` with ``option`` 'close' or 'far' asks
    for that one boundary on that side of the hazard band.
    """
    coincident_pairs(distances)             # the four distances are checked
    flush, far = placement_targets(crossover_hz, temp_c)
    speed = speed_of_sound(temp_c)
    front, side, floor, ceiling = (float(distances[name]) for name in BOUNDARIES)
    height = floor + ceiling

    def fits(name, value):
        low, high, _ = LIMITS[name]
        if not low <= value <= high or _in_band(speed / (4 * value), crossover_hz):
            return False
        if name != boundary:
            return True
        return value <= flush + TOLERANCE if option == 'close' else value >= far - TOLERANCE

    def apart(first, second):
        return _ratio(first, second) > COINCIDENT_RATIO + TARGET_MARGIN

    def staggered(first, second):
        return _ratio(first, second) >= STAGGER_RATIO - TOLERANCE

    spots = [math.floor(flush / step * 100) / 100 for step in SPREAD]
    spots += [math.ceil(round(far * step * 100, 6)) / 100 for step in SPREAD]
    spots = [spot for spot in spots if spot >= MIN_TARGET_M]
    floors = [(floor, ceiling)]
    lowest = round(MIN_VERTICAL_TARGET_M * 100)
    for centimetres in range(lowest, math.floor(round(height * 100, 6)) - lowest + 1):
        floors.append((centimetres / 100, round(height - centimetres / 100, 4)))
    floors = sorted((pair for pair in floors if min(pair) >= MIN_VERTICAL_TARGET_M and fits('floor_height_m', pair[0])
                     and fits('ceiling_clearance_m', pair[1]) and apart(*pair)),
                    key=lambda pair: (pair[0] != floor, abs(pair[0] - floor)))
    best = None
    for new_front in (value for value in (front, *spots) if fits('front_wall_m', value)):
        for new_side in (value for value in (side, *spots) if fits('sidewall_m', value)):
            if not apart(new_front, new_side):
                continue
            seen = False
            for new_floor, new_ceiling in floors:
                if not all(apart(one, two) for one in (new_front, new_side) for two in (new_floor, new_ceiling)):
                    continue
                stagger = all(staggered(one, two) for one, two in
                              ((new_front, new_side), (new_front, new_floor), (new_side, new_floor)))
                if seen and not stagger:
                    continue
                seen = True
                moves = (new_front != front) + (new_side != side) + (new_floor != floor)
                shift = abs(new_front - front) + abs(new_side - side) + abs(new_floor - floor)
                key = (not stagger, moves, shift)
                if best is None or key < best[0]:
                    best = key, dict(zip(BOUNDARIES, (new_front, new_side, new_floor, new_ceiling)))
                if stagger or not staggered(new_front, new_side):
                    break
    return None if best is None else best[1]


def _staggered(distances):
    return all(_ratio(distances[first], distances[second]) >= STAGGER_RATIO - TOLERANCE
               for index, first in enumerate(STAGGERED) for second in STAGGERED[index + 1:])


def _moves(distances, target):
    """The moves from one layout to another, as words."""
    moved = [f'{LABELS[name]} to {target[name]:g} m' for name in STAGGERED if target[name] != distances[name]]
    if not moved:
        return 'move nothing'
    text = 'move ' + ', '.join(moved)
    if target['floor_height_m'] != distances['floor_height_m']:
        text += f" (ceiling clearance becomes {target['ceiling_clearance_m']:g} m)"
    return text


# ---- cut-only chain ------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class TrimFilter:
    """One cut: a ``Peaking`` or ``Lowshelf`` biquad with a gain of 0 dB or less; a shelf has a Q of 0.7071 or less."""

    kind: str
    freq_hz: float
    gain_db: float
    q: float

    def __post_init__(self):
        if type(self.kind) is not str or self.kind not in ('Peaking', 'Lowshelf'):
            raise SbirBoundaryEngineError('kind: must be Peaking or Lowshelf', 'unsafe_request')
        object.__setattr__(self, 'freq_hz', _number(self.freq_hz, 'freq_hz'))
        object.__setattr__(self, 'gain_db', _gain(self.gain_db))
        limit, label = ('shelf_q', 'shelf_q') if self.kind == 'Lowshelf' else ('peaking_q', 'q')
        object.__setattr__(self, 'q', _number(self.q, limit, label, 'unsafe_request'))


def subsonic_corner_hz(fb_hz=None, subsonic_hz=None):
    """The high-pass corner, or None. A ported box (``fb_hz``) always gets one of max(18, 0.75 * fb) Hz or more."""
    floor = MIN_SUBSONIC_HZ
    if fb_hz is not None:
        floor = max(floor, SUBSONIC_RATIO * _number(fb_hz, 'fb_hz'))
    if subsonic_hz is None:
        return None if fb_hz is None else math.ceil(round(floor * 10, 6)) / 10
    corner = _number(subsonic_hz, 'subsonic_hz')
    if corner < floor - TOLERANCE:
        raise SbirBoundaryEngineError(f'subsonic_hz: must be at least {floor:.6g} Hz for this port tuning',
                                      'unsafe_request')
    return corner


def camilladsp_config(filters=(), limiter_dbfs=-1.0, fb_hz=None, subsonic_hz=None):
    """The CamillaDSP chain as a dict: the cuts, the subsonic high-pass if any, and the limiter last."""
    if not isinstance(filters, (list, tuple)) or not all(type(item) is TrimFilter for item in filters):
        raise SbirBoundaryEngineError('filters: must be a list of TrimFilter', 'unsafe_request')
    ceiling, corner = _floor1(_limiter(limiter_dbfs)), subsonic_corner_hz(fb_hz, subsonic_hz)
    chain = {}
    for item in filters:
        item = dataclasses.replace(item)    # checked again, as a frozen value can still be forced
        if item.gain_db < 0:
            chain[f'sbir_trim_{len(chain) + 1}'] = {'type': 'Biquad', 'parameters': {
                'type': item.kind, 'freq': round(item.freq_hz, 1), 'gain': max(-12.0, _floor1(item.gain_db)),
                'q': item.q}}
    if corner is not None:
        chain['sbir_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': corner, 'order': 4}}
    chain['sbir_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
    return {'filters': chain, 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(chain)}]}


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    return repr(value) if type(value) is float else str(value)


def render_camilladsp_yaml(filters=(), limiter_dbfs=-1.0, fb_hz=None, subsonic_hz=None):
    """The chain of ``camilladsp_config`` as YAML text, with the same refusals."""
    config = camilladsp_config(filters, limiter_dbfs, fb_hz, subsonic_hz)
    lines = ['filters:']
    for name, item in config['filters'].items():
        lines += [f'  {name}:', f"    type: {item['type']}", '    parameters:']
        lines += [f'      {key}: {_scalar(value)}' for key, value in item['parameters'].items()]
    lines += ['pipeline:', '  - type: Filter', '    channels: [0]  # the outputs that play this speaker',
              f"    names: [{', '.join(config['pipeline'][0]['names'])}]"]
    return '\n'.join(lines) + '\n'


def _cut_db(filters):
    """The deepest attenuation of all filters together, in dB, as written to YAML (analog prototypes of the biquads)."""
    shapes = [(item.kind, round(item.freq_hz, 1), 10 ** (max(-12.0, _floor1(item.gain_db)) / 40), item.q)
              for item in filters]
    deepest = 0.0
    for freq in [10 ** (step / 200) for step in range(861)] + [shape[1] for shape in shapes]:
        total = 0.0
        for kind, center, amp, q in shapes:
            x = freq / center
            if kind == 'Peaking':
                response = complex(1 - x * x, x * amp / q) / complex(1 - x * x, x / (amp * q))
            else:
                damping = x * math.sqrt(amp) / q
                response = amp * complex(amp - x * x, damping) / complex(1 - amp * x * x, damping)
            total -= 20 * math.log10(abs(response))
        deepest = max(deepest, total)
    return deepest


def total_cut_db(filters):
    """The deepest combined attenuation of the cuts in dB, without the high-pass and the limiter."""
    if not isinstance(filters, (list, tuple)) or not all(type(item) is TrimFilter for item in filters):
        raise SbirBoundaryEngineError('filters: must be a list of TrimFilter', 'unsafe_request')
    return math.ceil(round(_cut_db(filters) * 100, 6)) / 100


def _toward_zero(filters, scale=1.0):
    """The cuts scaled and rounded to 0.1 dB, never deeper; a cut of nothing is left out.

    With a scale below 1 every cut loses at least 0.1 dB, however close to 1 the scale is, so scaling again and again
    leaves no filter after a bounded number of passes (60 for a cut of 6 dB).
    """
    kept = []
    for item in filters:
        tenths = math.floor(round(-item.gain_db * scale * 10, 6))
        if scale < 1:
            tenths = min(tenths, math.floor(round(-item.gain_db * 10, 6)) - 1)
        if tenths > 0:
            kept.append(dataclasses.replace(item, gain_db=-tenths / 10))
    return kept


def _trim_filters(distances, temp_c, crossover_hz, hazard_nulls, peak_db, gain_db, shelf_q):
    """Cuts at the half-wave peaks, and a low shelf for a speaker close to the front wall in a room without hazards."""
    if peak_db <= 0 or gain_db == 0:
        return ()
    groups = []
    for freq in sorted(half_wave_peak_hz(distances[name], temp_c) for name in BOUNDARIES):
        if not crossover_hz <= freq <= PEAK_TOP_HZ or any(_ratio(freq, null) < NULL_GUARD_RATIO
                                                          for null in hazard_nulls):
            continue
        if groups and freq / groups[-1][0] <= MERGE_RATIO:
            groups[-1].append(freq)
        else:
            groups.append([freq])
    filters = [TrimFilter('Peaking', math.prod(group) ** (1 / len(group)),
                          -min(MAX_AUTO_CUT_DB, peak_db * len(group)) if gain_db is None else gain_db, PEAK_Q)
               for group in groups]
    if not hazard_nulls and quarter_wave_null_hz(distances['front_wall_m'], temp_c) > HAZARD_TOP_HZ:
        cut = -min(MAX_AUTO_CUT_DB, peak_db) if gain_db is None else gain_db
        filters.insert(0, TrimFilter('Lowshelf', SHELF_HZ, cut, shelf_q))
    if gain_db is None:                     # the automatic cuts overlap, so their sum is bounded too
        filters = _toward_zero(filters)
        while (deepest := _cut_db(filters)) > MAX_AUTO_CUT_DB + TOLERANCE:
            filters = _toward_zero(filters, MAX_AUTO_CUT_DB / deepest)     # below 1, so every cut gets smaller
    return tuple(filters)


# ---- report --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Boundary:
    """The frequencies of one boundary."""

    name: str
    distance_m: float
    first_null_hz: float
    third_null_hz: float
    half_wave_peak_hz: float
    hazard: bool
    third_null_in_band: bool


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement; ``severity`` is PASS, INFO or WARN."""

    code: str
    severity: str
    message: str
    boundaries: tuple = ()
    recommendations: tuple = ()
    targets: tuple = ()                     # the verified layouts that the recommendations describe


@dataclasses.dataclass(frozen=True)
class SbirReport:
    """The judged placement. ``filters`` are cuts only."""

    preset: Optional[str]
    inputs: dict
    speed_of_sound_mps: float
    flush_max_m: float
    far_min_m: float
    boundaries: tuple
    findings: tuple
    filters: tuple
    total_cut_db: float
    camilladsp_yaml: str

    @property
    def status(self):
        """WARN if any finding warns, else PASS."""
        return 'WARN' if any(item.severity == 'WARN' for item in self.findings) else 'PASS'

    def codes(self):
        """The codes of all warnings."""
        return {item.code for item in self.findings if item.severity == 'WARN'}

    def recommendations(self):
        """What to do, nothing twice."""
        return tuple(dict.fromkeys(text for item in self.findings for text in item.recommendations))

    def to_dict(self):
        """The report as plain JSON."""
        values = dataclasses.asdict(self)
        findings = [{**item, 'boundaries': list(item['boundaries']), 'targets': list(item['targets']),
                     'recommendations': list(item['recommendations'])} for item in values.pop('findings')]
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
                'ok': True, 'status': self.status, **values, 'boundaries': list(values['boundaries']),
                'filters': list(values['filters']), 'findings': findings,
                'recommendations': list(self.recommendations()), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


def _hazard_advice(item, distances, options, label, flush, far):
    """The close and the far way out of one hazard, each as a verified layout or as a statement that there is none."""
    texts, targets = [], []
    height = distances['floor_height_m'] + distances['ceiling_clearance_m']
    vertical = item.name not in ('front_wall_m', 'sidewall_m')
    for option, limit in (('close', f'at most {flush:.2f} m'), ('far', f'at least {far:.2f} m')):
        target = options[item.name, option]
        start = f'{LABELS[item.name].capitalize()} {option} ({limit})'
        if target is None:
            reason = (f' with floor height plus ceiling clearance fixed at {height:g} m and at least '
                      f'{MIN_VERTICAL_TARGET_M:g} m to both') if vertical else ''
            texts.append(f'{start}: no verified target exists{reason}.')
            continue
        note = '' if _staggered(target) else ' The 25 % stagger is not met there.'
        texts.append(f'{label}{start}: {_moves(distances, target)}.{note}')
        targets.append(target)
    if item.name == 'front_wall_m':
        texts.append('Close to the front wall, 4-inch (100 mm) mineral wool behind the speaker and the directivity of '
                     'the baffle help above 250 Hz.')
    elif item.name == 'sidewall_m':
        texts.append('Close to the sidewall, 4-inch (100 mm) mineral wool on it helps above 250 Hz.')
    return (*texts, 'Never boost this null with EQ.'), tuple(targets)


def _findings(boundaries, distances, crossover, temp, flush, far):
    findings = []
    pairs = coincident_pairs(distances)
    close = tuple((first, second) for index, first in enumerate(STAGGERED) for second in STAGGERED[index + 1:]
                  if _ratio(distances[first], distances[second]) < STAGGER_RATIO - TOLERANCE)
    options = {(item.name, option): verified_layout(distances, crossover, temp, item.name, option)
               for item in boundaries if item.hazard for option in ('close', 'far')}
    best = verified_layout(distances, crossover, temp) if pairs or close else None
    # Every layout is complete on its own, so more than one in a report is a choice and not a list of steps.
    named = [*options.values(), best if best and (pairs or _staggered(best)) else None]
    several = len({tuple(target.values()) for target in named if target}) > 1
    label = 'Choose one layout - ' if several else ''
    for item in boundaries:
        if item.hazard:
            findings.append(Finding(
                'MIDBASS_SBIR_NULL_HAZARD', 'WARN',
                f'{item.name} of {item.distance_m:g} m cancels near {item.first_null_hz:.1f} Hz. EQ cannot fill it.',
                (item.name,), *_hazard_advice(item, distances, options, label, flush, far)))
    room = 'Room width and depth are not known: check that it fits.'
    if best is None:
        advice, targets = ('No verified target exists for this room height: no layout tried is free of hazards and '
                           f'coincidences with at least {MIN_VERTICAL_TARGET_M:g} m to floor and ceiling.',), ()
    else:
        advice, targets = (f'{label}Verified layout: {_moves(distances, best)}. {room}',), (best,)
    for first, second in pairs:
        findings.append(Finding(
            'COINCIDENT_BOUNDARY_DEEP_NULL', 'WARN',
            f'{first} ({distances[first]:g} m) and {second} ({distances[second]:g} m) are within 15 %: their reflections '
            'arrive together, which can deepen or widen the cancellation.', (first, second), advice, targets))
    if close:
        if best is None or not _staggered(best):
            advice, targets = ('No verified target exists that also staggers front wall, sidewall and floor height by '
                               '25 %.',), ()
        findings.append(Finding('STAGGER_BOUNDARIES', 'INFO', 'Some of front wall, sidewall and floor are less than '
                                '25 % apart.', tuple(dict.fromkeys(name for pair in close for name in pair)),
                                advice, targets))
    for item in boundaries:
        if item.third_null_in_band:
            findings.append(Finding(
                'THIRD_QUARTER_NULL_IN_BAND', 'INFO',
                f'{item.name} also has a third quarter-wave null near {item.third_null_hz:.1f} Hz, inside the band. It '
                'is not counted as a hazard, but it is not gone.', (item.name,)))
    if not pairs and not any(item.hazard for item in boundaries):
        findings.insert(0, Finding('FIRST_NULLS_CLEARED', 'PASS', f'No first quarter-wave null lies from {crossover:g} '
                                   f'to {HAZARD_TOP_HZ:g} Hz and no two distances coincide.'))
    return tuple(findings)


def evaluate_sbir(preset=None, **values):
    """Judge one speaker position and return a SbirReport.

    The keywords are the four boundary distances and those of ``DEFAULTS``; they replace those of the ``preset``, except
    for the unsafe presets, whose values always win. None stands for a value that is not given.
    Raises SbirBoundaryEngineError for invalid or unsafe values.
    """
    for name in values:
        if name not in BOUNDARIES and name not in DEFAULTS:
            raise SbirBoundaryEngineError(f'{name}: is not a known argument')
    stated = {name: value for name, value in values.items() if value is not None}
    base = {}
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise SbirBoundaryEngineError(f"preset: must be one of {', '.join(PRESETS)}")
        base = {name: value for name, value in PRESETS[preset].items() if name != 'description'}
    merged = {**DEFAULTS, **base, **stated, **(base if preset in UNSAFE_PRESETS else {})}

    _refuse_boosts(merged['allow_sbir_null_boost'], merged['allow_positive_eq'])
    if merged['gain_db'] is not None:
        merged['gain_db'] = _gain(merged['gain_db'])
    merged['limiter_dbfs'] = _limiter(merged['limiter_dbfs'])
    merged['shelf_q'] = _number(merged['shelf_q'], 'shelf_q', code='unsafe_request')
    for name in BOUNDARIES:
        if name not in merged:
            raise SbirBoundaryEngineError(f'{name}: is required without a preset', 'missing_field')
    for name in (*BOUNDARIES, 'crossover_hz', 'temp_c', 'boundary_peak_db'):
        merged[name] = _number(merged[name], name)
    crossover, temp = merged['crossover_hz'], merged['temp_c']
    corner = subsonic_corner_hz(merged['fb_hz'], merged['subsonic_hz'])
    if corner is not None and corner >= crossover:
        label = 'subsonic_hz' if merged['subsonic_hz'] is not None else f'fb_hz: its {corner:g} Hz high-pass'
        raise SbirBoundaryEngineError(f'{label}: must be below crossover_hz, or nothing is left to play')

    distances = {name: merged[name] for name in BOUNDARIES}
    boundaries = []
    for name, distance in distances.items():
        first, third = (quarter_wave_null_hz(distance, temp, order) for order in (1, 2))
        boundaries.append(Boundary(name, distance, first, third, half_wave_peak_hz(distance, temp),
                                   _in_band(first, crossover), _in_band(third, crossover)))
    flush, far = placement_targets(crossover, temp)
    hazards = [item.first_null_hz for item in boundaries if item.hazard]
    filters = _trim_filters(distances, temp, crossover, hazards, merged['boundary_peak_db'], merged['gain_db'],
                            merged['shelf_q'])
    total = total_cut_db(filters)
    text = render_camilladsp_yaml(filters, merged['limiter_dbfs'], merged['fb_hz'], merged['subsonic_hz'])
    return SbirReport(preset, merged, speed_of_sound(temp), flush, far, tuple(boundaries),
                      _findings(boundaries, distances, crossover, temp, flush, far), filters, total, text)


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    lines = [f'SBIR boundary report: {report.status}' + (f' ({report.preset})' if report.preset else ''),
             f"  Crossover {report.inputs['crossover_hz']:g} Hz, {report.inputs['temp_c']:g} C, c "
             f'{report.speed_of_sound_mps:.1f} m/s',
             '  boundary              distance   null c/4d   null 3c/4d   peak c/2d']
    lines += [f'  {item.name:<20} {item.distance_m:>6.2f} m {item.first_null_hz:>8.1f} Hz {item.third_null_hz:>9.1f} Hz '
              f'{item.half_wave_peak_hz:>8.1f} Hz' + ('  HAZARD' if item.hazard else '') for item in report.boundaries]
    lines += [f'  Null limits, one boundary alone: at most {report.flush_max_m:.2f} m, or at least '
              f'{report.far_min_m:.2f} m',
              f'  Combined trim: at most {report.total_cut_db:.2f} dB of cut',
              'Findings:', *(f'  [{item.severity}] {item.code}: {item.message}' for item in report.findings)]
    if report.recommendations():
        lines += ['Recommendations:', *(f'  - {text}' for text in report.recommendations())]
    lines += ['Assumptions:', *(f'  - {text}' for text in ASSUMPTIONS),
              'CamillaDSP snippet (cut-only, not applied):',
              *('  ' + line for line in report.camilladsp_yaml.splitlines()), SAFETY_NOTE]
    return '\n'.join(lines)


def _write(text, stream):
    """Print a text. A reader that left early, like head, is no error and the verdict still counts."""
    if stream is None:
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _emit(text):
    _write(text, sys.stdout)


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(f"error: {' '.join(message.split())}", sys.stderr)
        self.exit(2)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.sbir_boundary_engine', allow_abbrev=False,
                     description='Speaker-boundary (SBIR) placement and cut-only peak trim. Read-only.',
                     epilog='Exit status: 0 report (also with warnings), 2 refused or invalid. With --all-presets: 0 if '
                            'every safe preset is judged and every unsafe one refused, else 1.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    which.add_argument('--all-presets', action='store_true', help='judge every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    for name in (*BOUNDARIES, 'crossover_hz', 'temp_c', 'fb_hz', 'subsonic_hz', 'boundary_peak_db', 'gain_db',
                 'shelf_q', 'limiter_dbfs'):
        low, high, unit = LIMITS[name]
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N',
                            help=f'{low:g} to {high:g} {unit}'.rstrip())
    parser.add_argument('--allow-sbir-null-boost', action='store_true', default=None, help='always refused')
    parser.add_argument('--allow-positive-eq', action='store_true', default=None, help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP snippet')
    return parser


def _run_all(options, as_json):
    results, sound = [], True
    for name in PRESETS:
        try:
            report = evaluate_sbir(name, **options)
        except SbirBoundaryEngineError as error:
            # A safe preset is only refused by a bad option, which is a refusal of the whole run.
            if name not in UNSAFE_PRESETS:
                raise
            results.append({'preset': name, 'ok': False, 'status': 'REFUSED', 'error': error_payload(error)})
            continue
        sound = sound and name not in UNSAFE_PRESETS
        results.append(report.to_dict())
    if as_json:
        _emit(_json({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                     'live_sound_changed': False, 'ok': sound, 'reports': results}))
    else:
        _emit('\n'.join(f"{item['status']:<8} {item['preset']}" for item in results))
    return 0 if sound else 1


def main(argv=None):
    """Judge the given values and print the report. 0 is a report, 2 refused or invalid."""
    parser = _parser()
    options = vars(parser.parse_args(argv))
    as_json, as_yaml, listing, every, preset = (
        options.pop(name) for name in ('json', 'emit_yaml', 'list_presets', 'all_presets', 'preset'))
    if as_yaml and (listing or every):
        parser.error('--emit-yaml needs one report')
    options = {name: value for name, value in options.items() if value is not None}
    try:
        if listing:
            if options:
                parser.error('--list-presets takes no values')
            _emit(_json(list_presets()) if as_json else '\n'.join(
                f"{name:<44} {values['description']}" for name, values in PRESETS.items()))
            return 0
        if every:
            return _run_all(options, as_json)
        report = evaluate_sbir(preset, **options)
    except SbirBoundaryEngineError as error:
        if as_json:
            _emit(_json(error_payload(error)))
        _write(f'error: {error.message}', sys.stderr)
        return 2
    if as_yaml:
        _emit(report.camilladsp_yaml.rstrip('\n'))
    else:
        _emit(_json(report.to_dict()) if as_json else _report_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
