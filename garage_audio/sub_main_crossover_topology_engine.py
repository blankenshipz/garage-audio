"""Electro-acoustic subwoofer-to-main crossover topology engine (stdlib only).

A crossover slope that you hear is the electronic filter times the natural roll-off of the driver in its box. This
engine calculates both as complex transfer functions, adds the two branches, and searches the crossover frequency, the
filter families, the polarity and the alignment delay for the smallest ripple and phase error.

The filters are analog prototypes at s = jw. Below 300 Hz they equal the digital ones at 48 kHz for all practical
purposes. ``analyze(...)`` gives the report, ``dsp_config(...)`` a cut-only CamillaDSP configuration for a 2.1 layout,
checked by ``dsp_linter`` before it is returned. Both take a ``preset`` and keyword values that replace its values.

Every invalid or unsafe value raises ``CrossoverTopologyError``, a ``ValueError``. Nothing is clamped.

The model has no room and no distances: both branches are taken to arrive at the same time. Nothing here opens a file,
a device or a network connection, plays or applies anything.
"""
from __future__ import annotations

import argparse
import cmath
import dataclasses
import json
import math
import os
import sys

from garage_audio import dsp_linter

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.sub_main_crossover_topology_engine'

# Electronic families: (Butterworth order, times cascaded). Linkwitz-Riley N is Butterworth N/2 twice.
FAMILIES = {'LR2': (1, 2), 'LR4': (2, 2), 'LR8': (4, 2), 'BW2': (2, 1), 'BW3': (3, 1), 'BW4': (4, 1)}
ALIGNMENTS = ('sealed', 'ported')
BRANCHES = ('main', 'sub')
POLARITIES = ('normal', 'inverted')
NAMED_Q = {'butterworth': math.sqrt(0.5), 'bessel': 1 / math.sqrt(3)}

# Hard bounds. A value outside is refused, never clamped.
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.7
DELAY_MS = (0.0, 20.0)
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
LIMITER_DBFS = (-12.0, -0.1)
FC_HZ = (50.0, 140.0)
FC_STEP_HZ = (1.0, 90.0)

# Plausible inputs.
MAIN_F3_HZ = (15.0, 200.0)
SUB_FB_HZ = (10.0, 80.0)
SUB_LPF_HZ = (100.0, 2000.0)
SEALED_Q = (0.3, 2.0)
EQ_HZ, EQ_Q, MIN_EQ_GAIN_DB, MAX_EQ = (10.0, 20000.0), (0.1, 20.0), -24.0, 16

# Search.
SUBSONIC_ORDER = 4
COARSE_POINTS, FINE_POINTS = 25, 97     # over two octaves, Fc/2 to 2 Fc; odd, so that Fc is the middle one
PHASE_WEIGHT_DB = 0.01                  # in the delay search one degree at Fc costs as much as this ripple
DELAY_WEIGHT_DB = 0.02                  # and one millisecond as much as this, against needless half-cycle delays
MONO_SUM_DB = -6.03                     # left plus right to the sub, at most 0 dB
SAMPLE_RATE_HZ = 48000

FIELDS = {
    'main_alignment': 'sealed', 'main_f3_hz': None, 'main_q': None, 'sub_alignment': 'sealed', 'sub_fb_hz': None,
    'sub_natural_lpf_hz': 250.0, 'fc_min_hz': 50.0, 'fc_max_hz': 140.0, 'fc_step_hz': 5.0,
    'main_hpf': None, 'sub_lpf': None, 'subsonic_hz': None, 'delay_ms': None, 'delay_branch': None, 'polarity': None,
    'limiter_dbfs': -1.0, 'eq': (), 'shelves': (),
}


def _at(fc, **values):
    return {'fc_min_hz': fc, 'fc_max_hz': fc, **values}


