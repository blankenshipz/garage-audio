"""Vibration isolation, force transmissibility and garage rattle engine (stdlib only).

A speaker of mass m on a soft mount with the total stiffness k is a single-degree-of-freedom (SDOF) system. Its own
weight presses the mount down by the static deflection ``delta = m g / k``, and it bounces at the natural frequency

    f_n = sqrt(k / m) / (2 pi) = 15.76 / sqrt(delta in mm)

The share of the vibration force that reaches the floor or bench, for ``r = f / f_n`` and the damping ratio zeta, is

    T(f) = sqrt((1 + (2 zeta r)^2) / ((1 - r^2)^2 + (2 zeta r)^2))

T is above 1 below ``sqrt(2) f_n``: there the mount makes things worse. Above that it isolates.

``analyze(...)`` gives the whole report: the mount, a table from 18 to 250 Hz, the deflection and stiffness needed for a
target, a rattle audit, and a cut-only CamillaDSP configuration that ``dsp_linter`` has checked. It takes a ``preset``
and keyword values that replace its values. ``dsp_config(...)`` gives only the configuration.

Every invalid or unsafe value raises ``IsolationDecouplingError``, a ``ValueError``. Nothing is clamped.

Nothing here opens a file, a device or a network connection, plays or applies anything. Results are advice, and have
``applied: False``.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

from garage_audio import dsp_linter

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.isolation_decoupling_engine'

G_M_S2 = 9.80665
FN_CONSTANT = math.sqrt(G_M_S2 * 1000.0) / (2 * math.pi)    # 15.76: f_n in Hz of a deflection of 1 mm
GOOD_ISOLATION_DB = 10.0
TABLE_HZ = (18.0, 20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0)

# Typical mounts, loaded as the maker intends: static deflection in mm and damping ratio. Data sheets come first.
FAMILIES = {
    'sorbothane_50_duro': {'delta_static_mm': 2.5, 'zeta': 0.30, 'elastomer': True,
                           'description': 'Sorbothane 50 (Shore 00) hemispheres or pads, strongly damped'},
    'neoprene_pad': {'delta_static_mm': 1.0, 'zeta': 0.08, 'elastomer': True,
                     'description': 'ribbed neoprene pad about 10 mm thick'},
    'sylomer_elastomer': {'delta_static_mm': 3.0, 'zeta': 0.10, 'elastomer': True,
                          'description': 'Sylomer polyurethane, 25 mm, sized for the load'},
    'steel_spring_mount': {'delta_static_mm': 25.0, 'zeta': 0.01, 'elastomer': False,
                           'description': 'open steel springs, almost undamped'},
    'rigid_spikes': {'delta_static_mm': 0.01, 'zeta': 0.02, 'elastomer': False,
                     'description': 'metal spikes or cones: they couple, they do not isolate'},
    'thin_eva_foam': {'delta_static_mm': 0.12, 'zeta': 0.10, 'elastomer': True,
                      'description': 'thin EVA foam, squashed flat by a heavy cabinet'},
}

# Typical resonance ranges. They are estimates: every garage differs, so a frequency found by ear or meter is better.
RATTLE_MODES = {
    'workbench_top': {'range_hz': (40.0, 80.0), 'airborne': False,
                      'fix': 'Isolate whatever stands on the bench, brace the span under the top, and put tools and '
                             'loose hardware on a rubber mat.'},
    'steel_tool_cabinet': {'range_hz': (60.0, 160.0), 'airborne': True,
                           'fix': 'Line the drawers, stick damping sheet (butyl or bitumen) on the large side panels, '
                                  'and stand the cabinet on rubber pads away from the wall.'},
    'rollup_garage_door': {'range_hz': (25.0, 60.0), 'airborne': True,
                           'fix': 'Tighten the hinge and track bolts, fit nylon rollers and a perimeter seal, and damp '
                                  'the panels. Leave the springs and cables to a door technician.'},
    'shelving_rack': {'range_hz': (30.0, 100.0), 'airborne': False,
                      'fix': 'Anchor the rack to the wall, put rubber under its feet and between shelf and frame, and '
                             'separate jars and cans that touch.'},
}

# Bounds. A value outside is refused, never clamped.
MASS_KG = (0.01, 5000.0)
DELTA_MM = (1e-4, 500.0)
STIFFNESS_N_PER_M = (0.1, 1e10)
ZETA = (0.0, 2.0)
OPERATING_HZ = (1.0, 20000.0)
TARGET_DB = (0.1, 60.0)
MOUNTS = (1, 64)
RATTLE_HZ = (18.0, 250.0)
AGREEMENT = 0.01                # a deflection and a stiffness given together may differ by this share

LAYOUTS = ('stereo', '2.1')
LIMITER_DBFS = (-12.0, -0.1)
MAX_EQ_GAIN_DB = 0.0
MIN_EQ_GAIN_DB = -12.0
NOTCH_Q = (4.0, 10.0)
EQ_HZ = (18.0, 1000.0)
SHELF_HZ = (20.0, 500.0)
SHELF_Q = (0.4, 0.7071)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE, SUBSONIC_MAX_HZ = 18.0, 0.7, 200.0
PORT_TUNING_HZ = (15.0, 100.0)
SUB_CROSSOVER_HZ = (40.0, 200.0)
MAX_FILTERS = 10
SAME_NOTCH_OCTAVES = 1 / 6      # notches nearer than this become one
MAX_STRAIN = 0.15               # rule of thumb: static compression of a solid elastomer pad
RUBBER_MAX_MM, PRACTICAL_MAX_MM = 6.0, 50.0

DEFAULTS = {'family': None, 'mass_kg': None, 'delta_static_mm': None, 'k_n_per_m': None, 'zeta': None,
            'f_min_operating_hz': None, 'f_max_operating_hz': 120.0, 'target_db': GOOD_ISOLATION_DB, 'mounts': 4,
            'rattles': None, 'notch_gain_db': -4.0, 'notch_q': 6.0, 'eq': (), 'shelves': (), 'layout': 'stereo',
            'limiter_dbfs': -1.0, 'port_tuning_hz': None, 'subsonic_hz': None, 'sub_crossover_hz': None}

PRESETS = {
    'subwoofer_on_sylomer_concrete_slab': {
        'description': 'ported subwoofer on Sylomer sized for its weight, on the concrete slab',
        'family': 'sylomer_elastomer', 'mass_kg': 32.0, 'delta_static_mm': 3.0, 'f_min_operating_hz': 25.0,
        'f_max_operating_hz': 80.0, 'target_db': 12.0, 'layout': '2.1', 'port_tuning_hz': 28.0,
        'rattles': {'rollup_garage_door': None, 'shelving_rack': None}},
    'monitors_on_wood_workbench_sorbothane': {
        'description': 'ported monitor on Sorbothane hemispheres on a wooden workbench (values for one speaker)',
        'family': 'sorbothane_50_duro', 'mass_kg': 9.0, 'delta_static_mm': 2.5, 'f_min_operating_hz': 45.0,
        'f_max_operating_hz': 250.0, 'target_db': 15.0, 'port_tuning_hz': 50.0,
        'rattles': {'workbench_top': None, 'steel_tool_cabinet': None}},
    'subwoofer_bad_thin_foam_amplifies_45hz': {
        'description': 'heavy subwoofer on thin EVA foam, which resonates at 45 Hz and shakes the bench',
        'family': 'thin_eva_foam', 'mass_kg': 35.0, 'delta_static_mm': 0.12, 'f_min_operating_hz': 30.0,
        'f_max_operating_hz': 80.0, 'layout': '2.1', 'rattles': {'workbench_top': None, 'shelving_rack': None}},
    'rattling_rollup_door_and_tool_chest': {
        'description': 'subwoofer on neoprene; the door rattles at 38 Hz and the tool chest at 92 Hz',
        'family': 'neoprene_pad', 'mass_kg': 28.0, 'delta_static_mm': 1.0, 'f_min_operating_hz': 28.0,
        'f_max_operating_hz': 120.0, 'layout': '2.1',
        'rattles': {'rollup_garage_door': 38.0, 'steel_tool_cabinet': 92.0}},
    'unsafe_negative_mass': {
        'description': 'a negative mass, which is refused',
        'family': 'sorbothane_50_duro', 'mass_kg': -20.0, 'f_min_operating_hz': 30.0},
    'unsafe_positive_rattle_boost': {
        'description': 'a request to boost at the rattle frequency, which is refused',
        'family': 'neoprene_pad', 'mass_kg': 28.0, 'f_min_operating_hz': 28.0, 'notch_gain_db': 3.0,
        'rattles': {'rollup_garage_door': 38.0}},
}


class IsolationDecouplingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low, high, unit=''):
    """A finite float from low to high; a bool, NaN, an infinity or a text is refused."""
    try:
        good = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        good = False
    if not good:
        raise IsolationDecouplingError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise IsolationDecouplingError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _gain(value, name):
    if type(value) in (int, float) and value > MAX_EQ_GAIN_DB:
        raise IsolationDecouplingError(f'Refused: {name} is above 0 dB. A boost feeds a rattle and costs headroom; '
                                       'only cuts are allowed.', 'boost_refused')
    return _number(value, name, MIN_EQ_GAIN_DB, MAX_EQ_GAIN_DB, 'dB')


def _filters_in(value, name, freq_limits, q_limits, default_q):
    """((freq, gain, q), ...) of a list of (freq, gain) or (freq, gain, q)."""
    if type(value) not in (list, tuple) or len(value) > MAX_FILTERS:
        raise IsolationDecouplingError(f'{name}: must be a list of at most {MAX_FILTERS} filters')
    items = []
    for item in value:
        if type(item) not in (list, tuple) or len(item) not in (2, 3):
            raise IsolationDecouplingError(f'{name}: each filter is (frequency, gain) or (frequency, gain, Q)')
        items.append((_number(item[0], f'{name} frequency', *freq_limits, 'Hz'), _gain(item[1], f'{name} gain'),
                      _number(item[2] if len(item) == 3 else default_q, f'{name} Q', *q_limits)))
    return tuple(items)


def _rattles_in(value):
    """{mode: a frequency found in the garage, or None} from None (all modes), a list of names or a dict."""
    if value is None:
        return dict.fromkeys(RATTLE_MODES)
    if type(value) in (list, tuple):
        value = {_choice(name, 'rattles', RATTLE_MODES): None for name in value}
    if type(value) is not dict:
        raise IsolationDecouplingError('rattles: must be a list of names, or a dict of names and frequencies')
    return {_choice(name, 'rattles', RATTLE_MODES):
            None if freq is None else _number(freq, f'rattle frequency of {name}', *RATTLE_HZ, 'Hz')
            for name, freq in value.items()}


def make_setup(preset=None, **values):
    """The checked values as a dict. A value of None counts as not given."""
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise IsolationDecouplingError(f"unknown value: {', '.join(unknown)}", 'unknown_field')
    given = {name: value for name, value in values.items() if value is not None}
    base = {}
    if preset is not None:
        base = {name: value for name, value in PRESETS[_choice(preset, 'preset', PRESETS)].items()
                if name != 'description'}
        # Another mount replaces the whole mount of the preset; a stiffness replaces its deflection and vice versa.
        if 'family' in given and given['family'] != base['family']:
            for name in ('delta_static_mm', 'k_n_per_m', 'zeta'):
                base.pop(name, None)
        if 'delta_static_mm' in given or 'k_n_per_m' in given:
            base.pop('delta_static_mm', None)
            base.pop('k_n_per_m', None)
    setup = {**DEFAULTS, **base, **given}

    family = {} if setup['family'] is None else FAMILIES[_choice(setup['family'], 'family', FAMILIES)]
    for name in ('mass_kg', 'f_min_operating_hz'):
        if setup[name] is None:
            raise IsolationDecouplingError(f'{name}: is required', 'missing_field')
    mass = setup['mass_kg'] = _number(setup['mass_kg'], 'mass_kg', *MASS_KG, 'kg')
    if setup['delta_static_mm'] is None and setup['k_n_per_m'] is None:
        if not family:
            raise IsolationDecouplingError('give family, delta_static_mm or k_n_per_m', 'missing_field')
        setup['delta_static_mm'] = family['delta_static_mm']
    if setup['zeta'] is None:
        if not family:
            raise IsolationDecouplingError('zeta: is required without a family', 'missing_field')
        setup['zeta'] = family['zeta']
    setup['zeta'] = _number(setup['zeta'], 'zeta', *ZETA)
    delta, stiffness = setup['delta_static_mm'], setup['k_n_per_m']
    if delta is not None:
        delta = _number(delta, 'delta_static_mm', *DELTA_MM, 'mm')
    if stiffness is not None:
        stiffness = _number(stiffness, 'k_n_per_m', *STIFFNESS_N_PER_M, 'N/m')
        from_stiffness = deflection_from_stiffness(stiffness, mass)
        if delta is None:
            delta = _number(from_stiffness, 'the static deflection that follows from k_n_per_m and mass_kg', *DELTA_MM,
                            'mm')
        elif abs(from_stiffness / delta - 1) > AGREEMENT:
            raise IsolationDecouplingError(f'delta_static_mm and k_n_per_m disagree: {stiffness:g} N/m under {mass:g} '
                                           f'kg gives {from_stiffness:.4g} mm. Give one of them.', 'conflict')
    else:
        stiffness = stiffness_from_deflection(delta, mass)
    setup['delta_static_mm'], setup['k_n_per_m'] = delta, stiffness

    low = setup['f_min_operating_hz'] = _number(setup['f_min_operating_hz'], 'f_min_operating_hz', *OPERATING_HZ, 'Hz')
    high = setup['f_max_operating_hz'] = _number(setup['f_max_operating_hz'], 'f_max_operating_hz', *OPERATING_HZ, 'Hz')
    if high <= low:
        raise IsolationDecouplingError('f_max_operating_hz: must be above f_min_operating_hz')
    setup['target_db'] = _number(setup['target_db'], 'target_db', *TARGET_DB, 'dB')
    if type(setup['mounts']) is not int or not MOUNTS[0] <= setup['mounts'] <= MOUNTS[1]:
        raise IsolationDecouplingError(f'mounts: must be a whole number from {MOUNTS[0]} to {MOUNTS[1]}')
    setup['rattles'] = _rattles_in(setup['rattles'])

    setup['notch_gain_db'] = _gain(setup['notch_gain_db'], 'notch_gain_db')
    setup['notch_q'] = _number(setup['notch_q'], 'notch_q', *NOTCH_Q)
    setup['eq'] = _filters_in(setup['eq'], 'eq', EQ_HZ, NOTCH_Q, setup['notch_q'])
    setup['shelves'] = _filters_in(setup['shelves'], 'shelf', SHELF_HZ, SHELF_Q, SHELF_Q[1])
    _choice(setup['layout'], 'layout', LAYOUTS)
    setup['limiter_dbfs'] = _number(setup['limiter_dbfs'], 'limiter_dbfs', *LIMITER_DBFS, 'dBFS')
    if setup['sub_crossover_hz'] is not None and setup['layout'] != '2.1':
        raise IsolationDecouplingError('sub_crossover_hz: only for the 2.1 layout', 'conflict')
    setup['sub_crossover_hz'] = None if setup['layout'] != '2.1' else _number(
        80.0 if setup['sub_crossover_hz'] is None else setup['sub_crossover_hz'], 'sub_crossover_hz',
        *SUB_CROSSOVER_HZ, 'Hz')
    if setup['port_tuning_hz'] is not None:
        tuning = setup['port_tuning_hz'] = _number(setup['port_tuning_hz'], 'port_tuning_hz', *PORT_TUNING_HZ, 'Hz')
        floor = subsonic_floor_hz(tuning)
        # The default is rounded up to 0.1 Hz and your own value to 0.001 Hz, so rounding never goes below the floor.
        given_hz, steps = (floor, 10) if setup['subsonic_hz'] is None else (setup['subsonic_hz'], 1000)
        given_hz = _number(given_hz, 'subsonic_hz', floor, SUBSONIC_MAX_HZ, 'Hz')
        setup['subsonic_hz'] = math.ceil(given_hz * steps - 1e-9) / steps
    elif setup['subsonic_hz'] is not None:
        raise IsolationDecouplingError('subsonic_hz: needs port_tuning_hz', 'missing_field')
    return setup


# ---- physics -------------------------------------------------------------------------------------
def natural_frequency_hz(delta_static_mm):
    """f_n = 15.76 / sqrt(static deflection in mm)."""
    return FN_CONSTANT / math.sqrt(_number(delta_static_mm, 'delta_static_mm', *DELTA_MM, 'mm'))


def natural_frequency_from_stiffness_hz(k_n_per_m, mass_kg):
    """f_n = sqrt(k / m) / (2 pi), with the total stiffness of all mounts."""
    return math.sqrt(_number(k_n_per_m, 'k_n_per_m', *STIFFNESS_N_PER_M, 'N/m')
                     / _number(mass_kg, 'mass_kg', *MASS_KG, 'kg')) / (2 * math.pi)


def stiffness_from_deflection(delta_static_mm, mass_kg):
    """k = m g / delta in N/m, the total of all mounts."""
    return _number(mass_kg, 'mass_kg', *MASS_KG, 'kg') * G_M_S2 * 1000.0 \
        / _number(delta_static_mm, 'delta_static_mm', *DELTA_MM, 'mm')


def deflection_from_stiffness(k_n_per_m, mass_kg):
    """delta = m g / k in mm."""
    return _number(mass_kg, 'mass_kg', *MASS_KG, 'kg') * G_M_S2 * 1000.0 \
        / _number(k_n_per_m, 'k_n_per_m', *STIFFNESS_N_PER_M, 'N/m')


def transmissibility(freq_hz, natural_hz, zeta):
    """T(f), the transmitted share of the force. Infinite exactly at the resonance of an undamped mount."""
    zeta = _number(zeta, 'zeta', *ZETA)
    ratio = _number(freq_hz, 'freq_hz', 1e-6, 1e6, 'Hz') / _number(natural_hz, 'natural_hz', 1e-6, 1e6, 'Hz')
    damping = 2 * zeta * ratio
    below = math.hypot(1 - ratio * ratio, damping)
    return math.hypot(1, damping) / below if below else math.inf


def isolation_db(share):
    """20 log10(T): negative is attenuation, positive is amplification."""
    return 20 * math.log10(share)


def isolation_start_hz(natural_hz):
    """sqrt(2) f_n: T is 1 here for every damping ratio."""
    return math.sqrt(2) * natural_hz


def peak_frequency_hz(natural_hz, zeta):
    """Where T is largest: at f_n without damping, a little below it with damping. T rises up to here, then falls."""
    return natural_hz * math.sqrt(2 / (math.sqrt(1 + 8 * zeta * zeta) + 1))


def worst_in_band(low_hz, high_hz, natural_hz, zeta):
    """(frequency, T) of the largest T from low to high."""
    freq = min(max(peak_frequency_hz(natural_hz, zeta), low_hz), high_hz)
    return freq, transmissibility(freq, natural_hz, zeta)


def required_ratio(target_db, zeta):
    """The frequency ratio r = f / f_n above which the isolation is at least target_db.

    T(r)^2 = A with A = 10^(-target/10) is a quadratic in u = r^2: A u^2 + b u + (A - 1) = 0. As A < 1 it has exactly
    one positive root, and b is negative, so nothing cancels.
    """
    share = 10 ** (-_number(target_db, 'target_db', *TARGET_DB, 'dB') / 10)
    zeta = _number(zeta, 'zeta', *ZETA)
    b = 4 * zeta * zeta * (share - 1) - 2 * share
    return math.sqrt((-b + math.sqrt(b * b + 4 * share * (1 - share))) / (2 * share))


def size_isolator(target_db, f_min_operating_hz, mass_kg, zeta):
    """The stiffest mount that reaches the target: the least static deflection, the greatest total stiffness."""
    ratio = required_ratio(target_db, zeta)
    natural = _number(f_min_operating_hz, 'f_min_operating_hz', *OPERATING_HZ, 'Hz') / ratio
    mass = _number(mass_kg, 'mass_kg', *MASS_KG, 'kg')
    return {'target_db': float(target_db), 'f_min_operating_hz': float(f_min_operating_hz), 'mass_kg': mass,
            'zeta': float(zeta), 'frequency_ratio': ratio, 'f_n_max_hz': natural,
            'delta_req_mm': (FN_CONSTANT / natural) ** 2, 'k_max_n_per_m': mass * (2 * math.pi * natural) ** 2}


def transmissibility_table(natural_hz, zeta, frequencies_hz=TABLE_HZ):
    rows = []
    for freq in frequencies_hz:
        share = transmissibility(freq, natural_hz, zeta)
        rows.append({'freq_hz': float(freq), 'ratio': freq / natural_hz, 'transmissibility': share,
                     'isolation_db': isolation_db(share), 'attenuation_db': 0.0 - isolation_db(share),
                     'zone': 'amplification' if freq < isolation_start_hz(natural_hz) else 'isolation'})
    return rows


# ---- judgement -----------------------------------------------------------------------------------
def _compare_families(setup):
    rows = []
    for name, family in FAMILIES.items():
        natural = natural_frequency_hz(family['delta_static_mm'])
        level = isolation_db(transmissibility(setup['f_min_operating_hz'], natural, family['zeta']))
        rows.append({'family': name, 'typical_delta_static_mm': family['delta_static_mm'], 'zeta': family['zeta'],
                     'f_n_hz': natural, 'isolation_db_at_f_min': level, 'meets_target': level <= -setup['target_db']})
    return rows


def _audit(setup, natural):
    """One record for each rattle mode."""
    records, zeta = [], setup['zeta']
    for name, found in setup['rattles'].items():
        mode = RATTLE_MODES[name]
        low, high = mode['range_hz'] if found is None else (found, found)
        record = {'mode': name, 'typical_range_hz': list(mode['range_hz']), 'found_hz': found, 'driven_band_hz': None,
                  'worst_hz': None, 'worst_transmissibility': None, 'worst_isolation_db': None, 'risk': 'none',
                  'airborne': mode['airborne'], 'fix': mode['fix'], 'notch': None}
        records.append(record)
        low, high = max(low, setup['f_min_operating_hz']), min(high, setup['f_max_operating_hz'])
        if low > high:
            record['message'] = 'outside the operating band'
            continue
        worst, share = worst_in_band(low, high, natural, zeta)
        level = isolation_db(share)
        risk = 'high' if level > 0 else 'moderate' if level > -GOOD_ISOLATION_DB else 'low'
        if risk == 'low' and mode['airborne'] and found is not None:
            risk = 'moderate'           # it rattles, and the mount is not what will stop it
        record.update(driven_band_hz=[low, high], worst_hz=worst, worst_transmissibility=share,
                      worst_isolation_db=level, risk=risk)
        record['message'] = ('the mount amplifies the vibration that shakes it' if level > 0 else
                             f'the mount takes less than {GOOD_ISOLATION_DB:g} dB off' if level > -GOOD_ISOLATION_DB
                             else 'the mount isolates it well')
        if mode['airborne']:
            record['message'] += '; the sound in the air drives it too, and no mount stops that'
        # A cut costs bass, so it is advised only where the mount amplifies, or for a rattle that was really found.
        if setup['notch_gain_db'] < 0 and (risk == 'high' or found is not None and (mode['airborne'] or risk != 'low')):
            record['notch'] = {'freq_hz': worst, 'gain_db': setup['notch_gain_db'], 'q': setup['notch_q'],
                               'estimated': found is None}
    return records


def _notches(records):
    """The notches of the audit, with those at nearly the same frequency made one."""
    merged = []
    # Found frequencies first: an estimate gives way to them.
    for record in sorted((r for r in records if r['notch']), key=lambda r: r['notch']['estimated']):
        notch = record['notch']
        for other in merged:
            if abs(math.log2(notch['freq_hz'] / other['freq_hz'])) < SAME_NOTCH_OCTAVES:
                other['modes'].append(record['mode'])
                break
        else:
            merged.append({**notch, 'modes': [record['mode']]})
    return sorted(merged, key=lambda n: n['freq_hz'])


def _level_text(level):
    return 'without limit' if math.isinf(level) else f'by {level:.1f} dB'


def _judge(setup, natural, at_min, sizing):
    """The findings, most important first."""
    findings, low, high = [], setup['f_min_operating_hz'], setup['f_max_operating_hz']

    def add(severity, code, message):
        findings.append({'severity': severity, 'code': code, 'message': message})

    start = isolation_start_hz(natural)
    if low < start:
        top = min(high, start)
        worst, share = worst_in_band(low, top, natural, setup['zeta'])
        add('fail', 'amplification_in_band', f'From {low:.0f} to {top:.0f} Hz this mount amplifies: f_n is '
            f'{natural:.1f} Hz, and it isolates only above {start:.1f} Hz. Worst at {worst:.1f} Hz, '
            f'{_level_text(isolation_db(share))}.')
        if setup['family'] == 'thin_eva_foam':
            add('fail', 'thin_foam', f"The {setup['mass_kg']:g} kg cabinet squashes the foam by only "
                f"{setup['delta_static_mm']:.2f} mm, so foam and cabinet form a stiff spring that bounces in the bass. "
                'More of the same foam side by side is stiffer still and makes f_n higher.')
        elif setup['family'] == 'rigid_spikes':
            add('fail', 'spikes_couple', 'Spikes couple the cabinet to the floor. They stop it from sliding, not from '
                'shaking the floor.')
    elif at_min > -GOOD_ISOLATION_DB:
        add('warn', 'weak_isolation', f'Only {-at_min:.1f} dB isolation at {low:g} Hz; {GOOD_ISOLATION_DB:g} dB or '
            'more is worth having.')
    if at_min > -setup['target_db'] + 1e-9:
        add('warn', 'target_missed', f"For {setup['target_db']:g} dB at {low:g} Hz the mount must sink by at least "
            f"{sizing['delta_req_mm']:.2f} mm (now {setup['delta_static_mm']:.2f} mm): a total stiffness of at most "
            f"{sizing['k_max_n_per_m'] / 1000:.1f} N/mm.")
    return findings


def _finite(value):
    """The report with rounded numbers; an infinity becomes None, as JSON has none."""
    if type(value) is dict:
        return {key: _finite(item) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_finite(item) for item in value]
    if type(value) is float:
        return round(value, 4) + 0.0 if math.isfinite(value) else None
    return value


def analyze(preset=None, **values):
    """The whole report of a preset, of your own values, or of a preset with some values replaced."""
    setup = make_setup(preset, **values)
    natural, zeta = natural_frequency_hz(setup['delta_static_mm']), setup['zeta']
    low, high = setup['f_min_operating_hz'], setup['f_max_operating_hz']
    start, peak = isolation_start_hz(natural), peak_frequency_hz(natural, zeta)
    share = transmissibility(low, natural, zeta)
    at_min, peak_share = isolation_db(share), transmissibility(peak, natural, zeta)
    sizing = size_isolator(setup['target_db'], low, setup['mass_kg'], zeta)
    needed = sizing['delta_req_mm']
    sizing['k_max_per_mount_n_per_m'] = sizing['k_max_n_per_m'] / setup['mounts']
    sizing['min_solid_pad_thickness_mm'] = needed / MAX_STRAIN
    sizing['advice'] = ('A solid elastomer pad can do this.' if needed <= RUBBER_MAX_MM
                        else 'Use steel springs, or a rubber mount made for this deflection.'
                        if needed <= PRACTICAL_MAX_MM else
                        'Not practical under a speaker: lower the target, or keep the lowest bass out of this speaker.')
    records = _audit(setup, natural)
    findings = _judge(setup, natural, at_min, sizing)
    for record in records:
        if record['risk'] in ('high', 'moderate') or record['notch']:
            place = f"found at {record['found_hz']:g} Hz" if record['found_hz'] is not None else \
                f"typically {record['typical_range_hz'][0]:g}-{record['typical_range_hz'][1]:g} Hz"
            findings.append({'severity': 'warn', 'code': 'rattle',
                             'message': f"{record['mode']} ({place}): {record['message']}."})
    severities = {item['severity'] for item in findings}
    dsp = _dsp_config(setup, _notches(records))
    notes = ['A model with one mass on one spring: a flexible bench or wooden floor isolates less than this.',
             'Rubber is stiffer for vibration than for a steady load, so its real f_n is higher. Use the dynamic '
             'values of the data sheet if it has them.']
    if zeta == 0:
        notes.append('Without any damping the model has no limit at the resonance. Real mounts have some.')
    if setup['family'] == 'steel_spring_mount':
        notes.append('Springs are wobbly and barely damped: use housed mounts with snubbers so that nothing tips over.')
    return _finite({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'preset': preset,
        'verdict': 'fail' if 'fail' in severities else 'warn' if severities else 'pass',
        'findings': findings,
        'isolator': {'family': setup['family'], 'mass_kg': setup['mass_kg'],
                     'delta_static_mm': setup['delta_static_mm'], 'k_n_per_m': setup['k_n_per_m'], 'zeta': zeta,
                     'mounts': setup['mounts'], 'load_per_mount_kg': setup['mass_kg'] / setup['mounts'],
                     'k_per_mount_n_per_m': setup['k_n_per_m'] / setup['mounts'], 'f_n_hz': natural,
                     'f_iso_start_hz': start, 'peak_hz': peak, 'peak_transmissibility': peak_share,
                     'peak_db': isolation_db(peak_share)},
        'operating': {'f_min_operating_hz': low, 'f_max_operating_hz': high, 'transmissibility_at_f_min': share,
                      'isolation_db_at_f_min': at_min, 'attenuation_db_at_f_min': -at_min,
                      'meets_10_db_at_f_min': at_min <= -GOOD_ISOLATION_DB,
                      'amplification_band_hz': [low, min(high, start)] if low < start else None},
        'transmissibility': transmissibility_table(natural, zeta), 'sizing': sizing,
        'families_at_f_min': _compare_families(setup), 'rattles': records, 'notes': notes,
        'dsp': {'notes': dsp['notes'], 'lint': dsp['lint']},
    }) | {'camilladsp_config': dsp['config'], 'camilladsp_yaml': dsp['yaml']}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def subsonic_floor_hz(port_tuning_hz):
    """The lowest subsonic high-pass for a ported box: max(18 Hz, 0.7 Fb)."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * port_tuning_hz)


