#!/usr/bin/env python3
"""Outdoor zone planner: coverage, 70 V / 100 V line and weatherproofing of a patio, a driveway or a deck.

    python3 examples/outdoor-zone/plan_patio_zone.py
        --preset covered-eave-patio|driveway-70v-4speaker|coastal-exposed-deck
        [--format table|json] [--hpf-hz 60 | --no-hpf] [--tap-watts 15,15,15,15] [--cable-length-m 80] [...]
    python3 examples/outdoor-zone/plan_patio_zone.py --list-presets

Standard library only. Read-only: it plays nothing, writes nothing and applies nothing. It calls the outdoor zone
advisor (garage_audio.outdoor_zone_advisor), and every limit, status and computed value is the one of that module. The
values of the presets are made-up examples: replace them with those of your own zone.

The advisor does not compare its sections with each other, so this script keeps them together:

* On a 70 V / 100 V line the coverage section gets the number of taps as speaker_count and the smallest tap as
  speaker_max_watts, because a speaker gets no more than its tap.
* --speaker-count alone repeats the tap of the preset. Together with --tap-watts the two have to agree.
* With unequal taps, d_quiet_m of the audit is based on the smallest tap and is too short. A note then gives the
  distance for the sum of the taps, also calculated by the advisor.
* A low-impedance 8 ohm run has no transformers and no distributed line, so that section is skipped. Its cable is NOT
  checked here.

Exit status: 0 = the plan passes or only warns, 1 = the plan fails, 2 = an option cannot be used.
"""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.outdoor_zone_advisor import (COVERAGE_LIMITS, EXPOSURE_TIERS, LINE_LIMITS, LINE_VOLTAGES,
                                               WEATHER_LIMITS, OutdoorZoneAdvisorError, audit_outdoor_zone_plan,
                                               evaluate_weatherproofing, plan_70v_distributed_line,
                                               plan_outdoor_coverage)

# With a distributed line, speaker_count and speaker_max_watts of the coverage come from the taps.
PRESETS = {
    'covered-eave-patio': {
        'description': 'Two low-impedance 8 ohm speakers under the eave of a small patio, no 70 V line',
        'coverage': {'area_depth_m': 4.0, 'area_width_m': 6.0, 'speaker_count': 2, 'mount_height_m': 2.6,
                     'ear_height_m': 1.2, 'speaker_sensitivity_db_1w_1m': 88.0, 'speaker_max_watts': 60.0,
                     'target_spl_db': 75.0, 'crest_factor_db': 12.0, 'ambient_noise_dba': 50.0,
                     'neighbor_limit_dba': 55.0},
        'weatherproofing': {'ip_rating': 'IP54', 'exposure_tier': 'covered_eave', 'min_ambient_c': -5.0,
                            'max_ambient_c': 40.0, 'uv_direct_sun': False, 'has_drip_loop': True,
                            'direct_burial_wire': False}},
    'driveway-70v-4speaker': {
        'description': 'Four speakers with 15 W taps along a driveway, on a long 70.7 V line',
        'coverage': {'area_depth_m': 5.0, 'area_width_m': 12.0, 'mount_height_m': 3.5, 'ear_height_m': 1.5,
                     'speaker_sensitivity_db_1w_1m': 90.0, 'target_spl_db': 72.0, 'crest_factor_db': 12.0,
                     'ambient_noise_dba': 50.0, 'neighbor_limit_dba': 55.0},
        'distributed_line': {'line_voltage': 70.7, 'tap_watts_list': [15.0] * 4, 'amp_rated_watts': 80.0,
                             'cable_length_m': 80.0, 'wire_awg': 14, 'hpf_hz': 60.0},
        'weatherproofing': {'ip_rating': 'IP65', 'exposure_tier': 'full_rain_sun', 'min_ambient_c': -15.0,
                            'max_ambient_c': 45.0, 'uv_direct_sun': True, 'has_drip_loop': True,
                            'direct_burial_wire': True}},
    'coastal-exposed-deck': {
        'description': 'Four speakers with 20 W taps on a deck near the sea, on a 100 V line',
        'coverage': {'area_depth_m': 4.0, 'area_width_m': 10.0, 'mount_height_m': 3.0, 'ear_height_m': 1.2,
                     'speaker_sensitivity_db_1w_1m': 89.0, 'target_spl_db': 72.0, 'crest_factor_db': 12.0,
                     'ambient_noise_dba': 55.0, 'neighbor_limit_dba': 55.0},
        'distributed_line': {'line_voltage': 100.0, 'tap_watts_list': [20.0] * 4, 'amp_rated_watts': 120.0,
                             'cable_length_m': 40.0, 'wire_awg': 12, 'hpf_hz': 60.0},
        'weatherproofing': {'ip_rating': 'IP66', 'exposure_tier': 'coastal_salt', 'min_ambient_c': -5.0,
                            'max_ambient_c': 40.0, 'uv_direct_sun': True, 'has_drip_loop': True,
                            'direct_burial_wire': False}},
}
SECTIONS = {'coverage': plan_outdoor_coverage, 'distributed_line': plan_70v_distributed_line,
            'weatherproofing': evaluate_weatherproofing}

