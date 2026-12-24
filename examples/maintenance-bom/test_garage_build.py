#!/usr/bin/env python3
"""Tests of plan_garage_build.py. Standard library only.

  python3 -m unittest examples/maintenance-bom/test_garage_build.py -v

What the script prints is compared with what the advisors return for the same inputs. All values are made up.
"""
import ast
import contextlib
import copy
import functools
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'maintenance-bom' / 'plan_garage_build.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import bom_advisor as bom  # noqa: E402
from garage_audio import maintenance_advisor as care  # noqa: E402

STARTER, BIAMP, OVERDUE, TIGHT = PRESETS = (
    'starter-2p1-garage', 'biamp-dual-sub-workshop', 'overdue-dusty-shop-fail', 'tight-budget-warn')
EXPECTED = {STARTER: 'PASS', BIAMP: 'WARN', OVERDUE: 'FAIL', TIGHT: 'WARN'}
CHAIN, BUDGET, SCHEDULE, DRIFT = SECTIONS = (
    'signal_chain', 'bom_budget', 'maintenance_schedule', 'acoustic_drift')
RANK = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}
SEVERITY = {'ok': 'PASS', 'warn': 'WARN', 'action_required': 'FAIL'}
VERDICT = {'incomplete': ('FAIL',), 'over_budget': ('FAIL',), 'over_budget_optional': ('WARN',),
           'within_budget': ('PASS', 'WARN')}
RUN = {CHAIN: bom.validate_signal_chain, BUDGET: bom.evaluate_bom_budget,
       SCHEDULE: care.plan_maintenance_schedule, DRIFT: care.assess_acoustic_drift}
# Task: (interval in days when conditioned, whether it is a safety task)
TASKS = {'gfci_test': (30, True), 'config_backup': (90, True), 'terminal_check': (180, False),
         'amp_dust_clean': (180, False), 'baseline_sweep': (365, False)}

spec = importlib.util.spec_from_file_location('plan_garage_build', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@functools.cache
def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = json.loads(out, parse_constant=refuse_constant)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def preset(name, section):
    return copy.deepcopy(planner.PRESETS[name][section])


def plain(value):
    return json.loads(json.dumps(value))


def words(text):
    return ' '.join(text.split())


def option(name):
    return '--' + name.replace('_', '-')


def item(category, price=100.0, qty=1, name='Part', **more):
    return {'category': category, 'name': name, 'qty': qty, 'unit_price_usd': price, **more}


def items(*rows):
    return ('--items-json', json.dumps(rows or [item(name) for name in bom.CATEGORIES[:5]]))


def check(result, name):
    return next(row for row in result['checks'] if row['name'] == name)


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, text=''):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(text, err)

    def assert_section(self, name, payload, *args):
        """The section is exactly what the advisor gives for ``payload``."""
        report = data(*args)
        self.assertEqual(report[name]['result'], plain(RUN[name](payload)))
        self.assertEqual(report[name]['inputs'], plain(payload))
        self.assertTrue(report[name]['audit']['ok'])
        return report


