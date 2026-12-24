#!/usr/bin/env python3
"""A 12-month care calendar for the audio system of a garage, for three typical kinds of garage.

Read-only and standard library only: no network, no audio device and no file is written. The result is printed.

  python3 examples/maintenance/garage_care_schedule.py --profile woodworking-cold-garage
  python3 examples/maintenance/garage_care_schedule.py --profile humid-coastal --month 7 --format json

The climate of a profile is a TYPICAL, ILLUSTRATIVE ASSUMPTION for the northern hemisphere and not a measurement. Copy a
profile and put your own readings in. What follows from it comes from the advisors of the project:

* garage_audio.maintenance_advisor.plan_maintenance_schedule: the intervals of the GFCI test, the config backup, the
  terminal check, the cleaning of the amplifier and the baseline sweep, and the verdict on a set of dates.
* garage_audio.environment_advisor.evaluate_environment: per month the dew point, the warm-up, the trims for cold and
  heat, and the dust inspection interval. Its compare_seasons sets January against July.

How intervals become months: everything was done at the start of the year, there is one visit at the end of each month,
and a month counts as 30 days. A task is done at the last visit at which its interval is not yet exceeded. So 90 days
are every 3 months, and 135 days every 4. An interval below 30 days repeats within every month.

Two things are the choice of this script, because no advisor has an interval for them: the inspection of the speakers
and the care of the contacts. Both take the terminal check interval of a conditioned room, 180 days.

Exit status: 0 on success; 2 on a usage error.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio.environment_advisor import compare_seasons, evaluate_environment  # noqa: E402
from garage_audio.maintenance_advisor import plan_maintenance_schedule  # noqa: E402

SCHEMA_VERSION = 1
DAYS_PER_MONTH = 30
WINTER_MONTH, SUMMER_MONTH = 1, 7
MONTH_NAMES = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
               'November', 'December')
MODULES = ['garage_audio.maintenance_advisor', 'garage_audio.environment_advisor']
ASSUMPTIONS_NOTE = ('The climate and equipment values are typical, illustrative assumptions for the northern '
                    'hemisphere, not measurements. Use your own readings before you decide anything.')
SAFETY_NOTES = [
    'Read-only: this calendar changes nothing and plays no sound.',
    'The data sheet and manual of your equipment come first, wherever they are stricter.',
    'Switch the system off, unplug it and wait a few minutes before you clean anything or touch any wiring. Never open '
    'an amplifier: it can hold a dangerous charge.',
    'Never use a trim as a boost. Keep every limiter and thermal protection active.',
]

# What the climate of a month stands for.
COLD_SOAK = 'cold-soak morning'     # the air was just heated, the equipment is still as cold as the night left it
TYPICAL = 'typical day'             # the equipment is as warm as the air
PEAK = 'hot afternoon'
SCENARIOS = {COLD_SOAK: 'the air has just been warmed, but the equipment is still cold from the night',
             TYPICAL: 'the equipment is taken to be as warm as the air',
             PEAK: 'the hottest hours; the equipment is taken to be as warm as the air'}

# Per month: scenario, air in degrees C, relative humidity in %, surface of the equipment in degrees C or None.
PROFILES = {
    'woodworking-cold-garage': {
        'title': 'Woodworking shop in a cold garage',
        'description': 'Unheated at night, cold winters, a heater in the morning, and fine sawdust all year.',
        'environment_class': 'unconditioned_dusty_humid',
        'equipment': {'dust_class': 'woodshop', 'equipment_ip_rating': 'IP20', 'has_fan_or_filter': True,
                      'ventilation_clearance_cm': 12, 'duty_hours': 6, 'amp_topology': 'class_ab',
                      'enclosure_type': 'ported', 'surround_material': 'rubber', 'amp_max_ambient_c': 40,
                      'amp_min_operating_c': -10},
        'climate': ((COLD_SOAK, 12, 45, -8), (COLD_SOAK, 12, 45, -6), (COLD_SOAK, 13, 50, 1), (COLD_SOAK, 14, 55, 6),
                    (TYPICAL, 18, 55, None), (TYPICAL, 24, 55, None), (PEAK, 32, 50, None), (PEAK, 31, 50, None),
                    (TYPICAL, 20, 60, None), (COLD_SOAK, 13, 60, 7), (COLD_SOAK, 12, 55, 1), (COLD_SOAK, 12, 50, -5)),
    },
    'general-shop': {
        'title': 'General-purpose shop',
        'description': 'An insulated garage without steady heating, a moderate climate and little dust.',
        'environment_class': 'unconditioned_mild',
        'equipment': {'dust_class': 'clean', 'equipment_ip_rating': 'IP20', 'has_fan_or_filter': True,
                      'ventilation_clearance_cm': 15, 'duty_hours': 8, 'amp_topology': 'class_d',
                      'enclosure_type': 'sealed', 'surround_material': 'rubber', 'amp_max_ambient_c': 40,
                      'amp_min_operating_c': -10},
        'climate': ((COLD_SOAK, 14, 45, 3), (COLD_SOAK, 14, 45, 4), (COLD_SOAK, 15, 50, 8), (TYPICAL, 18, 50, None),
                    (TYPICAL, 22, 50, None), (PEAK, 31, 45, None), (PEAK, 34, 45, None), (PEAK, 33, 45, None),
                    (TYPICAL, 26, 50, None), (TYPICAL, 19, 55, None), (COLD_SOAK, 15, 50, 9), (COLD_SOAK, 14, 45, 4)),
    },
    'humid-coastal': {
        'title': 'Humid coastal garage',
        'description': 'Mild winters, hot summers and damp air all year, which condenses on cool equipment.',
        'environment_class': 'unconditioned_dusty_humid',
        'equipment': {'dust_class': 'clean', 'equipment_ip_rating': 'IP20', 'has_fan_or_filter': True,
                      'ventilation_clearance_cm': 15, 'duty_hours': 4, 'amp_topology': 'class_d',
                      'enclosure_type': 'sealed', 'surround_material': 'santoprene', 'amp_max_ambient_c': 40,
                      'amp_min_operating_c': -10},
        'climate': ((COLD_SOAK, 13, 84, 9), (COLD_SOAK, 14, 82, 12), (COLD_SOAK, 17, 82, 15), (TYPICAL, 20, 81, None),
                    (TYPICAL, 25, 82, None), (PEAK, 31, 70, None), (PEAK, 33, 65, None), (PEAK, 33, 66, None),
                    (PEAK, 31, 72, None), (TYPICAL, 25, 82, None), (COLD_SOAK, 19, 83, 17), (COLD_SOAK, 15, 84, 11)),
    },
}

ENVIRONMENT_FIELDS = ('status', 'power_on_allowed', 'dew_point_c', 'frost_point_c', 'dew_point_margin_c',
                      'cold_trim_db', 'warm_up_minutes', 'thermal_derating_factor', 'thermal_trim_db',
                      'recommended_trim_db', 'inspection_interval_days', 'warnings', 'violations', 'recommendations')
MAINTENANCE_TASKS = ('gfci_test', 'config_backup', 'terminal_check', 'amp_dust_clean', 'baseline_sweep')
PLAN = 'plan_maintenance_schedule'
SEMI_ANNUAL_SOURCE = f'choice of this script: {PLAN} terminal_check for a conditioned room'

# Name in ``intervals``: title, whether the power is off and the plug pulled, and what to do. In the order of a visit.
INTERVAL_TASKS = {
    'gfci_test': ('GFCI outlet test', False,
                  'Shut the system down cleanly first, because the test cuts the power. Press TEST, then RESET. If it '
                  'does not trip, stop using the outlet and call an electrician.'),
    'config_backup': ('DSP and configuration snapshot', False,
                      'Back up the configuration, keep the copy outside the audio host and check that it can be read '
                      'and has the crossover and limiter settings.'),
    'dust_clean': ('Dust, filter and heatsink cleaning', True,
                   'Clean the filters, fan grilles, vents and outside heatsink fins, dry and without opening the '
                   'amplifier.'),
    'terminal_check': ('Binding post and cable check', True,
                       'Check the binding posts and speaker cables for looseness, corrosion and stray strands.'),
    'speaker_inspection': ('Semi-annual speaker surround, cone and fastener check', True,
                           'Look for torn or cracked surrounds, damaged cones and loose glue. Snug loose driver screws '
                           'by hand. Do this in a garage above 10 degrees C, because cold surrounds are stiff.'),
    'contact_care': ('Contact cleaner maintenance', True,
                     'Clean oxidized plugs and binding posts with a residue-free contact cleaner on a cloth, as its '
                     'label says. Ventilate, and let everything dry fully before you plug in again.'),
    'baseline_sweep': ('Baseline sweep', False,
                       'Repeat the sweep at a low level with the microphone in the same position, once the garage and '
                       'the speakers are warm, and compare it with the baseline.'),
}


# ---- advisor calls -------------------------------------------------------------------------------
def maintenance_payload(environment_class, days):
    """The payload for plan_maintenance_schedule from {task: days since it was done}."""
    return {'environment_class': environment_class, **{f'days_since_{task}': days[task] for task in MAINTENANCE_TASKS}}


def environment_payload(profile, month):
    """The payload for evaluate_environment of one month, 1 to 12."""
    _, air, humidity, surface = profile['climate'][month - 1]
    payload = {**profile['equipment'], 'ambient_temp_c': air, 'relative_humidity_pct': humidity}
    if surface is not None:
        payload['equipment_surface_temp_c'] = surface
    return payload


def advisor_intervals(environment_class):
    """{task: interval in days} as the maintenance advisor gives them."""
    plan = plan_maintenance_schedule(maintenance_payload(environment_class, dict.fromkeys(MAINTENANCE_TASKS, 0)))
    return {row['task']: row['interval_days'] for state in ('due_now', 'due_soon', 'up_to_date')
            for row in plan[state]}


def maintenance_state(environment_class, days):
    """What the maintenance advisor says about a set of dates."""
    plan = plan_maintenance_schedule(maintenance_payload(environment_class, days))
    return {'days_since': dict(days), 'verdict': plan['verdict'], 'severity': plan['severity'],
            **{state: [row['task'] for row in plan[state]] for state in ('due_now', 'due_soon', 'up_to_date')},
            'recommendations': plan['recommendations']}


# ---- calendar ------------------------------------------------------------------------------------
def step_months(interval_days):
    """How many whole months fit into an interval; at least 1."""
    return max(1, int(interval_days // DAYS_PER_MONTH))


def build_intervals(environment_class, inspection_days):
    """{name: interval_days, step_months, source} for every task that repeats."""
    advised = advisor_intervals(environment_class)
    semi_annual = advisor_intervals('conditioned')['terminal_check']
    cleaning = advised['amp_dust_clean']
    if inspection_days < cleaning:
        dust = (inspection_days, 'evaluate_environment inspection_interval_days, the shorter one')
    else:
        dust = (cleaning, f'{PLAN} amp_dust_clean, not longer than the inspection interval')
    chosen = {name: (advised[name], f'{PLAN} {name}')
              for name in ('gfci_test', 'config_backup', 'terminal_check', 'baseline_sweep')}
    chosen.update(dust_clean=dust, speaker_inspection=(semi_annual, SEMI_ANNUAL_SOURCE),
                  contact_care=(semi_annual, SEMI_ANNUAL_SOURCE))
    result = {name: {'interval_days': chosen[name][0], 'step_months': step_months(chosen[name][0]),
                     'source': chosen[name][1]} for name in INTERVAL_TASKS}
    result['dust_clean'].update(amp_dust_clean_days=cleaning, inspection_interval_days=inspection_days)
    return result


def _task(name, title, power_off, detail, source, interval=None):
    return {'id': name, 'title': title, 'power_off': power_off, 'interval_days': interval,
            'repeat_every_days': interval if interval is not None and interval < DAYS_PER_MONTH else None,
            'source': source, 'detail': detail}


def climate_tasks(report):
    """The tasks that a month needs because of its climate, from the checks of evaluate_environment."""
    troubled = {check['name'] for check in report['checks'] if check['status'] != 'pass'}
    tasks = []
    causes = [name for name in ('condensation', 'cold_surround') if name in troubled]
    if causes:
        steps = ['Before power-on, measure the surface of the equipment and compare it with the dew point of the air.']
        if not report['power_on_allowed']:
            steps.append('In the assumed climate the equipment must stay off and unplugged until it is warm and dry.')
        if report['warm_up_minutes'] > 0:
            steps.append(f"Then allow {report['warm_up_minutes']:g} minutes of warm-up without heavy bass, at least "
                         f"{-report['cold_trim_db']:g} dB below the usual ceiling, counted from when the garage is "
                         'above 10 degrees C.')
        tasks.append(_task('warm_up_check', 'Cold-soak and dew-point warm-up check', True, ' '.join(steps),
                           f"evaluate_environment checks: {', '.join(causes)}"))
    if 'thermal_derating' in troubled:
        detail = 'Check that the vents are free, the fans turn and the rack lets warm air out.'
        if report['thermal_trim_db'] < 0:
            detail += (f" In the assumed heat, lower the output by at least {-report['thermal_trim_db']:g} dB: "
                       f"{report['thermal_derating_factor'] * 100:.0f} % of the thermal headroom is left.")
        tasks.append(_task('airflow_check', 'Rack airflow and thermal inspection', False, detail,
                           'evaluate_environment checks: thermal_derating'))
    if 'humidity' in troubled:
        tasks.append(_task('humidity_check', 'Humidity control', False,
                           'Read the hygrometer and follow the advice on humidity for this month.',
                           'evaluate_environment checks: humidity'))
    return tasks


def _month(profile, number, report, intervals, days):
    """One month. ``days`` are the days since each task was done, as they stand at the visit before the work."""
    scenario, air, humidity, surface = profile['climate'][number - 1]
    tasks = [_task(name, title, power_off, detail, intervals[name]['source'], intervals[name]['interval_days'])
             for name, (title, power_off, detail) in INTERVAL_TASKS.items()
             if number % intervals[name]['step_months'] == 0]
    return {'month': number, 'name': MONTH_NAMES[number - 1],
            'assumed_climate': {'scenario': scenario, 'ambient_temp_c': air, 'relative_humidity_pct': humidity,
                                'equipment_surface_temp_c': surface},
            'environment': {name: report[name] for name in ENVIRONMENT_FIELDS},
            'maintenance_before_visit': maintenance_state(profile['environment_class'], days),
            'tasks': climate_tasks(report) + tasks}


def build_schedule(name, month=None):
    """The calendar of one profile as plain JSON data; ``month`` keeps only that one."""
    profile = PROFILES[name]
    reports = [evaluate_environment(environment_payload(profile, number)) for number in range(1, 13)]
    intervals = build_intervals(profile['environment_class'],
                                min(report['inspection_interval_days'] for report in reports))
    done_by = {task: 'dust_clean' if task == 'amp_dust_clean' else task for task in MAINTENANCE_TASKS}

    def days_at(number, after=False):
        """Days since each task was done at the visit of a month, before the work or after it."""
        days = {}
        for task, source in done_by.items():
            interval, step = intervals[source]['interval_days'], intervals[source]['step_months']
            months = number % step if after else (number - 1) % step + 1
            days[task] = min(months * DAYS_PER_MONTH, interval)     # below a month it repeats between the visits
        return days

    months = [_month(profile, number, reports[number - 1], intervals, days_at(number))
              for number in range(1, 13) if month in (None, number)]
    seasons = compare_seasons({'winter': environment_payload(profile, WINTER_MONTH),
                               'summer': environment_payload(profile, SUMMER_MONTH)})
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'garage_care_schedule', 'applied': False,
        'live_sound_changed': False, 'modules': MODULES,
        'profile': {'name': name, 'title': profile['title'], 'description': profile['description'],
                    'environment_class': profile['environment_class'], 'dust_class': profile['equipment']['dust_class'],
                    'equipment': profile['equipment'], 'assumptions_note': ASSUMPTIONS_NOTE},
        'intervals': intervals,
        'maintenance': {'start_of_year': maintenance_state(profile['environment_class'], days_at(0, after=True)),
                        'end_of_year': maintenance_state(profile['environment_class'], days_at(12, after=True))},
        'seasons': {'winter_month': WINTER_MONTH, 'summer_month': SUMMER_MONTH, 'status': seasons['status'],
                    'speed_of_sound_shift_pct': seasons['speed_of_sound_shift_pct'],
                    'room_mode_shift_pct': seasons['room_mode_shift_pct'],
                    'seasonal_profile': seasons['seasonal_profile']},
        'year_round_recommendations': [text for text in reports[0]['recommendations']
                                       if all(text in report['recommendations'] for report in reports)],
        'month_filter': month, 'months': months, 'safety_notes': SAFETY_NOTES}


# ---- Markdown ------------------------------------------------------------------------------------
def _table(header, rows):
    return [f"| {' | '.join(header)} |", f"|{'|'.join(['---'] * len(header))}|",
            *(f"| {' | '.join(row)} |" for row in rows), '']


def _yes(value):
    return 'yes' if value else 'no'


def _maintenance_line(label, state):
    due = [f"{words}: {', '.join(state[key])}" for key, words in (('due_now', 'due now'), ('due_soon', 'due soon'))
           if state[key]]
    return f"- {label}: verdict `{state['verdict']}`, severity `{state['severity']}`" + \
        (f" ({'; '.join(due)})" if due else '')


def _month_lines(month, year_round):
    climate, report = month['assumed_climate'], month['environment']
    surface = climate['equipment_surface_temp_c']
    lines = [f"## {month['name']}", '',
             f"Assumed {climate['scenario']}: air {climate['ambient_temp_c']:g} C at "
             f"{climate['relative_humidity_pct']:g} % humidity"
             + (f', equipment surface {surface:g} C' if surface is not None else '')
             + f". {SCENARIOS[climate['scenario']].capitalize()}.", '',
             f"- Dew point {report['dew_point_c']:.1f} C, margin {report['dew_point_margin_c']:+.1f} C; "
             f"status `{report['status']}`; power-on allowed: {_yes(report['power_on_allowed'])}",
             f"- Trim {report['recommended_trim_db']:g} dB (cold {report['cold_trim_db']:g}, heat "
             f"{report['thermal_trim_db']:g}); warm-up {report['warm_up_minutes']:g} min; thermal headroom "
             f"{report['thermal_derating_factor'] * 100:.0f} %",
             _maintenance_line('Maintenance before this visit', month['maintenance_before_visit']), '', 'Tasks:', '']
    for task in month['tasks']:
        repeat = f", every {task['repeat_every_days']:g} days" if task['repeat_every_days'] else ''
        off = ' (power off, unplugged)' if task['power_off'] else ''
        lines.append(f"- [ ] **{task['title']}**{repeat}{off}: {task['detail']}")
    advice = [text for text in report['recommendations'] if text not in year_round]
    if advice:
        lines += ['', 'Advice of the environment advisor for this climate:', '', *(f'- {text}' for text in advice)]
    return [*lines, '']


def render_markdown(schedule):
    profile, seasons = schedule['profile'], schedule['seasons']
    shape = seasons['seasonal_profile']
    lines = [f"# Garage care schedule: {profile['title']}", '', profile['description'], '',
             f"**Assumptions:** {profile['assumptions_note']}", '',
             f"**Advisors:** {', '.join(f'`{name}`' for name in schedule['modules'])}", '',
             '## Safety', '', *(f'- {note}' for note in schedule['safety_notes']), '',
             '## Profile', '', f"- Profile: `{profile['name']}`",
             f"- Environment class: `{profile['environment_class']}`",
             *(f'- {key}: `{_yes(value) if isinstance(value, bool) else value}`'
               for key, value in profile['equipment'].items()), '',
             '## Intervals', '',
             *_table(('Task', 'Interval in days', 'In the calendar', 'Source'), [
                 (INTERVAL_TASKS[name][0], f"{row['interval_days']:g}",
                  f"every {row['interval_days']:g} days" if row['interval_days'] < DAYS_PER_MONTH
                  else 'every month' if row['step_months'] == 1 else f"every {row['step_months']} months",
                  row['source']) for name, row in schedule['intervals'].items()]),
             'The calendar has one visit at the end of each month and counts a month as 30 days.', '',
             _maintenance_line('Everything done at the start of the year', schedule['maintenance']['start_of_year']),
             _maintenance_line('End of the year, after the December visit', schedule['maintenance']['end_of_year']), '',
             'Next year, count from the dates on which you really did each task.', '',
             f"## {MONTH_NAMES[seasons['winter_month'] - 1]} against {MONTH_NAMES[seasons['summer_month'] - 1]}", '',
             f"- Speed of sound and room modes move by {seasons['speed_of_sound_shift_pct']:+.2f} %",
             f"- Cut-only DSP profile per season warranted: {_yes(shape['cut_only_dsp_profile_warranted'])}",
             f"- Warm-up preset warranted: {_yes(shape['warm_up_preset_warranted'])}",
             f"- Derating preset warranted: {_yes(shape['derating_preset_warranted'])}",
             f"- Brighter season: {shape['brighter_season'] or 'none'}",
             *(f'- {text}' for text in shape['reasons']), '']
    if schedule['year_round_recommendations']:
        lines += ['## All year', '', *(f'- {text}' for text in schedule['year_round_recommendations']), '']
    lines += ['## Calendar', '', *_table(
        ('Month', 'Air C / RH %', 'Surface C', 'Dew point C', 'Margin C', 'Status', 'Power-on', 'Trim dB',
         'Warm-up min', 'Tasks'),
        [(month['name'],
          f"{month['assumed_climate']['ambient_temp_c']:g} / {month['assumed_climate']['relative_humidity_pct']:g}",
          'as air' if month['assumed_climate']['equipment_surface_temp_c'] is None
          else f"{month['assumed_climate']['equipment_surface_temp_c']:g}",
          f"{month['environment']['dew_point_c']:.1f}", f"{month['environment']['dew_point_margin_c']:+.1f}",
          month['environment']['status'], _yes(month['environment']['power_on_allowed']),
          f"{month['environment']['recommended_trim_db']:g}", f"{month['environment']['warm_up_minutes']:g}",
          ', '.join(task['id'] for task in month['tasks'])) for month in schedule['months']])]
    for month in schedule['months']:
        lines += _month_lines(month, schedule['year_round_recommendations'])
    return '\n'.join(lines).rstrip() + '\n'


# ---- command line --------------------------------------------------------------------------------
def month_number(text):
    if not re.fullmatch('0?[1-9]|1[0-2]', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a month from 1 to 12')
    return int(text)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Print a 12-month care calendar for a garage audio system. Read-only.', allow_abbrev=False,
        epilog='The climates are typical assumptions, not measurements.')
    parser.add_argument('--profile', choices=tuple(PROFILES), default='general-shop',
                        help='the kind of garage (default: %(default)s)')
    parser.add_argument('--format', choices=('markdown', 'json'), default='markdown',
                        help='the output format (default: %(default)s)')
    parser.add_argument('--month', type=month_number, metavar='N', help='only this month, 1 to 12')
    args = parser.parse_args(argv)
    schedule = build_schedule(args.profile, args.month)
    if args.format == 'json':
        print(json.dumps(schedule, indent=2, allow_nan=False))
    else:
        print(render_markdown(schedule), end='')
    return 0


if __name__ == '__main__':
    sys.exit(main())
