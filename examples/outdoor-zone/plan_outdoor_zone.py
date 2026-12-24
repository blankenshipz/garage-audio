#!/usr/bin/env python3
"""Plan sound on a driveway or in a backyard: level and neighbor reach, 70.7 V / 100 V line, and weatherproofing.

Read-only and standard library only: no network, no audio device, no file writes, and nothing is applied. Every figure,
limit and verdict comes from garage_audio.outdoor_zone_advisor. It judges stated values and measures nothing.

  python3 examples/outdoor-zone/plan_outdoor_zone.py
  python3 examples/outdoor-zone/plan_outdoor_zone.py --preset long-thin-70v-line-fail --wire-awg 12
  python3 examples/outdoor-zone/plan_outdoor_zone.py --preset backyard-70v-six-pass --tap-watts 30,30,15,15 --json
  python3 examples/outdoor-zone/plan_outdoor_zone.py --preset backyard-70v-six-pass --low-z --speaker-max-watts 100

The presets are ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, not products or measurements. Each name ends with its status:

* covered-driveway-pair-pass (default): two 8 ohm speakers under the eave above the garage door.
* backyard-70v-six-pass: six 30 W taps along a shaded backyard on a 70.7 V line.
* deep-yard-spill-dropoff-warn: two loud 8 ohm speakers on the house have to fill a deep yard. It warns about the drop
  from front to back, NOT about the neighbors: the advisor only reports how far the sound reaches.
* exposed-driveway-sun-warn: four speakers on a 100 V line in rain and sun. The rating is enough, but direct sun
  always warns.
* long-thin-70v-line-fail: eight 40 W taps at the end of 200 m of AWG 20. Only the loss in the cable fails.
* exposed-ip44-no-drip-loop-fail: IP44 speakers without a drip loop in full rain. Only the weatherproofing fails.

The advisor does not compare its sections with each other, so this script keeps them together:

* On a line, a speaker gets no more than its tap. The coverage gets the number of taps as speaker_count and the smallest
  tap as speaker_max_watts, and --speaker-max-watts is refused.
* One value of --tap-watts is for every speaker. A list has one tap per speaker and also sets their number, and
  --speaker-count has to agree with it. --speaker-count alone repeats the tap of the preset.
* The advisor gives the neighbor distance for full power. The "neighbor_reach" of this script adds the same figure with
  only the power that the target needs, and with the sum of unequal taps. Both are further calls of the advisor.
* The advisor does not take the level drop of the cable off the headroom at the far edge. A note shows both.
* --low-z plans an 8 ohm run without a line. The options of the line are refused then, as they are with a preset that
  has no line. The speaker cable and the load on the amplifier are NOT checked for such a run.

Exit status: 0 for PASS and WARN, and for --help and --list-presets; 1 for FAIL; 2 for an invalid option or value, with
one line "error: ..." on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import outdoor_zone_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 110
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}
DEFAULT_PRESET = 'covered-driveway-pair-pass'
SECTIONS = {'coverage': advisor.plan_outdoor_coverage, 'distributed_line': advisor.plan_70v_distributed_line,
            'weatherproofing': advisor.evaluate_weatherproofing}

# MADE-UP EXAMPLE VALUES. A preset with a line has equal taps and no speaker_count or speaker_max_watts of its own.
EAVE = {'ip_rating': 'IP54', 'exposure_tier': 'covered_eave', 'min_ambient_c': -10.0, 'max_ambient_c': 40.0,
        'uv_direct_sun': False, 'has_drip_loop': True, 'direct_burial_wire': False}
EXPOSED = {'ip_rating': 'IP66', 'exposure_tier': 'full_rain_sun', 'min_ambient_c': -15.0, 'max_ambient_c': 45.0,
           'uv_direct_sun': True, 'has_drip_loop': True, 'direct_burial_wire': True}
DRIVEWAY = {'area_depth_m': 5.0, 'area_width_m': 6.0, 'mount_height_m': 3.2, 'ear_height_m': 1.3,
            'speaker_sensitivity_db_1w_1m': 90.0, 'target_spl_db': 74.0, 'crest_factor_db': 12.0,
            'ambient_noise_dba': 55.0, 'neighbor_limit_dba': 55.0}
PRESETS = {
    'covered-driveway-pair-pass': {
        'about': 'two 8 ohm speakers under the eave above the garage door, facing the driveway',
        'expected': 'PASS',
        'plan': {'coverage': {**DRIVEWAY, 'speaker_count': 2, 'speaker_max_watts': 80.0}, 'weatherproofing': EAVE}},
    'backyard-70v-six-pass': {
        'about': 'six 30 W taps along a shaded backyard on a 70.7 V line',
        'expected': 'PASS',
        'plan': {
            'coverage': {**DRIVEWAY, 'area_depth_m': 6.0, 'area_width_m': 18.0, 'mount_height_m': 3.5,
                         'ear_height_m': 1.2, 'target_spl_db': 72.0, 'ambient_noise_dba': 50.0,
                         'neighbor_limit_dba': 50.0},
            'distributed_line': {'line_voltage': 70.7, 'tap_watts_list': [30.0] * 6, 'amp_rated_watts': 240.0,
                                 'cable_length_m': 60.0, 'wire_awg': 12, 'hpf_hz': 60.0},
            'weatherproofing': {**EXPOSED, 'exposure_tier': 'open_patio', 'uv_direct_sun': False}}},
    'deep-yard-spill-dropoff-warn': {
        'about': 'two loud 8 ohm speakers on the house for a deep yard: warns about the front-to-back drop; the reach '
                 'to the neighbors is large, but only reported and not judged',
        'expected': 'WARN',
        'plan': {
            'coverage': {**DRIVEWAY, 'area_depth_m': 12.0, 'area_width_m': 12.0, 'mount_height_m': 3.0,
                         'ear_height_m': 1.2, 'speaker_count': 2, 'speaker_sensitivity_db_1w_1m': 92.0,
                         'speaker_max_watts': 200.0, 'target_spl_db': 80.0, 'neighbor_limit_dba': 50.0},
            'weatherproofing': EAVE}},
    'exposed-driveway-sun-warn': {
        'about': 'four 25 W taps on a 100 V line along a driveway in rain and sun: suitable, but direct sun warns',
        'expected': 'WARN',
        'plan': {
            'coverage': {**DRIVEWAY, 'area_width_m': 20.0, 'target_spl_db': 72.0},
            'distributed_line': {'line_voltage': 100.0, 'tap_watts_list': [25.0] * 4, 'amp_rated_watts': 160.0,
                                 'cable_length_m': 50.0, 'wire_awg': 14, 'hpf_hz': 60.0},
            'weatherproofing': EXPOSED}},
    'long-thin-70v-line-fail': {
        'about': 'BROKEN example: eight 40 W taps at the end of 200 m of thin AWG 20 cable, loses too much',
        'expected': 'FAIL',
        'plan': {
            'coverage': {**DRIVEWAY, 'area_width_m': 60.0, 'target_spl_db': 72.0},
            'distributed_line': {'line_voltage': 70.7, 'tap_watts_list': [40.0] * 8, 'amp_rated_watts': 500.0,
                                 'cable_length_m': 200.0, 'wire_awg': 20, 'hpf_hz': 60.0},
            'weatherproofing': {**EXPOSED, 'uv_direct_sun': False}}},
    'exposed-ip44-no-drip-loop-fail': {
        'about': 'BROKEN example: IP44 speakers without a drip loop in full rain',
        'expected': 'FAIL',
        'plan': {
            'coverage': {**DRIVEWAY, 'area_width_m': 20.0, 'target_spl_db': 72.0},
            'distributed_line': {'line_voltage': 70.7, 'tap_watts_list': [25.0] * 4, 'amp_rated_watts': 160.0,
                                 'cable_length_m': 50.0, 'wire_awg': 14, 'hpf_hz': 60.0},
            'weatherproofing': {**EXPOSED, 'ip_rating': 'IP44', 'uv_direct_sun': False, 'has_drip_loop': False}}},
}

# Field of the advisor: (section, unit, help). The option is the name of the field.
NUMBERS = {
    'area_depth_m': ('coverage', 'm', 'depth of the area, away from the speakers'),
    'area_width_m': ('coverage', 'm', 'width of the area'),
    'speaker_count': ('coverage', '', 'number of speakers'),
    'mount_height_m': ('coverage', 'm', 'height of the speakers'),
    'ear_height_m': ('coverage', 'm', 'height of the ears'),
    'speaker_sensitivity_db_1w_1m': ('coverage', 'dB', 'level of one speaker at 1 W and 1 m'),
    'speaker_max_watts': ('coverage', 'W', 'most power per speaker; only without a line'),
    'target_spl_db': ('coverage', 'dB', 'average level wanted at the far edge'),
    'crest_factor_db': ('coverage', 'dB', 'peaks above the average'),
    'ambient_noise_dba': ('coverage', 'dBA', 'noise in the area'),
    'neighbor_limit_dba': ('coverage', 'dBA', 'level for the reported neighbor distance'),
    'amp_rated_watts': ('distributed_line', 'W', 'rating of the amplifier channel at the line voltage'),
    'cable_length_m': ('distributed_line', 'm', 'length of the line, one way'),
    'wire_awg': ('distributed_line', '', 'AWG of the line; a smaller number is thicker'),
    'min_ambient_c': ('weatherproofing', 'C', 'lowest temperature'),
    'max_ambient_c': ('weatherproofing', 'C', 'highest temperature')}
WHOLE_NUMBERS = ('speaker_count', 'wire_awg')
FLAGS = {'has_drip_loop': ('--drip-loop', 'the cable has a drip loop'),
         'uv_direct_sun': ('--uv-direct-sun', 'the sun reaches the speaker or the cable'),
         'direct_burial_wire': ('--direct-burial-wire', 'the wire is rated for direct burial')}
LIMITS = {**advisor.COVERAGE_LIMITS, **advisor.LINE_LIMITS, **advisor.WEATHER_LIMITS}
LINE_FIELDS = ('line_voltage', 'tap_watts_list', 'amp_rated_watts', 'cable_length_m', 'wire_awg', 'hpf_hz')
OPTION_NAMES = {'tap_watts_list': '--tap-watts', 'has_drip_loop': '--drip-loop'}

# Section: (title, ((field of the report, label, unit), ...)).
ROWS = {
    'coverage': ('Coverage (free field)', (
        ('d_near_m', 'Nearest listener', 'm'), ('d_far_m', 'Far edge', 'm'),
        ('dropoff_db', 'Front-to-back drop', 'dB'), ('max_avg_spl_db', 'Highest average level, far edge', 'dB'),
        ('headroom_db', 'Headroom, far edge', 'dB'),
        ('required_watts_per_speaker', 'Power needed per speaker', 'W'))),
    'distributed_line': ('Distributed line', (
        ('total_tap_watts', 'Sum of the taps', 'W'), ('amp_utilization_pct', 'Amplifier utilization', '%'),
        ('recommended_amp_watts', 'Smallest recommended amplifier', 'W'),
        ('line_impedance_ohm', 'Line impedance', 'ohm'), ('loop_resistance_ohm', 'Cable loop resistance', 'ohm'),
        ('loss_db', 'Power loss in the cable', 'dB'), ('level_drop_db', 'Level drop at the speakers', 'dB'))),
    'weatherproofing': ('Weatherproofing', (('required_ip', 'Smallest IP rating for this place', ''),))}
REACH_ROWS = (('full_power_m', 'At full power'), ('at_target_m', 'With just the power for the target'))

VALUES_NOTE = 'The presets are made-up examples. Replace their values with those of your own zone.'
NEIGHBOR_NOTE = ('The neighbor distance is an estimate that the advisor only reports. It is NOT judged, so a PASS does '
                 'not mean that the neighbors are fine: compare it with the distance to the property line yourself.')
LOW_Z_NOTE = ('Low-impedance 8 ohm run: there is no distributed line to check. The speaker cable and the load on the '
              'amplifier are NOT checked here; see garage_audio.cabling_advisor.')
CARRIED_NOTE = 'On the line a speaker gets no more than its tap, so the taps set the number and power of the speakers.'
TAP_VOLTAGE_NOTE = ('The taps are taken as watts at the stated line voltage: a tap marked for 70 V takes twice the '
                    'power on 100 V.')


class InputError(ValueError):
    """Options that do not fit together."""


def option_of(field):
    return OPTION_NAMES.get(field, '--' + field.replace('_', '-'))


# ---- plan ----------------------------------------------------------------------------------------
def build_plan(preset, overrides, low_z=False):
    """(the spec for audit_outdoor_zone_plan, notes) of a preset with the options that were given."""
    plan = {name: dict(values) for name, values in PRESETS[preset]['plan'].items()}
    left, notes, coverage = dict(overrides), [], plan['coverage']
    preset_line = plan.get('distributed_line')
    if low_z or not preset_line:
        unused = [option_of(field) if left[field] is not None else '--no-hpf' for field in LINE_FIELDS if field in left]
        if unused:
            why = 'of --low-z' if low_z else f'the preset {preset} is a low-impedance 8 ohm run'
            raise InputError(f"{', '.join(unused)}: there is no distributed line, because {why}")
        notes.append(LOW_Z_NOTE)
        if preset_line:
            del plan['distributed_line']
            taps = preset_line['tap_watts_list']
            coverage.update(speaker_count=len(taps), speaker_max_watts=taps[0])
            if 'speaker_max_watts' not in left:
                notes.append(f'The power per speaker stays at the {taps[0]:g} W of the dropped tap. Set '
                             '--speaker-max-watts for the 8 ohm speakers.')
    else:
        if 'speaker_max_watts' in left:
            raise InputError('--speaker-max-watts: on a distributed line the tap decides; use --tap-watts or --low-z')
        count = left.pop('speaker_count', None)
        taps = left.pop('tap_watts_list', preset_line['tap_watts_list'][:1])
        if len(taps) == 1:
            taps = taps * (count or len(preset_line['tap_watts_list']))
        elif count not in (None, len(taps)):
            raise InputError(f'--speaker-count: is {count}, but --tap-watts has {len(taps)} taps')
        preset_line['tap_watts_list'] = taps
        coverage.update(speaker_count=len(taps), speaker_max_watts=min(taps))
        notes.append(CARRIED_NOTE)
        if 'line_voltage' in left:
            notes.append(TAP_VOLTAGE_NOTE)
    for field, value in left.items():
        section = NUMBERS[field][0] if field in NUMBERS else (
            'distributed_line' if field in LINE_FIELDS else 'weatherproofing')
        plan[section][field] = value
    return plan, notes


def run_sections(plan):
    """The report of each section, or None. What the advisor refuses is an invalid input and not a failed plan."""
    reports = dict.fromkeys(SECTIONS)
    for name in ('distributed_line', 'coverage', 'weatherproofing'):    # the taps come first: coverage depends on them
        if name in plan:
            reports[name] = SECTIONS[name](plan[name])
    return reports


def reach(coverage, **changes):
    """d_quiet_m of the advisor for a changed coverage, or None where that is outside its limits."""
    try:
        return advisor.plan_outdoor_coverage({**coverage, **changes})['d_quiet_m']
    except advisor.OutdoorZoneAdvisorError:
        return None


def neighbor_reach(plan, reports):
    """(where the sound has dropped to the limit of the neighbors, notes). Every distance is one of the advisor."""
    coverage, covered, line = plan['coverage'], reports['coverage'], reports['distributed_line']
    full, at_target, notes = covered['d_quiet_m'], None, []
    if line and len(set(plan['distributed_line']['tap_watts_list'])) > 1:
        # All speakers count as one source, so one speaker with the sum of the taps is the same.
        full = reach(coverage, speaker_count=1, speaker_max_watts=line['total_tap_watts'])
        shown = 'it is outside the limits of the advisor' if full is None else f'it is {full:.1f} m'
        notes.append('The taps differ. The coverage is judged with the smallest one, so its d_quiet_m of '
                     f"{covered['d_quiet_m']:.1f} m is too short: for the sum of the taps {shown}.")
    elif covered['headroom_db'] >= 0:
        at_target = reach(coverage, speaker_max_watts=covered['required_watts_per_speaker'])
    return {'judged': False, 'limit_dba': covered['inputs']['neighbor_limit_dba'], 'full_power_m': full,
            'at_target_m': at_target}, notes


def build_report(preset, overrides=None, low_z=False):
    """The whole report, ready for JSON. Raises InputError or OutdoorZoneAdvisorError for an invalid input."""
    overrides = overrides or {}
    plan, notes = build_plan(preset, overrides, low_z)
    reports = run_sections(plan)
    audit = advisor.audit_outdoor_zone_plan(plan)
    spill, spill_notes = neighbor_reach(plan, reports)
    line = reports['distributed_line']
    if line:
        notes.append(f"The cable lowers the level at the speakers by {line['level_drop_db']:.2f} dB. The advisor does "
                     f"not take that off the headroom of {reports['coverage']['headroom_db']:.2f} dB at the far edge.")
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'preset': preset,
            'about': PRESETS[preset]['about'], 'system': 'distributed_line' if line else 'low_impedance',
            'status': STATUS_OF[audit['status']], 'exit_code': 0 if audit['ok'] else 1, 'low_z': low_z,
            'overrides': overrides, 'inputs': plan, 'neighbor_reach': spill, 'sections': reports, 'audit': audit,
            'notes': [VALUES_NOTE, NEIGHBOR_NOTE, *notes, *spill_notes], 'safety_note': audit['safety_note']}


# ---- text ----------------------------------------------------------------------------------------
def wrapped(text, first='  - '):
    return textwrap.fill(text, WIDTH, initial_indent=first, subsequent_indent=' ' * len(first),
                         break_on_hyphens=False)


def shown(value):
    if value is None:
        return 'none'
    if type(value) is bool:
        return 'yes' if value else 'no'
    if type(value) is list:
        return ', '.join(map(shown, value))
    return f'{value:.10g}' if type(value) is float else str(value)


def section_lines(name, report, inputs):
    title, rows = ROWS[name]
    if report is None:
        return ['', f'{title}: SKIPPED', wrapped(LOW_Z_NOTE, '  ')]
    lines = ['', f"{title}: {STATUS_OF[report['status']]}",
             wrapped('; '.join(f'{field} {shown(value)}' for field, value in inputs.items()), '  Inputs: ')]
    for field, label, unit in rows:
        value = report[field]
        lines.append(f'  {label:<36}' + (value if type(value) is str else f'{value:.3f} {unit}'))
    return lines + [wrapped(check['message'], f"  [{STATUS_OF[check['status']]}] {check['name']}: ")
                    for check in report['checks']]


def as_text(result):
    audit, spill = result['audit'], result['neighbor_reach']
    lines = [f"Outdoor zone planner: {result['preset']}", wrapped(result['about'], ''), f"Status: {result['status']}"]
    if result['overrides'] or result['low_z']:
        given = [option_of(field) if value is not None else '--no-hpf' for field, value in result['overrides'].items()]
        lines.append(wrapped(', '.join([*given, *(['--low-z'] if result['low_z'] else [])]), 'Changed by options: '))
    for name in SECTIONS:
        lines += section_lines(name, result['sections'][name], result['inputs'].get(name))
        if name == 'coverage':
            lines += ['', f"Distance at which the sound drops to {spill['limit_dba']:g} dBA (reported, NOT judged)"]
            lines += [f'  {label:<36}' + ('not available' if spill[field] is None else f'{spill[field]:.1f} m')
                      for field, label in REACH_ROWS]
    issues = [wrapped(issue['message'], f"  [{STATUS_OF[issue['severity']]}] ") for issue in audit['issues']]
    lines += ['', 'Issues:', *(issues or ['  none'])]
    lines += ['', 'Recommendations:', *map(wrapped, audit['recommendations'])]
    lines += ['', 'Notes:', *(wrapped(note) for note in result['notes'] if note != LOW_Z_NOTE)]    # shown above
    lines += ['', wrapped(result['safety_note'], 'Safety note: '), '']
    lines.append('Checks: ' + ', '.join(f"{check['name']} {check['status'].upper()}" for check in audit['checks']))
    return '\n'.join([*lines, f"Result: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({'schema_version': SCHEMA_VERSION, 'presets': [
            {'preset': name, 'about': preset['about'], 'expected_status': preset['expected'],
             'default': name == DEFAULT_PRESET, 'values': preset['plan']} for name, preset in PRESETS.items()]})
    return '\n'.join(f"{name:<32}{preset['expected']:<6}{preset['about']}"
                     f"{' (default)' if name == DEFAULT_PRESET else ''}" for name, preset in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def number(field, unit=''):
    """An argparse type for a finite number within the limits of the advisor."""
    (low, high), whole = LIMITS[field], field in WHOLE_NUMBERS

    def parse(text):
        try:
            value = int(text) if whole else float(text)
        except ValueError:
            value = math.nan
        if not low <= value <= high:        # NaN fails every comparison
            raise argparse.ArgumentTypeError(f"must be a {'whole ' if whole else ''}number from {low:g} to {high:g} "
                                             f'{unit}'.rstrip() + f', not {text[:40]!r}')
        return value
    return parse


def tap_list(text):
    return [number('tap_watts_list', 'W')(item) for item in text.split(',')]


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def in_range(text, field, unit):
    low, high = LIMITS[field]
    return f'{text}, {low:g} to {high:g} {unit}'.rstrip()


def build_parser():
    listed = '\n'.join(f"  {name} ({preset['expected']}{', default' if name == DEFAULT_PRESET else ''})"
                       for name, preset in PRESETS.items())
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME] [--json] [options] | --list-presets [--json]    (see --help)',
                    formatter_class=argparse.RawDescriptionHelpFormatter,
                    epilog=f'presets, which are made-up examples:\n{listed}\n\n'
                           'Read-only: nothing is played, written or applied.\n'
                           'Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid option or value.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME', help='one of the presets below')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their expected status')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text')
    parser.add_argument('--low-z', action='store_true', help='plan an 8 ohm run without a distributed line')

    # Without a default, only the options that were given are in the result.
    given = {'default': argparse.SUPPRESS}
    groups = {name: parser.add_argument_group(f'{ROWS[name][0]}, replaces values of the preset') for name in SECTIONS}
    for field, (section, unit, text) in NUMBERS.items():
        groups[section].add_argument(option_of(field), dest=field, type=number(field, unit),
                                     metavar=unit.upper() or 'N', help=in_range(text, field, unit), **given)
    line = groups['distributed_line']
    line.add_argument('--line-voltage', type=float, choices=advisor.LINE_VOLTAGES, help='70.7 or 100 V', **given)
    line.add_argument('--tap-watts', dest='tap_watts_list', type=tap_list, metavar='W[,W...]', **given,
                      help=in_range('one tap for every speaker, or a list with one per speaker', 'tap_watts_list',
                                    'W each'))
    high_pass = line.add_mutually_exclusive_group()
    high_pass.add_argument('--hpf-hz', type=number('hpf_hz', 'Hz'), metavar='HZ',
                           help=in_range('high-pass before the line', 'hpf_hz', 'Hz'), **given)
    high_pass.add_argument('--no-hpf', dest='hpf_hz', action='store_const', const=None, help='there is no high-pass',
                           **given)
    weather = groups['weatherproofing']
    weather.add_argument('--ip-rating', metavar='IPXX', help='IP and two digits, such as IP65; write 0 for an X',
                         **given)
    weather.add_argument('--exposure-tier', choices=advisor.EXPOSURE_TIERS, help='where the speakers hang', **given)
    for field, (option, text) in FLAGS.items():
        either = weather.add_mutually_exclusive_group()
        either.add_argument(option, dest=field, action='store_const', const=True, help=text, **given)
        either.add_argument(option.replace('--', '--no-', 1), dest=field, action='store_const', const=False,
                            help='the opposite', **given)
    return parser


def in_options(message):
    """The message of the advisor with the options instead of its field names."""
    fields = '|'.join([*LIMITS, 'line_voltage', 'ip_rating', 'exposure_tier', *FLAGS])
    return re.sub(rf'\b(?:spec\.)?({fields})\b', lambda found: option_of(found[1]), message)


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, listing, as_json, low_z = (overrides.pop(name) for name in ('preset', 'list_presets', 'json', 'low_z'))
    if listing:
        if overrides or low_z:
            parser.error('--list-presets: goes only with --json')
        print(list_presets(as_json))
        return 0
    try:
        result = build_report(preset or DEFAULT_PRESET, overrides, low_z)
    except InputError as error:
        parser.error(str(error))                        # exits with 2
    except advisor.OutdoorZoneAdvisorError as error:
        parser.error(in_options(error.message))
    print(as_json_text(result) if as_json else as_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
