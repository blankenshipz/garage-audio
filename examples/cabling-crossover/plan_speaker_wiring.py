#!/usr/bin/env python3
"""Speaker Wiring Planner: is the cable thick enough for the run, and which parts does a passive crossover need?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. The judges are
garage_audio.cabling_advisor and garage_audio.passive_crossover_advisor, each checked by the audit function of its
module. The worst status counts.

  python3 examples/cabling-crossover/plan_speaker_wiring.py
  python3 examples/cabling-crossover/plan_speaker_wiring.py --preset long-12awg-4ohm-sub --awg 10
  python3 examples/cabling-crossover/plan_speaker_wiring.py --length-ft 40 --routing in_wall --jacket cl2 --json
  python3 examples/cabling-crossover/plan_speaker_wiring.py --crossover-hz 3000 --topology bw2_12db --lpad-db 4

Presets, which are examples and not your system; replace their values with your own by the options:

* short-14awg-8ohm (default): PASS. 6 m of 14 AWG copper to an 8 ohm speaker in a one-car garage.
* long-12awg-4ohm-sub: WARN. 20 m of 12 AWG copper to a 4 ohm subwoofer in a detached bay, slightly too thin.
* thin-18awg-loss-fail: FAIL. What not to do: 25 m of 18 AWG to a 4 ohm speaker.
* diy-2way-garage-monitor: PASS. 8 m of 14 AWG to a self-built two-way monitor with a passive crossover.

The crossover is worked out if the preset has one or any crossover option is given. Without other values it is an
lr2_12db at 2800 Hz, both drivers have the nominal impedance of the speaker, and the parts are rated for --power-w.

What belongs to the speaker of a preset does not outlive it. With another --impedance, the minimum impedance of the
preset keeps its ratio to the nominal one. With another woofer impedance, the Zobel network of the preset is left out.
A note says so. An L-pad can only cut: --lpad-db 3 and --lpad-db -3 both mean 3 dB less tweeter.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid option or value, with one line on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import cabling_advisor as cabling  # noqa: E402
from garage_audio import passive_crossover_advisor as passive  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}    # any other status is a FAIL
ADVISOR_ERRORS = (cabling.CablingAdvisorError, passive.PassiveCrossoverAdvisorError)
DEFAULT_PRESET = 'short-14awg-8ohm'

# Preset: what it is, and its values by the name of the option.
PRESETS = {
    'short-14awg-8ohm': ('Short run in a one-car garage, 14 AWG copper, 8 ohm speaker', {
        'awg': 14, 'conductor': 'copper', 'length_m': 6.0, 'impedance': 8.0, 'min_impedance': 6.0,
        'amp_damping_factor': 200.0, 'power_w': 100.0, 'routing': 'exposed', 'jacket': 'none'}),
    'long-12awg-4ohm-sub': ('Long run in conduit to a detached bay, 12 AWG copper, 4 ohm subwoofer', {
        'awg': 12, 'conductor': 'copper', 'length_m': 20.0, 'impedance': 4.0, 'min_impedance': 3.2,
        'amp_damping_factor': 200.0, 'power_w': 300.0, 'routing': 'conduit', 'jacket': 'cl2'}),
    'thin-18awg-loss-fail': ('What not to do: 18 AWG on a long run to a 4 ohm speaker', {
        'awg': 18, 'conductor': 'copper', 'length_m': 25.0, 'impedance': 4.0, 'min_impedance': 3.2,
        'amp_damping_factor': 200.0, 'power_w': 150.0, 'routing': 'exposed', 'jacket': 'none'}),
    'diy-2way-garage-monitor': ('Self-built two-way monitor with a passive crossover, 14 AWG copper, 8 ohm', {
        'awg': 14, 'conductor': 'copper', 'length_m': 8.0, 'impedance': 8.0, 'min_impedance': 5.6,
        'amp_damping_factor': 200.0, 'power_w': 80.0, 'routing': 'exposed', 'jacket': 'none',
        'crossover_hz': 2800.0, 'topology': 'lr2_12db', 'lpad_db': 3.0, 'woofer_re': 6.2, 'woofer_le_mh': 0.5,
        'inductor_dcr': 0.3})}

# Option: the field of the advisor.
CABLING_FIELDS = {
    'awg': 'awg', 'conductor': 'conductor', 'length_m': 'length_m', 'length_ft': 'length_ft',
    'impedance': 'nominal_impedance_ohm', 'min_impedance': 'min_impedance_ohm',
    'amp_damping_factor': 'amp_damping_factor', 'power_w': 'continuous_power_w', 'routing': 'routing',
    'jacket': 'jacket_rating'}
CROSSOVER_FIELDS = {
    'crossover_hz': 'crossover_hz', 'topology': 'topology', 'woofer_impedance': 'woofer_impedance_ohm',
    'tweeter_impedance': 'tweeter_impedance_ohm', 'lpad_db': 'tweeter_attenuation_db', 'woofer_re': 'woofer_re_ohm',
    'woofer_le_mh': 'woofer_le_mh', 'inductor_dcr': 'inductor_dcr_ohm', 'power_w': 'amp_rated_w'}
CROSSOVER_OPTIONS = tuple(name for name in CROSSOVER_FIELDS if name != 'power_w')
CROSSOVER_DEFAULTS = {'crossover_hz': 2800.0, 'topology': 'lr2_12db', 'lpad_db': 0.0}


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisors check the range."""
    try:
        value = math.nan if '_' in text else float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