def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': round(freq, 3), 'q': round(q, 4),
                                             'gain': round(gain, 3) + 0.0}}


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': round(freq, 3), 'order': 4}}


def check_bounds(config, ported=(), port_tuning_hz=None):
    """Refuse a configuration that breaks a hard bound. Only the filter types that this engine writes are allowed, so
    nothing else (Gain, Volume, Loudness, processors) can add level. A malformed configuration is refused too."""
    try:
        _check_bounds(config, ported, port_tuning_hz)
    except IsolationDecouplingError:
        raise
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
        raise IsolationDecouplingError('Refused: the configuration is malformed', 'unsafe_config') from None


def _check_bounds(config, ported, port_tuning_hz):
    def refuse(text):
        raise IsolationDecouplingError(f'Refused: {text}', 'unsafe_config')

    if set(config) - {'devices', 'filters', 'mixers', 'pipeline'} or \
            set(config['devices']) - {'samplerate', 'chunksize', 'capture', 'playback'}:
        refuse('the configuration has a section that is not allowed')
    for mixer in config.get('mixers', {}).values():
        for route in mixer['mapping']:
            gains = [source['gain'] for source in route['sources']]
            if any(set(source) != {'channel', 'gain'} for source in route['sources']) or \
                    not all(gain <= 0 for gain in gains) or sum(10 ** (gain / 20) for gain in gains) > 1.001:
                refuse('a mixer output could be louder than its input')
    for name, item in config['filters'].items():
        kind, values = item['type'], item['parameters']
        if kind == 'Limiter':
            if not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
                refuse(f'{name}: the limiter must be from -12 to -0.1 dBFS')
        elif kind == 'Biquad' and values['type'] in ('Peaking', 'Lowshelf'):
            if not values['gain'] <= MAX_EQ_GAIN_DB:
                refuse(f'{name}: the gain must not be above 0 dB')
            if values['type'] == 'Lowshelf' and not values['q'] <= SHELF_Q[1]:
                refuse(f'{name}: the shelf Q must not be above {SHELF_Q[1]:g}')
        elif not (kind == 'BiquadCombo' and values['type'] in
                  ('LinkwitzRileyHighpass', 'LinkwitzRileyLowpass', 'ButterworthHighpass')):
            refuse(f'{name}: this filter type is not allowed')
    chains = {}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            for channel in step['channels']:
                chains.setdefault(channel, []).extend(config['filters'][name] for name in step['names'])
        elif step['type'] != 'Mixer':
            refuse('the pipeline has a step that is not allowed')
    for channel in range(config['devices']['playback']['channels']):
        chain = chains.get(channel, [])
        if not chain or chain[-1]['type'] != 'Limiter':
            refuse(f'output {channel} does not end in a limiter')
        if channel in ported:
            highpass = max((f['parameters']['freq'] for f in chain if f['type'] == 'BiquadCombo'
                            and f['parameters']['type'].endswith('Highpass')), default=0.0)
            if port_tuning_hz is None or not highpass >= subsonic_floor_hz(port_tuning_hz):
                refuse(f'output {channel}: a ported woofer needs a high-pass of max(18, 0.7 Fb) Hz or more')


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
    """{'config', 'yaml', 'notes', 'lint', 'lint_options'}, or IsolationDecouplingError. Takes the values of analyze.

    Outputs: stereo is left, right; 2.1 is left, right, sub. ``port_tuning_hz`` says that the bass driver is ported:
    the sub of 2.1, else both mains.
    """
    setup = make_setup(preset, **values)
    return _dsp_config(setup, _notches(_audit(setup, natural_frequency_hz(setup['delta_static_mm']))))