class Presets(Case):
    def test_names_and_default(self):
        self.assertEqual(tuple(planner.PRESETS), PRESETS)
        self.assertEqual(data(), data('--preset', STARTER))

    def test_starter_passes(self):
        report = data('--preset', STARTER)
        self.assertEqual(report['section_status'], dict.fromkeys(SECTIONS, 'PASS'))
        self.assertEqual(report['findings'], [])

    def test_biamp_warns_for_dust(self):
        report = data('--preset', BIAMP)
        self.assertEqual(report['section_status'],
                         {CHAIN: 'PASS', BUDGET: 'PASS', SCHEDULE: 'WARN', DRIFT: 'SKIPPED'})
        self.assertEqual([row['task'] for row in report[SCHEDULE]['result']['due_soon']], ['amp_dust_clean'])
        self.assertTrue(report[BUDGET]['result']['tweeter_protection_planned'])

    def test_biamp_states_what_is_not_covered(self):
        report = data('--preset', BIAMP)
        chain = report[CHAIN]['result']
        self.assertEqual(sum(row['role'] == 'sub' for row in chain['speakers']), 2)
        self.assertEqual((chain['required_channels'], bom.TOPOLOGIES['biamp_sub']['roles']['sub']), (5, 1))
        self.assertIn('only partly covered', ' '.join(report['notes']))
        self.assertIn('only partly covered', words(call('--preset', BIAMP)[1]))

    def test_overdue_fails(self):
        report = data('--preset', OVERDUE)
        self.assertEqual(report['section_status'],
                         {CHAIN: 'PASS', BUDGET: 'SKIPPED', SCHEDULE: 'FAIL', DRIFT: 'FAIL'})
        self.assertEqual(report[SCHEDULE]['result']['verdict'], 'safety_task_due')
        self.assertEqual(len(report[SCHEDULE]['result']['due_now']), 5)
        self.assertEqual(report[DRIFT]['result']['verdict'], 'inspect_now')

    def test_tight_budget_warns(self):
        report = data('--preset', TIGHT)
        self.assertEqual(report['section_status'],
                         {CHAIN: 'PASS', BUDGET: 'WARN', SCHEDULE: 'SKIPPED', DRIFT: 'SKIPPED'})
        budget = report[BUDGET]['result']
        self.assertEqual(budget['verdict'], 'over_budget_optional')
        self.assertLessEqual(budget['cost_after_drops_usd'], budget['budget_usd'])

    def test_text_status_and_exit_code(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                code, out, err = call('--preset', name)
                self.assertEqual((code, err), (int(status == 'FAIL'), ''))
                self.assertIn(f'OVERALL STATUS: {status}\n', out)

    def test_as_a_command(self):
        for name, status in EXPECTED.items():
            for more in ((), ('--json',)):
                with self.subTest(name, more=more):
                    done = run('--preset', name, *more)
                    self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
                    self.assertEqual(done.stdout, call('--preset', name, *more)[1])

    def test_every_status_is_shown_by_a_preset(self):
        self.assertEqual({data('--preset', name)['status'] for name in PRESETS}, set(RANK))

    def test_sections_match_the_advisors(self):
        for name in PRESETS:
            for section in SECTIONS:
                with self.subTest(name, section=section):
                    if section in planner.PRESETS[name]:
                        self.assert_section(section, preset(name, section), '--preset', name)
                    else:
                        self.assertIsNone(data('--preset', name)[section])

    def test_presets_are_not_changed(self):
        before = copy.deepcopy(planner.PRESETS)
        planner.build_report(BIAMP, {'distance_m': 9.0, 'tweeter_protection_cap': False, 'topology': '2.0',
                                     'days_since_gfci_test': 99.0, 'measurement_mic': False})
        self.assertEqual(planner.PRESETS, before)


class ListPresets(Case):
    def test_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('Made-up example values', out)
        self.assertEqual([line.split(':')[0] for line in out.splitlines()[1:]], list(PRESETS))

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        listing = json.loads(out, parse_constant=refuse_constant)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((listing['default'], listing['illustrative_assumptions']), (STARTER, True))
        self.assertEqual(listing['presets'], plain(planner.PRESETS))

    def test_goes_alone(self):
        self.assert_refused('--list-presets', '--budget-usd', '5', text='cannot be combined')


class Chain(Case):
    def test_numbers(self):
        for flag, value, group, field in (
                ('--distance-m', 6.5, None, 'distance_m'), ('--f-protect-hz', 2000.0, None, 'f_protect_hz'),
                ('--interconnect-m', 7.0, 'cables', 'interconnect_length_m'),
                ('--speaker-run-m', 25.0, 'cables', 'speaker_run_m'), ('--speaker-awg', 18, 'cables', 'speaker_awg'),
                ('--tweeter-cap-uf', 100.0, 'bringup_accessories', 'tweeter_protection_cap_uf')):
            with self.subTest(flag):
                payload = preset(BIAMP, CHAIN)
                (payload[group] if group else payload)[field] = value
                self.assert_section(CHAIN, payload, '--preset', BIAMP, flag, str(value))

    def test_thin_long_cable_warns(self):
        report = data('--speaker-awg', '24', '--speaker-run-m', '30')
        self.assertEqual(report['section_status'][CHAIN], 'WARN')
        self.assertEqual(check(report[CHAIN]['result'], 'speaker_cable')['status'], 'warn')

    def test_no_gauge_is_thick_enough(self):
        self.assertIsNone(data('--speaker-run-m', '100')[CHAIN]['result']['speaker_cable']['recommended_speaker_awg'])
        self.assertIn('none is thick enough', call('--speaker-run-m', '100')[1])

    def test_far_listener_warns(self):
        report = data('--distance-m', '30')
        self.assertEqual(report['status'], 'WARN')
        self.assertEqual(check(report[CHAIN]['result'], 'spl_headroom')['status'], 'warn')

    def test_gfci_circuit(self):
        for flag, value, status in (('--gfci-circuit', True, 'PASS'), ('--no-gfci-circuit', False, 'WARN')):
            payload = preset(STARTER, CHAIN)
            payload['bringup_accessories']['gfci_circuit'] = value
            self.assertEqual(self.assert_section(CHAIN, payload, flag)['section_status'][CHAIN], status)

    def test_wrong_tweeter_capacitor_warns(self):
        report = data('--preset', BIAMP, '--tweeter-cap-uf', '200')
        self.assertEqual(report['section_status'][CHAIN], 'WARN')
        self.assertIn('too large', ' '.join(row['message'] for row in report['findings']))

    def test_chain_json(self):
        payload = preset(TIGHT, CHAIN)
        payload['speakers'][0]['nominal_ohm'] = 2.0
        report = self.assert_section(CHAIN, payload, '--chain-json', json.dumps(payload))
        self.assertEqual(report['section_status'][CHAIN], 'FAIL')
        self.assertFalse(report[CHAIN]['result']['compatible'])
        self.assertRegex(call('--chain-json', json.dumps(payload))[1], r'Compatible +NO\n')

    def test_chain_without_channels_left(self):
        payload = preset(STARTER, CHAIN)
        payload['amps'].pop()
        self.assertRegex(call('--chain-json', json.dumps(payload))[1], r'Subwoofer \(sub\): 4 ohm on nothing, none W')

    def test_chain_file(self):
        payload = preset(BIAMP, CHAIN)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'chain.json')
            path.write_text(json.dumps(payload))
            report = self.assert_section(CHAIN, payload, '--preset', BIAMP, '--chain-file', str(path))
        self.assertEqual(report['overrides'], {'chain_file': '(given)'})

    def test_options_go_on_top_of_the_json(self):
        payload = preset(STARTER, CHAIN)
        del payload['cables'], payload['distance_m']
        expected = {**payload, 'cables': {'speaker_awg': 12}, 'distance_m': 2.0}
        for given in (payload, {**payload, 'cables': None}):
            self.assert_section(CHAIN, expected, '--chain-json', json.dumps(given), '--speaker-awg', '12',
                                '--distance-m', '2')

    def test_chain_takes_the_topology_of_the_budget(self):
        payload = preset(STARTER, CHAIN)
        del payload['topology']
        self.assert_section(CHAIN, preset(STARTER, CHAIN), '--chain-json', json.dumps(payload))

    def test_refused_chains(self):
        good = preset(STARTER, CHAIN)
        for change, text in (({'dac': None}, 'payload.dac: is required'), ({'nope': 1}, 'unknown field'),
                             ({'cables': 5}, 'cables: must be an object'), ({'amps': []}, 'list of 1 to 16'),
                             ({'distance_m': True}, 'distance_m'), ({'topology': 7}, 'topology')):
            with self.subTest(change):
                bad = json.dumps({**good, **change})
                self.assert_refused('--topology', '2.1', '--chain-json', bad, text=text) if 'topology' not in change \
                    else self.assert_refused('--chain-json', bad, text=text)
        self.assert_refused('--chain-json', json.dumps({**good, 'cables': 5}), '--speaker-awg', '14', text='cables')


