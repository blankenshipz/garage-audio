#!/usr/bin/env python3
"""Tests of garage_care_schedule.py. Standard library only.

  python3 -m unittest examples/maintenance/test_care_schedule.py -v

What the script prints is compared with what the advisors return for the inputs stated in the same output.
"""
from concurrent.futures import ThreadPoolExecutor
import functools
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'maintenance' / 'garage_care_schedule.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import environment_advisor, maintenance_advisor  # noqa: E402

COLD, GENERAL, HUMID = 'woodworking-cold-garage', 'general-shop', 'humid-coastal'
PROFILES = (COLD, GENERAL, HUMID)
MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November',
          'December')
TASKS = ('gfci_test', 'config_backup', 'terminal_check', 'amp_dust_clean', 'baseline_sweep')
STATES = ('due_now', 'due_soon', 'up_to_date')

spec = importlib.util.spec_from_file_location('garage_care_schedule', SCRIPT)
care = importlib.util.module_from_spec(spec)
spec.loader.exec_module(care)


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


@functools.cache
def output(profile, fmt='json', month=None):
    """The stdout of a successful run."""
    result = run('--profile', profile, '--format', fmt, *(() if month is None else ('--month', str(month))))
    if result.returncode or result.stderr:
        raise AssertionError(f'exit {result.returncode}: {result.stderr}')
    return result.stdout


def data(profile, month=None):
    return json.loads(output(profile, 'json', month))


def task_ids(month):
    return [task['id'] for task in month['tasks']]


def months_with(schedule, task):
    return [month['month'] for month in schedule['months'] if task in task_ids(month)]


def advisor_report(schedule, month):
    """evaluate_environment for the inputs that the output itself states."""
    climate = {key: value for key, value in month['assumed_climate'].items() if key != 'scenario'}
    return environment_advisor.evaluate_environment({**schedule['profile']['equipment'], **climate})


def advisor_plan(environment_class, days):
    return maintenance_advisor.plan_maintenance_schedule(
        {'environment_class': environment_class, **{f'days_since_{task}': value for task, value in days.items()}})


def advisor_intervals(environment_class):
    plan = advisor_plan(environment_class, dict.fromkeys(TASKS, 0))
    return {row['task']: row['interval_days'] for state in STATES for row in plan[state]}


class CommandLine(unittest.TestCase):
    def refused(self, *args):
        result = run(*args)
        self.assertEqual(result.returncode, 2, args)
        self.assertEqual(result.stdout, '')
        self.assertIn('error:', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result.stderr

    def test_help_exits_0(self):
        result = run('--help')
        self.assertEqual(result.returncode, 0)
        for text in ('--profile', '--format', '--month', *PROFILES):
            self.assertIn(text, result.stdout)

    def test_unknown_profile_is_refused(self):
        self.assertIn('--profile', self.refused('--profile', 'spaceship'))

    def test_unknown_format_is_refused(self):
        self.assertIn('--format', self.refused('--format', 'xml'))

    def test_month_0_is_refused(self):
        self.assertIn('month from 1 to 12', self.refused('--month', '0'))

    def test_month_13_is_refused(self):
        self.assertIn('month from 1 to 12', self.refused('--month', '13'))

    def test_negative_month_is_refused(self):
        self.refused('--month', '-1')
        self.refused('--month=-1')

    def test_month_that_is_no_integer_is_refused(self):
        for value in ('abc', '1.5', '', ' 1', '1_0', '1e0', '\u0661'):
            with self.subTest(value=value):
                self.refused(f'--month={value}')

    def test_missing_value_and_unknown_option_are_refused(self):
        self.refused('--month')
        self.refused('--output', 'file')
        self.refused('extra')

    def test_defaults_are_general_shop_and_markdown(self):
        result = run()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, output(GENERAL, 'markdown'))

    def test_runs_from_another_directory(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT.anchor, capture_output=True, text=True,
                                timeout=60)
        self.assertEqual((result.returncode, result.stdout), (0, output(GENERAL, 'markdown')))