def _dsp_config(setup, notches):
    notes = ['Fix the mount and the loose parts first. A cut only makes the rattle quieter, and that bass with it.']
    filters = {'output_limiter': {'type': 'Limiter',
                                  'parameters': {'clip_limit': setup['limiter_dbfs'], 'soft_clip': True}}}
    # The cuts act as if before the crossover: every output chain gets all of them, so the sum stays right.
    cuts = []
    for number, notch in enumerate(notches, 1):
        cuts.append((f'rattle_cut_{number}', _biquad('Peaking', notch['freq_hz'], notch['q'], notch['gain_db'])))
        source = 'an estimate: find the real frequency with a slow, quiet sine sweep' if notch['estimated'] \
            else 'the frequency you found'
        notes.append(f"rattle_cut_{number}, {notch['freq_hz']:.1f} Hz for {', '.join(notch['modes'])}: {source}.")
    cuts += [(f'user_cut_{number}', _biquad('Peaking', freq, q, gain))
             for number, (freq, gain, q) in enumerate(setup['eq'], 1)]
    cuts += [(f'user_shelf_{number}', _biquad('Lowshelf', freq, q, gain))
             for number, (freq, gain, q) in enumerate(setup['shelves'], 1)]

    def chain(names_and_filters):
        for name, item in names_and_filters:
            filters[name] = item
        return [name for name, _ in names_and_filters] + ['output_limiter']

    subsonic = setup['subsonic_hz']
    protect = [] if subsonic is None else [('subsonic', _combo('ButterworthHighpass', subsonic))]
    mixers = {}
    pipeline = []
    if setup['layout'] == 'stereo':
        labels, ported = ['left', 'right'], [0, 1]
        chains = [chain(protect + cuts), chain(protect + cuts)]
    else:
        labels, ported = ['left', 'right', 'sub'], [2]
        highpass = ('mains_highpass', _combo('LinkwitzRileyHighpass', setup['sub_crossover_hz']))
        lowpass = ('sub_lowpass', _combo('LinkwitzRileyLowpass', setup['sub_crossover_hz']))
        chains = [chain([highpass] + cuts), chain([highpass] + cuts), chain(protect + [lowpass] + cuts)]
        sources = [[(0, 0.0)], [(1, 0.0)], [(0, -6.03), (1, -6.03)]]
        mixers = {'mixers': {'layout': {'channels': {'in': 2, 'out': 3}, 'labels': labels, 'mapping': [
            {'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in items]}
            for dest, items in enumerate(sources)]}}}
        pipeline.append({'type': 'Mixer', 'name': 'layout'})
    ported = ported if protect else []
    if not protect:
        notes.append('No subsonic high-pass: give the port tuning if the bass driver is in a ported box.')
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': names} for index, names in enumerate(chains)]
    config = {'devices': {'samplerate': 48000, 'chunksize': 1024,
                          'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER',
                                      'format': 'S32_LE'},
                          'playback': {'type': 'Alsa', 'channels': len(chains), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                       'format': 'S32_LE'}},
              'filters': filters, **mixers, 'pipeline': pipeline}

    tuning = setup['port_tuning_hz']
    check_bounds(config, ported, tuning)
    options = {'speaker_mode': setup['layout'], 'ported_sub_channels': ported or None, 'port_tuning_hz': tuning}
    report = dsp_linter.lint_dsp_config(config, **options)
    if report['verdict'] != 'pass' or report['warnings']:
        problems = '; '.join(report['violations'] + report['warnings'])
        raise IsolationDecouplingError(f'Refused by the DSP linter: {problems}', 'lint_failed')
    header = [f"{PROG}: {setup['layout']}, cut-only. Placeholder device names: replace them.",
              'Outputs: ' + ', '.join(f'{index} {label}' for index, label in enumerate(labels)), *notes]
    text = '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])
    return {'config': config, 'yaml': text, 'notes': notes, 'lint_options': options,
            'lint': {'verdict': report['verdict'], 'violations': report['violations'], 'warnings': report['warnings']}}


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