class Budget(Case):
    def test_budget_usd(self):
        self.assert_section(BUDGET, {**preset(STARTER, BUDGET), 'budget_usd': 2000.0}, '--budget-usd', '2000')

    def test_budget_edges(self):
        for value, verdict, status in (('1180', 'within_budget', 'PASS'), ('1179.99', 'over_budget_optional', 'WARN'),
                                       ('1100', 'over_budget_optional', 'WARN'), ('1099.99', 'over_budget', 'FAIL')):
            with self.subTest(value):
                report = data('--budget-usd', value)
                self.assertEqual((report[BUDGET]['result']['verdict'], report['status']), (verdict, status))

    def test_budget_limits(self):
        self.assertEqual(data('--budget-usd', '1')['status'], 'FAIL')
        self.assertEqual(data('--budget-usd', '10000000')['status'], 'PASS')
        self.assert_refused('--budget-usd', '0.99', text='is not from 1 to 10000000')
        self.assert_refused('--budget-usd', '10000000.01', text='is not from')

    def test_higher_budget_cures_the_tight_preset(self):
        self.assertEqual(data('--preset', TIGHT, '--budget-usd', '1140')['status'], 'PASS')

    def test_items_json(self):
        rows = [item(name) for name in bom.CATEGORIES[:5]]
        self.assert_section(BUDGET, {**preset(STARTER, BUDGET), 'items': rows}, *items(*rows))

    def test_items_file(self):
        rows = [item(name) for name in bom.CATEGORIES]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'items.json')
            path.write_text(json.dumps(rows))
            self.assert_section(BUDGET, {**preset(STARTER, BUDGET), 'items': rows}, '--items-file', str(path))

    def test_incomplete_fails(self):
        report = data(*items(item('host_dac')))
        self.assertEqual((report[BUDGET]['result']['verdict'], report['status']), ('incomplete', 'FAIL'))

    def test_unusual_allocation_warns(self):
        report = data(*items(*(item(name, 500.0 if name == 'host_dac' else 100.0) for name in bom.CATEGORIES[:5])))
        self.assertEqual(report[BUDGET]['result']['verdict'], 'within_budget')
        self.assertEqual(report['section_status'][BUDGET], 'WARN')
        self.assertTrue(report[BUDGET]['result']['bottlenecks'])

    def test_items_already_there_skip_the_allocation(self):
        rows = [item(name, 0) for name in bom.CATEGORIES[:5]]
        self.assertEqual(check(data(*items(*rows))[BUDGET]['result'], 'allocation')['status'], 'skipped')
        self.assertIn('Not checked allocation: The shares say little', words(call(*items(*rows))[1]))

    def test_adding_a_budget(self):
        rows = [item(name) for name in bom.CATEGORIES[:5]]
        self.assert_section(BUDGET, {'items': rows, 'budget_usd': 600.0, 'topology': '2.1'}, '--preset', OVERDUE,
                            *items(*rows), '--budget-usd', '600')

    def test_adding_needs_both(self):
        self.assert_refused('--preset', OVERDUE, *items(), text='--budget-usd: is needed')
        self.assert_refused('--preset', OVERDUE, '--budget-usd', '600', text='add one with --items-json')

    def test_item_limits(self):
        good = [item(name) for name in bom.CATEGORIES[:4]]
        for change in ({'qty': 1}, {'qty': 1000}, {'unit_price_usd': 0}, {'unit_price_usd': 1_000_000},
                       {'name': 'x' * 64}):
            self.assertEqual(call(*items({**item('host_dac'), **change}, *good))[2], '', change)
        self.assertEqual(call(*items(*[item('speakers')] * 100))[2], '')
        self.assert_refused(*items(*[item('speakers')] * 101), text='1 to 100')

    def test_refused_items(self):
        for change, text in (
                ({'category': 'lasers'}, 'items[0].category'), ({'name': ''}, 'items[0].name'),
                ({'name': 'x' * 65}, 'items[0].name'), ({'name': 'a\nb'}, 'items[0].name'),
                ({'qty': 0}, 'items[0].qty'), ({'qty': 1.5}, 'items[0].qty'), ({'qty': 1001}, 'items[0].qty'),
                ({'qty': None}, 'is required'), ({'unit_price_usd': -1}, 'unit_price_usd'),
                ({'unit_price_usd': '5'}, 'unit_price_usd'), ({'unit_price_usd': 1_000_001}, 'unit_price_usd'),
                ({'required': 1}, 'items[0].required'), ({'colour': 'red'}, 'unknown field')):
            with self.subTest(change):
                self.assert_refused(*items({**item('host_dac'), **change}), text=text)

    def test_not_finite_prices(self):
        for value in ('NaN', 'Infinity', '-Infinity', '1e999'):
            text = f'[{{"category":"speakers","name":"a","qty":1,"unit_price_usd":{value}}}]'
            self.assert_refused('--items-json', text, text='unit_price_usd')