class Structure(unittest.TestCase):
    def test_json_has_the_documented_keys(self):
        for name in PROFILES:
            with self.subTest(profile=name):
                schedule = data(name)
                self.assertEqual(set(schedule), {
                    'schema_version', 'kind', 'applied', 'live_sound_changed', 'modules', 'profile', 'intervals',
                    'maintenance', 'seasons', 'year_round_recommendations', 'month_filter', 'months', 'safety_notes'})
                self.assertEqual(schedule['kind'], 'garage_care_schedule')
                self.assertEqual(schedule['profile']['name'], name)
                self.assertIsNone(schedule['month_filter'])

    def test_nothing_is_applied(self):
        for name in PROFILES:
            self.assertIs(data(name)['applied'], False)
            self.assertIs(data(name)['live_sound_changed'], False)

    def test_modules_are_the_real_ones(self):
        self.assertEqual(data(GENERAL)['modules'], [maintenance_advisor.__name__, environment_advisor.__name__])

    def test_every_month_once_in_json(self):
        for name in PROFILES:
            months = data(name)['months']
            self.assertEqual([month['month'] for month in months], list(range(1, 13)))
            self.assertEqual([month['name'] for month in months], list(MONTHS))

    def test_every_month_once_in_markdown(self):
        for name in PROFILES:
            text = output(name, 'markdown')
            for month in MONTHS:
                self.assertEqual(len(re.findall(f'^## {month}$', text, re.M)), 1, month)
                self.assertEqual(len(re.findall(rf'^\| {month} \|', text, re.M)), 1, month)

    def test_tasks_have_every_field(self):
        for name in PROFILES:
            for month in data(name)['months']:
                self.assertTrue(month['tasks'])
                self.assertEqual(len(set(task_ids(month))), len(month['tasks']))
                for task in month['tasks']:
                    self.assertEqual(set(task), {'id', 'title', 'power_off', 'interval_days', 'repeat_every_days',
                                                 'source', 'detail'})

    def test_markdown_has_title_safety_and_assumptions(self):
        for name in PROFILES:
            text = output(name, 'markdown')
            self.assertTrue(text.startswith('# Garage care schedule: '))
            for part in ('typical, illustrative assumptions', 'not measurements', 'Read-only', 'data sheet',
                         'unplug it', f'`{name}`'):
                self.assertIn(part, text)

    def test_markdown_tables_have_even_rows(self):
        for name in PROFILES:
            for block in re.findall(r'(?:^\|.*\n)+', output(name, 'markdown'), re.M):
                self.assertEqual(len({line.count('|') for line in block.splitlines()}), 1)

    def test_markdown_shows_the_tasks_and_advice_of_the_json(self):
        for name in PROFILES:
            text = output(name, 'markdown')
            for month in data(name)['months']:
                section = text.split(f"\n## {month['name']}\n")[1].split('\n## ')[0]
                for task in month['tasks']:
                    self.assertIn(f"**{task['title']}**", section)
                    self.assertIn(task['detail'], section)
                for advice in month['environment']['recommendations']:
                    self.assertIn(advice, text)

    def test_output_is_deterministic(self):
        for name in PROFILES:
            for fmt in ('markdown', 'json'):
                self.assertEqual(run('--profile', name, '--format', fmt).stdout, output(name, fmt))

    def test_output_is_plain_ascii_without_host_paths(self):
        for name in PROFILES:
            for fmt in ('markdown', 'json'):
                text = output(name, fmt)
                self.assertTrue(text.isascii())
                self.assertNotIn(str(ROOT), text)
                self.assertNotRegex(text, r'/(?:home|Users|root|tmp|srv)\b')

    def test_no_file_is_written(self):
        before = sorted(SCRIPT.parent.iterdir())
        run('--profile', COLD)
        self.assertEqual(sorted(SCRIPT.parent.iterdir()), before)

    def test_profiles_differ(self):
        schedules = [data(name) for name in PROFILES]
        for part in (lambda s: [m['assumed_climate'] for m in s['months']],
                     lambda s: [task_ids(m) for m in s['months']]):
            values = [part(schedule) for schedule in schedules]
            for index, value in enumerate(values):
                self.assertNotIn(value, values[:index])


