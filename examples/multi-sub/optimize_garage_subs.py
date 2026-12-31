#!/usr/bin/env python3
"""Align two or more garage subwoofers from a JSON file and check the result against the safety limits.

    python3 examples/multi-sub/optimize_garage_subs.py [FILE] [--max-peq N] [--json]

Standard library only. Read-only: it plays nothing, writes nothing and applies nothing. The default file is synthetic
example data. Guide: docs/guides/multi-sub-walkthrough.md

The file is a JSON object:
  measurement       required: the input of garage_audio.multisub_optimizer, with freqs_hz, sub_names and responses
  subs              required: one object per sub, in the order of sub_names, with name, enclosure (ported or sealed),
                    port_tuning_hz (ported only) and optionally cabinet (arguments of design_enclosure)
  description       optional: one line of text
  garage            optional: the payload of evaluate_structure_rattle
  isolation_mounts  optional: the payload of design_isolation_mount
  mains_alignment   optional: the arguments of advise_subwoofer_alignment

Exit status: 0 = every safety limit is kept, 1 = a safety violation, 2 = the file or an option cannot be used.
A rattle or mount finding is advice and does not change the exit status.
"""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.crossover_advisor import MEASUREMENT_CEILING_DBFS, advise_subwoofer_alignment
from garage_audio.enclosure_advisor import audit_enclosure_plan, design_enclosure
from garage_audio.multisub_optimizer import (DELAY_MS, MAX_INPUT_BYTES, MAX_PEQ, SAFETY_RULE, MultisubError,
                                             audit_multisub_plan, optimize_multisub, simulate_multisub_response)
from garage_audio.target_curves import read_json_file
from garage_audio.vibration_advisor import audit_vibration_plan, design_isolation_mount, evaluate_structure_rattle

EXAMPLE = Path(__file__).resolve().parent / 'example-dual-sub-measurements.json'
DEFAULT_MAX_PEQ = 2
MAX_DESCRIPTION = 500

REQUIRED_KEYS = ('measurement', 'subs')
OPTIONAL_KEYS = ('description', 'garage', 'isolation_mounts', 'mains_alignment')
SUB_KEYS = ('name', 'enclosure', 'port_tuning_hz', 'cabinet')
# The alignment, tuning and subsonic filter of a cabinet come from the sub and from the plan.
CABINET_KEYS = ('preset', 'driver', 'vb_liters', 'port', 'input_power_watts', 'target_qtc')
MAINS_KEYS = ('main_distance_m', 'sub_distance_m', 'crossover_hz', 'speed_of_sound_mps', 'measured_phase_diff_deg')


class InputError(ValueError):
    """The file does not have the expected form."""