class Shared(Case):
    def test_topology_is_for_both(self):
        for topology in bom.TOPOLOGIES:
            with self.subTest(topology):
                self.assert_section(CHAIN, {**preset(STARTER, CHAIN), 'topology': topology}, '--topology', topology)
                self.assert_section(BUDGET, {**preset(STARTER, BUDGET), 'topology': topology}, '--topology', topology)

    def test_wrong_topology_fails(self):
        self.assertEqual(data('--topology', 'biamp')['section_status'][CHAIN], 'FAIL')

    def test_topology_has_to_agree(self):
        other = json.dumps(preset(BIAMP, CHAIN))
        self.assert_refused('--chain-json', other, text='different topologies')
        report = data('--chain-json', other, '--topology', 'biamp_sub')
        self.assertEqual({report[name]['result']['topology'] for name in (CHAIN, BUDGET)}, {'biamp_sub'})

    def test_measurement_mic_reaches_both(self):
        for flag, value in (('--measurement-mic', True), ('--no-measurement-mic', False)):
            chain = preset(STARTER, CHAIN)
            chain['bringup_accessories']['measurement_mic'] = value
            self.assert_section(CHAIN, chain, flag)
            self.assert_section(BUDGET, {**preset(STARTER, BUDGET), 'measurement_mic': value}, flag)

    def test_no_microphone_warns(self):
        rows = [item(name) for name in bom.CATEGORIES[:4]]
        report = data('--no-measurement-mic', '--budget-usd', '900', *items(*rows))
        self.assertEqual((report['section_status'][CHAIN], report['section_status'][BUDGET]), ('WARN', 'WARN'))
        self.assertEqual(report[BUDGET]['result']['verdict'], 'within_budget')
        self.assertEqual(check(report[BUDGET]['result'], 'measurement')['status'], 'warn')

    def test_microphone_without_a_budget(self):
        report = data('--preset', OVERDUE, '--no-measurement-mic')
        self.assertEqual((report['section_status'][CHAIN], report[BUDGET]), ('WARN', None))

    def test_tweeter_protection_cap(self):
        payload = {**preset(BIAMP, BUDGET), 'tweeter_protection_cap': True}
        self.assert_section(BUDGET, payload, '--preset', BIAMP, '--tweeter-protection-cap')

    def test_no_tweeter_protection_cap_reaches_both(self):
        chain = preset(BIAMP, CHAIN)
        chain['bringup_accessories']['tweeter_protection_cap_uf'] = None
        args = ('--preset', BIAMP, '--no-tweeter-protection-cap')
        self.assert_section(CHAIN, chain, *args)
        report = self.assert_section(BUDGET, {**preset(BIAMP, BUDGET), 'tweeter_protection_cap': False}, *args)
        self.assertEqual((report['section_status'][CHAIN], report['section_status'][BUDGET]), ('WARN', 'WARN'))
        self.assertIn('none uF stated', call(*args)[1])

    def test_tweeter_options_that_clash(self):
        self.assert_refused('--no-tweeter-protection-cap', '--tweeter-cap-uf', '20', text='cannot be combined')
        self.assert_refused('--preset', OVERDUE, '--tweeter-protection-cap', text='has no bom budget')