class MonthFilter(unittest.TestCase):
    def test_json_month_equals_that_of_the_full_year(self):
        cases = [(name, number) for name in PROFILES for number in range(1, 13)]
        with ThreadPoolExecutor(4) as pool:     # one process per case; a few at a time
            parts = dict(zip(cases, pool.map(lambda case: data(*case), cases)))
        for name in PROFILES:
            full = data(name)
            for number in range(1, 13):
                with self.subTest(profile=name, month=number):
                    part = parts[name, number]
                    self.assertEqual(part['month_filter'], number)
                    self.assertEqual(part['months'], [full['months'][number - 1]])

    def test_the_rest_of_the_json_does_not_change(self):
        full, part = data(COLD), data(COLD, 7)
        for key in set(full) - {'months', 'month_filter'}:
            self.assertEqual(part[key], full[key], key)

    def test_markdown_shows_only_that_month(self):
        for name, number in ((COLD, 1), (GENERAL, 7), (HUMID, 12)):
            text = output(name, 'markdown', number)
            self.assertEqual([month for month in MONTHS if f'\n## {month}\n' in text], [MONTHS[number - 1]])
            self.assertEqual([month for month in MONTHS if f'\n| {month} |' in text], [MONTHS[number - 1]])

    def test_leading_zero_is_the_same_month(self):
        self.assertEqual(run('--month', '07').stdout, output(GENERAL, 'markdown', 7))


class EnvironmentResults(unittest.TestCase):
    def each_month(self):
        for name in PROFILES:
            schedule = data(name)
            for month in schedule['months']:
                with self.subTest(profile=name, month=month['month']):
                    yield schedule, month, advisor_report(schedule, month)

    def test_all_values_are_those_of_the_advisor(self):
        for _, month, report in self.each_month():
            for key, value in month['environment'].items():
                self.assertEqual(value, report[key], key)

    def test_the_needed_values_are_there(self):
        for _, month, _ in self.each_month():
            self.assertLessEqual({'dew_point_c', 'dew_point_margin_c', 'status', 'power_on_allowed', 'cold_trim_db',
                                  'warm_up_minutes', 'recommended_trim_db', 'thermal_derating_factor',
                                  'thermal_trim_db', 'inspection_interval_days', 'recommendations'},
                                 set(month['environment']))

    def test_markdown_row_has_the_advisor_values(self):
        for schedule, month, report in self.each_month():
            text = output(schedule['profile']['name'], 'markdown')
            row = re.search(rf"^\| {month['name']} \|.*$", text, re.M).group().split(' | ')
            self.assertEqual(row[3:9], [f"{report['dew_point_c']:.1f}", f"{report['dew_point_margin_c']:+.1f}",
                                        report['status'], 'yes' if report['power_on_allowed'] else 'no',
                                        f"{report['recommended_trim_db']:g}", f"{report['warm_up_minutes']:g}"])

    def test_warm_up_check_exactly_where_the_advisor_is_concerned(self):
        for _, month, report in self.each_month():
            status = {check['name']: check['status'] for check in report['checks']}
            concern = status['condensation'] != 'pass' or status['cold_surround'] != 'pass'
            self.assertEqual('warm_up_check' in task_ids(month), concern)

    def test_airflow_check_exactly_where_the_advisor_sees_heat(self):
        for _, month, report in self.each_month():
            status = {check['name']: check['status'] for check in report['checks']}
            self.assertEqual('airflow_check' in task_ids(month), status['thermal_derating'] != 'pass')

    def test_humidity_task_exactly_where_the_advisor_warns(self):
        for _, month, report in self.each_month():
            status = {check['name']: check['status'] for check in report['checks']}
            self.assertEqual('humidity_check' in task_ids(month), status['humidity'] != 'pass')

    def test_warm_up_task_states_minutes_and_trim(self):
        for _, month, report in self.each_month():
            if report['warm_up_minutes'] > 0:
                detail = next(task['detail'] for task in month['tasks'] if task['id'] == 'warm_up_check')
                self.assertIn(f"{report['warm_up_minutes']:g} minutes", detail)
                self.assertIn(f"{-report['cold_trim_db']:g} dB below", detail)

    def test_warm_up_task_says_stay_off_where_power_on_is_not_allowed(self):
        for _, month, report in self.each_month():
            for task in month['tasks']:
                if task['id'] == 'warm_up_check':
                    self.assertEqual('must stay off' in task['detail'], not report['power_on_allowed'])

    def test_winter_of_the_cold_garage(self):
        schedule = data(COLD)
        for number in (12, 1, 2):
            month = schedule['months'][number - 1]
            self.assertIn('warm_up_check', task_ids(month))
            self.assertLess(month['assumed_climate']['equipment_surface_temp_c'], month['environment']['dew_point_c'])
            self.assertIs(month['environment']['power_on_allowed'], False)
            self.assertGreater(month['environment']['warm_up_minutes'], 0)

    def test_summer_schedules_airflow_checks(self):
        self.assertEqual(months_with(data(COLD), 'airflow_check'), [7, 8])
        self.assertEqual(months_with(data(GENERAL), 'airflow_check'), [6, 7, 8])
        self.assertEqual(months_with(data(HUMID), 'airflow_check'), [6, 7, 8, 9])

    def test_coastal_garage_is_the_damp_one(self):
        self.assertGreaterEqual(len(months_with(data(HUMID), 'humidity_check')), 6)
        self.assertEqual(months_with(data(GENERAL), 'humidity_check'), [])

    def test_no_trim_is_a_boost(self):
        for _, month, _ in self.each_month():
            for key in ('cold_trim_db', 'thermal_trim_db', 'recommended_trim_db'):
                self.assertLessEqual(month['environment'][key], 0)

    def test_seasons_are_those_of_the_advisor(self):
        for name in PROFILES:
            schedule = data(name)
            payload = {season: {**schedule['profile']['equipment'],
                                **{key: value for key, value in
                                   schedule['months'][number - 1]['assumed_climate'].items() if key != 'scenario'}}
                       for season, number in (('winter', 1), ('summer', 7))}
            expected = environment_advisor.compare_seasons(payload)
            for key in ('status', 'speed_of_sound_shift_pct', 'room_mode_shift_pct', 'seasonal_profile'):
                self.assertEqual(schedule['seasons'][key], expected[key])

    def test_year_round_advice_is_in_every_month(self):
        for schedule, _, report in self.each_month():
            for text in schedule['year_round_recommendations']:
                self.assertIn(text, report['recommendations'])


