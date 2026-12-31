#!/usr/bin/env python3
"""Property-line SPL budget: how loud the garage may be inside before the neighbor gets more than the limit.

    python3 examples/neighbor-noise/property_line_budget.py --distance-m 15 [--day-limit-dba 55] [--night-limit-dba 45]
        [--door-state open|closed|compare] [--format table|json] [...]

Standard library only. Read-only: it plays nothing, writes nothing and applies nothing. It calls the open door advisor
(garage_audio.open_door_advisor) and the loudness planner (garage_audio.loudness_planner).

Model:

* Open door: evaluate_open_door_coverage gives the level 1 m in front of the bay, which is the indoor level less the aim
  loss. evaluate_driveway_spill takes that as its source level and gives the level at the property line.
* Closed door: the advisor only knows an OPEN bay. The level 1 m outside is the indoor level less a transmission loss,
  15 dB in dBA and 5 dB in the bass. These two are PLANNING ASSUMPTIONS of this script and no advisor output. Verify
  them: with the speakers facing the bay, measure at 1 m outside with the door open and then closed, in dBA and in dBC.
  From there on, the spill model is the same. A closed door is never counted as less than the aim loss of an open one.
* Bass: the advisor describes it as an offset, dBC minus dBA. The aim loss is an A-weighted figure and bass is nearly
  omnidirectional, so the bass gets NO aim loss here: the offset outside is the offset inside plus the aim loss. For the
  closed door it is the offset inside plus the difference of the two transmission losses.
* Two limits: the dBA limit, and the low-frequency planning limit of the advisor, the dBA limit + 10 dB, in dBC.
  All losses are fixed numbers of dB, so the highest indoor level is the reference level plus the smaller of the two
  margins there. It is rounded down to 0.1 dB, and the advisor is asked again at that level to verify it.
* Trims: the dsp_cuts of the advisor when the reference level is played. The master trim meets the dBA limit and the sub
  trim takes the rest of the bass. With a sub trim the garage may therefore be louder than the highest indoor level,
  which is for music with its bass as it is. The broadband trim is for systems without a separate sub trim.
* The advisor takes source levels from 30 to 140 dBA. Below that, it is asked at the lowest level it takes, and the
  result is moved down by the same number of dB. Above it, the indoor level is capped. Both are noted in the report.

Exit status: 0 = report printed, 1 = an audit or a limit check of the report failed, 2 = an option cannot be used.
"""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.loudness_planner import LISTENING_PRESETS, LISTENING_SPL_DB, plan_safe_listening
from garage_audio.open_door_advisor import (AIM_LOSS_DB, BARRIER_M, BASS_OFFSET_DB, BAY_REFERENCE_M, DISTANCE_M,
                                            HEARING_DBA, LIMIT_DBA, LOW_FREQUENCY_ALLOWANCE_DB, SPL_DBA, TARGET_DBA,
                                            OpenDoorAdvisorError, audit_open_door_plan, evaluate_driveway_spill,
                                            evaluate_open_door_coverage)

# PLANNING ASSUMPTIONS for a closed sectional door. Typical values, not advisor output; verify them by measuring.
CLOSED_DOOR_TL_DBA_DB = 15.0
CLOSED_DOOR_TL_BASS_DB = 5.0
CLOSED_DOOR_TL_DB = (0.0, 30.0)             # accepted range; with REFERENCE_DBA it keeps the source level at 30 or more
REFERENCE_DBA = (60.0, 110.0)

# A 2-car garage. It decides the bass that is lost inside when the door opens, and not the budget.
GARAGE = {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7, 'door_width_m': 4.9, 'door_height_m': 2.1}
SOURCE_HEIGHT_M, RECEIVER_HEIGHT_M = 1.2, 1.5       # for the fence: speaker and ear
LOUDNESS_PRESET = 'late_night'