# Numeric overrides, named like the fields of the advisor: (section, limits, unit, help).
NUMBERS = {
    'area_depth_m': ('coverage', COVERAGE_LIMITS, 'm', 'depth of the area, away from the speakers'),
    'area_width_m': ('coverage', COVERAGE_LIMITS, 'm', 'width of the area'),
    'speaker_count': ('coverage', COVERAGE_LIMITS, '', 'number of speakers; on a line this repeats the preset tap'),
    'mount_height_m': ('coverage', COVERAGE_LIMITS, 'm', 'height of the speakers'),
    'ear_height_m': ('coverage', COVERAGE_LIMITS, 'm', 'height of the ears'),
    'speaker_sensitivity_db_1w_1m': ('coverage', COVERAGE_LIMITS, 'dB', 'level of one speaker at 1 W and 1 m'),
    'speaker_max_watts': ('coverage', COVERAGE_LIMITS, 'W', 'most power per speaker; only without a line'),
    'target_spl_db': ('coverage', COVERAGE_LIMITS, 'dB', 'average level wanted at the far edge'),
    'crest_factor_db': ('coverage', COVERAGE_LIMITS, 'dB', 'peaks above the average'),
    'ambient_noise_dba': ('coverage', COVERAGE_LIMITS, 'dBA', 'noise in the area'),
    'neighbor_limit_dba': ('coverage', COVERAGE_LIMITS, 'dBA', 'limit at the neighbor'),
    'amp_rated_watts': ('distributed_line', LINE_LIMITS, 'W', 'rating of the amplifier channel at the line voltage'),
    'cable_length_m': ('distributed_line', LINE_LIMITS, 'm', 'length of the line, one way'),
    'wire_awg': ('distributed_line', LINE_LIMITS, '', 'AWG of the line; smaller is thicker'),
    'min_ambient_c': ('weatherproofing', WEATHER_LIMITS, 'C', 'lowest temperature'),
    'max_ambient_c': ('weatherproofing', WEATHER_LIMITS, 'C', 'highest temperature'),
}
WHOLE_NUMBERS = ('speaker_count', 'wire_awg')