class Schedule(Case):
    def one(self, task, days, *more):
        report = data(option(f'days_since_{task}'), str(days), '--environment-class', 'conditioned', *more)
        rows = [row for state in ('due_now', 'due_soon', 'up_to_date') for row in report[SCHEDULE]['result'][state]]
        return report['section_status'][SCHEDULE], next(row for row in rows if row['task'] == task)

    def test_days_options(self):
        for task in TASKS:
            with self.subTest(task):
                field = f'days_since_{task}'
                self.assert_section(SCHEDULE, {**preset(STARTER, SCHEDULE), field: 20.5}, option(field), '20.5')

    def test_exactly_at_the_interval_is_due(self):
        for task, (interval, safety) in TASKS.items():
            with self.subTest(task):
                status, row = self.one(task, interval)
                self.assertEqual((status, row['status'], row['interval_days']),
                                 ('FAIL' if safety else 'WARN', 'due_now', interval))

    def test_just_before_the_interval_is_due_soon(self):
        for task, (interval, _) in TASKS.items():
            with self.subTest(task):
                status, row = self.one(task, interval - 0.01)
                self.assertEqual((status, row['status']), ('WARN', 'due_soon'))

    def test_due_soon_starts_at_80_percent(self):
        self.assertEqual(self.one('gfci_test', 24)[1]['status'], 'due_soon')
        self.assertEqual(self.one('gfci_test', 23.99)[1]['status'], 'up_to_date')

    def test_day_limits(self):
        for task in TASKS:
            with self.subTest(task):
                self.assertEqual(self.one(task, 0)[1]['status'], 'up_to_date')
                self.assertEqual(self.one(task, 36500)[1]['status'], 'due_now')
                self.assert_refused(option(f'days_since_{task}'), '36500.01', text='is not from 0 to 36500')

    def test_negative_days(self):
        for task in TASKS:
            for form in ((option(f'days_since_{task}'), '-1'), (option(f'days_since_{task}') + '=-0.5',)):
                self.assert_refused(*form, text='is not from')

    def test_environment_class(self):
        for name in care.ENVIRONMENTS:
            with self.subTest(name):
                self.assert_section(SCHEDULE, {**preset(STARTER, SCHEDULE), 'environment_class': name},
                                    '--environment-class', name)

    def test_adding_a_schedule(self):
        report = self.assert_section(SCHEDULE, {'days_since_gfci_test': 1.0, 'environment_class': 'conditioned'},
                                     '--preset', TIGHT, '--days-since-gfci-test', '1',
                                     '--environment-class', 'conditioned')
        self.assertEqual(report['section_status'][SCHEDULE], 'FAIL')    # no record of a backup
        self.assertIn('config_backup', report[SCHEDULE]['result']['not_recorded'])

    def test_missing_records_in_the_text(self):
        self.assertRegex(call('--preset', TIGHT, '--days-since-gfci-test', '1')[1],
                         r'config_backup +no record +90  due_now \(safety\)')

    def test_climate_alone_is_no_schedule(self):
        self.assert_refused('--preset', TIGHT, '--environment-class', 'conditioned', text='add one with a --days-since')

    def test_overdue_shop_can_be_cured(self):
        flags = [part for task in TASKS for part in (option(f'days_since_{task}'), '1')]
        report = data('--preset', OVERDUE, *flags, '--current-json', json.dumps(preset(OVERDUE, DRIFT)['baseline']))
        self.assertEqual(report['status'], 'PASS')