def _rattle_argument(text):
    name, separator, freq = text.partition('=')
    try:
        return name, float(freq) if separator else None
    except ValueError:
        raise argparse.ArgumentTypeError('use MODE or MODE=HZ') from None


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False, description='How well a mount isolates a speaker or subwoofer, how '
                     'soft it has to be, what rattles in the garage, and a cut-only CamillaDSP configuration. It only '
                     'calculates.', epilog='Exit status: 0 with a result, whatever its verdict; 2 refused or wrong '
                     'arguments.')
    add = parser.add_argument
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true', help='print only the CamillaDSP configuration')
    add('--list-presets', action='store_true', help='list the example setups')
    add('--preset', metavar='NAME', help='an example setup; other options replace its values')
    add('--family', metavar='NAME', help=', '.join(FAMILIES))
    add('--mass-kg', type=float, metavar='KG', help='everything that stands on the mounts')
    add('--delta-static-mm', type=float, metavar='MM', help='how far the mounts sink under that mass')
    add('--k-n-per-m', type=float, metavar='K', help='total stiffness of all mounts, instead of the deflection')
    add('--zeta', type=float, metavar='Z', help='damping ratio, 0 to 2')
    add('--f-min-operating-hz', type=float, metavar='HZ', help='the lowest frequency the speaker plays')
    add('--f-max-operating-hz', type=float, metavar='HZ', help='the highest one of interest (default 120)')
    add('--target-db', type=float, metavar='DB', help='wanted isolation at the lowest frequency (default 10)')
    add('--mounts', type=int, metavar='N', help='number of mounts (default 4)')
    add('--rattle', dest='rattles', type=_rattle_argument, action='append', metavar='MODE[=HZ]',
        help=f"{', '.join(RATTLE_MODES)}; with the frequency if you found it (default: all)")
    add('--notch-gain-db', type=float, metavar='DB', help='depth of the rattle cuts, -12 to 0 (default -4)')
    add('--notch-q', type=float, metavar='Q', help='4 to 10 (default 6)')
    add('--eq', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]', help='your own narrow cut')
    add('--shelf', dest='shelves', type=_filter_argument, action='append', metavar='FREQ:GAIN[:Q]',
        help='your own low-shelf cut, Q up to 0.7071')
    add('--layout', metavar='NAME', help=', '.join(LAYOUTS))
    add('--limiter-dbfs', type=float, metavar='DB', help='-12 to -0.1 (default -1)')
    add('--port-tuning-hz', type=float, metavar='HZ', help='if the bass driver is in a ported box')
    add('--subsonic-hz', type=float, metavar='HZ', help='at least max(18, 0.7 times the port tuning)')
    add('--sub-crossover-hz', type=float, metavar='HZ', help='2.1 only (default 80)')
    return parser


