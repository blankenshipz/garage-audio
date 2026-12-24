#!/usr/bin/env python3
"""Design an active 2-way bi-amp system and check it against the safety limits.

    python3 examples/biamp/design_biamp_system.py [--crossover-hz HZ] [--tweeter-fs-hz HZ] [...] [--json]

Standard library only. Read-only: it plays nothing, writes nothing and applies nothing. The default values are an
example, not your speakers. Guide: docs/guides/active-biamp-guide.md

It makes three plans and audits each one:
  crossover   garage_audio.crossover_advisor: tweeter high-pass, woofer low-pass, cut-only trims and polarity
  capacitor   garage_audio.passive_crossover_advisor: the series capacitor in the wire to each tweeter
  limiters    garage_audio.limiter_advisor: one ceiling for the tweeters and one for the woofers

A crossover below 800 Hz is rejected, not raised. One from 800 Hz up that is below twice the resonance of the tweeter is
raised to that floor, and the report says so.

Exit status: 0 = every check passed, 1 = unsafe or impossible design, 2 = an option cannot be used.
"""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.crossover_advisor import (DRIVER_LIMITS, IDENTIFY_CEILING_DBFS, MEASUREMENT_CEILING_DBFS, SLOPES,
                                            TWEETER_FS_FACTOR, TWEETER_HPF_FLOOR_HZ, TWEETER_HPF_MAX_HZ,
                                            advise_crossover, audit_crossover_plan)
from garage_audio.limiter_advisor import (AMP_GAIN_DB, IMPEDANCE_OHMS, NEAR_FULL_SCALE_DB, POWER_W,
                                          WORKER_MIN_LIMITER_DB, audit_limiter_plan, design_limiter_plan)
from garage_audio.passive_crossover_advisor import (AMP_W, CAP_TYPES, audit_passive_network,
                                                    size_tweeter_protection_cap)

TOPOLOGY = 'biamp-2way'
USABLE_VERDICTS = ('suitable', 'improve')
SENSITIVITY_DB = DRIVER_LIMITS['sensitivity_db']
POWER = (POWER_W[0], AMP_W[1])      # the range that the limiter and the capacitor advisor both take
# Option: (default, lowest, highest, unit, help). The advisors take every value in these ranges.
NUMBERS = {
    'crossover_hz': (2000.0, None, TWEETER_HPF_MAX_HZ, 'Hz', 'crossover; below 800 Hz it is rejected'),
    'tweeter_impedance_ohm': (8.0, *IMPEDANCE_OHMS, 'ohm', 'impedance of the tweeter, best measured at the crossover'),
    'tweeter_fs_hz': (900.0, *DRIVER_LIMITS['fs_hz'], 'Hz', 'resonance of the tweeter; the floor is twice that'),
    'tweeter_f_low_hz': (1800.0, *DRIVER_LIMITS['f_low_hz'], 'Hz', 'where the usable range of the tweeter starts'),
    'tweeter_sensitivity_db': (90.0, *SENSITIVITY_DB, 'dB', 'sensitivity of the tweeter'),
    'tweeter_rms_watts': (40.0, *POWER, 'W', 'continuous rating of the tweeter'),
    'woofer_impedance_ohm': (8.0, *IMPEDANCE_OHMS, 'ohm', 'impedance of the woofer'),
    'woofer_f_high_hz': (3000.0, *DRIVER_LIMITS['f_high_hz'], 'Hz', 'where the usable range of the woofer ends'),
    'woofer_sensitivity_db': (86.0, *SENSITIVITY_DB, 'dB', 'sensitivity of the woofer'),
    'woofer_rms_watts': (80.0, *POWER, 'W', 'continuous rating of the woofer'),
    'amp_watts': (50.0, *POWER, 'W', 'power of one amplifier channel into its driver'),
    'amp_gain_db': (26.0, *AMP_GAIN_DB, 'dB', 'voltage gain of the amplifier'),
    'dac_vrms': (2.0, 0.001, 100.0, 'Vrms', 'output of the DAC at 0 dBFS, after an analog pad if there is one'),
}
SAFETY_RULE = (f'Tweeter high-pass at least {TWEETER_HPF_FLOOR_HZ:g} Hz and twice the resonance, cuts only, a '
               'capacitor in series with each tweeter, and a limiter last on every output.')