# ---- input ---------------------------------------------------------------------------------------
def check_object(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise InputError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise InputError(f"{field}: has the unknown key {key[:40]!a}; allowed: {', '.join(allowed)}")
    for key in required:
        if key not in value:
            raise InputError(f'{field}: {key} is missing')
    return value


def check_input(data):
    """Check the wrapper. The advisors check the values that are passed on to them."""
    check_object(data, 'the file', (*REQUIRED_KEYS, *OPTIONAL_KEYS), REQUIRED_KEYS)
    description = data.get('description', '')
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION or not description.isprintable():
        raise InputError(f'description: must be one line of at most {MAX_DESCRIPTION} printable characters')

    measurement = data['measurement']
    if not isinstance(measurement, dict):
        raise InputError('measurement: must be an object')
    for key in ('freqs_hz', 'sub_names', 'responses'):
        if key not in measurement:
            raise InputError(f'measurement: {key} is missing')

    subs = data['subs']
    if not isinstance(subs, list):
        raise InputError('subs: must be a list with one object per sub')
    for index, sub in enumerate(subs):
        field = f'subs[{index}]'
        check_object(sub, field, SUB_KEYS, ('name', 'enclosure'))
        if sub['enclosure'] not in ('ported', 'sealed'):
            raise InputError(f'{field}.enclosure: must be ported or sealed')
        tuned = sub.get('port_tuning_hz') is not None
        if sub['enclosure'] == 'ported' and not tuned:
            raise InputError(f'{field}: a ported sub needs port_tuning_hz, which decides its subsonic high-pass')
        if sub['enclosure'] == 'sealed' and tuned:
            raise InputError(f'{field}: a sealed sub has no port_tuning_hz')
        if 'cabinet' in sub:
            check_object(sub['cabinet'], f'{field}.cabinet', CABINET_KEYS)
    if [sub['name'] for sub in subs] != measurement['sub_names']:
        raise InputError('subs: must name the same subs in the same order as measurement.sub_names')

    if 'mains_alignment' in data:
        check_object(data['mains_alignment'], 'mains_alignment', MAINS_KEYS, MAINS_KEYS[:3])
    for key in ('garage', 'isolation_mounts'):
        if key in data and not isinstance(data[key], dict):
            raise InputError(f'{key}: must be an object')
    return data


# ---- plan and checks -----------------------------------------------------------------------------
def make_plan(data, max_peq):
    tunings = [sub.get('port_tuning_hz') for sub in data['subs']]
    plan = optimize_multisub(data['measurement'], max_peq=max_peq, ported_tuning_hz=tunings)
    for planned, sub in zip(plan['subwoofers'], data['subs']):
        planned['enclosure'] = sub['enclosure']     # the optimizer does not know that a sub is sealed
    plan['safety'] = audit_multisub_plan(plan, ported_tuning_hz=tunings)
    return plan


def seat_ranges(measurement, plan):
    """The lowest and highest level at each seat, before and after. Before has the subsonic protection too."""
    neutral = [{key: sub[key] for key in ('enclosure', 'port_tuning_hz', 'subsonic_hpf')} for sub in plan['subwoofers']]
    before, after = (simulate_multisub_response(measurement, alignment) for alignment in (neutral, plan))
    return [{'name': old['name'], **{f'{when}_{which.__name__}_db': which(seat['level_db'])
                                     for when, seat in (('before', old), ('after', new)) for which in (min, max)}}
            for old, new in zip(before['seats'], after['seats'])]


def check_cabinets(subs, plan):
    """The cabinet of each sub, with the high-pass of the plan. A sub without cabinet data cannot be checked here."""
    results = []
    for sub, planned in zip(subs, plan['subwoofers']):
        if 'cabinet' not in sub:
            results.append({'name': sub['name'], 'verdict': 'skipped'})
            continue
        highpass = planned['subsonic_hpf']
        design = design_enclosure(alignment=sub['enclosure'], fb_hz=sub.get('port_tuning_hz'),
                                  subsonic_hpf_hz=highpass['freq_hz'] if highpass else None, **sub['cabinet'])
        audit = audit_enclosure_plan(design)
        results.append({'name': sub['name'], 'audit_safe': audit['safe'],
                        **{key: design[key] for key in ('verdict', 'safe', 'f3_hz', 'port_velocity_mps', 'subsonic_hpf_hz',
                                                        'max_safe_power_watts', 'warnings', 'violations',
                                                        'recommendations')},
                        'input_power_watts': design['inputs']['input_power_watts']})
    return results


def check_vibration(data, plan):
    """(mounts, rattle), each None if the file has no data for it."""
    mounts = rattle = None
    if 'isolation_mounts' in data:
        mounts = design_isolation_mount(data['isolation_mounts'])
        mounts['audit_ok'] = audit_vibration_plan(data['isolation_mounts'], mounts)['ok']
    if 'garage' in data:
        payload = dict(data['garage'])
        if mounts and payload.get('isolation_used') is True:
            payload.setdefault('natural_frequency_hz', mounts['natural_frequency_hz'])
        corners = [sub['subsonic_hpf']['freq_hz'] for sub in plan['subwoofers'] if sub['subsonic_hpf']]
        if len(corners) == len(plan['subwoofers']):
            payload.setdefault('high_pass_hz', min(corners))
        rattle = evaluate_structure_rattle(payload)
        rattle['audit_ok'] = audit_vibration_plan(payload, rattle)['ok']
    return mounts, rattle


def align_with_mains(data, plan):
    """What the group of subs needs on top of the plan, and the delay that each sub then has in total."""
    if 'mains_alignment' not in data:
        return None
    advice = advise_subwoofer_alignment(**data['mains_alignment'])
    group = advice['total_delay_ms']
    return {'main_delay_ms': group['main'], 'sub_group_delay_ms': group['sub'],
            'sub_group_polarity': advice['recommended_polarity'],
            'sub_total_delay_ms': [round(sub['delay_ms'] + group['sub'], 4) for sub in plan['subwoofers']],
            'explanation': advice['explanation']}


# ---- safety --------------------------------------------------------------------------------------
def within(value, low, high):
    """Whether it is a finite number inside the limits. NaN is outside, and a bool is not a number."""
    try:
        return type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:       # an int that is too large for a float
        return False


def safety_violations(plan, subs, cabinets=(), mains=None):
    """What must never happen, as a list of texts; empty means that every limit is kept.

    The values are read again here instead of trusting only the audit of the optimizer. ``subs`` is the list from the
    file: it decides which subs are ported, whatever the plan says.
    """
    audit = audit_multisub_plan(plan, ported_tuning_hz=[sub.get('port_tuning_hz') for sub in subs])
    found = [f'multisub audit: {text}' for text in audit['violations']]
    if not audit['safe'] and not found:
        found.append('multisub audit: not safe')
    planned = plan.get('subwoofers') if isinstance(plan, dict) else None
    if not isinstance(planned, list) or len(planned) != len(subs) or not all(isinstance(sub, dict) for sub in planned):
        return found + ['the plan does not have one object for each sub']

    def listed(value):          # anything else is already a violation of the audit
        return value if isinstance(value, list) else []

    low, high = DELAY_MS
    bands = [('shared EQ', band) for band in listed(plan.get('shared_peq'))]
    for sub, settings in zip(subs, planned):
        name = sub['name']
        if not within(settings.get('delay_ms'), low, high):
            found.append(f'{name}: the delay is not from {low:g} to {high:g} ms')
        if not within(settings.get('trim_db'), -math.inf, 0):
            found.append(f'{name}: the trim is above 0 dB or not a number')
        if sub['enclosure'] == 'ported' and not settings.get('subsonic_hpf'):
            found.append(f'{name}: a ported sub without a subsonic high-pass')
        bands += [(f'{name}: EQ', band) for band in listed(settings.get('peq'))]
    for where, band in bands:
        if not isinstance(band, dict) or not within(band.get('gain_db'), -math.inf, 0):
            found.append(f'{where}: a gain is above 0 dB or not a number')

    for cabinet in cabinets:
        if cabinet['verdict'] == 'skipped':
            continue
        if cabinet['verdict'] == 'fail' or not cabinet['safe'] or not cabinet['audit_safe']:
            reasons = cabinet['violations'] or ['the enclosure audit failed']
            found += [f"{cabinet['name']}: enclosure: {text}" for text in reasons]
    if mains:
        if not within(mains['main_delay_ms'], 0, math.inf):
            found.append('mains: the delay is negative')
        for sub, total in zip(subs, mains['sub_total_delay_ms']):
            if not within(total, low, high):
                found.append(f"{sub['name']}: with the alignment to the mains the delay is {total:g} ms, not from "
                             f'{low:g} to {high:g} ms')
    return found


def evaluate(data, max_peq=DEFAULT_MAX_PEQ):
    """The whole report for the content of a file, ready for JSON."""
    check_input(data)
    plan = make_plan(data, max_peq)
    cabinets = check_cabinets(data['subs'], plan)
    mounts, rattle = check_vibration(data, plan)
    mains = align_with_mains(data, plan)
    violations = safety_violations(plan, data['subs'], cabinets, mains)
    violations += [f'{name}: the vibration audit failed' for name, result in (('mounts', mounts), ('rattle', rattle))
                   if result and not result['audit_ok']]
    synthetic = data['measurement'].get('source') == 'synthetic' or plan['source']['kind'] == 'synthetic'
    return {
        'ok': not violations, 'applied': False,
        'input': {'description': data.get('description', ''), 'synthetic': synthetic,
                  'sub_names': [sub['name'] for sub in data['subs']], 'seat_names': plan['source']['seat_names'],
                  'points': plan['source']['points'], 'room': plan['source']['room']},
        'plan': plan,
        'seat_to_seat': {'before_db': plan['before']['seat_std_db'], 'after_db': plan['after']['seat_std_db'],
                         'reduction_db': plan['improvement']['seat_std_db_reduction'],
                         'reduction_pct': plan['improvement']['seat_std_pct']},
        'seats': seat_ranges(data['measurement'], plan) if not violations else [],
        'checks': {'multisub_audit': plan['safety'], 'enclosures': cabinets, 'isolation_mounts': mounts,
                   'rattle': rattle, 'mains_alignment': mains},
        'violations': violations, 'safety_rule': SAFETY_RULE}


# ---- report --------------------------------------------------------------------------------------
def section(title):
    print(f'\n== {title} ==')


def print_input(report):
    given = report['input']
    print('Multi-subwoofer report. Read-only: nothing is played, written or applied.')
    section('Input')
    if given['synthetic']:
        print('Data              SYNTHETIC: calculated, not measured. Do not use these settings in a real garage.')
    else:
        print('Data              stated as measured')
    if given['description']:
        print(f"Description       {given['description']}")
    if given['room']:
        print(f"Room              {' x '.join(f'{size:g}' for size in given['room']['dimensions_m'])} m")
    print(f"Subs              {', '.join(given['sub_names'])}")
    print(f"Seats             {', '.join(given['seat_names'])}")
    print(f"Points            {given['points']}, from 20 to 120 Hz")


def print_plan(report):
    plan = report['plan']
    section('Alignment')
    for sub in plan['subwoofers']:
        highpass = sub['subsonic_hpf']
        protection = (f"{highpass['type']}, order {highpass['order']}, {highpass['freq_hz']:g} Hz "
                      f"(port tuned to {sub['port_tuning_hz']:g} Hz)" if highpass else f"none ({sub['enclosure']})")
        print(sub['name'])
        print(f"  delay_ms        {sub['delay_ms']:.2f}")
        print(f"  polarity        {sub['polarity']}")
        print(f"  trim_db         {sub['trim_db']:.2f}")
        print(f'  subsonic HPF    {protection}')
    for band in plan['shared_peq']:
        print(f"EQ, all subs      {band['freq_hz']:g} Hz, {band['gain_db']:g} dB, Q {band['q']:g}")
    if not plan['shared_peq']:
        print('EQ, all subs      none')

    section('Before and after (predicted)')
    before, after, change = plan['before'], plan['after'], report['seat_to_seat']
    print(f"Seat to seat      {before['seat_std_db']:.2f} -> {after['seat_std_db']:.2f} dB: "
          f"{change['reduction_db']:.2f} dB less ({change['reduction_pct']:.1f} %)")
    print(f"Flatness          {before['flatness_std_db']:.2f} -> {after['flatness_std_db']:.2f} dB")
    print(f"Lowest to highest {before['spread_db']:.2f} -> {after['spread_db']:.2f} dB")
    print(f"Level             {after['headroom_delta_db']:+.2f} dB relative to the unaligned subs")
    for seat in report['seats']:
        print(f"  {seat['name']}: {seat['before_min_db']:.1f} to {seat['before_max_db']:.1f} dB before, "
              f"{seat['after_min_db']:.1f} to {seat['after_max_db']:.1f} dB after")

    section('CamillaDSP preview (not applied)')
    for step, sub in zip(plan['camilladsp']['pipeline'], plan['subwoofers']):
        print(f"Preview channel {step['channels'][0]}: {sub['name']}")
        for name in step['names']:
            item = plan['camilladsp']['filters'][name]
            values = ', '.join(f'{key}: {json.dumps(value)}' for key, value in item['parameters'].items())
            print(f"  {name}: {item['type']} {{{values}}}")
    print('Map the channels to your real outputs, and put these filters before the limiter of each output.')


def print_advice(report):
    checks = report['checks']
    section('Ported subs and cabinets')
    for item in checks['enclosures']:
        if item['verdict'] == 'skipped':
            print(f"{item['name']}: not checked, the file has no cabinet data")
            continue
        print(f"{item['name']}: {item['verdict']}, at most {item['max_safe_power_watts']:g} W, "
              f"checked at {item['input_power_watts']:g} W")
        for text in (*item['violations'], *item['warnings'], *item['recommendations']):
            print(f'  - {text}')

    section('Rattle and isolation (advice)')
    for title, item in (('Mounts', checks['isolation_mounts']), ('Rattle', checks['rattle'])):
        if item is None:
            print(f'{title}: not checked, the file has no data for it')
            continue
        print(f"{title}: {item['severity']}")
        for check in item['checks']:
            print(f"  {check['message']}")
        for text in item['recommendations']:
            print(f'  - {text}')

    mains = checks['mains_alignment']
    if mains:
        section('Next: align the group with the mains')
        print(f"Delay for the mains        {mains['main_delay_ms']:.2f} ms")
        print(f"Extra delay for every sub  {mains['sub_group_delay_ms']:.2f} ms")
        if mains['sub_group_polarity'] == 'inverted':
            print('Polarity                   turn the polarity of every sub around')
        print('A first value from the distances. Measure at the crossover before you keep it.')


def print_report(report):
    print_input(report)
    print_plan(report)
    print_advice(report)
    section('Notes')
    for text in (*report['plan']['notes'], *report['checks']['multisub_audit']['warnings']):
        print(f'- {text}')
    print(f'- Measure with sweeps at or below {MEASUREMENT_CEILING_DBFS:g} dBFS.')
    section('Safety')
    print(report['safety_rule'])
    for text in report['violations']:
        print(f'FAILED: {text}')
    if not report['ok']:
        print('Result            FAIL: do not use this plan')
        return
    print('Result            PASS: every delay, gain and subsonic filter is within the limits')
    open_items = [title for title, item in (('rattle', report['checks']['rattle']),
                                            ('mounts', report['checks']['isolation_mounts']))
                  if item and item['severity'] == 'action_required']
    if open_items:
        print(f"Still to do       action required: {' and '.join(open_items)}, see above")


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(description='Align garage subwoofers from a JSON file and check the safety limits.',
                                     epilog='Read-only: nothing is played, written or applied.')
    parser.add_argument('file', nargs='?', default=EXAMPLE, metavar='FILE',
                        help='JSON file (default: the synthetic 2-car garage next to this script)')
    parser.add_argument('--max-peq', type=int, choices=range(MAX_PEQ + 1), default=DEFAULT_MAX_PEQ, metavar='N',
                        help=f'most EQ cuts, the same for all subs, 0 to {MAX_PEQ} (default: {DEFAULT_MAX_PEQ})')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of text')
    args = parser.parse_args(argv)

    try:
        report = evaluate(read_json_file(args.file, 'the file', MAX_INPUT_BYTES), args.max_peq)
    except ValueError as error:     # also the base class of every error of the advisors
        if isinstance(error, MultisubError) and error.code == 'unsafe_plan':
            print(f'Safety violation: {error}', file=sys.stderr)
            return 1
        print(f'Cannot use the input: {error}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_report(report)
    for text in report['violations']:
        print(f'Safety violation: {text}', file=sys.stderr)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
