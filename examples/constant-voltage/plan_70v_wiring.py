#!/usr/bin/env python3
"""70 V line or low impedance? Plans the speaker wiring of a multi-bay garage, workshop, carport or patio.

    python3 examples/constant-voltage/plan_70v_wiring.py --list-presets
    python3 examples/constant-voltage/plan_70v_wiring.py --preset three-bay-patio-driveway-70v
    python3 examples/constant-voltage/plan_70v_wiring.py --preset series-parallel-4x8ohm --run-length-m 25 --awg 12
    python3 examples/constant-voltage/plan_70v_wiring.py --mode 70v --speakers 8 --tap-w 10 --amp-watts 120 --json
    python3 examples/constant-voltage/plan_70v_wiring.py --compare --speakers 4 --speaker-ohm 8 --wiring parallel
    python3 examples/constant-voltage/plan_70v_wiring.py --all

Standard library only. Read-only: no network, no file writes, no audio device; nothing is played or applied. Without
--preset the options change the preset three-bay-patio-driveway-70v. The values of the presets are made-up,
illustrative examples: replace them with those of your own system.

Both modes, with all speakers at the far end of one 2-conductor copper cable, which is the worst case:

    R_cable = 2 * one-way length * ohm per km / 1000      (table of garage_audio.outdoor_zone_advisor, 20 C)
    insertion loss in dB = 20 * log10((Z + R_cable) / Z)  (as in garage_audio.cabling_advisor)

    cable_loss       PASS up to 0.5 dB, WARN up to 1.0 dB, FAIL above: the limits of the cabling advisor
    limiter          PASS from -12.0 to -0.1 dBFS, FAIL for any other number
    play_cap         PASS up to 240 minutes, FAIL above

Mode 70v, a constant-voltage line of 70.7 V:

    load = speakers * tap, and Z = 70.7^2 / load
    tap_headroom     PASS up to 80 % of the amplifier rating, WARN up to 100 %, FAIL above
    transformer_hpf  PASS from 60 Hz, WARN from 50 Hz, FAIL below 50 Hz or without a high-pass. Sub-bass saturates the
                     iron cores of the 70 V transformers, which then overload and overheat the amplifier. The outdoor
                     zone advisor has the laxer limits of 50 and 40 Hz; those of this script count here.

Mode low-z, 4, 8 or 16 ohm speakers without transformers:

    Z = speaker (direct, one speaker), speaker / N (parallel), speaker * N (series), or speaker * N / 4
    (series-parallel: two parallel branches with N / 2 speakers in series each, so N has to be even)
    amp_load         FAIL if Z is below the smallest load the amplifier is rated for; equal is a PASS
    damping_factor   Z / R_cable of the cable alone: WARN below 20, which is a cable above 5 % of the load
    The high-pass is shown but not judged, since there is no transformer.

Power per speaker is an estimate at full amplifier power. For low-z it is amplifier power * Z / (Z + R_cable) / N, the
rating being the one into the load Z. On the line it is tap * (Z / (Z + R_cable))^2.

--compare judges both modes with the same speaker count, run, gauge and amplifier rating. The better one has the better
status, or with the same status the lower cable loss. The status of a comparison is that of the better one, so it only
fails if neither can be used.

The status is the worst one of the checks. Exactly on a limit counts as the better status. The CamillaDSP snippet is a
sample high-pass and cut-only: it has no gain, and no gain_db above 0.0 belongs in this protection.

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
from garage_audio.cabling_advisor import ACTION_LOSS_DB, MAX_LOSS_DB, MAX_RESISTANCE_RATIO  # noqa: E402
from garage_audio.outdoor_zone_advisor import COPPER_OHM_PER_KM, LINE_LIMITS, MAX_TAPS  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
MODES = ('70v', 'low-z')
AWGS = (10, 12, 14, 16, 18, 20)
SPEAKER_OHMS = (4.0, 8.0, 16.0)
WIRINGS = ('direct', 'single', 'parallel', 'series', 'series-parallel')     # single is another name for direct

LINE_VOLTAGE = 70.7
TARGET_UTILIZATION, MAX_UTILIZATION = 0.80, 1.00
GOOD_HPF_HZ, MIN_HPF_HZ = 60.0, 50.0
SAMPLE_LOW_Z_HPF_HZ = 40.0                  # of the snippet, if a low-z plan has no high-pass
MIN_DAMPING_FACTOR = 1 / MAX_RESISTANCE_RATIO
LIMITER_DBFS = (-12.0, -0.1)
MAX_PLAY_CAP_MIN = 240.0
RELATIVE_TOLERANCE = 1e-9                   # a rounding error of the arithmetic must not decide

ILLUSTRATIVE_NOTE = 'The values of the presets are made-up, illustrative examples; use those of your own system.'
SAFETY_NOTE = ('Read-only: nothing was played, written or applied. A 70 V line can give a shock: switch the amplifier '
               'off and unplug it before you touch the wiring, and follow the local electrical code.')
EQ_NOTE = 'Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.'

DEFAULT_PRESET = 'three-bay-patio-driveway-70v'
COMMON = {'limiter_dbfs': -1.0, 'play_cap_min': 120.0}


def preset(description, mode, speakers, run_length_m, awg, amp_watts, tap_w, hpf_hz, speaker_ohm, wiring, amp_min_ohm):
    """Every preset has the values of both modes, so that --mode and --compare work with it."""
    return description, {
        'mode': mode, 'speakers': speakers, 'run_length_m': run_length_m, 'awg': awg, 'amp_watts': amp_watts,
        'tap_w': tap_w, 'hpf_hz': hpf_hz, 'speaker_ohm': speaker_ohm, 'wiring': wiring, 'amp_min_ohm': amp_min_ohm,
        **COMMON}


PRESETS = {
    'two-bay-shop-4x16ohm-parallel': preset(
        'Two-bay shop: four 16 ohm speakers in parallel on a short run',
        'low-z', 4, 10.0, 12, 200.0, 30.0, 60.0, 16.0, 'parallel', 4.0),
    'three-bay-patio-driveway-70v': preset(
        'Three bays, patio and driveway: six 15 W taps on a 50 m line',
        '70v', 6, 50.0, 14, 120.0, 15.0, 60.0, 8.0, 'parallel', 4.0),
    'outdoor-eave-patio-70v': preset(
        'Eave and patio zone: four 10 W taps on a 35 m line',
        '70v', 4, 35.0, 16, 60.0, 10.0, 70.0, 8.0, 'series-parallel', 4.0),
    'series-parallel-4x8ohm': preset(
        'One large bay: two parallel branches with two 8 ohm speakers in series each',
        'low-z', 4, 15.0, 14, 150.0, 25.0, 60.0, 8.0, 'series-parallel', 4.0),
    'carport-70v-tight-headroom': preset(
        'Carport: the taps take 90 % of the amplifier',
        '70v', 6, 30.0, 14, 100.0, 15.0, 60.0, 8.0, 'parallel', 4.0),
    'three-bay-70v-hpf-55hz': preset(
        'Three bays: high-pass at 55 Hz, below the recommended 60 Hz',
        '70v', 6, 40.0, 14, 120.0, 15.0, 55.0, 8.0, 'series-parallel', 4.0),
    'detached-shop-long-low-z': preset(
        'Detached workshop: one 8 ohm speaker on a long, thin low-impedance run',
        'low-z', 1, 30.0, 16, 100.0, 60.0, 60.0, 8.0, 'direct', 4.0),
    'workshop-70v-overloaded-taps': preset(
        'What not to do: 240 W of taps on a 200 W amplifier',
        '70v', 8, 40.0, 12, 200.0, 30.0, 60.0, 8.0, 'series-parallel', 4.0),
    'detached-workshop-70v-no-hpf': preset(
        'What not to do: a 70 V line without a high-pass',
        '70v', 4, 60.0, 14, 120.0, 20.0, None, 8.0, 'series-parallel', 4.0),
    'four-4ohm-parallel-overload': preset(
        'What not to do: four 4 ohm speakers in parallel on an amplifier rated down to 2 ohm',
        'low-z', 4, 3.0, 12, 200.0, 30.0, 60.0, 4.0, 'parallel', 2.0),
}
SHARED = ('speakers', 'run_length_m', 'awg', 'amp_watts')
MODE_INPUTS = {'70v': (*SHARED, 'tap_w', 'hpf_hz', *COMMON),
               'low-z': (*SHARED, 'speaker_ohm', 'wiring', 'amp_min_ohm', 'hpf_hz', *COMMON)}


class InputError(ValueError):
    """Values that cannot be planned."""


# ---- electrics -----------------------------------------------------------------------------------
def at_most(value, limit):
    return value <= limit or math.isclose(value, limit, rel_tol=RELATIVE_TOLERANCE)


def at_least(value, limit):
    return value >= limit or math.isclose(value, limit, rel_tol=RELATIVE_TOLERANCE)


def cable_ohm(length_m, awg):
    """There and back: twice the one-way length."""
    return 2 * length_m * COPPER_OHM_PER_KM[awg] / 1000


def insertion_loss_db(load_ohm, wire_ohm):
    return 20 * math.log10((load_ohm + wire_ohm) / load_ohm)


def line_impedance(total_tap_w):
    return LINE_VOLTAGE ** 2 / total_tap_w


def net_impedance(speaker_ohm, count, wiring):
    """What the amplifier sees, without the cable."""
    if wiring in ('direct', 'single'):
        if count != 1:
            raise InputError(f'--wiring {wiring}: connects one speaker and not {count}; use parallel, series or '
                             'series-parallel')
        return speaker_ohm
    if wiring == 'parallel':
        return speaker_ohm / count
    if wiring == 'series':
        return speaker_ohm * count
    if count < 2 or count % 2:
        raise InputError(f'--wiring series-parallel: needs an even number of speakers, 2 or more, and not {count}, '
                         'because it has two equal branches in parallel')
    return speaker_ohm * count / 4


# ---- checks --------------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=STATUSES.index)


def check(name, status, message):
    return {'name': name, 'status': status, 'message': message}


def check_headroom(total, amp):
    message = f'{total:g} W of taps are {100 * total / amp:.2f} % of the {amp:g} W amplifier'
    if at_most(total, TARGET_UTILIZATION * amp):
        return check('tap_headroom', 'PASS', f'{message}; at least 20 % are in reserve.')
    if at_most(total, MAX_UTILIZATION * amp):
        return check('tap_headroom', 'WARN', f'{message}; keep them at or below 80 %, which is '
                                             f'{TARGET_UTILIZATION * amp:g} W.')
    return check('tap_headroom', 'FAIL', f'{message}: it is overloaded. Use lower taps, fewer speakers or an amplifier '
                                         f'of at least {total / TARGET_UTILIZATION:g} W.')


def check_hpf(hpf):
    if hpf is None:
        return check('transformer_hpf', 'FAIL', 'There is no high-pass. Sub-bass saturates the 70 V transformer cores '
                                                'and overheats the amplifier; set one at 60 Hz or above.')
    if hpf >= GOOD_HPF_HZ:
        return check('transformer_hpf', 'PASS', f'The high-pass at {hpf:.10g} Hz keeps sub-bass out of the '
                                                'transformers.')
    if hpf >= MIN_HPF_HZ:
        return check('transformer_hpf', 'WARN', f'The high-pass at {hpf:.10g} Hz is marginal; 60 Hz or above is '
                                                'recommended.')
    return check('transformer_hpf', 'FAIL', f'The high-pass at {hpf:.10g} Hz is below 50 Hz. Sub-bass saturates the '
                                            '70 V transformer cores and overheats the amplifier; set 60 Hz or above.')


def check_loss(loss):
    message = f'The cable costs {loss:.3f} dB'
    if at_most(loss, MAX_LOSS_DB):
        return check('cable_loss', 'PASS', f'{message}, at most {MAX_LOSS_DB:g} dB.')
    if at_most(loss, ACTION_LOSS_DB):
        return check('cable_loss', 'WARN', f'{message}, more than {MAX_LOSS_DB:g} dB; a thicker or shorter cable is '
                                           'better.')
    return check('cable_loss', 'FAIL', f'{message}, more than {ACTION_LOSS_DB:g} dB. Use a thicker or shorter cable, '
                                       'or a load of higher impedance.')


def check_amp_load(net, minimum):
    if at_least(net, minimum):
        return check('amp_load', 'PASS', f'The load of {net:.4g} ohm is not below the {minimum:g} ohm the amplifier is '
                                         'rated for.')
    return check('amp_load', 'FAIL', f'The load of {net:.4g} ohm is below the {minimum:g} ohm the amplifier is rated '
                                     'for: it can overheat or shut down. Use another wiring, other speakers or a '
                                     '70 V line.')


def check_damping(factor):
    if at_least(factor, MIN_DAMPING_FACTOR):
        return check('damping_factor', 'PASS', f'The cable allows a damping factor of {factor:.1f}, at least '
                                               f'{MIN_DAMPING_FACTOR:g}.')
    return check('damping_factor', 'WARN', f'The cable limits the damping factor to {factor:.1f}, below '
                                           f'{MIN_DAMPING_FACTOR:g}: the bass gets looser.')


def check_safety(limiter, cap):
    low, high = LIMITER_DBFS
    inside = low <= limiter <= high
    yield check('limiter', 'PASS' if inside else 'FAIL',
                f"The limiter at {limiter:.10g} dBFS is {'within' if inside else 'outside'} {low} to {high} dBFS.")
    inside = cap <= MAX_PLAY_CAP_MIN
    yield check('play_cap', 'PASS' if inside else 'FAIL',
                f"The play cap of {cap:.10g} minutes is {'within' if inside else 'above'} the {MAX_PLAY_CAP_MIN:g} "
                'minute limit.')


# ---- plan ----------------------------------------------------------------------------------------
def snippet(mode, hpf):
    """A sample high-pass for CamillaDSP. A Highpass has no gain, so it can only cut."""
    if mode == '70v':
        freq = max(hpf or 0.0, GOOD_HPF_HZ)
        purpose = '70 V transformer protection, never below 60 Hz'
    else:
        freq = hpf or SAMPLE_LOW_Z_HPF_HZ
        purpose = 'speaker protection' if hpf else 'optional speaker protection; the plan itself has no high-pass'
    text = '\n'.join((
        f'# Sample high-pass: {purpose}.',
        '# Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.',
        '# Set the channels to those that feed this zone, and keep the limiter as the last step.',
        'filters:',
        '  zone_highpass:',
        '    type: Biquad',
        '    parameters:',
        '      type: Highpass',
        f'      freq: {freq!r}',
        '      q: 0.7071',
        'pipeline:',
        '  - type: Filter',
        '    channels: [0, 1]',
        '    names: [zone_highpass]'))
    return {'highpass_hz': freq, 'cut_only': True, 'max_gain_db': 0.0, 'snippet': text}


def tidy(value):
    return round(value, 6) if type(value) is float else value


def make_plan(values, mode):
    """The plan of one mode, ready for JSON."""
    count, amp = values['speakers'], values['amp_watts']
    wire = cable_ohm(values['run_length_m'], values['awg'])
    if mode == '70v':
        total = count * values['tap_w']
        load = line_impedance(total)
        share = load / (load + wire)
        figures = {'total_tap_w': total, 'amp_utilization_pct': 100 * total / amp, 'recommended_amp_w':
                   total / TARGET_UTILIZATION, 'power_per_speaker_w': values['tap_w'] * share ** 2}
        checks = [check_headroom(total, amp), check_hpf(values['hpf_hz'])]
        largest_wire_ratio = math.inf
    else:
        load = net_impedance(values['speaker_ohm'], count, values['wiring'])
        share = load / (load + wire)
        figures = {'damping_factor': load / wire, 'delivered_power_pct': 100 * share,
                   'power_per_speaker_w': amp * share / count}
        checks = [check_amp_load(load, values['amp_min_ohm']), check_damping(load / wire)]
        largest_wire_ratio = MAX_RESISTANCE_RATIO
    loss = insertion_loss_db(load, wire)
    checks += [check_loss(loss), *check_safety(values['limiter_dbfs'], values['play_cap_min'])]

    def thick_enough(awg):
        ohm = cable_ohm(values['run_length_m'], awg)
        return at_most(insertion_loss_db(load, ohm), MAX_LOSS_DB) and at_most(ohm / load, largest_wire_ratio)

    figures = {'load_impedance_ohm': load, 'cable_resistance_ohm': wire, 'cable_loss_db': loss, **figures,
               'thinnest_good_awg': max(filter(thick_enough, AWGS), default=None)}
    status = worst(item['status'] for item in checks)
    return {'mode': mode, 'status': status, 'inputs': {name: values[name] for name in MODE_INPUTS[mode]},
            'computed': {name: tidy(value) for name, value in figures.items()}, 'checks': checks,
            'camilladsp': snippet(mode, values['hpf_hz'])}


def better_of(plans):
    """(mode or None, reason)."""
    line, low = plans['70v'], plans['low-z']
    states = f"70v is {line['status']} and low-z is {low['status']}"
    if line['status'] == low['status'] == 'FAIL':
        return None, 'Neither can be used as it is: both FAIL.'
    if line['status'] != low['status']:
        return min(plans, key=lambda mode: STATUSES.index(plans[mode]['status'])), f'{states}.'
    losses = {mode: plan['computed']['cable_loss_db'] for mode, plan in plans.items()}
    if losses['70v'] == losses['low-z']:
        return None, f'{states}, with the same cable loss: a tie.'
    mode = min(losses, key=losses.get)
    return mode, f"{states}; {mode} loses less in the cable ({losses[mode]:.3f} dB, not {max(losses.values()):.3f} dB)."


def make_report(name, overrides, compare=False):
    """The whole report of one preset, ready for JSON."""
    description, base = PRESETS[name]
    values = {**base, **overrides}
    values['wiring'] = 'direct' if values['wiring'] == 'single' else values['wiring']
    head = {'schema_version': SCHEMA_VERSION, 'applied': False, 'preset': name, 'description': description,
            'overrides': overrides}
    limits = {'limiter_dbfs': values['limiter_dbfs'], 'limiter_range_dbfs': list(LIMITER_DBFS),
              'play_cap_min': values['play_cap_min'], 'max_play_cap_min': MAX_PLAY_CAP_MIN, 'eq': EQ_NOTE,
              'note': SAFETY_NOTE}
    notes = [ILLUSTRATIVE_NOTE]
    if compare:
        plans = {mode: make_plan(values, mode) for mode in MODES}
        better, reason = better_of(plans)
        status = min((plan['status'] for plan in plans.values()), key=STATUSES.index)
        notes.append('The status is that of the better mode; it is FAIL only if neither mode can be used.')
        if 'mode' in overrides:
            notes.append('--mode changes nothing here: a comparison always shows both modes.')
        body = {'mode': 'compare', 'plans': plans, 'better': better, 'reason': reason}
    else:
        body = make_plan(values, values['mode'])
        status = body['status']
        unused = [option(key) for key in overrides if key != 'mode' and key not in MODE_INPUTS[values['mode']]]
        if unused:
            notes.append(f"Not used in the mode {values['mode']}: {', '.join(unused)}.")
        if values['mode'] == 'low-z':
            notes.append('The high-pass is not judged: low-impedance speakers have no line transformer.')
    return {**head, **body, 'status': status, 'exit_code': int(status == 'FAIL'), 'safety': limits, 'notes': notes}


# ---- text ----------------------------------------------------------------------------------------
def hertz(value):
    return 'none' if value is None else f'{value:g} Hz'


def gauge(value):
    return f'none of {AWGS[0]} to {AWGS[-1]} AWG' if value is None else f'{value} AWG'


def rows(plan):
    """[(label, text)] of one plan."""
    given, figures = plan['inputs'], plan['computed']
    yield 'Speakers', str(given['speakers'])
    if plan['mode'] == '70v':
        yield 'Tap per speaker', f"{given['tap_w']:g} W"
        yield 'Sum of the taps', f"{figures['total_tap_w']:g} W"
    else:
        yield 'Speaker impedance', f"{given['speaker_ohm']:g} ohm"
        yield 'Wiring', given['wiring']
    yield 'Amplifier rating', f"{given['amp_watts']:g} W"
    if plan['mode'] == '70v':
        yield 'Amplifier utilization', f"{figures['amp_utilization_pct']:.1f} %"
        yield 'Amplifier for 20 % reserve', f"{figures['recommended_amp_w']:.1f} W"
    else:
        yield 'Smallest amplifier load', f"{given['amp_min_ohm']:g} ohm"
    yield 'Load impedance', f"{figures['load_impedance_ohm']:.3f} ohm"
    yield 'Cable', f"{given['run_length_m']:g} m one way, {given['awg']} AWG copper"
    yield 'Cable resistance', f"{figures['cable_resistance_ohm']:.4f} ohm there and back"
    yield 'Cable insertion loss', f"{figures['cable_loss_db']:.3f} dB"
    yield 'Thinnest good cable', gauge(figures['thinnest_good_awg'])
    if plan['mode'] == 'low-z':
        yield 'Damping factor of the cable', f"{figures['damping_factor']:.1f}"
        yield 'Power reaching the speakers', f"{figures['delivered_power_pct']:.1f} %"
    yield 'Power per speaker', f"{figures['power_per_speaker_w']:.1f} W"
    yield 'High-pass', hertz(given['hpf_hz'])
    yield 'Limiter', f"{given['limiter_dbfs']:g} dBFS"
    yield 'Play cap', f"{given['play_cap_min']:g} minutes"


def check_lines(plan):
    return [f"  [{item['status']}] {item['name']}: {item['message']}" for item in plan['checks']]


def snippet_lines(plan):
    return ['CamillaDSP sample (cut-only, not applied):',
            *(f'  {line}' for line in plan['camilladsp']['snippet'].splitlines())]


def compare_lines(plans):
    line, low = plans['70v'], plans['low-z']
    given = {**low['inputs'], **line['inputs']}
    yield (f"Same for both: {given['speakers']} speaker(s), {given['run_length_m']:g} m one way, {given['awg']} AWG "
           f"copper, {given['amp_watts']:g} W amplifier")
    yield f"70v: {given['tap_w']:g} W taps, high-pass {hertz(given['hpf_hz'])}"
    yield (f"low-z: {given['speaker_ohm']:g} ohm speakers, {given['wiring']}, amplifier rated down to "
           f"{given['amp_min_ohm']:g} ohm")
    yield ''

    def state(plan, name):
        return next(item['status'] for item in plan['checks'] if item['name'] == name)

    def figure(name, form, unit):
        return [f"{plan['computed'][name]:{form}} {unit}" for plan in (line, low)]

    for row in (('', '70v', 'low-z'),
                ('Load impedance', *figure('load_impedance_ohm', '.3f', 'ohm')),
                ('Cable resistance', *figure('cable_resistance_ohm', '.4f', 'ohm')),
                ('Cable insertion loss', *figure('cable_loss_db', '.3f', 'dB')),
                ('Cable loss check', state(line, 'cable_loss'), state(low, 'cable_loss')),
                ('Amplifier load check', state(line, 'tap_headroom'), state(low, 'amp_load')),
                ('Power per speaker', *figure('power_per_speaker_w', '.1f', 'W')),
                ('Status of the mode', line['status'], low['status'])):
        yield '  {:<24}{:>16}{:>16}'.format(*row)
    for mode, plan in plans.items():
        yield from ('', f'Checks of {mode}:', *check_lines(plan))


def as_text(report):
    compare = report['mode'] == 'compare'
    lines = [f"Preset: {report['preset']} - {report['description']}"]
    if report['overrides']:
        lines.append('Changed by options: ' + ', '.join(map(option, report['overrides'])))
    lines += [f"Mode: {report['mode']}", '']
    if compare:
        lines += [*compare_lines(report['plans']), '', f"Better: {report['better'] or 'none'}. {report['reason']}"]
        shown = report['plans']['70v']
    else:
        lines += [*(f'  {label:<29}{text}' for label, text in rows(report)), '', 'Checks:', *check_lines(report)]
        shown = report
    return '\n'.join([*lines, '', *snippet_lines(shown), '', f'EQ: {EQ_NOTE}',
                      *(f'Note: {text}' for text in report['notes']), f'Safety: {SAFETY_NOTE}',
                      f"Status: {report['status']}"])


def preset_list(as_json):
    if as_json:
        return dump({'default': DEFAULT_PRESET, 'note': ILLUSTRATIVE_NOTE, 'presets': {
            name: {'description': text, 'mode': values['mode']} for name, (text, values) in PRESETS.items()}})
    return '\n'.join(f"{name:<31}{values['mode']:<7}{text}{' (default)' if name == DEFAULT_PRESET else ''}"
                     for name, (text, values) in PRESETS.items())


def dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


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


def number(low=-math.inf, high=math.inf, unit='', zero=False):
    """An argparse type for a plain finite number from ``low`` to ``high``, or also 0."""
    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text) \
                or not math.isfinite(float(text)):
            raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
        value = float(text) + 0.0           # no -0.0
        if not low <= value <= high and not (zero and value == 0):
            raise argparse.ArgumentTypeError(f"must be {'0 or ' if zero else ''}from {low:g} to {high:g} {unit}")
        return value
    return parse


def one_of(allowed, unit):
    def parse(text):
        value = number()(text)
        if value not in allowed:
            raise argparse.ArgumentTypeError(f"must be one of {', '.join(f'{item:g}' for item in allowed)} {unit}")
        return type(allowed[0])(value)
    return parse


def whole(low, high):
    def parse(text):
        if not re.fullmatch(r'[0-9]{1,9}', text) or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f'must be a whole number from {low} to {high}, not {text[:40]!r}')
        return int(text)
    return parse


def build_parser():
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False,
                    usage='%(prog)s [--preset NAME | --all | --list-presets] [--compare] [--json] [options]')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the system to start from (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='plan every preset, with the other options applied to each')
    start.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--compare', action='store_true', help='70v and low-z side by side')
    parser.add_argument('--format', choices=('text', 'json'), help='output format (default: text)')
    parser.add_argument('--json', action='store_true', help='the same as --format json')

    group = parser.add_argument_group('values that replace those of the preset')

    def add(name, text, **more):
        # Without a default, only the options that were given are in the result.
        group.add_argument(option(name), default=argparse.SUPPRESS, help=text, **more)

    def add_number(name, text, limits, unit):
        add(name, f'{text}, {limits[0]:g} to {limits[1]:g} {unit}', type=number(*limits, unit), metavar=unit.upper())

    add('mode', 'constant-voltage line or low impedance', choices=MODES)
    add('speakers', f'number of speakers, 1 to {MAX_TAPS}', type=whole(1, MAX_TAPS), metavar='N')
    add_number('amp_watts', 'amplifier rating', LINE_LIMITS['amp_rated_watts'], 'W')
    add_number('run_length_m', 'cable length one way', LINE_LIMITS['cable_length_m'], 'm')
    add('awg', f"copper wire gauge: {', '.join(map(str, AWGS))}", type=one_of(AWGS, 'AWG'), metavar='AWG')
    add_number('tap_w', '70v: tap of every speaker', LINE_LIMITS['tap_watts_list'], 'W')
    high_pass = group.add_mutually_exclusive_group()
    low, high = LINE_LIMITS['hpf_hz']
    high_pass.add_argument('--hpf-hz', default=argparse.SUPPRESS, type=number(low, high, 'Hz', zero=True), metavar='HZ',
                           help=f'high-pass, {low:g} to {high:g} Hz, or 0 for none')
    high_pass.add_argument('--no-hpf', dest='hpf_hz', action='store_const', const=0.0, default=argparse.SUPPRESS,
                           help='no high-pass, which fails for 70v')
    add('speaker_ohm', 'low-z: nominal impedance of every speaker: 4, 8 or 16 ohm', type=one_of(SPEAKER_OHMS, 'ohm'),
        metavar='OHM')
    add('wiring', 'low-z: how the speakers are connected; single is the same as direct', choices=WIRINGS)
    add_number('amp_min_ohm', 'low-z: smallest load the amplifier is rated for', (0.5, 100.0), 'ohm')
    add('limiter_dbfs', 'limiter level; outside -12.0 to -0.1 dBFS is a FAIL', type=number(), metavar='DBFS')
    add('play_cap_min', 'play cap in minutes; above 240 is a FAIL', type=number(0.1, 1e6, 'minutes'),
        metavar='MINUTES')
    return parser


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    name, every, listing, compare, form, as_json = (
        overrides.pop(key) for key in ('preset', 'all', 'list_presets', 'compare', 'format', 'json'))
    if as_json and form == 'text':
        parser.error('--json: does not go with --format text')
    as_json = as_json or form == 'json'
    if 'hpf_hz' in overrides:
        overrides['hpf_hz'] = overrides['hpf_hz'] or None
    try:
        if listing:
            if compare or overrides:
                raise InputError('--list-presets: goes only with --json or --format')
            emit(preset_list(as_json))
            return 0
        names = tuple(PRESETS) if every else (name or DEFAULT_PRESET,)
        reports = []
        for item in names:
            try:
                reports.append(make_report(item, overrides, compare))
            except InputError as error:
                raise InputError(f'{error} (preset {item})' if every else str(error)) from None
        status = worst(report['status'] for report in reports)
        if every:
            emit(dump({'schema_version': SCHEMA_VERSION, 'applied': False, 'status': status,
                       'exit_code': int(status == 'FAIL'), 'presets': reports}) if as_json else
                 f"\n\n{'-' * 80}\n".join([*map(as_text, reports), f'All presets, the worst status counts.\n'
                                                                   f'Status: {status}']))
        else:
            emit(dump(reports[0]) if as_json else as_text(reports[0]))
    except InputError as error:
        parser.error(error)                 # exits with 2
    return int(status == 'FAIL')


if __name__ == '__main__':
    sys.exit(main())