# ---- input ---------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def number(low, high, unit):
    """An argparse type for a finite number from ``low`` to ``high``; without ``low`` it must be above 0."""
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError('must be a number') from None
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError('must be a finite number')
        if value > high or (value <= 0 if low is None else value < low):
            raise argparse.ArgumentTypeError(f"must be {'above 0' if low is None else f'from {low:g}'} "
                                             f"{'and at most' if low is None else 'to'} {high:g} {unit}")
        return value
    return parse


def parse_options(argv):
    """(the values, the names of the numbers that were not given, whether JSON is wanted)."""
    parser = argparse.ArgumentParser(description='Design an active 2-way bi-amp system and check the safety limits.',
                                     epilog='Read-only: nothing is played, written or applied. Exit status: 0 = every '
                                            'check passed, 1 = unsafe or impossible design, 2 = an option cannot be '
                                            'used.',
                                     allow_abbrev=False)
    for name, (default, low, high, unit, text) in NUMBERS.items():
        parser.add_argument(option(name), type=number(low, high, unit), metavar=unit.upper(),
                            help=f'{text} (default: {default:g})')
    parser.add_argument('--slope', choices=tuple(SLOPES), default='LR4',
                        help='both sides of the crossover (default: LR4, 24 dB per octave)')
    parser.add_argument('--cap-type', choices=CAP_TYPES, default='polypropylene_film',
                        help='type of the protection capacitor (default: polypropylene_film)')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of text')
    values = vars(parser.parse_args(argv))
    as_json = values.pop('json')
    missing = [name for name in NUMBERS if values[name] is None]
    values.update({name: NUMBERS[name][0] for name in missing})
    return values, missing, as_json


# ---- plans ---------------------------------------------------------------------------------------
def make_plans(values):
    """The three plans. The capacitor and the tweeter limiter follow the corner that the first plan chose."""
    crossover = advise_crossover(
        TOPOLOGY, slope=values['slope'], requested_tweeter_hz=values['crossover_hz'],
        main_driver={'name': 'woofer', 'sensitivity_db': values['woofer_sensitivity_db'],
                     'f_high_hz': values['woofer_f_high_hz']},
        tweeter_driver={'name': 'tweeter', 'sensitivity_db': values['tweeter_sensitivity_db'],
                        'fs_hz': values['tweeter_fs_hz'], 'f_low_hz': values['tweeter_f_low_hz']})
    corner = crossover['crossovers']['tweeter_hz']
    capacitor = size_tweeter_protection_cap({
        'tweeter_impedance_ohm': values['tweeter_impedance_ohm'], 'dsp_crossover_hz': corner,
        'amp_rated_w': values['amp_watts'], 'cap_type': values['cap_type']})
    amplifier = {'amp_power_w': values['amp_watts'], 'amp_gain_db': values['amp_gain_db'],
                 'dac_max_vrms': values['dac_vrms']}
    return {'crossover': crossover, 'capacitor': capacitor, 'limiters': {
        'tweeter': design_limiter_plan('tweeter', values['tweeter_rms_watts'], values['tweeter_impedance_ohm'],
                                       tweeter_hpf_hz=corner, **amplifier),
        'woofer': design_limiter_plan('woofer', values['woofer_rms_watts'], values['woofer_impedance_ohm'],
                                      **amplifier)}}


# ---- safety --------------------------------------------------------------------------------------
def dig(value, *keys):
    """The value below ``keys``, or None if the way to it is not there."""
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def within(value, low, high):
    """Whether it is a finite number inside the limits. NaN is outside, and a bool is not a number."""
    try:
        return type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:       # an int that is too large for a float
        return False


def audit_plans(plans):
    capacitor = dig(plans, 'capacitor')
    return {'crossover': audit_crossover_plan(dig(plans, 'crossover')),
            'capacitor': audit_passive_network({'inputs': dig(capacitor, 'inputs'), 'result': capacitor}),
            'limiters': {name: audit_limiter_plan(dig(plans, 'limiters', name)) for name in ('tweeter', 'woofer')}}