def positive(text):
    value = finite(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f'must be above 0, not {text[:40]!r}')
    return value


def whole(text):
    if not re.fullmatch(r'[+-]?[0-9]{1,9}', text):
        raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}')
    return int(text)


class InputError(ValueError):
    """An option that cannot be used here."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def flag(name):
    return '--' + name.replace('_', '-')


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset PRESET] [options]    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid option or value.')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the system to start from (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--json', action='store_true', help='print JSON instead of text')

    def add(group, name, text, kind=finite, **more):
        # Without a default, only the options that were given are in the result.
        more = more if 'choices' in more else {'type': kind, 'metavar': 'N', **more}
        group.add_argument(flag(name), default=argparse.SUPPRESS, help=text, **more)

    group = parser.add_argument_group('speaker cable')
    add(group, 'awg', 'wire gauge, 10 to 22', whole)
    add(group, 'conductor', 'material of the wire', choices=cabling.CONDUCTORS)
    length = group.add_mutually_exclusive_group()
    add(length, 'length_m', 'length one way in metres, up to 1000')
    add(length, 'length_ft', 'length one way in feet, up to 3280')
    add(group, 'impedance', 'nominal impedance of the speaker, 2 to 16 ohm')
    add(group, 'min_impedance', 'lowest impedance of the speaker in ohm, not above the nominal one')
    add(group, 'amp_damping_factor', 'damping factor of the amplifier')
    add(group, 'power_w', 'continuous amplifier power in watts; also rates the crossover parts')
    add(group, 'routing', 'where the cable runs', choices=cabling.ROUTINGS)
    add(group, 'jacket', 'fire rating of the jacket', choices=cabling.JACKET_RATINGS)

    group = parser.add_argument_group('passive crossover', 'Any of these options adds the crossover to the plan.')
    group.add_argument('--crossover', action='store_true', help='add a crossover, with default values if need be')
    add(group, 'crossover_hz', 'crossover frequency in Hz; below 800 Hz is a FAIL', positive)
    add(group, 'topology', 'filter type', choices=passive.TOPOLOGIES)
    add(group, 'woofer_impedance', 'woofer impedance in ohm (default: --impedance)')
    add(group, 'tweeter_impedance', 'tweeter impedance in ohm (default: --impedance)')
    add(group, 'lpad_db', 'cut of the tweeter in dB, with or without a minus sign')
    add(group, 'woofer_re', 'DC resistance of the woofer in ohm, for a Zobel network')
    add(group, 'woofer_le_mh', 'voice coil inductance of the woofer in mH, for a Zobel network')
    add(group, 'inductor_dcr', 'DC resistance of the woofer inductor in ohm')
    return parser


# ---- plan ----------------------------------------------------------------------------------------
def merge(preset, overrides, crossover):
    """(values of the cable, values of the crossover or None, notes)."""
    base, notes = PRESETS[preset][1], []
    values = {**base, **overrides}
    if 'length_ft' in overrides:
        del values['length_m']
    if values['impedance'] != base['impedance'] and 'min_impedance' not in overrides:
        values['min_impedance'] = round(values['impedance'] * base['min_impedance'] / base['impedance'], 6)
        notes.append(f"The minimum impedance was scaled with --impedance to {values['min_impedance']:g} ohm; give "
                     '--min-impedance if you know it.')
    cable = {name: values[name] for name in CABLING_FIELDS if name in values}
    if not (crossover or any(name in values for name in CROSSOVER_OPTIONS)):
        return cable, None, notes

    network = {**CROSSOVER_DEFAULTS, 'woofer_impedance': values['impedance'],
               'tweeter_impedance': values['impedance'],
               **{name: values[name] for name in CROSSOVER_FIELDS if name in values}}
    network['lpad_db'] = 0.0 - abs(network['lpad_db'])
    # The voice coil values of a preset are those of its own woofer.
    stale = [name for name in ('woofer_re', 'woofer_le_mh') if name in base and name not in overrides]
    if stale and network['woofer_impedance'] != base.get('woofer_impedance', base['impedance']):
        for name in stale:
            del network[name]
        notes.append(f"{' and '.join(map(flag, stale))} of the preset belong to another woofer and were left out; "
                     'give both for a Zobel network.')
    return cable, network, notes


def call(function, fields, values):
    """(payload, result) of an advisor. Its refusal names the option instead of the field."""
    payload = {fields[name]: value for name, value in values.items()}
    try:
        return payload, function(payload)
    except ADVISOR_ERRORS as error:
        names = {field: flag(name) for name, field in fields.items()}
        text = re.sub(r'\b(?:payload\.)?(\w+)\b', lambda found: names.get(found[1], found[0]), str(error))
        raise InputError(text.removeprefix('payload: ')) from None


def worst(statuses):
    return max(statuses, key=STATUSES.index)


def make_plan(preset, overrides, crossover=False):
    """The whole report, ready for JSON."""
    cable, network, notes = merge(preset, overrides, crossover)
    payload, run = call(cabling.evaluate_speaker_run, CABLING_FIELDS, cable)
    results = {'cabling': run, 'crossover': None}
    audits = {'cabling': cabling.audit_cabling_plan({'inputs': payload, 'result': run}), 'crossover': None}
    if network is not None:
        payload, design = call(passive.design_passive_network, CROSSOVER_FIELDS, network)
        results['crossover'] = design
        audits['crossover'] = passive.audit_passive_network({'inputs': payload, 'result': design})
    statuses = [STATUS_OF.get(result['status'], 'FAIL') for result in results.values() if result is not None]
    statuses += ['PASS' if audit['ok'] is True else 'FAIL' for audit in audits.values() if audit is not None]
    status = worst(statuses)
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'description': PRESETS[preset][0], 'applied': False,
            'status': status, 'exit_code': 1 if status == 'FAIL' else 0, 'overrides': overrides, 'notes': notes,
            **results, 'audits': audits}


# ---- text ----------------------------------------------------------------------------------------
def cable_rows(run):
    """[(label, text)] of the figures of the cable."""
    given, lowest = run['inputs'], run['loss_db_min']
    yield 'Cable', (f"{given['awg']} AWG {given['conductor']}, {run['length_m']:.4g} m ({run['length_ft']:.4g} ft) one "
                    f"way, {given['routing']}, jacket {given['jacket_rating']}")
    yield 'Speaker', (f"{given['nominal_impedance_ohm']:g} ohm nominal, "
                      f"{given['min_impedance_ohm']:g} ohm minimum, {given['continuous_power_w']:g} W")
    yield 'Round-trip resistance', f"{run['round_trip_resistance_ohm']:.4f} ohm"
    yield 'Insertion loss', f"{run['loss_db_nominal']:.3f} dB at nominal, {lowest:.3f} dB at minimum impedance"
    yield 'Damping factor', (f"{run['damping_factor_amp']:g} at the amplifier, "
                             f"{run['damping_factor_speaker']:.1f} at the speaker")
    yield 'Cable loss', f"{run['cable_loss_pct']:.2f} % of the power, {run['cable_loss_w']:.2f} W"
    gauge = f"{run['recommended_copper_awg']} AWG"
    yield 'Recommended copper', (f'{gauge} or thicker' if run['recommended_awg_meets_limits'] else
                                 f'even {gauge} is too thin')


def part_rows(design):
    """[(part, exact value, E24 value, rating)] of the parts of the crossover."""
    volts = design['recommended_cap_voltage_v']
    volts = '-' if volts is None else f'{volts:g} V'

    def resistor(label, part, name):
        watts = part[f'{name}_recommended_wattage_w']
        return (label, f"{part[f'{name}_ohm']:.3f} ohm", f"{part[f'{name}_standard_ohm']:g} ohm",
                '-' if watts is None else f'{watts:g} W')

    for label, leg in ('Woofer', design['woofer_low_pass']), ('Tweeter', design['tweeter_high_pass']):
        if leg['inductor_mh'] is not None:
            yield (f'{label} inductor', f"{leg['inductor_mh']:.4f} mH", f"{leg['inductor_standard_mh']:g} mH", '-')
        if leg['capacitor_uf'] is not None:
            yield (f'{label} capacitor', f"{leg['capacitor_uf']:.3f} uF", f"{leg['capacitor_standard_uf']:g} uF",
                   volts)
    if design['l_pad'] is not None:
        yield resistor('L-pad series R', design['l_pad'], 'r_series')
        yield resistor('L-pad parallel R', design['l_pad'], 'r_parallel')
    if design['zobel'] is not None:
        zobel = design['zobel']
        yield resistor('Zobel R', zobel, 'r_z')
        yield 'Zobel C', f"{zobel['c_z_uf']:.3f} uF", f"{zobel['c_z_standard_uf']:g} uF", volts


def crossover_lines(design):
    given = design['inputs']
    yield (f"  {design['topology']} at {design['crossover_hz']:g} Hz, woofer {given['woofer_impedance_ohm']:g} ohm, "
           f"tweeter {given['tweeter_impedance_ohm']:g} ohm, tweeter level {given['tweeter_attenuation_db']:g} dB")
    if design['woofer_low_pass'] is None:
        yield '  No parts were worked out for a refused design.'
        return
    if design['inductor_insertion_loss_db'] is not None:
        yield (f"  Woofer inductor of {given['inductor_dcr_ohm']:g} ohm DC resistance: "
               f"{design['inductor_insertion_loss_db']:.2f} dB")
    yield ''
    for row in (('Part', 'Exact', 'E24', 'Rating'), *part_rows(design)):
        yield '  {:<20}{:>12}{:>12}{:>10}'.format(*row)


def verdict_lines(result, audit):
    """The checks, the audit and the advice of one advisor."""
    yield from ('', '  Checks:')
    for check in result['checks']:
        yield f"  [{STATUS_OF.get(check['status'], check['status'].upper())}] {check['name']}: {check['message']}"
    yield ('  [PASS] audit: ok, the result agrees with its inputs.' if audit['ok'] is True else
           f"  [FAIL] audit: not ok. {' '.join(audit['violations'])}")
    if result['recommendations']:
        yield from ('', '  Recommendations:', *(f'  - {text}' for text in result['recommendations']))


def as_text(report):
    run, design, audits = report['cabling'], report['crossover'], report['audits']
    lines = [f"Speaker Wiring Plan: {report['preset']}", report['description'],
             *(f'Note: {text}' for text in report['notes']), '',
             f"Speaker cable: {STATUS_OF.get(run['status'], 'FAIL')}",
             *(f'  {label:<23}{text}' for label, text in cable_rows(run)), *verdict_lines(run, audits['cabling'])]
    if design is not None:
        lines += ['', f"Passive crossover: {STATUS_OF.get(design['status'], 'FAIL')}", *crossover_lines(design),
                  *verdict_lines(design, audits['crossover'])]
    return '\n'.join([*lines, '', 'Nothing was played, written or applied. Switch the amplifier off before wiring.',
                      f"Result: {report['status']}"])


def preset_list(as_json):
    if as_json:
        return json.dumps({'default': DEFAULT_PRESET, 'presets': {name: item[0] for name, item in PRESETS.items()}},
                          indent=2, allow_nan=False)
    return '\n'.join(f"{name:<25}{text}{' (default)' if name == DEFAULT_PRESET else ''}"
                     for name, (text, _) in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, as_json, listing, crossover = (overrides.pop(name)
                                           for name in ('preset', 'json', 'list_presets', 'crossover'))
    if listing:
        print(preset_list(as_json))
        return 0
    try:
        report = make_plan(preset, overrides, crossover)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else as_text(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