# Option: (default, lowest, highest, unit, help). The advisor takes every value in these ranges.
NUMBERS = {
    'distance_m': (None, BAY_REFERENCE_M, DISTANCE_M[1], 'm', 'from the garage door to the property line, required'),
    'day_limit_dba': (55.0, *LIMIT_DBA, 'dBA', 'daytime limit at the property line'),
    'evening_limit_dba': (50.0, *LIMIT_DBA, 'dBA', 'evening limit, a planning value between day and night'),
    'night_limit_dba': (45.0, *LIMIT_DBA, 'dBA', 'limit in the quiet hours'),
    'reference_indoor_dba': (80.0, *REFERENCE_DBA, 'dBA', 'indoor level at a trim of 0 dB'),
    'bass_offset_db': (10.0, *BASS_OFFSET_DB, 'dB', 'dBC minus dBA of the music inside'),
    'closed_door_tl_dba_db': (CLOSED_DOOR_TL_DBA_DB, *CLOSED_DOOR_TL_DB, 'dB',
                              'planning assumption: what the closed door takes from the dBA level'),
    'closed_door_tl_bass_db': (CLOSED_DOOR_TL_BASS_DB, *CLOSED_DOOR_TL_DB, 'dB',
                               'planning assumption: what the closed door takes from the bass'),
    'fence_height_m': (None, *BARRIER_M, 'm', 'top of a fence, together with --fence-distance-m'),
    'fence_distance_m': (None, *DISTANCE_M, 'm', 'from the garage door to the fence'),
}
# Name: (door, option of the limit, time_of_day of the advisor).
SCENARIOS = {
    'daytime_door_open': ('open', 'day_limit_dba', 'daytime'),
    'daytime_door_closed': ('closed', 'day_limit_dba', 'daytime'),
    'evening_door_closed': ('closed', 'evening_limit_dba', 'evening'),
    'late_night_quiet': ('closed', 'night_limit_dba', 'quiet_hours'),
}
DOOR_STATES = ('open', 'closed', 'compare')

SAFETY_NOTE = ('Planning estimate, not a measurement and not legal advice: measure at the property line in dBA and dBC '
               'with the music that you really play, and check the local noise rules. Nothing was played or applied.')
MODEL_NOTE = (f"The model treats the bay as a small source at {BAY_REFERENCE_M:g} m. Near a door that is "
              f"{GARAGE['door_width_m']:g} m wide, the level falls more slowly, so the neighbor may get more than "
              'estimated.')
LOUDNESS_CAUTION = ('Quiet-hours neighbor scenes avoid loudness compensation: it keeps the bass, and bass is what '
                    'passes through walls. If you use it, do not turn the volume up to '
                    'make up for the quieter midrange.')


class InputError(ValueError):
    """Options that do not fit together."""


def tidy(value):
    return round(value, 6) + 0.0  # no -0.0


def floor_tenth(value):
    return math.floor(tidy(value * 10)) / 10 + 0.0


# ---- input ---------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def number(low, high, unit):
    """An argparse type for a finite number from ``low`` to ``high``."""
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError('must be a number') from None
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError('must be a finite number')
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low:g} to {high:g} {unit}')
        return value
    return parse


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def make_parser():
    parser = Parser(description='Property-line SPL budget: the highest indoor level that keeps the neighbor within the '
                                'limit, with the garage door open and closed.',
                    epilog='Read-only: nothing is played, written or applied. Uses the open door advisor '
                           '(garage_audio.open_door_advisor) and the loudness planner (garage_audio.loudness_planner). '
                           'Exit status: 0 = report printed, 1 = a check of the report failed, 2 = an option cannot be '
                           'used.',
                    allow_abbrev=False)
    for name, (default, low, high, unit, text) in NUMBERS.items():
        shown = '' if default is None else f' (default: {default:g})'
        parser.add_argument(option(name), type=number(low, high, unit), metavar=unit.upper(), default=default,
                            required=name == 'distance_m', help=f'{text}, {low:g} to {high:g} {unit}{shown}')
    parser.add_argument('--speaker-orientation', choices=tuple(AIM_LOSS_DB), default='facing_outward',
                        help='where the speakers point, seen from the bay (default: facing_outward)')
    parser.add_argument('--door-state', choices=DOOR_STATES, default='compare',
                        help='which scenarios to show (default: compare, which shows all)')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='output format (default: table)')
    return parser