class Drift(Case):
    def test_current_against_the_baseline_of_the_preset(self):
        payload = {**preset(STARTER, DRIFT), 'current': {'spl_db': 83.5}}
        report = self.assert_section(DRIFT, payload, '--current-json', '{"spl_db": 83.5}')
        self.assertEqual(report['section_status'][DRIFT], 'WARN')
        self.assertIn('not compared', call('--current-json', '{"spl_db": 83.5}')[1])

    def test_baseline(self):
        self.assert_section(DRIFT, {**preset(STARTER, DRIFT), 'baseline': {'thd_pct': 0.1}},
                            '--baseline-json', '{"thd_pct": 0.1}')

    def test_statuses(self):
        for level, status in ((85, 'PASS'), (83.51, 'PASS'), (83.5, 'WARN'), (82.01, 'WARN'), (82, 'FAIL'),
                              (88, 'WARN')):
            with self.subTest(level):
                self.assertEqual(data('--baseline-json', '{"spl_db":85}', '--current-json', f'{{"spl_db":{level}}}')
                                 ['section_status'][DRIFT], status)

    def test_adding_a_checkup(self):
        payload = {'baseline': {'spl_db': 85}, 'current': {'spl_db': 80}}
        report = self.assert_section(DRIFT, payload, '--preset', TIGHT, '--baseline-json', '{"spl_db": 85}',
                                     '--current-json', '{"spl_db": 80}')
        self.assertEqual(report['status'], 'FAIL')

    def test_half_a_checkup(self):
        self.assert_refused('--preset', TIGHT, '--baseline-json', '{"spl_db":85}', text='--current-json: is needed')
        self.assert_refused('--preset', TIGHT, '--current-json', '{"spl_db":85}', text='--baseline-json: is needed')

    def test_refused_checkups(self):
        for value, text in (('{"spl": 85}', 'unknown field'), ('{"spl_db": 161}', 'spl_db'),
                            ('{"spl_db": NaN}', 'spl_db'), ('{"thd_pct": -1}', 'thd_pct'),
                            ('{"noise_floor_dbfs": 1}', 'noise_floor_dbfs'), ('{"spl_db": "85"}', 'spl_db'),
                            ('{"spl_db": true}', 'spl_db'), ('{}', 'at least one metric')):
            with self.subTest(value):
                self.assert_refused('--current-json', value, text=text)

    def test_text_has_causes_and_steps(self):
        out, result = words(call('--preset', OVERDUE)[1]), data('--preset', OVERDUE)[DRIFT]['result']
        for text in (*result['likely_causes'], *(step['action'] for step in result['inspection_checklist'])):
            self.assertIn(words(text), out)


class Combination(Case):
    CASES = (*(('--preset', name) for name in PRESETS), ('--budget-usd', '5'), ('--topology', 'biamp'),
             ('--no-gfci-circuit',), ('--days-since-gfci-test', '30'), ('--current-json', '{"spl_db":80}'),
             ('--preset', BIAMP, '--no-tweeter-protection-cap'), items(item('speakers')))

    def test_section_status_is_that_of_the_advisor(self):
        for args in self.CASES:
            report = data(*args)
            for name in filter(report.get, SECTIONS):
                with self.subTest(args, section=name):
                    result, status = report[name]['result'], report[name]['status']
                    self.assertEqual(status, STATUS_OF[result['status']])
                    if name == CHAIN:
                        self.assertEqual(status == 'FAIL', not result['compatible'])
                    elif name == BUDGET:
                        self.assertIn(status, VERDICT[result['verdict']])
                    else:
                        self.assertEqual(status, SEVERITY[result['severity']])

    def test_overall_is_the_worst(self):
        for args in self.CASES:
            with self.subTest(args):
                report = data(*args)
                states = [status for status in report['section_status'].values() if status != 'SKIPPED']
                self.assertEqual(report['status'], max(states, key=RANK.index))

    def test_audits_are_those_of_the_modules(self):
        for args in self.CASES:
            report = data(*args)
            for name in filter(report.get, SECTIONS):
                with self.subTest(args, section=name):
                    part = report[name]
                    plan = {'inputs': part['inputs'], 'result': part['result']}
                    audit = (bom.audit_bom_plan({'kind': name, **plan}) if name in (CHAIN, BUDGET)
                             else care.audit_maintenance_plan(plan))
                    self.assertEqual(part['audit'], plain(audit))
                    self.assertIs(audit['ok'], True)
            self.assertIs(report['audits_ok'], True)

    def test_a_failed_audit_fails_the_plan(self):
        for module, name, count in ((bom, 'audit_bom_plan', 2), (care, 'audit_maintenance_plan', 2)):
            audit = {'ok': False, 'status': 'fail', 'violations': ['tampered']}
            with self.subTest(name), mock.patch.object(module, name, return_value=audit):
                report = planner.build_report(STARTER, {})
                self.assertEqual((report['status'], report['exit_code'], report['audits_ok']), ('FAIL', 1, False))
                self.assertEqual(list(report['section_status'].values()).count('FAIL'), count)
                self.assertIn('The audit failed: tampered', planner.render_text(report))
                self.assertIn('FAILED (audit status fail)', planner.render_text(report))

    def test_a_tampered_result_fails(self):
        real = bom.evaluate_bom_budget
        with mock.patch.object(planner.bom, 'evaluate_bom_budget',
                               side_effect=[{**real(preset(STARTER, BUDGET)), 'total_cost_usd': 1.0},
                                            real(preset(STARTER, BUDGET))]):
            self.assertEqual(planner.build_report(STARTER, {})['section_status'][BUDGET], 'FAIL')

    def test_findings_are_those_of_the_advisors(self):
        for args in self.CASES:
            with self.subTest(args):
                report = data(*args)
                expected = [{'section': name, 'status': status, 'message': text}
                            for name in SECTIONS if report[name]
                            for status, key in (('FAIL', 'violations'), ('WARN', 'warnings'))
                            for text in report[name]['result'][key]]
                self.assertEqual(report['findings'], expected)