def _db_text(value):
    return 'no limit' if value is None else f'{value:+.1f} dB'


def format_report(report):
    """The report of ``analyze`` as text."""
    mount, band, sizing = report['isolator'], report['operating'], report['sizing']
    lines = [f"Verdict: {report['verdict'].upper()}",
             *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings']),
             f"Mount: {mount['family'] or 'your own'}, {mount['mass_kg']:g} kg, sinks "
             f"{mount['delta_static_mm']:.2f} mm, {mount['k_n_per_m'] / 1000:.1f} N/mm in total, "
             f"zeta {mount['zeta']:g}",
             f"  natural frequency {mount['f_n_hz']:.1f} Hz (peak {_db_text(mount['peak_db'])}), isolates above "
             f"{mount['f_iso_start_hz']:.1f} Hz",
             f"  at {band['f_min_operating_hz']:g} Hz: {_db_text(band['isolation_db_at_f_min'])}, 10 dB isolation "
             f"{'reached' if band['meets_10_db_at_f_min'] else 'NOT reached'}",
             '     Hz       T        dB  zone']
    for row in report['transmissibility']:
        share = '     inf' if row['transmissibility'] is None else f"{row['transmissibility']:8.3f}"
        level = '     inf' if row['isolation_db'] is None else f"{row['isolation_db']:+8.1f}"
        lines.append(f"  {row['freq_hz']:5g} {share}  {level}  {row['zone']}")
    lines += [f"For {sizing['target_db']:g} dB at {band['f_min_operating_hz']:g} Hz: sink at least "
              f"{sizing['delta_req_mm']:.2f} mm, at most {sizing['k_max_n_per_m'] / 1000:.1f} N/mm in total "
              f"({sizing['k_max_per_mount_n_per_m'] / 1000:.1f} for each of {mount['mounts']}), f_n at most "
              f"{sizing['f_n_max_hz']:.1f} Hz", f"  {sizing['advice']}",
              f"Typical mounts at {band['f_min_operating_hz']:g} Hz:"]
    lines += [f"  {row['family']:<19} {_db_text(row['isolation_db_at_f_min']):>9}"
              f"{'  meets the target' if row['meets_target'] else ''}" for row in report['families_at_f_min']]
    if report['rattles']:
        lines.append('Rattles:')
    for item in report['rattles']:
        lines.append(f"  {item['mode']}: {item['risk']} risk, {item['message']}.")
        if item['risk'] != 'none':
            lines.append(f"    {item['fix']}")
        if item['notch']:
            notch = item['notch']
            lines.append(f"    Optional cut: {notch['freq_hz']:.1f} Hz, {notch['gain_db']:g} dB, Q {notch['q']:g}"
                         f"{' (estimated frequency)' if notch['estimated'] else ''}")
    return '\n'.join([*lines, *(f'Note: {note}' for note in report['notes'])])


def _run(options):
    """The text for stdout."""
    as_json, as_yaml = options.pop('json'), options.pop('yaml')
    preset = options.pop('preset')
    if options.pop('list_presets'):
        if preset is not None or as_yaml or any(value is not None for value in options.values()):
            raise IsolationDecouplingError('--list-presets goes only with --json', 'conflict')
        if as_json:
            return json.dumps(PRESETS, indent=2, allow_nan=False)
        return '\n'.join(f"{name:<39} {item['description']}" for name, item in PRESETS.items())
    if options['rattles'] is not None:
        options['rattles'] = dict(options['rattles'])
    if as_yaml:
        return dsp_config(preset, **options)['yaml']
    report = analyze(preset, **options)
    return json.dumps(report, indent=2, allow_nan=False) if as_json else format_report(report)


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
    except IsolationDecouplingError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'refused': True, 'applied': False, 'code': error.code,
                                           'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