def check_together(values):
    """Refuses options that are valid alone but not together."""
    if values['closed_door_tl_bass_db'] > values['closed_door_tl_dba_db']:
        raise InputError('--closed-door-tl-bass-db: must not be above --closed-door-tl-dba-db: a door stops less bass')
    if (values['fence_height_m'] is None) != (values['fence_distance_m'] is None):
        raise InputError('--fence-height-m and --fence-distance-m: give both or none')
    if values['fence_distance_m'] is not None and values['fence_distance_m'] >= values['distance_m']:
        raise InputError('--fence-distance-m: the fence must be nearer than --distance-m')
    for door in ('open', 'closed'):
        offset = outside(door, values)[1]
        if offset > BASS_OFFSET_DB[1]:
            raise InputError(f'--bass-offset-db: with the door {door} the bass outside would be {offset:g} dB above '
                             f'the dBA level, and the advisor takes at most {BASS_OFFSET_DB[1]:g} dB')


# ---- model ---------------------------------------------------------------------------------------
def outside(door, values):
    """(loss in dBA from the inside to 1 m outside, dBC minus dBA there)."""
    aim = AIM_LOSS_DB[values['speaker_orientation']]
    if door == 'open':
        return aim, tidy(values['bass_offset_db'] + aim)
    loss = max(values['closed_door_tl_dba_db'], aim)
    return loss, tidy(values['bass_offset_db'] + loss - values['closed_door_tl_bass_db'])


def coverage_at(indoor, values):
    """The advisor's report on the level 1 m in front of the open bay. It is not asked to reach any target."""
    return evaluate_open_door_coverage(**GARAGE, indoor_spl_dba=indoor, driveway_distance_m=BAY_REFERENCE_M,
                                       target_driveway_spl_dba=TARGET_DBA[0], headroom_db=0.0,
                                       speaker_orientation=values['speaker_orientation'])


def spill_at(door, indoor, limit, time_of_day, values):
    """(the advisor's report on the neighbor at this indoor level, whether the audits confirm every report used)."""
    loss, offset = outside(door, values)
    reports = []
    if door == 'open':
        coverage = coverage_at(indoor, values)
        reports.append(coverage)
        source = coverage['predicted_driveway_spl_dba']
    else:
        source = tidy(indoor - loss)
    fence = {} if values['fence_height_m'] is None else {
        'barrier_height_m': values['fence_height_m'], 'source_to_barrier_m': values['fence_distance_m'],
        'source_height_m': SOURCE_HEIGHT_M, 'receiver_height_m': RECEIVER_HEIGHT_M}
    spill = evaluate_driveway_spill(source_spl_dba=source, neighbor_distance_m=values['distance_m'],
                                    bass_offset_dbc_minus_dba=offset, time_of_day=time_of_day,
                                    ordinance_limit_dba=limit, source_reference_distance_m=BAY_REFERENCE_M, **fence)
    reports.append(spill)
    return spill, all(audit_open_door_plan(report['inputs'], report)['ok'] for report in reports)


