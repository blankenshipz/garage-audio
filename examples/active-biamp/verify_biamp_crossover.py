#!/usr/bin/env python3
"""Verifies the plan of an active bi-amp crossover: tweeter protection, trims, polarity, delays and limiters.

    python3 examples/active-biamp/verify_biamp_crossover.py --list-presets
    python3 examples/active-biamp/verify_biamp_crossover.py --preset pa-horn-12in-three-car-shop
    python3 examples/active-biamp/verify_biamp_crossover.py --xo-hz 2200 --slope LR4 --tweeter-fs-hz 950 --json
    python3 examples/active-biamp/verify_biamp_crossover.py --preset active-2way-sub-usb-dac --emit-yaml
    python3 examples/active-biamp/verify_biamp_crossover.py --all

Standard library only. Read-only: no network, no file writes, no audio device; nothing is played or applied. Without
--preset the options change the preset bookshelf-2way-lr4. The values of the presets are made-up, illustrative
examples: replace them with those of your own drivers. examples/biamp/design_biamp_system.py designs a system; this
script checks a plan that you already have.

Tweeter protection rule, with xo = corner of the tweeter high-pass and Fs = resonance of the tweeter:

    tweeter_highpass   FAIL without a high-pass, below 800 Hz or above 8000 Hz. No option turns this off.
    tweeter_resonance  LR2, BW2 (12 dB/octave):               PASS from 2.5 * Fs, WARN from 2.0 * Fs, FAIL below
                       LR4, BW4 (24 dB/octave), LR8 (48):     PASS from 2.0 * Fs, WARN from 1.5 * Fs, FAIL below
                       Fs unknown: WARN, because only the 800 Hz floor was checked.

The other checks:

    protection_cap     series capacitor C = 1 / (2 pi f_cap R), f_cap from xo / 4 to xo / 2 (1 to 2 octaves below the
                       crossover). WARN if there is none or its corner is outside; FAIL if it is polarized.
    sensitivity_trim   needed trim = sensitivity of the least sensitive driver - own sensitivity, never above 0 dB.
                       FAIL for a boost. WARN if a driver stays louder than the least sensitive one, is cut more than
                       3 dB too far, has a trim below -24 dB, or if the sensitivity of a sub is unknown.
    crossover_match    WARN if the woofer low-pass and the tweeter high-pass differ in frequency or slope.
    summing_polarity   LR2 and BW2 need an inverted tweeter; LR4, LR8 and BW4 need a normal one; WARN otherwise, or if
                       the slopes differ. BW2 and BW4 are always a WARN: even with the right polarity they add up to
                       +3 dB at the crossover, while Linkwitz-Riley adds up to 0 dB.
    time_alignment     WARN above 20 ms, which a stored configuration does not accept. A negative delay is invalid
                       input (exit status 2): delay the closer driver, normally the tweeter, instead.
    limiter            FAIL if the ceiling of any way is outside -12.0 to -0.1 dBFS.
    limiter_order      WARN if the tweeter is more sensitive than the woofer and its limiter is above the woofer's.
    play_cap           FAIL above 240 minutes.
    subwoofer          2way-sub only. FAIL without a low-pass, or if the woofer has less than one octave left between
                       the two crossovers; WARN if the crossover is outside 40 to 200 Hz.

The status is the worst one of the checks. Exactly on a limit counts as the better status. The sums are those of ideal
drivers that are aligned in time, so they are a starting point for a measurement.

--emit-yaml prints only a CamillaDSP snippet (mixer, filters and pipeline, without devices), with the findings as
comments. With JSON the same text is in the field camilladsp_yaml. The snippet never has a gain above 0 dB. What makes
a plan FAIL is not copied into it but replaced by a permitted value, with a line that starts with "# CHANGED:". What is
only a WARN is copied as stated. The exit status is still that of the plan. With --all the snippets are separated by
"---".

Exit status: 0 = PASS or WARN, 1 = FAIL (with --all: any preset fails), 2 = invalid input, with one line on stderr.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import crossover_advisor as crossover  # noqa: E402
from garage_audio import passive_crossover_advisor as passive  # noqa: E402
from garage_audio import phase_advisor as phase  # noqa: E402
from garage_audio.limiter_advisor import NEAR_FULL_SCALE_DB, WORKER_MIN_LIMITER_DB  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
TOPOLOGIES = ('2way', '2way-sub')
SLOPES = tuple(crossover.SLOPES)
FLOOR_HZ, CEILING_HZ = crossover.TWEETER_HPF_FLOOR_HZ, crossover.TWEETER_HPF_MAX_HZ
LIMITER_DBFS = (WORKER_MIN_LIMITER_DB, NEAR_FULL_SCALE_DB)

# {steep or not: (factor of Fs for a PASS, factor for a WARN)}
FS_FACTORS = {False: (2.5, crossover.TWEETER_FS_FACTOR), True: (crossover.TWEETER_FS_FACTOR, 1.5)}
STEEP_DB = 24
MAX_FS_HZ = CEILING_HZ / FS_FACTORS[False][0]   # above it no high-pass up to 8000 Hz protects at every slope
# Of the crossover. Every E24 value next to it has a corner inside the window of 0.25 to 0.5.
CAP_TARGET_RATIO, CAP_WINDOW = 0.45, (1 / passive.MAX_CORNER_DIVISOR, 0.5)
FILM_CAP = 'polypropylene_film'
MAX_OVERCUT_DB = 3.0
SUB_XO_HZ = (40.0, 200.0)
SUB_SLOPE = 'LR4'
SILENCE_DB = phase.SILENCE_DB
RELATIVE_TOLERANCE = 1e-9                       # a rounding error of the arithmetic must not decide

ILLUSTRATIVE_NOTE = 'The values of the presets are made-up, illustrative examples; use those of your own system.'
MODEL_NOTE = ('The sums assume ideal drivers that are aligned in time. The protection capacitor also shifts the phase: '
              'measure with it in place.')
SAFETY_NOTE = ('Read-only: nothing was played, written or applied. Check every output at a low level before a tweeter '
               'is connected, and switch the amplifier off before you touch the wiring.')

DEFAULT_PRESET = 'bookshelf-2way-lr4'
BASE = {
    'topology': '2way', 'xo_hz': 2500.0, 'slope': 'LR4', 'tweeter_hpf_enabled': True,
    'woofer_lpf_hz': None, 'woofer_slope': None,                # None: the same as the tweeter high-pass
    'tweeter_fs_hz': 900.0, 'tweeter_ohm': 8.0, 'protection_cap_uf': None, 'cap_type': FILM_CAP,
    'tweeter_sens_db': 90.0, 'woofer_sens_db': 86.0, 'sub_sens_db': None,
    'tweeter_trim_db': None, 'woofer_trim_db': None, 'sub_trim_db': None,       # None: the needed trim
    'tweeter_polarity': 'normal', 'tweeter_delay_ms': 0.0, 'woofer_delay_ms': 0.0, 'sub_delay_ms': 0.0,
    'tweeter_limiter_dbfs': -3.0, 'woofer_limiter_dbfs': -1.0, 'sub_limiter_dbfs': -1.0,
    'sub_xo_hz': None, 'play_cap_min': 120.0}


def preset(expected, about, **values):
    return {'expected': expected, 'about': about, 'values': {**BASE, **values}}


PRESETS = {
    'bookshelf-2way-lr4': preset(
        'PASS', 'DIY bookshelf speaker: 1 in dome and 6.5 in woofer on a 4-channel amplifier',
        tweeter_ohm=6.0, protection_cap_uf=24.0, tweeter_delay_ms=0.08),
    'pa-horn-12in-three-car-shop': preset(
        'PASS', 'Three-car shop: compression driver on a horn, cut by 13 dB to match a 12 in woofer',
        xo_hz=1600.0, tweeter_fs_hz=500.0, protection_cap_uf=27.0, tweeter_sens_db=107.0, woofer_sens_db=94.0,
        tweeter_delay_ms=0.35, tweeter_limiter_dbfs=-6.0),
    'active-2way-sub-usb-dac': preset(
        'PASS', 'Active 2-way speakers and a sub on a USB DAC with 6 or 8 outputs',
        topology='2way-sub', xo_hz=2200.0, tweeter_fs_hz=950.0, protection_cap_uf=20.0, tweeter_sens_db=93.0,
        woofer_sens_db=90.0, sub_sens_db=87.0, sub_xo_hz=80.0, tweeter_delay_ms=0.1, sub_limiter_dbfs=-2.0),
    'lr2-inverted-tweeter': preset(
        'PASS', 'LR2 crossover with the tweeter inverted, as it has to be',
        xo_hz=3000.0, slope='LR2', tweeter_fs_hz=1000.0, protection_cap_uf=15.0, tweeter_polarity='inverted'),
    'lr2-not-inverted': preset(
        'WARN', 'LR2 crossover with normal polarity: a deep null at the crossover',
        xo_hz=3000.0, slope='LR2', tweeter_fs_hz=1000.0, protection_cap_uf=15.0),
    'no-protection-cap': preset(
        'WARN', 'A good DSP crossover, but nothing in the wire against DC or a swapped cable'),
    'tweeter-hpf-600hz': preset(
        'FAIL', 'What not to do: a large compression driver crossed over at 600 Hz, below the 800 Hz floor',
        xo_hz=600.0, tweeter_fs_hz=250.0, protection_cap_uf=75.0, tweeter_sens_db=108.0, woofer_sens_db=93.0,
        tweeter_limiter_dbfs=-6.0),
    'no-tweeter-hpf': preset(
        'FAIL', 'What not to do: the tweeter gets the full range',
        tweeter_hpf_enabled=False, protection_cap_uf=18.0),
    'dome-lr2-1000hz': preset(
        'FAIL', 'What not to do: a dome with an Fs of 650 Hz crossed over at 1000 Hz with only 12 dB per octave',
        xo_hz=1000.0, slope='LR2', tweeter_fs_hz=650.0, protection_cap_uf=43.0, tweeter_polarity='inverted'),
    'party-without-limits': preset(
        'FAIL', 'What not to do: tweeter limiter at 0 dBFS and a play cap of 300 minutes',
        protection_cap_uf=18.0, tweeter_limiter_dbfs=0.0, play_cap_min=300.0),
}


class InputError(ValueError):
    """Values that cannot be verified."""


# ---- figures -------------------------------------------------------------------------------------
def at_most(value, limit):
    return value <= limit or math.isclose(value, limit, rel_tol=RELATIVE_TOLERANCE)


def at_least(value, limit):
    return value >= limit or math.isclose(value, limit, rel_tol=RELATIVE_TOLERANCE)


def tidy(value, digits=6):
    return round(value, digits) + 0.0 if type(value) is float else value    # + 0.0: no -0.0


def slope_db(slope):
    return 6 * crossover.SLOPES[slope][1]


def fs_factors(slope):
    return FS_FACTORS[slope_db(slope) >= STEEP_DB]


def cap_uf(corner_hz, ohm):
    """C = 1 / (2 pi f R), in uF."""
    return 1e6 / (2 * math.pi * corner_hz * ohm)


def cap_corner_hz(microfarad, ohm):
    return 1e6 / (2 * math.pi * microfarad * ohm)


def ways(values):
    return ('tweeter', 'woofer', 'sub') if values['topology'] == '2way-sub' else ('tweeter', 'woofer')


def needed_trims(values):
    """The cut that brings every way down to the least sensitive driver; None without a sensitivity."""
    known = {way: values[f'{way}_sens_db'] for way in ways(values)}
    quietest = min(value for value in known.values() if value is not None)
    return {way: None if value is None else min(0.0, tidy(quietest - value, 2)) for way, value in known.items()}


def right_polarity(slope):
    """High-pass over low-pass is s^order, so the ways are opposite if half the order is odd."""
    return 'inverted' if crossover.SLOPES[slope][1] // 2 % 2 else 'normal'


def level_db(size):
    return max(SILENCE_DB, 20 * math.log10(size)) if size > 0 else SILENCE_DB


def summing(values, polarity):
    """The sum of both ways at the corner of the woofer low-pass, level-matched and aligned in time."""
    highpass, lowpass, slope = values['xo_hz'], values['woofer_lpf_hz'], values['slope']
    if slope == values['woofer_slope'] and slope in phase.TOPOLOGIES and highpass >= FLOOR_HZ:
        report = phase.evaluate_polarity_and_summation({
            'pair': 'biamp', 'crossover_topology': slope, 'crossover_hz': lowpass, 'tweeter_hpf_hz': highpass,
            'polarity_b': polarity})
        if report['ok']:
            return {'source': 'phase_advisor', 'sum_at_crossover_db': report['sum_at_crossover_db'],
                    'null_depth_db': report['null_depth_db']}
    # LR8, different slopes and a refused high-pass are not covered by the phase advisor.
    low = crossover.filter_response(values['woofer_slope'], 'lowpass', lowpass, lowpass)
    high = crossover.filter_response(slope, 'highpass', highpass, lowpass) * (-1 if polarity == 'inverted' else 1)
    level = level_db(abs(low + high))
    loss = min(-SILENCE_DB, max(0.0, level_db(abs(low) + abs(high)) - level))
    return {'source': 'filter_response', 'sum_at_crossover_db': tidy(level, 4), 'null_depth_db': tidy(loss, 4)}


def recommend_cap(values):
    """The capacitor to buy, from the advisor or, for a crossover that it refuses, from the formula alone."""
    corner, ohm = values['xo_hz'], values['tweeter_ohm']
    report = passive.size_tweeter_protection_cap({
        'tweeter_impedance_ohm': ohm, 'dsp_crossover_hz': corner, 'cap_corner_ratio': CAP_TARGET_RATIO,
        'cap_type': FILM_CAP})
    refused = report['standard_cap_uf'] is None
    return {'source': 'formula' if refused else 'passive_crossover_advisor',
            'target_corner_hz': tidy(CAP_TARGET_RATIO * corner),
            'exact_uf': tidy(cap_uf(CAP_TARGET_RATIO * corner, ohm)) if refused else report['c_exact_uf'],
            'standard_uf': report['standard_cap_uf'], 'corner_hz': report['actual_corner_hz'],
            'range_uf': [tidy(cap_uf(share * corner, ohm)) for share in reversed(CAP_WINDOW)]}


# ---- checks --------------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=STATUSES.index)


def check(name, status, message):
    return {'name': name, 'status': status, 'message': message}


def combined(name, troubles, good):
    """One check from [(status, message)] of what is wrong, or a PASS with ``good``."""
    if not troubles:
        return check(name, 'PASS', good)
    return check(name, worst(status for status, _ in troubles), ' '.join(text for _, text in troubles))


def check_highpass(values):
    corner = values['xo_hz']
    if not values['tweeter_hpf_enabled']:
        return check('tweeter_highpass', 'FAIL', 'The tweeter has no high-pass: bass destroys it in a moment. Enable '
                                                 f'one of at least {FLOOR_HZ:g} Hz.')
    if corner < FLOOR_HZ:
        return check('tweeter_highpass', 'FAIL', f'The tweeter high-pass at {corner:.10g} Hz is below the hard floor '
                                                 f'of {FLOOR_HZ:g} Hz.')
    if corner > CEILING_HZ:
        return check('tweeter_highpass', 'FAIL', f'The tweeter high-pass at {corner:.10g} Hz is above the limit of '
                                                 f'{CEILING_HZ:g} Hz.')
    return check('tweeter_highpass', 'PASS', f'The tweeter high-pass at {corner:.10g} Hz is within {FLOOR_HZ:g} to '
                                             f'{CEILING_HZ:g} Hz.')


def check_resonance(values):
    corner, fs, slope = values['xo_hz'], values['tweeter_fs_hz'], values['slope']
    if not values['tweeter_hpf_enabled']:
        return check('tweeter_resonance', 'FAIL', 'Without a high-pass nothing keeps the signal away from the '
                                                  'resonance of the tweeter.')
    if fs is None:
        return check('tweeter_resonance', 'WARN', f'The resonance Fs of the tweeter is unknown: only the {FLOOR_HZ:g} '
                                                  'Hz floor was checked. Look it up in the data sheet.')
    good, least = fs_factors(slope)
    message = f'{corner:.10g} Hz is {corner / fs:.2f} x the Fs of {fs:.10g} Hz; {slope} ({slope_db(slope)} dB/octave)'
    if at_least(corner, good * fs):
        return check('tweeter_resonance', 'PASS', f'{message} needs {good:g} x.')
    advice = f'needs {good:g} x, which is {good * fs:.10g} Hz'
    if at_least(corner, least * fs):
        return check('tweeter_resonance', 'WARN', f'{message} {advice}: the margin is small.')
    return check('tweeter_resonance', 'FAIL', f'{message} {advice}, and at least {least:g} x: the tweeter moves too '
                                              'far at its resonance.')


def check_cap(values, recommended):
    stated, kind, corner = values['protection_cap_uf'], values['cap_type'], values['xo_hz']
    low, high = (share * corner for share in CAP_WINDOW)
    value = (f"{recommended['exact_uf']:.3g} uF by the formula; correct the crossover first and work it out again"
             if recommended['standard_uf'] is None else
             f"{recommended['standard_uf']:g} uF, with a corner at {recommended['corner_hz']:.0f} Hz")
    advice = f'Recommended: a non-polarized film capacitor of {value}.'
    judged = passive.size_tweeter_protection_cap({
        'tweeter_impedance_ohm': values['tweeter_ohm'], 'dsp_crossover_hz': max(corner, FLOOR_HZ), 'cap_type': kind})
    if 'polarized_cap_forbidden' in judged['flags']:
        return check('protection_cap', 'FAIL', 'A polarized electrolytic capacitor must not carry audio: it can fail '
                                               f'as a short circuit and leave the tweeter unprotected. {advice}')
    if stated is None:
        return check('protection_cap', 'WARN', 'There is no series capacitor. It is optional, but the last protection '
                                               f'against DC from the amplifier and a swapped cable. {advice}')
    actual = cap_corner_hz(stated, values['tweeter_ohm'])
    droop = 10 * math.log10(1 + (actual / corner) ** 2)
    message = (f"{stated:.10g} uF into {values['tweeter_ohm']:g} ohm have a corner at {actual:.0f} Hz and cost "
               f'{droop:.2f} dB at the crossover')
    if not at_most(actual, high):
        return check('protection_cap', 'WARN', f'{message}: less than one octave below it, above {high:.0f} Hz. '
                                               f'{advice}')
    if not at_least(actual, low):
        return check('protection_cap', 'WARN', f'{message}: more than two octaves below it, under {low:.0f} Hz, where '
                                               f'it hardly protects. {advice}')
    film = ' Film is better than an electrolytic, which ages.' if kind == 'non_polarized_electrolytic' else ''
    return check('protection_cap', 'PASS', f'{message}, 1 to 2 octaves below it.{film} It never replaces the '
                                           'high-pass.')


def check_trims(values, needed, trims):
    troubles, levels = [], {}
    for way in ways(values):
        trim = trims[way]
        if trim > 0:
            troubles.append(('FAIL', f'The {way} trim of {trim:+.10g} dB is a boost; only cuts are allowed.'))
        elif trim < crossover.TRIM_FLOOR_DB:
            troubles.append(('WARN', f'The {way} trim of {trim:.10g} dB is below the {crossover.TRIM_FLOOR_DB:g} dB '
                                     'that can be stored; lower the gain of its amplifier instead.'))
        if needed[way] is None:
            troubles.append(('WARN', f'The {way} sensitivity is unknown, so its level is not matched.'))
        else:
            levels[way] = trim - needed[way]        # above the least sensitive driver without a trim
    loudest = max(levels.values())
    for way, level in levels.items():
        if level > 0 and not math.isclose(level, 0, abs_tol=0.005) and trims[way] <= 0:
            troubles.append(('WARN', f'Level mismatch: the {way} needs {needed[way]:.10g} dB and has only '
                                     f'{trims[way]:.10g} dB, so it is {level:.2f} dB too loud.'))
        elif not at_most(loudest - level, MAX_OVERCUT_DB):
            troubles.append(('WARN', f'Level mismatch: the {way} is {loudest - level:.2f} dB below the loudest way.'))
    text = ', '.join(f'{way} {trims[way]:.10g} dB' for way in ways(values))
    return combined('sensitivity_trim', troubles, f'Cut-only and matched to the least sensitive driver: {text}.')


def check_match(values):
    troubles = []
    if not math.isclose(values['xo_hz'], values['woofer_lpf_hz'], rel_tol=RELATIVE_TOLERANCE):
        gap = 'a gap' if values['woofer_lpf_hz'] < values['xo_hz'] else 'an overlap'
        troubles.append(('WARN', f"The woofer low-pass at {values['woofer_lpf_hz']:.10g} Hz and the tweeter high-pass "
                                 f"at {values['xo_hz']:.10g} Hz leave {gap}."))
    if values['slope'] != values['woofer_slope']:
        troubles.append(('WARN', f"The slopes differ: woofer {values['woofer_slope']}, tweeter {values['slope']}."))
    return combined('crossover_match', troubles, f"Both ways cross over at {values['xo_hz']:.10g} Hz with "
                                                 f"{values['slope']}.")


def check_polarity(values, sums):
    slope, polarity = values['slope'], values['tweeter_polarity']
    figures = '; '.join(f"{name} polarity gives {item['sum_at_crossover_db']:.1f} dB" for name, item in sums.items())
    if slope != values['woofer_slope']:
        return check('summing_polarity', 'WARN', f"{values['woofer_slope']} and {slope} do not belong together, so no "
                                                 f'polarity is right in general. At the woofer corner {figures}.')
    needed = right_polarity(slope)
    reason = ('second-order ways are 180 degrees apart, so one of them has to be inverted' if needed == 'inverted' else
              f'the ways of {slope} are in phase, so neither is inverted')
    if polarity != needed:
        return check('summing_polarity', 'WARN', f'The tweeter polarity is {polarity}, but {reason}: set it to '
                                                 f'{needed}. At the woofer corner {figures}.')
    if slope.startswith('BW'):
        return check('summing_polarity', 'WARN', f'The {polarity} tweeter polarity is right for {slope}, but '
                                                 'Butterworth ways add up to +3 dB at the crossover; Linkwitz-Riley '
                                                 'adds up to 0 dB.')
    return check('summing_polarity', 'PASS', f'The {polarity} tweeter polarity is right for {slope}: {reason}, and '
                                             'the sum is 0 dB.')


def check_delays(values):
    limit = crossover.MAX_STORED_DELAY_MS
    delays = {way: values[f'{way}_delay_ms'] for way in ways(values)}
    troubles = [('WARN', f'The {way} delay of {delay:.10g} ms is above the {limit:g} ms that can be stored.')
                for way, delay in delays.items() if delay > limit]
    return combined('time_alignment', troubles,
                    ', '.join(f'{way} {delay:.10g} ms' for way, delay in delays.items())
                    + f': none is negative or above {limit:g} ms.')


def check_limiters(values):
    low, high = LIMITER_DBFS
    levels = {way: values[f'{way}_limiter_dbfs'] for way in ways(values)}
    troubles = [('FAIL', f'The {way} limiter at {level:.10g} dBFS is outside {low} to {high} dBFS.')
                for way, level in levels.items() if not low <= level <= high]
    yield combined('limiter', troubles, ', '.join(f'{way} {level:.10g} dBFS' for way, level in levels.items())
                   + f': within {low} to {high} dBFS.')
    tweeter, woofer = levels['tweeter'], levels['woofer']
    if values['tweeter_sens_db'] <= values['woofer_sens_db']:
        yield check('limiter_order', 'PASS', 'The tweeter is not more sensitive than the woofer, so its limiter may '
                                             'be as high.')
    elif tweeter <= woofer:
        yield check('limiter_order', 'PASS', 'The limiter of the more sensitive tweeter is not above that of the '
                                             'woofer.')
    else:
        yield check('limiter_order', 'WARN', f'The tweeter is more sensitive, but its limiter at {tweeter:.10g} dBFS '
                                             f'is above the {woofer:.10g} dBFS of the woofer; set it at or below.')


def check_play_cap(values):
    cap, limit = values['play_cap_min'], crossover.MAX_PLAY_MINUTES
    if cap <= limit:
        return check('play_cap', 'PASS', f'The play cap of {cap:.10g} minutes is within the {limit} minute limit.')
    return check('play_cap', 'FAIL', f'The play cap of {cap:.10g} minutes is above the {limit} minute limit.')


def check_sub(values):
    corner, (low, high) = values['sub_xo_hz'], SUB_XO_HZ
    if corner is None:
        return check('subwoofer', 'FAIL', 'The sub has no low-pass, so it plays the full range. Give --sub-xo-hz, for '
                                          f'example {crossover.DEFAULT_MAIN_SUB_HZ:g}.')
    troubles = []
    if not at_most(2 * corner, values['woofer_lpf_hz']):
        troubles.append(('FAIL', f"The woofer has less than one octave between {corner:.10g} and "
                                 f"{values['woofer_lpf_hz']:.10g} Hz."))
    if not low <= corner <= high:
        troubles.append(('WARN', f'The sub crossover at {corner:.10g} Hz is outside the usual {low:g} to {high:g} '
                                 'Hz.'))
    return combined('subwoofer', troubles, f'The sub low-pass and the woofer high-pass are at {corner:.10g} Hz '
                                           f'({SUB_SLOPE}).')


# ---- CamillaDSP ----------------------------------------------------------------------------------
def safe_values(values, needed, trims):
    """(values for the snippet, [what was changed]). Everything that is a FAIL gets a permitted value."""
    result, changes = {**values, **{f'{way}_trim_db': trims[way] for way in ways(values)}}, []

    def change(name, value, text):
        if result[name] == value:
            return
        changes.append(f'{text}: now {value:.10g}, not ' + (
            'none' if result[name] is None else f'{result[name]:.10g}'))
        result[name] = value

    fs, (good, least) = values['tweeter_fs_hz'] or 0.0, fs_factors(values['slope'])
    corner = values['xo_hz']
    if not values['tweeter_hpf_enabled']:
        changes.append('tweeter high-pass: enabled')
    if corner < FLOOR_HZ or not at_least(corner, least * fs):
        change('xo_hz', max(FLOOR_HZ, good * fs), 'tweeter high-pass in Hz')
    elif corner > CEILING_HZ:
        change('xo_hz', CEILING_HZ, 'tweeter high-pass in Hz')
    if result['xo_hz'] != corner and values['woofer_lpf_hz'] == corner:
        change('woofer_lpf_hz', result['xo_hz'], 'woofer low-pass in Hz')
    for way in ways(values):
        if trims[way] > 0:
            change(f'{way}_trim_db', needed[way] or 0.0, f'{way} trim in dB')
        level = values[f'{way}_limiter_dbfs']
        allowed = min(LIMITER_DBFS[1], max(LIMITER_DBFS[0], level))
        if allowed != level:
            change(f'{way}_limiter_dbfs', allowed, f'{way} limiter in dBFS')
    if values['topology'] == '2way-sub':
        if values['sub_xo_hz'] is None:
            change('sub_xo_hz', crossover.DEFAULT_MAIN_SUB_HZ, 'sub crossover in Hz')
        if not at_most(2 * result['sub_xo_hz'], result['woofer_lpf_hz']):
            # A low-pass that low is wrong as well, so both sides of the woofer go to a sensible place.
            if result['woofer_lpf_hz'] < 2 * SUB_XO_HZ[1]:
                change('woofer_lpf_hz', result['xo_hz'], 'woofer low-pass in Hz')
            change('sub_xo_hz', min(result['sub_xo_hz'], crossover.DEFAULT_MAIN_SUB_HZ), 'sub crossover in Hz')
    return result, changes


def make_filters(values):
    """(filters, {way: names}), with the limiter as the last one of every way."""
    def cross(slope, kind, corner):
        family, order = crossover.SLOPES[slope]
        return {'type': 'BiquadCombo', 'parameters': {'type': family + kind, 'freq': tidy(corner), 'order': order}}

    filters, chains = {}, {}
    for way in ways(values):
        chain = {}
        if way == 'tweeter':
            chain['tweeter_highpass'] = cross(values['slope'], 'Highpass', values['xo_hz'])
        elif way == 'woofer':
            if values['topology'] == '2way-sub':
                chain['woofer_highpass'] = cross(SUB_SLOPE, 'Highpass', values['sub_xo_hz'])
            chain['woofer_lowpass'] = cross(values['woofer_slope'], 'Lowpass', values['woofer_lpf_hz'])
        else:
            chain['sub_lowpass'] = cross(SUB_SLOPE, 'Lowpass', values['sub_xo_hz'])
        chain[f'{way}_trim'] = {'type': 'Gain', 'parameters': {
            'gain': tidy(values[f'{way}_trim_db']),
            'inverted': way == 'tweeter' and values['tweeter_polarity'] == 'inverted'}}
        chain[f'{way}_delay'] = {'type': 'Delay', 'parameters': {
            'delay': tidy(values[f'{way}_delay_ms']), 'unit': 'ms', 'subsample': True}}
        chain[f'{way}_limiter'] = {'type': 'Limiter', 'parameters': {
            'clip_limit': tidy(values[f'{way}_limiter_dbfs']), 'soft_clip': False}}
        filters.update(chain)
        chains[way] = list(chain)
    return filters, chains


def yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):        # never 1e-05, which some YAML readers take for a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    return str(value)


CHANNELS = {'tweeter': (0, 1), 'woofer': (2, 3), 'sub': (4,)}
SOURCES = {0: ((0, 0.0),), 1: ((1, 0.0),), 2: ((0, 0.0),), 3: ((1, 0.0),), 4: ((0, -6.03), (1, -6.03))}


def make_yaml(head, checks, values, changes, filters, chains):
    outputs = [channel for way in chains for channel in CHANNELS[way]]
    mixer = 'stereo_to_ways'
    lines = [f"# Active bi-amp crossover, {values['topology']}, from the preset {head['preset']}"
             + (' with changes by options' if head['overrides'] else ''),
             f"# Status of the plan: {head['status']}",
             *(f"# {item['status']} {item['name']}: {item['message']}" for item in checks if item['status'] != 'PASS'),
             *(f'# CHANGED: {text}' for text in changes),
             '# Cut-only: every gain is 0 dB or less. Keep it that way, and keep the limiter as the last filter.',
             '# Outputs: ' + ', '.join(f"{' and '.join(map(str, CHANNELS[way]))} {way}" for way in chains)
             + '. A tweeter on another output gets bass: check them',
             '# at a low level without the tweeters. Add your devices, and set "out" to the playback channels.',
             *(['# A ported sub also needs a subsonic high-pass for its port tuning.'] if 'sub' in chains else []),
             'mixers:', f'  {mixer}:', '    channels:', '      in: 2', f'      out: {len(outputs)}', '    mapping:']
    for channel in outputs:
        lines += [f'      - dest: {channel}', '        sources:']
        for source, gain in SOURCES[channel]:
            lines += [f'          - channel: {source}', f'            gain: {yaml_scalar(gain)}',
                      '            inverted: false']
    lines.append('filters:')
    for name, item in filters.items():
        lines += [f'  {name}:', f"    type: {item['type']}", '    parameters:']
        lines += [f'      {key}: {yaml_scalar(value)}' for key, value in item['parameters'].items()]
    lines += ['pipeline:', '  - type: Mixer', f'    name: {mixer}']
    for way, names in chains.items():
        lines += ['  - type: Filter', f"    channels: [{', '.join(map(str, CHANNELS[way]))}]",
                  f"    names: [{', '.join(names)}]"]
    return '\n'.join(lines)


# ---- report --------------------------------------------------------------------------------------
def merge(name, overrides):
    """The complete values of a preset with the options."""
    given = dict(overrides)
    shared = given.pop('limiter_dbfs', None)
    if shared is not None:              # the option of one way counts more than the one for all
        given = {**{f'{way}_limiter_dbfs': shared for way in ('tweeter', 'woofer', 'sub')}, **given}
    values = {**PRESETS[name]['values'], **given}
    if values['topology'] == '2way':
        unusable = [option(key) for key in overrides if key.startswith('sub_')]
        if unusable:
            raise InputError(f"{', '.join(unusable)}: needs --topology 2way-sub")
    for key, source in (('woofer_lpf_hz', 'xo_hz'), ('woofer_slope', 'slope')):
        if values[key] is None:
            values[key] = values[source]
    for way in ways(values):
        if values[f'{way}_delay_ms'] < 0:
            raise InputError(f'{option(way)}-delay-ms: must not be negative; delay the closer driver instead')
    return values


def make_report(name, overrides=None, emit_yaml=False):
    """The whole report of one preset, ready for JSON."""
    overrides = overrides or {}
    values = merge(name, overrides)
    needed = needed_trims(values)
    trims = {way: (needed[way] or 0.0) if values[f'{way}_trim_db'] is None else values[f'{way}_trim_db']
             for way in ways(values)}
    recommended = recommend_cap(values)
    sums = {polarity: summing(values, polarity) for polarity in phase.POLARITIES}
    checks = [check_highpass(values), check_resonance(values), check_cap(values, recommended),
              check_trims(values, needed, trims), check_match(values), check_polarity(values, sums),
              check_delays(values), *check_limiters(values), check_play_cap(values)]
    if values['topology'] == '2way-sub':
        checks.append(check_sub(values))
    status = worst(item['status'] for item in checks)
    head = {'schema_version': SCHEMA_VERSION, 'applied': False, 'preset': name, 'about': PRESETS[name]['about'],
            'expected_status': PRESETS[name]['expected'], 'overrides': overrides, 'status': status,
            'exit_code': int(status == 'FAIL')}
    fs, cap = values['tweeter_fs_hz'], values['protection_cap_uf']
    corrected, changes = safe_values(values, needed, trims)
    filters, chains = make_filters(corrected)
    report = {
        **head,
        'inputs': {key: value for key, value in values.items()
                   if not key.startswith('sub_') or values['topology'] == '2way-sub'},
        'computed': {
            'tweeter_slope_db_per_octave': slope_db(values['slope']),
            'tweeter_hpf_good_from_hz': tidy(max(FLOOR_HZ, fs_factors(values['slope'])[0] * (fs or 0.0))),
            'tweeter_hpf_to_fs_ratio': None if fs is None else tidy(values['xo_hz'] / fs),
            'recommended_cap': recommended,
            'stated_cap_corner_hz': None if cap is None else tidy(cap_corner_hz(cap, values['tweeter_ohm'])),
            'needed_trims_db': needed, 'trims_db': trims, 'summing': sums},
        'checks': checks,
        'camilladsp': {'filters': filters, 'chains': chains, 'changes': changes},
        'notes': [ILLUSTRATIVE_NOTE, MODEL_NOTE], 'safety_note': SAFETY_NOTE}
    if emit_yaml:
        report['camilladsp_yaml'] = make_yaml(head, checks, corrected, changes, filters, chains)
    return report


# ---- text ----------------------------------------------------------------------------------------
def rows(report):
    """[(label, text)] of the plan."""
    given, figures = report['inputs'], report['computed']
    fs, cap, best = given['tweeter_fs_hz'], given['protection_cap_uf'], figures['recommended_cap']
    yield 'Topology', given['topology']
    yield 'Tweeter high-pass', (f"{given['xo_hz']:.10g} Hz, {given['slope']}" if given['tweeter_hpf_enabled'] else
                                f"none; the crossover is meant to be at {given['xo_hz']:.10g} Hz, {given['slope']}")
    yield 'Good from', f"{figures['tweeter_hpf_good_from_hz']:.10g} Hz"
    yield 'Tweeter Fs', 'unknown' if fs is None else f'{fs:.10g} Hz'
    yield 'Woofer low-pass', f"{given['woofer_lpf_hz']:.10g} Hz, {given['woofer_slope']}"
    if 'sub_xo_hz' in given:
        yield 'Sub crossover', ('none' if given['sub_xo_hz'] is None else f"{given['sub_xo_hz']:.10g} Hz, {SUB_SLOPE}")
    yield 'Protection capacitor', 'none' if cap is None else (
        f"{cap:.10g} uF, {given['cap_type']}, corner {figures['stated_cap_corner_hz']:.0f} Hz")
    yield 'Recommended capacitor', (f"{best['exact_uf']:.3g} uF (formula)" if best['standard_uf'] is None else
                                    f"{best['standard_uf']:g} uF (exactly {best['exact_uf']:.2f} uF)")
    for way, trim in figures['trims_db'].items():
        sensitivity = given[f'{way}_sens_db']
        yield way.capitalize(), (
            f"{'unknown sensitivity' if sensitivity is None else f'{sensitivity:.10g} dB'}, trim {trim:.10g} dB, "
            f"delay {given[f'{way}_delay_ms']:.10g} ms, limiter {given[f'{way}_limiter_dbfs']:.10g} dBFS")
    yield 'Tweeter polarity', given['tweeter_polarity']
    yield 'Play cap', f"{given['play_cap_min']:.10g} minutes"


def as_text(report):
    lines = [f"Preset: {report['preset']} - {report['about']}"]
    if report['overrides']:
        lines.append('Changed by options: ' + ', '.join(given_options(report['overrides'])))
    return '\n'.join([
        *lines, '', *(f'  {label:<24}{text}' for label, text in rows(report)), '', 'Checks:',
        *(f"  [{item['status']}] {item['name']}: {item['message']}" for item in report['checks']), '',
        *(f'Note: {text}' for text in report['notes']), f"Safety: {report['safety_note']}",
        f"Status: {report['status']}"])


def dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def preset_list(as_json):
    if as_json:
        return dump({'schema_version': SCHEMA_VERSION, 'default': DEFAULT_PRESET, 'note': ILLUSTRATIVE_NOTE,
                     'presets': {name: {'about': item['about'], 'expected_status': item['expected'],
                                        'topology': item['values']['topology']} for name, item in PRESETS.items()}})
    return '\n'.join(f"{name:<29}{item['expected']:<6}{item['about']}{' (default)' if name == DEFAULT_PRESET else ''}"
                     for name, item in PRESETS.items())


def render_all(reports, status, as_json, emit_yaml):
    if as_json:
        return dump({'schema_version': SCHEMA_VERSION, 'applied': False, 'status': status,
                     'exit_code': int(status == 'FAIL'), 'presets': reports})
    if emit_yaml:
        return '\n---\n'.join(report['camilladsp_yaml'] for report in reports)
    summary = ['All presets:', *(f"  {report['status']:<6}{report['preset']}" for report in reports),
               f'Status: {status}']
    return f"\n\n{'-' * 80}\n".join([*map(as_text, reports), '\n'.join(summary)])


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    """Prints the text. A reader that has stopped, like head, changes nothing: the verdict still counts."""
    try:
        print(text, flush=True)
    except OSError as error:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())      # so that the exit does not fail again
        if not isinstance(error, BrokenPipeError):
            raise InputError('the output cannot be written') from None


class Parser(argparse.ArgumentParser):
    """One line per error, without the usage."""

    def error(self, message):
        text = ' '.join(''.join(char if char.isprintable() else ' ' for char in str(message)).split())
        self.exit(2, f'error: {text}\n')

    def print_help(self, file=None):
        emit(self.format_help().rstrip())


def option(name):
    return '--' + name.replace('_', '-')


def given_options(overrides):
    """The options as they were written."""
    negated = {('tweeter_hpf_enabled', False): '--no-tweeter-hpf', ('protection_cap_uf', None): '--no-protection-cap'}
    return [negated.get(item, option(item[0])) for item in overrides.items()]


def number(low=-math.inf, high=math.inf, unit='', unknown=False):
    """An argparse type for a plain finite number from ``low`` to ``high``, or also the word unknown."""
    def parse(text):
        if unknown and text == 'unknown':
            return None
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text) \
                or not math.isfinite(float(text)):
            raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
        value = float(text) + 0.0           # no -0.0
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low:g} to {high:g} {unit}')
        return value
    return parse


def build_parser():
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False,
                    usage='%(prog)s [--preset NAME | --all | --list-presets] [--emit-yaml] [--json] [options]')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the plan to start from (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='verify every preset as it is')
    start.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print a cut-only CamillaDSP snippet instead of the report; with JSON, add it')
    parser.add_argument('--format', choices=('text', 'json'), help='output format (default: text)')
    parser.add_argument('--json', action='store_true', help='the same as --format json')

    group = parser.add_argument_group('values that replace those of the preset')

    def add(name, text, where=group, **more):
        # Without a default, only the options that were given are in the result.
        where.add_argument(option(name), default=argparse.SUPPRESS, help=text, **more)

    def add_number(name, text, low, high, unit, where=group, unknown=False):
        add(name, f"{text}, {low:g} to {high:g} {unit}{', or the word unknown' if unknown else ''}", where,
            type=number(low, high, unit, unknown), metavar=unit.upper())

    add('topology', 'with or without a subwoofer', choices=TOPOLOGIES)
    add_number('xo_hz', 'crossover, which is the corner of the tweeter high-pass', 20, 20000, 'Hz')
    add('slope', 'slope of both ways', choices=SLOPES)
    highpass = group.add_mutually_exclusive_group()
    highpass.add_argument('--tweeter-hpf-enabled', action='store_true', default=argparse.SUPPRESS,
                          help='the tweeter has its high-pass')
    highpass.add_argument('--no-tweeter-hpf', dest='tweeter_hpf_enabled', action='store_false',
                          default=argparse.SUPPRESS, help='the tweeter has no high-pass, which is a FAIL')
    add_number('woofer_lpf_hz', 'corner of the woofer low-pass, if it is not that of the tweeter', 20, 20000, 'Hz')
    add('woofer_slope', 'slope of the woofer low-pass, if it is not that of the tweeter', choices=SLOPES)
    add_number('tweeter_fs_hz', 'resonance of the tweeter', 20, MAX_FS_HZ, 'Hz', unknown=True)
    add_number('tweeter_ohm', 'impedance of the tweeter, best at the crossover', *passive.IMPEDANCE_OHM, 'ohm')
    capacitor = group.add_mutually_exclusive_group()
    add_number('protection_cap_uf', 'series capacitor of the tweeter', 0.01, 10000, 'uF', capacitor)
    capacitor.add_argument('--no-protection-cap', dest='protection_cap_uf', action='store_const', const=None,
                           default=argparse.SUPPRESS, help='there is no series capacitor')
    add('cap_type', 'type of that capacitor', choices=passive.CAP_TYPES)
    for way in ('tweeter', 'woofer', 'sub'):
        add_number(f'{way}_sens_db', f'sensitivity of the {way}', *crossover.DRIVER_LIMITS['sensitivity_db'],
                   'dB')
    for way in ('tweeter', 'woofer', 'sub'):
        add_number(f'{way}_trim_db', f'trim of the {way}, if it is not the needed one; above 0 is a FAIL', -100, 40,
                   'dB')
    for way in ('tweeter', 'woofer', 'sub'):
        add_number(f'{way}_delay_ms', f'delay of the {way}, never negative', 0, 1000, 'ms')
    add('tweeter_polarity', 'polarity of the tweeter', choices=phase.POLARITIES)
    add('limiter_dbfs', 'limiter of every way; outside -12.0 to -0.1 dBFS is a FAIL', type=number(), metavar='DBFS')
    for way in ('tweeter', 'woofer', 'sub'):
        add(f'{way}_limiter_dbfs', f'limiter of the {way} alone', type=number(), metavar='DBFS')
    add_number('sub_xo_hz', 'crossover between sub and woofer', 10, 1000, 'Hz')
    add_number('play_cap_min', 'play cap; above 240 is a FAIL', 0.1, 1e6, 'minutes')
    return parser


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    name, every, listing, emit_yaml, form, as_json = (
        overrides.pop(key) for key in ('preset', 'all', 'list_presets', 'emit_yaml', 'format', 'json'))
    if as_json and form == 'text':
        parser.error('--json: does not go with --format text')
    as_json = as_json or form == 'json'
    try:
        if listing and (overrides or emit_yaml):
            raise InputError('--list-presets: goes only with --json or --format')
        if every and overrides:
            raise InputError(f'{given_options(overrides)[0]}: does not go with --all, which verifies the presets as '
                             'they are')
        if listing:
            emit(preset_list(as_json))
            return 0
        reports = [make_report(item, overrides, emit_yaml) for item in
                   (PRESETS if every else (name or DEFAULT_PRESET,))]
        status = worst(report['status'] for report in reports)
        if every:
            emit(render_all(reports, status, as_json, emit_yaml))
        else:
            emit(dump(reports[0]) if as_json else reports[0]['camilladsp_yaml'] if emit_yaml else as_text(reports[0]))
    except InputError as error:
        parser.error(error)                 # exits with 2
    return int(status == 'FAIL')


if __name__ == '__main__':
    sys.exit(main())