def safety_violations(plans, audits, tweeter_fs_hz):
    """What must never happen, as a list of texts; empty means that every limit is kept.

    An audit judges one plan. This also reads the values again, and checks that the plans belong together.
    ``tweeter_fs_hz`` is the resonance that was asked for, whatever the plan says.
    """
    found = [f'crossover audit: {text}' for text in audits['crossover']['violations']]
    if not audits['crossover']['safe'] and not found:
        found.append('crossover audit: not safe')
    if dig(plans, 'crossover', 'topology') != TOPOLOGY:     # another topology would not be checked for a tweeter
        found.append(f'crossover: the topology is not {TOPOLOGY}')
    corner = dig(plans, 'crossover', 'crossovers', 'tweeter_hz')
    floor = max(TWEETER_HPF_FLOOR_HZ, TWEETER_FS_FACTOR * tweeter_fs_hz)
    if not within(corner, floor, TWEETER_HPF_MAX_HZ):
        found.append(f'crossover: the tweeter high-pass is not from {floor:g} to {TWEETER_HPF_MAX_HZ:g} Hz')
    for band in ('main', 'tweeter'):
        if not within(dig(plans, 'crossover', 'trims_db', band), -math.inf, 0):
            found.append(f'crossover: the {band} trim is above 0 dB or not a number')

    # The audit only says that the result is genuine; the verdict of the design itself is separate.
    capacitor, audit = dig(plans, 'capacitor'), audits['capacitor']
    if not audit['ok']:
        found += [f'capacitor audit: {text}' for text in audit['violations'] or ['failed']]
    if dig(capacitor, 'kind') != 'tweeter_protection_cap':
        found.append('capacitor: not a plan for a tweeter protection capacitor')
    if dig(capacitor, 'ok') is not True or dig(capacitor, 'verdict') not in USABLE_VERDICTS \
            or audit['recomputed_verdict'] not in USABLE_VERDICTS:
        reasons = dig(capacitor, 'violations')
        found += [f'capacitor: {text}' for text in (reasons if isinstance(reasons, list) and reasons else
                                                    ['the verdict is do_not_use_as_is'])]
    elif not within(dig(capacitor, 'standard_cap_uf'), math.ulp(0.0), math.inf):
        found.append('capacitor: no value above 0 uF')
    if dig(capacitor, 'dsp_crossover_hz') != corner:
        found.append('capacitor: made for another crossover')

    for name in ('tweeter', 'woofer'):
        plan, audit = dig(plans, 'limiters', name), audits['limiters'][name]
        found += [f'{name} limiter audit: {text}' for text in audit['violations']]
        if not (audit['ok'] and audit['safe']) and not audit['violations']:
            found.append(f'{name} limiter audit: not safe')
        if dig(plan, 'driver_type') != name:
            found.append(f'{name} limiter: made for another type of driver')
        limit = dig(plan, 'limiter', 'clip_limit')
        if within(limit, WORKER_MIN_LIMITER_DB, NEAR_FULL_SCALE_DB):
            continue
        reason = ''
        if within(limit, -math.inf, WORKER_MIN_LIMITER_DB):
            reason = ': too much gain follows the limiter; use less amplifier gain or an analog pad'
        elif within(limit, NEAR_FULL_SCALE_DB, 0):
            reason = ': the driver cannot reach its limit, so this is no protection; check the gain and the ratings'
        shown = f'{limit:.2f}' if within(limit, -math.inf, math.inf) else 'missing'
        found.append(f'{name} limiter: the ceiling ({shown}) is not from {WORKER_MIN_LIMITER_DB:g} to '
                     f'{NEAR_FULL_SCALE_DB:g} dBFS{reason}')
    if dig(plans, 'limiters', 'tweeter', 'parameters', 'tweeter_hpf_hz') != corner:
        found.append('tweeter limiter: made for another crossover')
    return found


def evaluate(values, missing=()):
    """The whole report, ready for JSON. A refused design has no plans."""
    report = {'safe': False, 'applied': False, 'inputs': dict(values), 'example_values_used': list(missing),
              'plans': None, 'audits': None, 'violations': [], 'safety_rule': SAFETY_RULE}
    if values['crossover_hz'] < TWEETER_HPF_FLOOR_HZ:
        report['violations'] = [f"crossover: {values['crossover_hz']:g} Hz is below the {TWEETER_HPF_FLOOR_HZ:g} Hz "
                                'floor for any tweeter. Rejected, not raised: check the data sheet of your tweeter']
        return report
    try:
        plans = make_plans(values)
    except ValueError as error:     # also the base class of every error of the advisors
        report['violations'] = [f'no design is possible: {error}']
        return report
    audits = audit_plans(plans)
    violations = safety_violations(plans, audits, values['tweeter_fs_hz'])
    return {**report, 'safe': not violations, 'plans': plans, 'audits': audits, 'violations': violations}


# ---- report --------------------------------------------------------------------------------------
def section(title):
    print(f'\n== {title} ==')