class MaintenanceResults(unittest.TestCase):
    def test_intervals_are_those_of_the_advisor(self):
        for name in PROFILES:
            schedule = data(name)
            expected = advisor_intervals(schedule['profile']['environment_class'])
            for task in ('gfci_test', 'config_backup', 'terminal_check', 'baseline_sweep'):
                self.assertEqual(schedule['intervals'][task]['interval_days'], expected[task])
            self.assertEqual(schedule['intervals']['dust_clean']['amp_dust_clean_days'], expected['amp_dust_clean'])

    def test_cleaning_takes_the_shorter_interval(self):
        for name in PROFILES:
            schedule = data(name)
            cleaning = advisor_intervals(schedule['profile']['environment_class'])['amp_dust_clean']
            inspection = advisor_report(schedule, schedule['months'][0])['inspection_interval_days']
            row = schedule['intervals']['dust_clean']
            self.assertEqual(row['inspection_interval_days'], inspection)
            self.assertEqual(row['interval_days'], min(cleaning, inspection))

    def test_woodworking_is_cleaned_more_often(self):
        wood, general = data(COLD), data(GENERAL)
        self.assertLess(wood['intervals']['dust_clean']['interval_days'],
                        general['intervals']['dust_clean']['interval_days'])
        self.assertEqual(months_with(wood, 'dust_clean'), list(range(1, 13)))
        self.assertEqual(months_with(general, 'dust_clean'), [3, 6, 9, 12])
        self.assertIn('**Dust, filter and heatsink cleaning**, every 14 days', output(COLD, 'markdown'))

    def test_gfci_test_every_month(self):
        for name in PROFILES:
            self.assertEqual(data(name)['intervals']['gfci_test']['interval_days'], 30)
            self.assertEqual(months_with(data(name), 'gfci_test'), list(range(1, 13)))

    def test_config_backup_every_quarter(self):
        for name in PROFILES:
            self.assertEqual(months_with(data(name), 'config_backup'), [3, 6, 9, 12])

    def test_semi_annual_check_is_6_months_apart(self):
        for name in PROFILES:
            schedule = data(name)
            for task in ('speaker_inspection', 'contact_care'):
                first, second = months_with(schedule, task)
                self.assertEqual(second - first, 6)
                self.assertEqual(schedule['intervals'][task]['interval_days'],
                                 advisor_intervals('conditioned')['terminal_check'])
                self.assertIn('choice of this script', schedule['intervals'][task]['source'])

    def test_no_gap_exceeds_its_interval(self):
        for name in PROFILES:
            schedule = data(name)
            for task, row in schedule['intervals'].items():
                if row['interval_days'] < 30:
                    continue
                visits = [0, *months_with(schedule, task)]
                for before, after in zip(visits, visits[1:]):
                    self.assertLessEqual((after - before) * 30, row['interval_days'], (name, task))
                self.assertLess((12 - visits[-1]) * 30, row['interval_days'], (name, task))

    def test_state_before_each_visit_is_that_of_the_advisor(self):
        for name in PROFILES:
            schedule = data(name)
            for state in (*schedule['maintenance'].values(),
                          *(month['maintenance_before_visit'] for month in schedule['months'])):
                plan = advisor_plan(schedule['profile']['environment_class'], state['days_since'])
                for key in ('verdict', 'severity', 'recommendations'):
                    self.assertEqual(state[key], plan[key])
                for key in STATES:
                    self.assertEqual(state[key], [row['task'] for row in plan[key]])

    def test_days_before_a_visit_follow_from_the_calendar(self):
        for name in PROFILES:
            schedule = data(name)
            for task in ('gfci_test', 'config_backup', 'terminal_check', 'baseline_sweep'):
                last = 0
                for month in schedule['months']:
                    self.assertEqual(month['maintenance_before_visit']['days_since'][task],
                                     (month['month'] - last) * 30, (name, task, month['month']))
                    if task in task_ids(month):
                        last = month['month']

    def test_what_is_due_now_is_scheduled(self):
        for name in PROFILES:
            for month in data(name)['months']:
                for task in month['maintenance_before_visit']['due_now']:
                    self.assertIn('dust_clean' if task == 'amp_dust_clean' else task, task_ids(month))

    def test_fresh_year_starts_and_ends_up_to_date(self):
        for name in PROFILES:
            states = data(name)['maintenance']
            self.assertEqual(set(states['start_of_year']['days_since'].values()), {0})
            for state in states.values():
                self.assertEqual((state['verdict'], state['severity']), ('up_to_date', 'ok'))

    def test_cleaning_and_wiring_need_the_plug_pulled(self):
        needed = {'dust_clean', 'terminal_check', 'speaker_inspection', 'contact_care', 'warm_up_check'}
        for name in PROFILES:
            for month in data(name)['months']:
                for task in month['tasks']:
                    self.assertEqual(task['power_off'], task['id'] in needed, task['id'])


class Helpers(unittest.TestCase):
    def test_interval_to_months(self):
        for interval, months in ((7, 1), (30, 1), (59, 1), (90, 3), (135, 4), (182.5, 6), (273.75, 9), (365, 12)):
            self.assertEqual(care.step_months(interval), months)

    def test_profiles_have_12_months_and_cold_surfaces_only_on_cold_mornings(self):
        for name in PROFILES:
            climate = care.PROFILES[name]['climate']
            self.assertEqual(len(climate), 12)
            for scenario, air, _, surface in climate:
                self.assertEqual(scenario == care.COLD_SOAK, surface is not None)
                self.assertTrue(surface is None or surface < air)

    def test_import_gives_the_same_as_the_command(self):
        for name in PROFILES:
            self.assertEqual(json.loads(json.dumps(care.build_schedule(name))), data(name))


if __name__ == '__main__':
    unittest.main()