class Output(Case):
    def test_json_fields(self):
        for name in PRESETS:
            report = data('--preset', name)
            self.assertLessEqual({'schema_version', 'kind', 'preset', 'preset_description', 'status', 'section_status',
                                  'overrides', 'audits_ok', 'findings', 'recommendations', 'notes', 'safety_notes',
                                  *SECTIONS}, set(report))
            self.assertEqual((report['preset'], report['preset_description']),
                             (name, planner.PRESETS[name]['description']))
            self.assertIs(report['illustrative_assumptions'], True)
            self.assertIs(report['applied'], False)
            self.assertIs(report['live_sound_changed'], False)
            for section in filter(report.get, SECTIONS):
                self.assertEqual(set(report[section]), {'status', 'inputs', 'result', 'audit', 'findings'})

    def test_made_up_values_are_marked(self):
        for name in PRESETS:
            self.assertIn('MADE-UP EXAMPLE VALUES', call('--preset', name)[1])
            self.assertIn('made-up examples', data('--preset', name)['notes'][0])

    def test_overrides_are_listed(self):
        self.assertEqual(data('--budget-usd', '1300', '--no-measurement-mic', *items())['overrides'],
                         {'budget_usd': 1300.0, 'measurement_mic': False, 'items_json': '(given)'})
        self.assertIn('budget_usd = 1300\n', call('--budget-usd', '1300')[1])
        self.assertNotIn('Overrides', call()[1])

    def test_text_has_the_figures(self):
        out, report = call()[1], data()
        budget, chain = report[BUDGET]['result'], report[CHAIN]['result']
        for text in (f"{budget['total_cost_usd']:.2f} USD", f"{budget['budget_delta_usd']:+.2f} USD",
                     f"{chain['spl']['system_max_spl_db']:.1f} dB at 3 m",
                     f"{chain['speaker_cable']['worst_loss_db']:.2f} dB"):
            self.assertIn(text, out)
        for name, part in budget['categories'].items():
            self.assertRegex(out, rf"{name} +{part['items']} +{part['cost_usd']:.2f} +{part['percent_of_total']:.1f} %")

    def test_text_has_every_section_and_audit(self):
        for name in PRESETS:
            out, report = call('--preset', name)[1], data('--preset', name)
            for section, title in planner.SECTIONS.items():
                self.assertIn(f"\n{title}: {report['section_status'][section]}\n", out)
            self.assertEqual(out.count('ok (audit status '), sum(bool(report[section]) for section in SECTIONS))

    def test_text_shows_every_finding_and_recommendation(self):
        for name in PRESETS:
            out, report = words(call('--preset', name)[1]), data('--preset', name)
            for text in [row['message'] for row in report['findings']] + report['recommendations'] + report['notes']:
                self.assertIn(words(text), out)

    def test_skipped_checks_are_shown(self):
        chain = preset(STARTER, CHAIN)
        del chain['bringup_accessories']['gfci_circuit']
        self.assertIn('Not checked electrical_safety: It is not stated', words(call('--chain-json',
                                                                                    json.dumps(chain))[1]))

    def test_text_width(self):
        for name in PRESETS:
            self.assertLessEqual(max(map(len, call('--preset', name)[1].splitlines())), 100)

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for text in (*PRESETS, *map(option, planner.NUMBERS), *map(option, planner.JSON_OPTIONS), '--topology',
                     '--no-measurement-mic', '--no-tweeter-protection-cap', '--no-gfci-circuit',
                     '--environment-class', 'exit status'):
            self.assertIn(text, done.stdout)

    def test_name_the_terminal_cannot_show(self):
        stream = io.TextIOWrapper(io.BytesIO(), encoding='ascii')
        with contextlib.redirect_stdout(stream):
            planner.show('L\u00e4rm')
        stream.flush()
        self.assertEqual(stream.buffer.getvalue(), b'L\\xe4rm\n')

    def test_deterministic(self):
        for args in ((), ('--json',), ('--preset', OVERDUE)):
            self.assertEqual(run(*args).stdout, run(*args).stdout)