def evaluate_scenario(name, values):
    """(the scenario for the report, whether every audit and check passed)."""
    door, limit_option, time_of_day = SCENARIOS[name]
    limit, reference = values[limit_option], values['reference_indoor_dba']
    at_reference, reference_ok = spill_at(door, reference, limit, time_of_day, values)
    bass_limit = at_reference['low_frequency']['planning_limit_dbc']
    dba_room = at_reference['compliance']['margin_db']
    bass_room = tidy(bass_limit - at_reference['neighbor_low_frequency_spl_dbc'])
    binding = 'both' if dba_room == bass_room else 'dba' if dba_room < bass_room else 'bass'
    indoor, notes = floor_tenth(reference + min(dba_room, bass_room)), []
    if indoor > SPL_DBA[1]:
        indoor, binding = SPL_DBA[1], 'advisor_range'
        notes.append(f'Capped at {SPL_DBA[1]:g} dBA, the highest level that the advisor takes.')

    # The advisor takes no level below 30 dBA, inside or as a source; then ask it there and move the result down.
    asked = max(indoor, SPL_DBA[0] + outside(door, values)[0])
    shift = tidy(indoor - asked)
    at_max, max_ok = spill_at(door, asked, limit, time_of_day, values)
    neighbor = tidy(at_max['neighbor_spl_dba'] + shift)
    neighbor_bass = tidy(at_max['neighbor_low_frequency_spl_dbc'] + shift)
    if shift < 0:
        notes.append(f'The level at 1 m outside is below the {SPL_DBA[0]:g} dBA that the advisor takes; its result for '
                     f'{asked:.1f} dBA inside was moved down by {-shift:.1f} dB.')
    if indoor < SPL_DBA[0]:
        notes.append(f'Below {SPL_DBA[0]:g} dBA inside there is no useful music level: do not play in this scenario.')
    if indoor >= HEARING_DBA:
        notes.append(f'Safe for the neighbor is not safe for you: from {HEARING_DBA:g} dBA, long exposure can harm '
                     'hearing.')

    cuts = at_reference['dsp_cuts']
    master, sub = cuts['master_trim_db'], cuts['sub_trim_db']
    trimmed, trimmed_bass = (tidy(at_reference['neighbor_spl_dba'] + master),
                             tidy(at_reference['neighbor_low_frequency_spl_dbc'] + master + sub))
    broadband = min(0.0, tidy(indoor - reference))
    passed = (reference_ok and max_ok and neighbor <= limit and neighbor_bass <= bass_limit
              and trimmed <= limit and trimmed_bass <= bass_limit and max(master, sub, broadband) <= 0)
    return {
        'name': name, 'door': door, 'limit_dba': limit, 'bass_planning_limit_dbc': bass_limit,
        'max_safe_indoor_spl_dba': indoor, 'binding_constraint': binding,
        'level_at_1m_outside_dba': tidy(at_max['inputs']['source_spl_dba'] + shift),
        'neighbor_spl_dba': neighbor, 'margin_db': tidy(limit - neighbor),
        'neighbor_low_frequency_spl_dbc': neighbor_bass, 'bass_margin_db': tidy(bass_limit - neighbor_bass),
        'trims': {'reference_indoor_dba': reference, 'master_trim_db': master, 'sub_trim_db': sub,
                  'high_pass_hz': cuts['high_pass_hz'], 'indoor_spl_with_trims_dba': tidy(reference + master),
                  'broadband_trim_db': broadband},
        'advisor_check': {'function': 'evaluate_driveway_spill', 'inputs': at_max['inputs'], 'level_shift_db': shift},
        'notes': notes}, passed


def compare_doors(scenarios, values):
    """(what the open door costs at the same indoor level, whether the audits passed)."""
    indoor, limit = values['reference_indoor_dba'], values['day_limit_dba']
    (opened, open_ok), (closed, closed_ok) = (spill_at(door, indoor, limit, 'daytime', values)
                                              for door in ('open', 'closed'))
    open_max, closed_max = (scenarios[name]['max_safe_indoor_spl_dba']
                            for name in ('daytime_door_open', 'daytime_door_closed'))
    result = {'indoor_spl_dba': indoor}
    for key, field in (('dba', 'neighbor_spl_dba'), ('bass_dbc', 'neighbor_low_frequency_spl_dbc')):
        result[key] = {'neighbor_door_open': opened[field], 'neighbor_door_closed': closed[field],
                       'open_minus_closed_db': tidy(opened[field] - closed[field])}
    # Two capped levels say nothing about the door.
    capped = 'advisor_range' in (scenarios[name]['binding_constraint']
                                 for name in ('daytime_door_open', 'daytime_door_closed'))
    result['extra_indoor_db_with_door_closed_at_day_limit'] = None if capped else tidy(closed_max - open_max)
    return result, open_ok and closed_ok