PRESETS = {
    'compact_sealed_mains_ported_sub_80hz': {
        'description': 'compact sealed mains, f3 70 Hz, with a ported sub tuned to 28 Hz, crossed at 80 Hz',
        'values': _at(80.0, main_f3_hz=70.0, sub_alignment='ported', sub_fb_hz=28.0)},
    'ported_bookshelf_high_f3_100hz_relief': {
        'description': 'ported bookshelf mains, f3 65 Hz, relieved of the bass by crossing at 100 Hz',
        'values': _at(100.0, main_alignment='ported', main_f3_hz=65.0, sub_alignment='ported', sub_fb_hz=30.0)},
    'floorstanding_mains_60hz_lr4': {
        'description': 'ported floorstanding mains, f3 28 Hz, sealed sub, classic LR4/LR4 at 60 Hz',
        'values': _at(60.0, main_alignment='ported', main_f3_hz=28.0, sub_fb_hz=22.0, main_hpf=('LR4',),
                      sub_lpf=('LR4',))},
    'asymmetric_bw2_sealed_main_to_lr4': {
        'description': 'sealed mains, f3 80 Hz: an electronic BW2 makes an acoustic LR4, with an LR4 on the sub',
        'values': _at(80.0, main_f3_hz=80.0, sub_fb_hz=25.0, main_hpf=('BW2',), sub_lpf=('LR4',))},
    'unsafe_subsonic_below_floor': {
        'description': 'refused: a 20 Hz subsonic filter on a sub tuned to 40 Hz, which needs 28 Hz',
        'values': _at(80.0, main_f3_hz=70.0, sub_alignment='ported', sub_fb_hz=40.0, subsonic_hz=20.0)},
    'unsafe_negative_delay': {
        'description': 'refused: an alignment delay of -3 ms',
        'values': _at(80.0, main_f3_hz=70.0, sub_fb_hz=30.0, delay_ms=-3.0, delay_branch='sub')},
}


class CrossoverTopologyError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low, high, unit='', code='out_of_range'):
    """A finite float from low to high; a bool, NaN, an infinity or a text is refused."""
    try:
        good = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        good = False
    if not good or not low <= value <= high:
        raise CrossoverTopologyError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip(),
                                     code if good else 'invalid_number')
    return float(value) + 0.0


def _choice(value, name, choices):
    if type(value) is not str or value not in choices:
        raise CrossoverTopologyError(f"{name}: must be one of {', '.join(choices)}", 'unknown_choice')
    return value


def _families(value, name):
    if value is None:
        return tuple(FAMILIES)
    items = [value] if type(value) is str else value
    if type(items) not in (list, tuple) or not items:
        raise CrossoverTopologyError(f"{name}: must be one or more of {', '.join(FAMILIES)}", 'unknown_choice')
    return tuple(dict.fromkeys(_choice(item, name, FAMILIES) for item in items))


def _sealed_q(value):
    if value is None:
        return NAMED_Q['butterworth']
    if type(value) is str:
        return NAMED_Q[_choice(value, 'main_q', NAMED_Q)]
    return _number(value, 'main_q', *SEALED_Q)


def _cuts(value, name, default_q, max_q):
    """Checked (freq, gain, q) filters. A boost is refused, and so is a shelf that is steep enough to overshoot."""
    if type(value) not in (list, tuple) or len(value) > MAX_EQ:
        raise CrossoverTopologyError(f'{name}: must be a list of at most {MAX_EQ} filters')
    result = []
    for item in value:
        if type(item) not in (list, tuple) or len(item) not in (2, 3):
            raise CrossoverTopologyError(f'{name}: each filter is frequency, gain and optionally Q')
        result.append((_number(item[0], f'{name}.freq_hz', *EQ_HZ, 'Hz'),
                       _number(item[1], f'{name}.gain_db', MIN_EQ_GAIN_DB, MAX_EQ_GAIN_DB, 'dB (cut only)',
                               'eq_boost_refused'),
                       _number(item[2], f'{name}.q', EQ_Q[0], max_q) if len(item) == 3 else default_q))
    return tuple(result)