class ReadOnly(Case):
    TREE = ast.parse(SCRIPT.read_text())

    def test_other_directory_and_nothing_written(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--preset', STARTER, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((done.returncode, done.stdout), call('--preset', STARTER)[:2])

    def test_input_file_is_not_changed(self):
        text = json.dumps([item(name) for name in bom.CATEGORIES])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'items.json')
            path.write_text(text)
            self.assertEqual(run('--items-file', str(path)).stderr, '')
            self.assertEqual((path.read_text(), list(Path(folder).iterdir())), (text, [path]))

    def test_imports(self):
        found = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module)
        self.assertEqual({name for name in found if name.split('.')[0] not in sys.stdlib_module_names},
                         {'garage_audio', 'garage_audio.target_curves'})
        self.assertFalse(found & {'math', 'socket', 'subprocess', 'urllib', 'http', 'os', 'shutil', 'tempfile'})

    def test_no_call_that_writes(self):
        names = {node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
                 for node in ast.walk(self.TREE) if isinstance(node, ast.Call)}
        self.assertFalse(names & {'open', 'write', 'write_text', 'write_bytes', 'mkdir', 'unlink', 'system', 'eval',
                                  'exec'})

    def test_no_math_of_its_own(self):
        operators = (ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.FloorDiv, ast.Mod)
        found = [ast.unparse(node) for node in ast.walk(self.TREE)
                 if isinstance(node, ast.BinOp) and isinstance(node.op, operators)]
        self.assertEqual(found, ["' ' * 29"])       # the indent of the text
        self.assertFalse({getattr(node.func, 'id', '') for node in ast.walk(self.TREE) if isinstance(node, ast.Call)}
                         & {'sum', 'round', 'abs', 'pow', 'divmod'})

    def test_no_private_names_of_the_advisors(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and node.value.id in ('bom', 'care'):
                self.assertFalse(node.attr.startswith('_'), node.attr)


class Refusals(Case):
    def test_as_a_command(self):
        for args in (('--preset', 'nope'), ('--budget-usd', 'nan'), ('--items-file', '/nonexistent/items.json'),
                     ('--days-since-gfci-test', '-1'), ('--chain-json', '{')):
            with self.subTest(args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_not_finite(self):
        for name in planner.NUMBERS:
            for value in ('nan', 'inf', '-inf', 'Infinity', '1e999'):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{option(name)}={value}', text=option(name))

    def test_not_a_number(self):
        for name in planner.NUMBERS:
            for value in ('', 'abc', '1_0', '0x10', '\u0663', 'a\nb'):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{option(name)}={value}', text=option(name))

    def test_out_of_range(self):
        for name, (_, _, _, (low, high), *_) in planner.NUMBERS.items():
            step = 1 if name in planner.WHOLE else 0.01
            for value in (low - step, high + step):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{option(name)}={value}', text='is not from')

    def test_limits_are_accepted(self):
        for name, (_, _, _, limits, *_) in planner.NUMBERS.items():
            for value in limits:
                with self.subTest(name, value=value):
                    self.assertEqual(data('--preset', STARTER, f'{option(name)}={value}')['overrides'], {name: value})

    def test_gauge_is_whole(self):
        self.assert_refused('--speaker-awg', '14.5', text='whole number')

    def test_unknown_choices(self):
        for flag in ('--preset', '--topology', '--environment-class'):
            self.assert_refused(flag, 'nope', text='invalid choice')

    def test_unknown_arguments(self):
        for args in (('--nope',), ('extra',), ('--budget', '3'), ('--budget-usd',), ('--measurement-mic=yes',)):
            with self.subTest(args):
                self.assert_refused(*args)

    def test_invalid_json(self):
        for flag in ('--chain-json', '--items-json', '--baseline-json', '--current-json'):
            for value in ('', '{', "{'a': 1}", '[' * 100_000):
                with self.subTest(flag, value=value[:10]):
                    self.assert_refused(flag, value, text=f'{flag}: not valid JSON')

    def test_wrong_kind_of_json(self):
        for flag, kind in (('--chain-json', 'object'), ('--items-json', 'list'), ('--baseline-json', 'object'),
                           ('--current-json', 'object')):
            for value in ('null', '5', '"a"', '[]' if kind == 'object' else '{}'):
                with self.subTest(flag, value=value):
                    self.assert_refused(flag, value, text=f'{flag}: must be a JSON {kind}')

    def test_bad_files(self):
        with tempfile.TemporaryDirectory() as folder:
            broken, binary, large = (Path(folder, name) for name in ('broken', 'binary', 'large'))
            broken.write_text('{')
            binary.write_bytes(b'\xff\xfe\x00\x81')
            large.write_text(' ' * (planner.MAX_FILE_BYTES + 1))
            for flag in ('--chain-file', '--items-file'):
                for path, text in ((Path(folder, 'missing'), 'No such file'), (folder, 'Is a directory'),
                                   (broken, 'not valid JSON'), (binary, 'not valid JSON'), (large, 'larger than'),
                                   ('a\0b', 'not a usable path')):
                    with self.subTest(flag, text=text):
                        self.assert_refused(flag, str(path), text=f'{flag}: {text}')

    def test_json_and_file_exclude_each_other(self):
        self.assert_refused('--chain-json', '{}', '--chain-file', 'x', text='not allowed with')
        self.assert_refused('--items-json', '[]', '--items-file', 'x', text='not allowed with')

    def test_control_characters_are_not_passed_on(self):
        err = call('--current-json', json.dumps({'\x1b[31m\nred': 1}))[2]
        self.assertRegex(err, r'\Aerror: [^\x00-\x1f]+\n\Z')


if __name__ == '__main__':
    unittest.main()