def print_plans(report):
    crossover, capacitor = report['plans']['crossover'], report['plans']['capacitor']
    checks, trims = crossover['safety_checks'], crossover['trims_db']
    section('Crossover (DSP)')
    print(f"Requested         {report['inputs']['crossover_hz']:g} Hz")
    print(f"Tweeter floor     {checks['tweeter_hpf_floor_hz']:g} Hz: the higher of {TWEETER_HPF_FLOOR_HZ:g} Hz and "
          f"{TWEETER_FS_FACTOR:g} x {report['inputs']['tweeter_fs_hz']:g} Hz")
    print(f"Crossover         {crossover['crossovers']['tweeter_hz']:g} Hz, {crossover['slope']}, "
          f"{6 * SLOPES[crossover['slope']][1]} dB per octave")
    for text in crossover['safety_enforced']:
        print(f'RAISED            {text}')
    print(f"Trims             woofer {trims['main']:.1f} dB, tweeter {trims['tweeter']:.1f} dB")
    print(f"Tweeter polarity  {crossover['junctions']['main_tweeter']['recommended_polarity']}")

    section('Protection capacitor (one in series with each tweeter)')
    if capacitor['standard_cap_uf'] is None:
        print('Capacitor         none: the design was refused')
    else:
        volts = capacitor['recommended_cap_voltage_v']
        print(f"Capacitor         {capacitor['standard_cap_uf']:g} uF, {report['inputs']['cap_type']}")
        print(f"Voltage rating    {'no standard rating' if volts is None else f'{volts:g} V'}, "
              f"at least {capacitor['min_cap_voltage_v']:.1f} V")
        print(f"Corner            {capacitor['actual_corner_hz']:.0f} Hz, "
              f"{capacitor['attenuation_db_at_crossover']:.2f} dB at the crossover")
    print(f"Verdict           {capacitor['verdict']}")
    print('It blocks DC and weakens thumps and misrouted bass. It never replaces the high-pass in the DSP.')

    section('Limiters (last filter of each output)')
    for name, plan in report['plans']['limiters'].items():
        limiter = plan['limiter']
        print(f"{name.capitalize():<17} {limiter['clip_limit']:.2f} dBFS, set by the {limiter['binding_limit']} limit, "
              f"for {plan['parameters']['rms_power_w']:g} W into {plan['parameters']['impedance_ohms']:g} ohm")


def print_audits(report):
    audits = report['audits']
    section('Audits')
    results = {'Crossover': audits['crossover']['safe'], 'Capacitor': audits['capacitor']['ok'],
               **{f'{name.capitalize()} limiter': audit['safe'] for name, audit in audits['limiters'].items()}}
    for name, passed in results.items():
        print(f"{name:<17} {'passed' if passed else 'FAILED'}")


def print_notes(report):
    plans = report['plans']
    section('Notes')
    notes = [*plans['crossover']['warnings'], *plans['capacitor']['warnings']]
    notes += [f'{name.capitalize()}: {text}' for name, plan in plans['limiters'].items() for text in plan['warnings']]
    notes += ['The woofer limiter is for a sealed box. A ported one also needs a subsonic high-pass.',
              f'Identify outputs at or below {IDENTIFY_CEILING_DBFS:g} dBFS and measure at or below '
              f'{MEASUREMENT_CEILING_DBFS:g} dBFS.']
    if report['inputs']['slope'] != 'LR4':
        notes.append('Take the high-pass from the crossover plan: the preview in the tweeter limiter plan is always '
                     'LR4.')
    for text in dict.fromkeys(notes):
        print(f'- {text}')


def print_report(report):
    print('Active 2-way bi-amp design. Read-only: nothing is played, written or applied.')
    if report['example_values_used']:
        print('EXAMPLE VALUES, not yours, were used for: '
              + ', '.join(option(name) for name in report['example_values_used']))
    if report['plans']:
        print_plans(report)
        print_audits(report)
        print_notes(report)
    section('Safety')
    print(report['safety_rule'])
    for text in report['violations']:
        print(f'FAILED: {text}')
    print('Verdict: PASS' if report['safe'] else 'Verdict: FAIL')


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    values, missing, as_json = parse_options(argv)
    report = evaluate(values, missing)
    if as_json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_report(report)
    for text in report['violations']:
        print(f'Safety violation: {text}', file=sys.stderr)
    return 0 if report['safe'] else 1


if __name__ == '__main__':
    sys.exit(main())