# Section: (title, ((field of the report, label, unit), ...)).
KEY_VALUES = {
    'coverage': ('Coverage (free field)', (
        ('d_near_m', 'Nearest listener', 'm'), ('d_far_m', 'Far edge', 'm'),
        ('dropoff_db', 'Front-to-back drop', 'dB'), ('max_avg_spl_db', 'Highest average level at the far edge', 'dB'),
        ('headroom_db', 'Headroom at the far edge', 'dB'),
        ('required_watts_per_speaker', 'Required power per speaker', 'W'),
        ('d_quiet_m', 'Neighbor limit reached at (full power)', 'm'))),
    'distributed_line': ('Distributed line (70.7 V / 100 V)', (
        ('total_tap_watts', 'Sum of the taps', 'W'), ('amp_utilization_pct', 'Amplifier utilization', '%'),
        ('recommended_amp_watts', 'Smallest amplifier with 20 % reserve', 'W'),
        ('line_impedance_ohm', 'Line impedance', 'ohm'), ('loop_resistance_ohm', 'Cable loop resistance', 'ohm'),
        ('loss_db', 'Power loss in the cable', 'dB'), ('level_drop_db', 'Level drop at the speakers', 'dB'))),
    'weatherproofing': ('Weatherproofing', (('required_ip', 'Smallest IP rating for this place', ''),)),
}
LOW_IMPEDANCE_NOTE = ('Low-impedance 8 ohm run: there is no distributed line, so taps, line loss and transformer '
                      'high-pass are not checked. The speaker cable and the load on the amplifier are NOT checked '
                      'here; see garage_audio.cabling_advisor.')


class InputError(ValueError):
    """Options that do not fit together."""


# ---- input ---------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def number(low, high, unit='', whole=False):
    """An argparse type for a finite number from ``low`` to ``high``."""
    def parse(text):
        try:
            value = int(text) if whole else float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"must be a {'whole ' if whole else ''}number") from None
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError('must be a finite number')
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low:g} to {high:g} {unit}'.rstrip())
        return value
    return parse


def taps(text):
    """An argparse type for one tap or a list with commas."""
    parse = number(*LINE_LIMITS['tap_watts_list'], 'W')
    return [parse(item) for item in text.split(',')]


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def make_parser():
    parser = Parser(description='Plan an outdoor audio zone: coverage and neighbor spill, 70.7 V / 100 V line, and '
                                'weatherproofing. Every other option replaces a value of the preset.',
                    epilog='Read-only: nothing is played, written or applied. Uses garage_audio.outdoor_zone_advisor. '
                           'Exit status: 0 = the plan passes or only warns, 1 = the plan fails, 2 = an option cannot '
                           'be used.',
                    allow_abbrev=False)
    start = parser.add_mutually_exclusive_group(required=True)
    start.add_argument('--preset', choices=tuple(PRESETS), help='the plan to start from')
    start.add_argument('--list-presets', action='store_true', help='show the presets and exit')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='output format (default: table)')

    groups = {name: parser.add_argument_group(KEY_VALUES[name][0].replace('%', '%%')) for name in SECTIONS}
    for name, (section, limits, unit, text) in NUMBERS.items():
        low, high = limits[name]
        groups[section].add_argument(option(name), type=number(low, high, unit, name in WHOLE_NUMBERS),
                                     metavar=unit.upper() or 'N', help=f'{text}, {low:g} to {high:g} {unit}'.rstrip())
    line = groups['distributed_line']
    low, high = LINE_LIMITS['tap_watts_list']
    line.add_argument('--tap-watts', type=taps, action='append', metavar='W[,W...]',
                      help=f'tap of every speaker, {low:g} to {high:g} W each; a list with commas, or repeat the '
                           'option')
    line.add_argument('--line-voltage', type=number(0, LINE_VOLTAGES[-1], 'V'), choices=LINE_VOLTAGES,
                      help='70.7 or 100 V')
    high_pass = line.add_mutually_exclusive_group()
    low, high = LINE_LIMITS['hpf_hz']
    high_pass.add_argument('--hpf-hz', type=number(low, high, 'Hz'), metavar='HZ',
                           help=f'high-pass before the line, {low:g} to {high:g} Hz; 50 to 70 Hz is recommended')
    high_pass.add_argument('--no-hpf', action='store_const', const=True, help='state no high-pass, which fails')
    line.add_argument('--skip-distributed-line', action='store_true',
                      help='plan a low-impedance 8 ohm run without a 70.7 V / 100 V line')
    weather = groups['weatherproofing']
    weather.add_argument('--ip-rating', metavar='IPXX', help='IP and two digits, such as IP65; write 0 for an X')
    weather.add_argument('--exposure-tier', choices=EXPOSURE_TIERS, help='where the speakers hang')
    weather.add_argument('--no-drip-loop', dest='has_drip_loop', action='store_const', const=False,
                         help='the cable has no drip loop')
    sun = weather.add_mutually_exclusive_group()
    sun.add_argument('--uv-direct-sun', dest='uv_direct_sun', action='store_const', const=True,
                     help='the sun reaches the speaker or the cable')
    sun.add_argument('--no-uv-direct-sun', dest='uv_direct_sun', action='store_const', const=False,
                     help='the speaker and the cable are in the shade')
    return parser