def subsonic_floor_hz(sub_fb_hz):
    """The lowest subsonic high-pass allowed on a ported sub."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * sub_fb_hz)


@dataclasses.dataclass(frozen=True)
class Setup:
    main_alignment: str
    main_f3_hz: float
    main_q: float               # None for ported mains
    sub_alignment: str
    sub_fb_hz: float
    sub_natural_lpf_hz: float
    fc_min_hz: float
    fc_max_hz: float
    fc_step_hz: float
    main_hpf: tuple
    sub_lpf: tuple
    subsonic_hz: float          # None for a sealed sub
    delay_ms: float             # None: search
    delay_branch: str           # None: search
    polarity: str               # None: search
    limiter_dbfs: float
    eq: tuple                   # (freq, gain, q), on every output
    shelves: tuple


def make_setup(preset=None, **values):
    """The checked Setup of a preset and the given values; a value of None is not given."""
    for name in values:
        if name not in FIELDS:
            raise CrossoverTopologyError(f'{name}: is not a known argument', 'unknown_field')
    if preset is not None:
        _choice(preset, 'preset', PRESETS)
    data = {**FIELDS, **(PRESETS[preset]['values'] if preset else {}),
            **{name: value for name, value in values.items() if value is not None}}
    for name in ('main_f3_hz', 'sub_fb_hz'):
        if data[name] is None:
            raise CrossoverTopologyError(f'{name}: is needed without a preset', 'missing_field')

    main = _choice(data['main_alignment'], 'main_alignment', ALIGNMENTS)
    if main == 'ported' and data['main_q'] is not None:
        raise CrossoverTopologyError('main_q: only for sealed mains', 'conflict')
    sub = _choice(data['sub_alignment'], 'sub_alignment', ALIGNMENTS)
    tuning = _number(data['sub_fb_hz'], 'sub_fb_hz', *SUB_FB_HZ, 'Hz')
    fc_min = _number(data['fc_min_hz'], 'fc_min_hz', *FC_HZ, 'Hz')
    fc_max = _number(data['fc_max_hz'], 'fc_max_hz', *FC_HZ, 'Hz')
    if fc_max < fc_min:
        raise CrossoverTopologyError('fc_max_hz: must not be below fc_min_hz')

    subsonic = None
    if sub == 'ported':
        floor = subsonic_floor_hz(tuning)
        # The default is rounded up to 0.1 Hz, so that rounding cannot take it below the floor.
        subsonic = math.ceil(floor * 10 - 1e-9) / 10 if data['subsonic_hz'] is None else data['subsonic_hz']
        if type(subsonic) in (int, float) and subsonic < floor:
            raise CrossoverTopologyError(
                f'subsonic_hz: {subsonic:g} Hz is below the floor of {floor:g} Hz for a ported sub tuned to '
                f'{tuning:g} Hz, max(18, 0.7 Fb)', 'subsonic_below_floor')
        subsonic = _number(subsonic, 'subsonic_hz', floor, 200.0, 'Hz')
        if subsonic >= fc_min:
            raise CrossoverTopologyError(f'fc_min_hz: must be above the subsonic filter at {subsonic:g} Hz')
    elif data['subsonic_hz'] is not None:
        raise CrossoverTopologyError('subsonic_hz: only for a ported sub', 'conflict')

    delay, branch = data['delay_ms'], data['delay_branch']
    if delay is not None:
        delay = _number(delay, 'delay_ms', *DELAY_MS, 'ms', 'delay_out_of_range')
        branch = 'main' if branch is None else branch
    elif branch is not None:
        raise CrossoverTopologyError('delay_branch: needs delay_ms', 'missing_field')
    return Setup(
        main_alignment=main, main_f3_hz=_number(data['main_f3_hz'], 'main_f3_hz', *MAIN_F3_HZ, 'Hz'),
        main_q=_sealed_q(data['main_q']) if main == 'sealed' else None, sub_alignment=sub, sub_fb_hz=tuning,
        sub_natural_lpf_hz=_number(data['sub_natural_lpf_hz'], 'sub_natural_lpf_hz', *SUB_LPF_HZ, 'Hz'),
        fc_min_hz=fc_min, fc_max_hz=fc_max, fc_step_hz=_number(data['fc_step_hz'], 'fc_step_hz', *FC_STEP_HZ, 'Hz'),
        main_hpf=_families(data['main_hpf'], 'main_hpf'), sub_lpf=_families(data['sub_lpf'], 'sub_lpf'),
        subsonic_hz=subsonic, delay_ms=delay,
        delay_branch=None if branch is None else _choice(branch, 'delay_branch', BRANCHES),
        polarity=None if data['polarity'] is None else _choice(data['polarity'], 'polarity', POLARITIES),
        limiter_dbfs=_number(data['limiter_dbfs'], 'limiter_dbfs', *LIMITER_DBFS, 'dBFS', 'limiter_out_of_range'),
        eq=_cuts(data['eq'], 'eq', 1.0, EQ_Q[1]), shelves=_cuts(data['shelves'], 'shelves', MAX_SHELF_Q, MAX_SHELF_Q))


# ---- transfer functions --------------------------------------------------------------------------
def second_order(kind, corner_hz, q, freq_hz):
    """A second-order ``highpass`` or ``lowpass`` at a frequency."""
    s = 1j * freq_hz / corner_hz
    return (s * s if kind == 'highpass' else 1.0) / (s * s + s / q + 1)


def butterworth(order, kind, corner_hz, freq_hz):
    s = 1j * freq_hz / corner_hz
    value = (s if kind == 'highpass' else 1.0) / (s + 1) if order % 2 else 1.0 + 0j
    for index in range(order // 2):
        q = 1 / (2 * math.sin(math.pi * (2 * index + 1) / (2 * order)))
        value *= second_order(kind, corner_hz, q, freq_hz)
    return value


def electronic_response(family, kind, corner_hz, freq_hz):
    """The complex response of an electronic crossover filter."""
    order, times = FAMILIES[_choice(family, 'family', FAMILIES)]
    return butterworth(order, _choice(kind, 'kind', ('highpass', 'lowpass')), corner_hz, freq_hz) ** times


def sealed_corner_hz(f3_hz, q):
    """The resonance of a sealed box that is 3 dB down at f3; both are the same for a Q of 0.7071."""
    b = 1 / (q * q) - 2
    return f3_hz * math.sqrt((math.sqrt(b * b + 4) - b) / 2)


def main_acoustic(setup, freq_hz):
    if setup.main_alignment == 'ported':
        return butterworth(4, 'highpass', setup.main_f3_hz, freq_hz)
    return second_order('highpass', sealed_corner_hz(setup.main_f3_hz, setup.main_q), setup.main_q, freq_hz)


def sub_acoustic(setup, freq_hz):
    """The box and the natural second-order low-pass of the driver, without any electronic filter."""
    box = butterworth(4 if setup.sub_alignment == 'ported' else 2, 'highpass', setup.sub_fb_hz, freq_hz)
    return box * butterworth(2, 'lowpass', setup.sub_natural_lpf_hz, freq_hz)


def main_response(setup, fc_hz, family, freq_hz):
    """H_main: electronic high-pass times acoustic roll-off."""
    return electronic_response(family, 'highpass', fc_hz, freq_hz) * main_acoustic(setup, freq_hz)


def sub_response(setup, fc_hz, family, freq_hz):
    """H_sub: electronic low-pass, subsonic filter and acoustic response."""
    value = electronic_response(family, 'lowpass', fc_hz, freq_hz) * sub_acoustic(setup, freq_hz)
    if setup.subsonic_hz is not None:
        value *= butterworth(SUBSONIC_ORDER, 'highpass', setup.subsonic_hz, freq_hz)
    return value


def _db(value):
    return 20 * math.log10(max(abs(value), 1e-15))


def wrap_deg(degrees):
    """An angle from above -180 to 180 degrees."""
    return 180.0 - (180.0 - degrees) % 360.0


# ---- alignment -----------------------------------------------------------------------------------
def _grid(fc, points):
    return [fc * 2 ** (2 * index / (points - 1) - 1) for index in range(points)]


def _measure(main, sub, freqs, lag_ms, sign):
    """Ripple in dB, and phase of the main against the sub at Fc. A lag above 0 delays the sub, below 0 the main."""
    total = [abs(m + sign * s * cmath.exp(-2j * math.pi * f * lag_ms / 1000)) for m, s, f in zip(main, sub, freqs)]
    middle = len(freqs) // 2
    turned = main[middle] * (sign * sub[middle] * cmath.exp(-2j * math.pi * freqs[middle] * lag_ms / 1000)).conjugate()
    return _db(max(total)) - _db(min(total)), wrap_deg(math.degrees(cmath.phase(turned)))


class _Search:
    """What all topologies of one crossover frequency share."""

    def __init__(self, setup, fc):
        self.setup, self.fc = setup, fc
        self.coarse, self.fine = _grid(fc, COARSE_POINTS), _grid(fc, FINE_POINTS)
        self.lags = [index / 2 for index in range(-2 * int(DELAY_MS[1]), 2 * int(DELAY_MS[1]) + 1)]
        self.turns = [[cmath.exp(2j * math.pi * f * lag / 1000) for f in self.coarse] for lag in self.lags]
        self.cache = {}

    def _responses(self, function, family):
        key = function, family
        if key not in self.cache:
            fine = [function(self.setup, self.fc, family, f) for f in self.fine]
            self.cache[key] = fine[::(FINE_POINTS - 1) // (COARSE_POINTS - 1)], fine
        return self.cache[key]

    def _align(self, main, sub, signs):
        """The signed lag and the sign with the lowest cost, on the coarse grid and then to 0.01 ms."""
        power = [abs(m) ** 2 + abs(s) ** 2 for m, s in zip(main, sub)]
        cross = [2 * m * s.conjugate() for m, s in zip(main, sub)]
        middle, best = len(main) // 2, {}
        for lag, turn in zip(self.lags, self.turns):
            swing = [(c * t).real for c, t in zip(cross, turn)]
            angle = math.degrees(cmath.phase(cross[middle] * turn[middle]))
            for sign in signs:
                total = [p + sign * x for p, x in zip(power, swing)]
                ripple = 10 * math.log10(max(total) / max(min(total), 1e-30))
                error = abs(angle) if sign > 0 else 180 - abs(angle)
                cost = ripple + PHASE_WEIGHT_DB * error + DELAY_WEIGHT_DB * abs(lag)
                if sign not in best or cost < best[sign][0]:
                    best[sign] = cost, lag

        def cost_of(lag, sign):
            ripple, angle = _measure(main, sub, self.coarse, lag, sign)
            return ripple + PHASE_WEIGHT_DB * abs(angle) + DELAY_WEIGHT_DB * abs(lag)

        found = []
        for sign, (_, lag) in best.items():
            for step, reach in ((0.1, 5), (0.01, 10)):
                near = [round(lag + step * index, 2) for index in range(-reach, reach + 1)]
                lag = min((x for x in near if abs(x) <= DELAY_MS[1]), key=lambda x: (cost_of(x, sign), abs(x)))
            found.append((cost_of(lag, sign), abs(lag), lag, sign))
        return min(found, key=lambda item: item[:2])[2:]

    def evaluate(self, main_family, sub_family, *, aligned=True):
        """The record of one topology; not aligned is without delay and with normal polarity."""
        setup = self.setup
        main, main_fine = self._responses(main_response, main_family)
        sub, sub_fine = self._responses(sub_response, sub_family)
        if not aligned:
            lag, sign = 0.0, 1
        else:
            signs = (1, -1) if setup.polarity is None else (1 if setup.polarity == 'normal' else -1,)
            if setup.delay_ms is None:
                lag, sign = self._align(main, sub, signs)
            else:
                lag = setup.delay_ms if setup.delay_branch == 'sub' else -setup.delay_ms
                sign = min(signs, key=lambda item: _measure(main, sub, self.coarse, lag, item)[0])
        ripple, angle = _measure(main_fine, sub_fine, self.fine, lag, sign)
        middle = FINE_POINTS // 2
        return {'fc_hz': self.fc, 'main_hpf': main_family, 'sub_lpf': sub_family,
                'ripple_db': round(ripple, 3), 'phase_mismatch_deg': round(angle, 2) + 0.0,
                'polarity': 'normal' if sign > 0 else 'inverted', 'delay_ms': abs(lag),
                'delay_branch': 'none' if lag == 0 else 'sub' if lag > 0 else 'main',
                'main_level_at_fc_db': round(_db(main_fine[middle]), 2),
                'sub_level_at_fc_db': round(_db(sub_fine[middle]), 2)}


def _rank(record):
    return (record['ripple_db'], abs(record['phase_mismatch_deg']), record['delay_ms'], record['fc_hz'],
            record['main_hpf'], record['sub_lpf'])


def candidate_frequencies(setup):
    count = int((setup.fc_max_hz - setup.fc_min_hz) / setup.fc_step_hz + 1e-9) + 1
    return [round(setup.fc_min_hz + index * setup.fc_step_hz, 6) for index in range(count)]


def evaluate_topology(fc_hz, main_family, sub_family, preset=None, *, aligned=True, **values):
    """The record of a single topology, whatever the crossover range and families of the preset are."""
    setup = make_setup(preset, **values)
    fc = _number(fc_hz, 'fc_hz', *FC_HZ, 'Hz')
    if setup.subsonic_hz is not None and setup.subsonic_hz >= fc:
        raise CrossoverTopologyError(f'fc_hz: must be above the subsonic filter at {setup.subsonic_hz:g} Hz')
    return _Search(setup, fc).evaluate(_choice(main_family, 'main_hpf', FAMILIES),
                                       _choice(sub_family, 'sub_lpf', FAMILIES), aligned=aligned)


def _compare(search):
    """Symmetric LR4/LR4 against the pair of different families that fits best without help, at one frequency.

    Both are given twice: as is, which is without delay and with normal polarity, and aligned.
    """
    f3, fc = search.setup.main_f3_hz, search.fc
    pair = min((search.evaluate(main, sub, aligned=False) for main in FAMILIES for sub in FAMILIES if main != sub),
               key=_rank)
    records = {'symmetric_as_is': search.evaluate('LR4', 'LR4', aligned=False),
               'symmetric_aligned': search.evaluate('LR4', 'LR4'), 'asymmetric_as_is': pair,
               'asymmetric_aligned': search.evaluate(pair['main_hpf'], pair['sub_lpf'])}
    octaves = math.log2(fc / f3)
    result = {'fc_hz': fc, 'octaves_above_main_f3': round(octaves, 3), 'within_one_octave_of_f3': abs(octaves) <= 1,
              **records}
    for state in ('as_is', 'aligned'):
        old, new = records[f'symmetric_{state}'], records[f'asymmetric_{state}']
        result[f'improvement_{state}'] = {
            'ripple_db': round(old['ripple_db'] - new['ripple_db'], 3),
            'phase_deg': round(abs(old['phase_mismatch_deg']) - abs(new['phase_mismatch_deg']), 2)}
    return result


def _analyze(setup, preset):
    ranked, searches = [], {}
    for fc in candidate_frequencies(setup):
        searches[fc] = search = _Search(setup, fc)
        ranked += [search.evaluate(main, sub) for main in setup.main_hpf for sub in setup.sub_lpf]
    ranked.sort(key=_rank)
    best = ranked[0]
    notes = ['Distances are not in the model. For every metre that one branch is closer to you, delay it '
             '2.9 ms more.']
    if setup.eq or setup.shelves:
        notes.append('Your EQ is on every output, so it does not change the alignment; the ripple is without it.')
    if best['fc_hz'] < setup.main_f3_hz:
        notes.append('The crossover is below the f3 of the mains: expect a hole that no filter can fill.')
    inputs = dataclasses.asdict(setup)
    if setup.main_q is not None:
        inputs['main_q'] = round(setup.main_q, 4)
    floor = subsonic_floor_hz(setup.sub_fb_hz) if setup.sub_alignment == 'ported' else None
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'inputs': inputs,
            'candidates_evaluated': len(ranked), 'best': best, 'ranking': ranked[:10],
            'comparison': _compare(searches[best['fc_hz']]),
            'safety': {'subsonic_hz': setup.subsonic_hz,
                       'subsonic_floor_hz': None if floor is None else round(floor, 3),
                       'delay_limits_ms': list(DELAY_MS), 'max_eq_gain_db': MAX_EQ_GAIN_DB,
                       'max_shelf_q': MAX_SHELF_Q, 'limiter_dbfs': setup.limiter_dbfs,
                       'limiter_limits_dbfs': list(LIMITER_DBFS)},
            'notes': notes}


def analyze(preset=None, **values):
    """The ranked candidates, the best one and the comparison with a symmetric LR4, as plain data."""
    return _analyze(make_setup(preset, **values), preset)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def _combo(family, kind, freq):
    name = 'LinkwitzRiley' if family.startswith('LR') else 'Butterworth'
    return {'type': 'BiquadCombo', 'parameters': {'type': f'{name}{kind}', 'freq': freq, 'order': int(family[2:])}}


def check_bounds(config, port_tuning_hz=None, sub_channel=2):
    """Refuse a finished configuration that breaks a hard bound, however it was made."""
    def refuse(message):
        raise CrossoverTopologyError(f'Refused: {message}', 'unsafe_config')

    try:
        filters = config['filters']
        for name, item in filters.items():
            values = item['parameters']
            if not values.get('gain', 0.0) <= MAX_EQ_GAIN_DB:
                refuse(f'filter {name}: a gain above 0 dB')
            if 'shelf' in str(values.get('type')) and not values['q'] <= MAX_SHELF_Q:
                refuse(f'filter {name}: a shelf Q above {MAX_SHELF_Q}')
            if item['type'] == 'Delay' and not (values['unit'] == 'ms'
                                                and DELAY_MS[0] <= values['delay'] <= DELAY_MS[1]):
                refuse(f'filter {name}: a delay outside 0 to 20 ms')
            if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
                refuse(f'filter {name}: a limiter outside -12 to -0.1 dBFS')
        chains = {channel: [filters[name] for name in step['names']]
                  for step in config['pipeline'] if step['type'] == 'Filter' for channel in step['channels']}
        for channel in range(config['devices']['playback']['channels']):
            if not chains.get(channel) or chains[channel][-1]['type'] != 'Limiter':
                refuse(f'output {channel}: a limiter must be the last filter')
        if port_tuning_hz is not None:
            corners = [item['parameters']['freq'] for item in chains[sub_channel]
                       if str(item['parameters'].get('type')).endswith('Highpass')]
            if not max(corners, default=0.0) >= subsonic_floor_hz(port_tuning_hz):
                refuse(f'output {sub_channel}: a ported sub needs a high-pass of max(18, 0.7 Fb) Hz or more')
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise CrossoverTopologyError('Refused: the configuration is not complete', 'unsafe_config') from error


def _scalar(value):
    return ('true' if value else 'false') if type(value) is bool else json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """YAML of the dicts, lists, texts, numbers and bools of a CamillaDSP configuration. Texts are quoted."""
    pad, lines = '  ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (dict, list):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 1)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            if type(item) is dict:
                inner = to_yaml(item, indent + 1).split('\n')
                lines += [f'{pad}- {inner[0].lstrip()}', *inner[1:]]
            else:
                lines.append(f'{pad}- {_scalar(item)}')
    return '\n'.join(lines)


def dsp_config(preset=None, **values):
    """{'config', 'yaml', 'report', 'lint', 'lint_options'} of the best topology, or CrossoverTopologyError.

    The outputs are left, right and sub.
    """
    setup = make_setup(preset, **values)
    report = _analyze(setup, preset)
    best = report['best']
    filters = {'mains_highpass': _combo(best['main_hpf'], 'Highpass', best['fc_hz']),
               'sub_lowpass': _combo(best['sub_lpf'], 'Lowpass', best['fc_hz'])}
    mains, sub = ['mains_highpass'], ['sub_lowpass']
    if setup.subsonic_hz is not None:
        filters['sub_subsonic'] = _combo(f'BW{SUBSONIC_ORDER}', 'Highpass', setup.subsonic_hz)
        sub.insert(0, 'sub_subsonic')
    if best['polarity'] == 'inverted':
        filters['sub_polarity'] = {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': True}}
        sub.append('sub_polarity')
    if best['delay_ms']:
        name = f"{best['delay_branch']}_delay"
        filters[name] = {'type': 'Delay', 'parameters': {'delay': best['delay_ms'], 'unit': 'ms'}}
        (sub if best['delay_branch'] == 'sub' else mains).append(name)
    for prefix, kind, items in (('eq', 'Peaking', setup.eq), ('shelf', 'Lowshelf', setup.shelves)):
        for number, (freq, gain, q) in enumerate(items, 1):
            filters[f'{prefix}_{number}'] = _biquad(kind, freq, q, gain)
            mains.append(f'{prefix}_{number}')
            sub.append(f'{prefix}_{number}')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup.limiter_dbfs, 'soft_clip': True}}

    def source(channel, gain):
        return {'channel': channel, 'gain': gain}

    config = {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                    'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
                    'playback': {'type': 'Alsa', 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'layout': {'channels': {'in': 2, 'out': 3}, 'labels': ['left', 'right', 'sub'], 'mapping': [
            {'dest': 0, 'sources': [source(0, 0.0)]}, {'dest': 1, 'sources': [source(1, 0.0)]},
            {'dest': 2, 'sources': [source(0, MONO_SUM_DB), source(1, MONO_SUM_DB)]}]}},
        'pipeline': [{'type': 'Mixer', 'name': 'layout'},
                     *({'type': 'Filter', 'channels': [channel], 'names': [*names, 'output_limiter']}
                       for channel, names in enumerate((mains, mains, sub)))]}

    ported = setup.sub_alignment == 'ported'
    check_bounds(config, setup.sub_fb_hz if ported else None)
    options = {'speaker_mode': '2.1', 'ported_sub_channels': [2] if ported else None,
               'port_tuning_hz': setup.sub_fb_hz if ported else None, 'max_gain_db': 0.0}
    lint = dsp_linter.lint_dsp_config(config, **options)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        problems = '; '.join(lint['violations'] + lint['warnings'])
        raise CrossoverTopologyError(f'Refused by the DSP linter: {problems}', 'lint_failed')
    header = [f'{PROG}: 2.1, cut-only. Placeholder device names: replace them.', 'Outputs: 0 left, 1 right, 2 sub',
              f'Predicted: {_line(best)}', *report['notes']]
    text = '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])
    return {'config': config, 'yaml': text, 'report': report, 'lint_options': options,
            'lint': {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']}}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: {' '.join(message.split())}")
        self.exit(2)

    def print_help(self, file=None):
        _write(file or sys.stdout, self.format_help().rstrip('\n'))


def _filter_argument(text):
    parts = text.split(':')
    if len(parts) not in (2, 3):
        raise argparse.ArgumentTypeError('use FREQ:GAIN or FREQ:GAIN:Q')
    try:
        return tuple(float(part) for part in parts)
    except ValueError:
        raise argparse.ArgumentTypeError('use numbers: FREQ:GAIN or FREQ:GAIN:Q') from None


def _q_argument(text):
    try:
        return float(text)
    except ValueError:
        return text         # a name, checked with the other values


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False,
                     description='Find the crossover frequency, filters, polarity and delay between mains and a '
                                 'subwoofer from the electronic and acoustic roll-offs together.',
                     epilog='Exit status: 0 done, 2 refused or wrong arguments.')
    add = parser.add_argument
    add('--list-presets', action='store_true', help='print the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true', help='print a CamillaDSP configuration')
    add('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    add('--main-alignment', metavar='KIND', help='sealed (default) or ported')
    add('--main-f3-hz', type=float, metavar='HZ', help='where the mains are 3 dB down')
    add('--main-q', type=_q_argument, metavar='Q', help='sealed mains: butterworth (default), bessel or a number')
    add('--sub-alignment', metavar='KIND', help='sealed (default) or ported')
    add('--sub-fb-hz', type=float, metavar='HZ', help='port tuning, or the f3 of a sealed sub')
    add('--sub-natural-lpf-hz', type=float, metavar='HZ', help='upper roll-off of the sub driver (default 250)')
    add('--fc-min-hz', type=float, metavar='HZ', help='lowest crossover to try (default 50)')
    add('--fc-max-hz', type=float, metavar='HZ', help='highest crossover to try (default 140)')
    add('--fc-step-hz', type=float, metavar='HZ', help='default 5')
    add('--main-hpf', action='append', metavar='FAMILY', help=f"{', '.join(FAMILIES)}; repeat for more (default all)")
    add('--sub-lpf', action='append', metavar='FAMILY', help='the same for the sub')
    add('--subsonic-hz', type=float, metavar='HZ', help='ported sub: at least max(18, 0.7 Fb), which is the default')
    add('--delay-ms', type=float, metavar='MS', help='a fixed delay, 0 to 20, instead of the search')
    add('--delay-branch', metavar='BRANCH', help='main (default) or sub, for --delay-ms')
    add('--polarity', metavar='KIND', help='normal or inverted sub, instead of the search')
    add('--limiter-dbfs', type=float, metavar='DBFS', help='-12 to -0.1 (default -1)')
    add('--eq', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]', help='a peaking cut on every output')
    add('--shelf', dest='shelves', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]',
        help='a low-shelf cut on every output, Q at most 0.7071')
    return parser


def _line(record):
    delay = 'no delay' if record['delay_branch'] == 'none' else f"{record['delay_branch']} +{record['delay_ms']:.2f} ms"
    return (f"{record['fc_hz']:g} Hz, main {record['main_hpf']}, sub {record['sub_lpf']}, sub {record['polarity']}, "
            f"{delay}: ripple {record['ripple_db']:.2f} dB, phase {record['phase_mismatch_deg']:+.1f} deg")


def _text(report):
    inputs, best, compared = report['inputs'], report['best'], report['comparison']
    q = '' if inputs['main_q'] is None else f", Q {inputs['main_q']:.3f}"
    lines = [f"Mains: {inputs['main_alignment']}, f3 {inputs['main_f3_hz']:g} Hz{q}",
             f"Sub: {inputs['sub_alignment']}, {inputs['sub_fb_hz']:g} Hz, natural low-pass "
             f"{inputs['sub_natural_lpf_hz']:g} Hz"
             + ('' if inputs['subsonic_hz'] is None else f", subsonic filter {inputs['subsonic_hz']:g} Hz"),
             f"Best of {report['candidates_evaluated']}:", f'  {_line(best)}',
             f"  acoustic level at Fc: main {best['main_level_at_fc_db']:.1f} dB, "
             f"sub {best['sub_level_at_fc_db']:.1f} dB"]
    if len(report['ranking']) > 1:
        lines += ['Next:', *(f'  {_line(record)}' for record in report['ranking'][1:5])]
    lines += [f"Symmetric or asymmetric at {compared['fc_hz']:g} Hz, {compared['octaves_above_main_f3']:+.2f} octaves "
              'from the f3 of the mains:',
              f"  symmetric as is     {_line(compared['symmetric_as_is'])}",
              f"  asymmetric as is    {_line(compared['asymmetric_as_is'])}",
              f"  symmetric aligned   {_line(compared['symmetric_aligned'])}",
              f"  asymmetric aligned  {_line(compared['asymmetric_aligned'])}"]
    for state, label in (('as_is', 'as is'), ('aligned', 'aligned')):
        gain = compared[f'improvement_{state}']
        lines.append(f"  asymmetric improves {label} by {gain['ripple_db']:+.2f} dB of ripple and "
                     f"{gain['phase_deg']:+.1f} deg of phase")
    return '\n'.join(lines + [f'Note: {note}' for note in report['notes']])


def _run(options):
    as_json, as_yaml = options.pop('json'), options.pop('yaml')
    if options.pop('list_presets'):
        if as_json:
            return json.dumps(PRESETS, indent=2, allow_nan=False)
        return '\n'.join(f"{name:<38} {item['description']}" for name, item in PRESETS.items())
    # The configuration is made for every output: a report without a safe configuration is a refusal.
    result = dsp_config(options.pop('preset'), **options)
    if as_yaml:
        return result['yaml']
    if as_json:
        return json.dumps({**result['report'], 'lint': result['lint'], 'config': result['config']}, indent=2,
                          allow_nan=False)
    return _text(result['report'])


def _write(stream, text):
    """Print and flush. A closed pipe is not an error; the stream then goes to the null device, so that the flush at
    interpreter shutdown is silent too."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 with a result, 2 refused or invalid."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text = _run(options)
    except CrossoverTopologyError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'code': error.code, 'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