def loudness_hint(scenario):
    """(hint of the loudness planner for listening at the highest indoor level, whether its audit passed).

    The dBA level is taken as the listening level of the planner, which is an approximation.
    """
    indoor = scenario['max_safe_indoor_spl_dba']
    reference = LISTENING_PRESETS[LOUDNESS_PRESET]['reference_spl_db']
    hint = {'scenario': scenario['name'], 'max_safe_indoor_spl_dba': indoor, 'status': 'not_needed',
            'listening_spl_db': None, 'reference_spl_db': reference, 'level_change_1khz_db': None, 'min_gain_db': None,
            'max_gain_db': None, 'filters': [], 'notes': []}
    if indoor >= reference:
        beyond = (f', and it is above the {LISTENING_SPL_DB[1]:g} dB that the planner takes'
                  if indoor > LISTENING_SPL_DB[1] else '')
        hint['notes'].append(f'Not needed: the level is not below the reference of {reference:g} dB{beyond}.')
        return hint, True
    listening = max(indoor, LISTENING_SPL_DB[0])
    if listening > indoor:
        hint['notes'].append(f'Calculated for {listening:g} dB, the lowest level that the planner takes; the allowed '
                             f'level is only {indoor:.1f} dBA.')
    plan = plan_safe_listening(preset=LOUDNESS_PRESET, listening_spl_db=listening, target_avg_spl_db=listening)
    curve = plan['loudness']
    hint.update({key: curve[key] for key in ('listening_spl_db', 'level_change_1khz_db', 'min_gain_db', 'max_gain_db',
                                             'filters')})
    hint['status'] = 'clamped' if listening > indoor else 'optional'
    hint['notes'].append(LOUDNESS_CAUTION)
    # plan_safe_listening audits its own plan with audit_loudness_plan.
    return hint, plan['safety']['safe']


def build_report(values, door_state='compare'):
    """The whole report, ready for JSON. ``door_state`` only decides what of it is shown."""
    check_together(values)
    scenarios, hints, passed = {}, {}, []
    for name in SCENARIOS:
        scenarios[name], ok = evaluate_scenario(name, values)
        hints[name], hint_ok = loudness_hint(scenarios[name])
        passed += [ok, hint_ok]
    comparison, ok = compare_doors(scenarios, values)
    passed.append(ok)
    coverage = coverage_at(values['reference_indoor_dba'], values)
    shown = [name for name, (door, _, _) in SCENARIOS.items() if door_state in (door, 'compare')]
    aim = AIM_LOSS_DB[values['speaker_orientation']]
    return {
        'applied': False, 'audits_ok': all(passed), 'inputs': {**values, 'door_state': door_state},
        'assumptions': {
            'closed_door': {
                'kind': 'planning_assumption', 'tl_dba_db': values['closed_door_tl_dba_db'],
                'tl_bass_db': values['closed_door_tl_bass_db'],
                'note': 'Typical planning values, not advisor output. Verify them: measure 1 m outside with the door '
                        'open and then closed, in dBA and in dBC.'},
            'open_door': {
                'aim_loss_dba_db': aim, 'aim_loss_bass_db': 0.0,
                'bass_boundary_loss_db': coverage['bass_boundary_loss_db'],
                'note': 'The bass lost inside when the door opens (bass_boundary_loss_db) is not credited to the '
                        'neighbor.'},
            'garage': dict(GARAGE), 'low_frequency_allowance_db': LOW_FREQUENCY_ALLOWANCE_DB,
            'model_note': MODEL_NOTE},
        'scenarios': [scenarios[name] for name in shown],
        'comparison': comparison if door_state == 'compare' else None,
        'loudness_hints': [hints[name] for name in shown], 'safety_note': SAFETY_NOTE}


# ---- table ---------------------------------------------------------------------------------------
def print_columns(rows):
    """Aligned columns: the first one to the left, the others to the right."""
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        print('  '.join([row[0].ljust(widths[0]), *(cell.rjust(width) for cell, width in zip(row[1:], widths[1:]))]))


def section(title):
    print(f'\n== {title} ==')