# ---- plan ----------------------------------------------------------------------------------------
def build_plan(preset, overrides, skip_line=False):
    """(the spec for audit_outdoor_zone_plan, notes). ``overrides`` holds only the options that were given."""
    chosen, left, notes = PRESETS[preset], dict(overrides), []
    plan = {name: dict(chosen[name]) for name in SECTIONS if name in chosen}
    coverage, line = plan['coverage'], plan.get('distributed_line')

    if line:
        # A speaker gets no more than its tap, also when the line is skipped and nothing else is stated.
        wanted = left.pop('speaker_count', None)
        given = None if skip_line else left.pop('tap_watts', None)
        if given is None:
            tap = line['tap_watts_list'][0]     # the taps of a preset are all the same
            line['tap_watts_list'] = [tap] * (wanted or len(line['tap_watts_list']))
        else:
            line['tap_watts_list'] = [tap for group in given for tap in group]
            if wanted not in (None, len(line['tap_watts_list'])):
                raise InputError(f"--speaker-count: is {wanted}, but --tap-watts has {len(line['tap_watts_list'])} "
                                 'taps; give one tap per speaker')
        coverage.update(speaker_count=len(line['tap_watts_list']), speaker_max_watts=min(line['tap_watts_list']))
    if skip_line and line:
        del plan['distributed_line']
        line = None
        if 'speaker_max_watts' not in left:
            notes.append(f"The power per speaker stays at the {coverage['speaker_max_watts']:g} W of the skipped taps. "
                         'Set --speaker-max-watts for the 8 ohm speakers.')
    if line and 'speaker_max_watts' in left:
        raise InputError('--speaker-max-watts: on a 70.7 V / 100 V line the tap decides; use --tap-watts')

    if not line:
        unused = [name for name in ('tap_watts', 'line_voltage', 'hpf_hz', 'no_hpf', *NUMBERS) if name in left
                  and (name not in NUMBERS or NUMBERS[name][0] == 'distributed_line')]
        if unused:
            why = 'it is skipped' if skip_line else f'the preset {preset} is a low-impedance 8 ohm run'
            raise InputError(f"{', '.join(map(option, unused))}: there is no distributed line, because {why}")
        notes.append(LOW_IMPEDANCE_NOTE)
    if left.pop('no_hpf', None):
        line['hpf_hz'] = None                   # None stands for a value that is not given
    if 'line_voltage' in left:
        notes.append('The taps are taken as watts at the stated line voltage: a tap marked for 70 V takes twice the '
                     'power on 100 V.')
    for name, value in left.items():
        section = (NUMBERS[name][0] if name in NUMBERS else
                   'distributed_line' if name in ('line_voltage', 'hpf_hz') else 'weatherproofing')
        plan[section][name] = value
    return plan, notes


def check_plan(plan):
    """Raises for what the advisor refuses: the audit would report that as a failed plan."""
    for name, spec in sorted(plan.items(), key=lambda item: item[0] != 'distributed_line'):  # its taps are the cause
        try:
            SECTIONS[name](spec)
        except OutdoorZoneAdvisorError as error:
            field, colon, text = error.message.partition(':')
            shown = {'spec.tap_watts_list': '--tap-watts'}.get(field, option(field.removeprefix('spec.')))
            raise InputError(f'{shown}{colon}{text}') from None


def build_report(preset, overrides, skip_line=False):
    """The whole report, ready for JSON."""
    plan, notes = build_plan(preset, overrides, skip_line)
    check_plan(plan)
    line = plan.get('distributed_line')
    if line and len(set(line['tap_watts_list'])) > 1:
        mean = math.fsum(line['tap_watts_list']) / len(line['tap_watts_list'])
        spill = plan_outdoor_coverage({**plan['coverage'], 'speaker_max_watts': mean})
        notes.append(f"The taps differ. The coverage is that of the smallest one, {min(line['tap_watts_list']):g} W, "
                     f"so d_quiet_m is too short: for the sum of the taps it is {spill['d_quiet_m']:.2f} m.")
    audit = audit_outdoor_zone_plan(plan)
    return {'preset': preset, 'description': PRESETS[preset]['description'], 'applied': False,
            'overrides': {**overrides, **({'skip_distributed_line': True} if skip_line else {})}, 'inputs': plan,
            'notes': notes, 'audit': audit, 'status': audit['status'], 'exit_code': 0 if audit['ok'] else 1}


# ---- table ---------------------------------------------------------------------------------------
def show(value):
    if value is None:
        return 'none'
    if type(value) is bool:
        return 'yes' if value else 'no'
    if type(value) is list:
        return ', '.join(map(show, value))
    return f'{value:.10g}' if type(value) is float else str(value)


def print_check(check):
    print(f"  [{check['status'].upper()}] {check['name']}: {check['message']}")


def print_section(name, report, spec):
    title, fields = KEY_VALUES[name]
    print(f"\n== {title}: {report['status'].upper() if report else 'SKIPPED'} ==")
    if not report:
        print(f'  [SKIPPED] {name}: {LOW_IMPEDANCE_NOTE}')
        return
    print('  Inputs: ' + '; '.join(f'{field} {show(value)}' for field, value in spec.items()))
    for field, label, unit in fields:
        value = report[field]
        text = value if type(value) is str else f'{value:.3f} {unit}'
        print(f'  {label:<40}{text:>12}  ({field})')
    print('  Checks:')
    for check in report['checks']:
        print_check(check)


def print_table(report):
    audit = report['audit']
    print('Outdoor zone plan. Read-only: nothing is played, written or applied.')
    print(f"Preset: {report['preset']} - {report['description']}")
    if report['overrides']:
        print('Changed by options: ' + ', '.join(report['overrides']))
    for name in SECTIONS:
        print_section(name, audit['sections'][name], report['inputs'].get(name))

    print('\n== Issues ==')
    for issue in audit['issues']:
        print(f"  [{issue['severity'].upper()}] {issue['message']}")
    if not audit['issues']:
        print('  none')
    print('\n== Recommendations ==')
    for text in audit['recommendations']:
        print(f'  - {text}')
    notes = [text for text in report['notes'] if text != LOW_IMPEDANCE_NOTE]    # that one is shown in its section
    if notes:
        print('\n== Notes ==')
        for text in notes:
            print(f'  - {text}')
    print(f"\n== Safety ==\n  {audit['safety_note']}")
    states = ', '.join(f"{check['name']} {check['status'].upper()}" for check in audit['checks'])
    print(f"\nOverall: {report['status'].upper()} ({states})")


def print_presets(output):
    if output == 'json':
        print(json.dumps({'presets': {name: item['description'] for name, item in PRESETS.items()}}, indent=2,
                         allow_nan=False))
        return
    for name, item in PRESETS.items():
        print(f"{name:<23}{item['description']}")


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = make_parser()
    values = vars(parser.parse_args(argv))
    preset, output = values.pop('preset'), values.pop('format')
    listing, skip_line = values.pop('list_presets'), values.pop('skip_distributed_line')
    overrides = {name: value for name, value in values.items() if value is not None}
    if listing:
        if overrides or skip_line:
            parser.error('--list-presets: goes only with --format')
        print_presets(output)
        return 0
    try:
        report = build_report(preset, overrides, skip_line)
    except InputError as error:
        parser.error(str(error))
    if output == 'json':
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_table(report)
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