def print_table(report):
    inputs, assumptions = report['inputs'], report['assumptions']
    closed = assumptions['closed_door']
    print('Property-line SPL budget. Read-only: nothing is played, written or applied.')
    section('Inputs')
    rows = [('Distance to the property line', f"{inputs['distance_m']:g} m"),
            ('Limits, day / evening / night', ' / '.join(f"{inputs[f'{name}_limit_dba']:g}" for name in (
                'day', 'evening', 'night')) + ' dBA'),
            ('Reference indoor level', f"{inputs['reference_indoor_dba']:g} dBA at a trim of 0 dB"),
            ('Bass of the music', f"dBC is {inputs['bass_offset_db']:g} dB above dBA"),
            ('Speakers', f"{inputs['speaker_orientation']}, aim loss "
                         f"{assumptions['open_door']['aim_loss_dba_db']:g} dB in dBA, none in the bass")]
    if inputs['fence_height_m'] is not None:
        rows.append(('Fence', f"{inputs['fence_height_m']:g} m high, {inputs['fence_distance_m']:g} m from the door"))
    for label, text in rows:
        print(f'{label:<31}{text}')

    section('Planning assumptions')
    print(f"Closed door: -{closed['tl_dba_db']:g} dB in dBA, -{closed['tl_bass_db']:g} dB in the bass. "
          f"{closed['note']}")
    print(f"Bass limit: the dBA limit + {assumptions['low_frequency_allowance_db']:g} dB, in dBC; a planning value and "
          'not a law.')
    print(assumptions['model_note'])

    section('Highest indoor level that is safe for the neighbor')
    print_columns([('Scenario', 'Limit dBA', 'Max indoor dBA', 'Neighbor dBA', 'Margin dB', 'Neighbor bass dBC',
                    'Bass limit dBC', 'Set by')] + [
        (item['name'], f"{item['limit_dba']:.1f}", f"{item['max_safe_indoor_spl_dba']:.1f}",
         f"{item['neighbor_spl_dba']:.1f}", f"{item['margin_db']:.1f}", f"{item['neighbor_low_frequency_spl_dbc']:.1f}",
         f"{item['bass_planning_limit_dbc']:.1f}", item['binding_constraint']) for item in report['scenarios']])
    for item in report['scenarios']:
        for text in item['notes']:
            print(f"- {item['name']}: {text}")

    section(f"Scene trims, from {inputs['reference_indoor_dba']:g} dBA indoors (cuts only)")
    rows = [('Scenario', 'Master dB', 'Sub dB', 'High-pass Hz', 'Indoor dBA then', 'Or broadband dB')]
    for item in report['scenarios']:
        trims = item['trims']
        high_pass = '-' if trims['high_pass_hz'] is None else f"{trims['high_pass_hz']:g}"
        rows.append((item['name'], f"{trims['master_trim_db']:.1f}", f"{trims['sub_trim_db']:.1f}", high_pass,
                     f"{trims['indoor_spl_with_trims_dba']:.1f}", f"{trims['broadband_trim_db']:.1f}"))
    print_columns(rows)
    print('The sub trim comes in addition to the master trim. Without a separate sub trim, use the broadband one.')

    comparison = report['comparison']
    if comparison:
        section(f"Door open and closed, both at {comparison['indoor_spl_dba']:g} dBA indoors")
        print_columns([('At the neighbor', 'Open', 'Closed', 'Open is louder by')] + [
            (label, f"{item['neighbor_door_open']:.1f}", f"{item['neighbor_door_closed']:.1f}",
             f"{item['open_minus_closed_db']:.1f} dB")
            for label, item in (('Mid, dBA', comparison['dba']), ('Bass, dBC', comparison['bass_dbc']))])
        extra = comparison['extra_indoor_db_with_door_closed_at_day_limit']
        if extra is not None:
            print(f'At the day limit, closing the door allows {extra:.1f} dB more indoors.')

    section('Loudness compensation (loudness planner, cuts only, optional)')
    for hint in report['loudness_hints']:
        if hint['status'] == 'not_needed':
            print(f"{hint['scenario']}: {hint['notes'][0]}")
            continue
        print(f"{hint['scenario']}: for {hint['listening_spl_db']:g} dB, 1 kHz {hint['level_change_1khz_db']:.1f} dB, "
              f"deepest cut {hint['min_gain_db']:.1f} dB")
        for band in hint['filters']:
            print(f"    {band['type']:<9} {band['freq_hz']:>7.1f} Hz  {band['gain_db']:>6.2f} dB  Q {band['q']:.2f}")
    for text in dict.fromkeys(text for hint in report['loudness_hints'] if hint['status'] != 'not_needed'
                              for text in hint['notes']):
        print(f'- {text}')

    section('Safety')
    print(f"Audits: {'passed' if report['audits_ok'] else 'FAILED'}")
    print(report['safety_note'])


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = make_parser()
    values = vars(parser.parse_args(argv))
    door_state, output = values.pop('door_state'), values.pop('format')
    try:
        report = build_report(values, door_state)
    except (InputError, OpenDoorAdvisorError) as error:
        parser.error(str(error))
    if output == 'json':
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_table(report)
    if not report['audits_ok']:
        print('error: an audit or a limit check of this report failed; do not use it', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
