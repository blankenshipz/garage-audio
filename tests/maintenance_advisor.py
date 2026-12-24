"""The maintenance advisor: drift, schedule, fail-closed validation, the audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/maintenance_advisor.py.
"""
import contextlib
import copy
import io
import json
import math
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cli
from garage_audio import maintenance_advisor as ma
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

PAGE = ROOT / 'docs/maintenance-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {1: 2})

BASELINE = {'spl_db': 85.0, 'thd_pct': 0.5, 'noise_floor_dbfs': -78.0, 'channel_balance_db': 0.0,
            'crossover_phase_shift_deg': 0.0, 'usb_xruns_per_hour': 2.0}
# Typed in here on their own: field, base interval, safety task, shortened by the environment.
TASKS = {
    'gfci_test': ('days_since_gfci_test', 30, True, False),
    'config_backup': ('days_since_config_backup', 90, True, False),
    'terminal_check': ('days_since_terminal_check', 180, False, True),
    'amp_dust_clean': ('days_since_amp_dust_clean', 180, False, True),
    'baseline_sweep': ('days_since_baseline_sweep', 365, False, True),
}
FACTORS = {'conditioned': 1.0, 'unconditioned_mild': 0.75, 'unconditioned_dusty_humid': 0.5}
VERDICTS = {'ok': 'healthy', 'warn': 'monitor', 'action_required': 'inspect_now'}


def drift(**changes):
    """The baseline, and a checkup that differs from it in ``changes``."""
    return {'baseline': dict(BASELINE), 'current': {**BASELINE, **changes}}


def pair(metric, old, new):
    return {'baseline': {metric: old}, 'current': {metric: new}}


def days(environment=None, **changes):
    """A schedule with every task done today, except for ``changes`` by the name of the task."""
    payload = {field: 0 for field, *_ in TASKS.values()}
    payload.update({TASKS[task][0]: value for task, value in changes.items()})
    return payload if environment is None else {**payload, 'environment_class': environment}


def rows(report):
    return [row for state in ('due_now', 'due_soon', 'up_to_date') for row in report[state]]


def row_of(report, task):
    return next(row for row in rows(report) if row['task'] == task)


PAYLOADS = (
    ('acoustic_drift', drift()),
    ('acoustic_drift', drift(spl_db=83.0)),
    ('acoustic_drift', drift(spl_db=80.0, thd_pct=3.0, noise_floor_dbfs=-70, channel_balance_db=-3,
                             crossover_phase_shift_deg=45, usb_xruns_per_hour=20)),
    ('acoustic_drift', pair('thd_pct', 0.4, 0.3)),
    ('maintenance_schedule', days()),
    ('maintenance_schedule', days('unconditioned_mild', terminal_check=110)),
    ('maintenance_schedule', days('unconditioned_dusty_humid', gfci_test=31, amp_dust_clean=100)),
    ('maintenance_schedule', {'environment_class': 'conditioned'}),
)


def make(kind, payload):
    function = ma.assess_acoustic_drift if kind == 'acoustic_drift' else ma.plan_maintenance_schedule
    return function(payload)


def plan(index):
    kind, payload = PAYLOADS[index]
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


class DriftTests(unittest.TestCase):
    def severity(self, metric, old, new):
        report = ma.assess_acoustic_drift(pair(metric, old, new))
        severity = report['metrics'][metric]['severity']
        self.assertEqual(report['severity'], severity)
        self.assertEqual(report['verdict'], VERDICTS[severity])
        self.assertIs(report['ok'], severity != 'action_required')
        return severity

    def test_an_unchanged_baseline_is_healthy(self):
        report = ma.assess_acoustic_drift(drift())
        self.assertEqual((report['kind'], report['severity'], report['verdict'], report['status'], report['ok']),
                         ('acoustic_drift', 'ok', 'healthy', 'pass', True))
        self.assertEqual({check['status'] for check in report['checks']}, {'pass'})
        for field in ('metrics_not_compared', 'likely_causes', 'inspection_checklist', 'warnings', 'violations'):
            self.assertEqual(report[field], [], field)
        for name, row in report['metrics'].items():
            self.assertEqual(row, {'baseline': BASELINE[name], 'current': BASELINE[name], 'delta': 0.0,
                                   'severity': 'ok', 'compared': True})

    def test_the_thresholds_and_their_exact_limits(self):
        cases = (
            # metric, baseline, [(current, severity)]
            ('spl_db', 85, ((83.51, 'ok'), (83.5, 'warn'), (82.01, 'warn'), (82, 'action_required'),
                            (0, 'action_required'), (87.99, 'ok'), (88, 'warn'), (120, 'warn'))),
            ('thd_pct', 1, ((1.49, 'ok'), (1.5, 'warn'), (2.99, 'warn'), (3, 'action_required'),
                            (100, 'action_required'))),
            ('noise_floor_dbfs', -78, ((-75.01, 'ok'), (-75, 'warn'), (-72.01, 'warn'), (-72, 'action_required'))),
            ('channel_balance_db', 0.5, ((1.49, 'ok'), (1.5, 'warn'), (2.99, 'warn'), (3, 'action_required'),
                                         (-0.49, 'ok'), (-0.5, 'warn'), (-1.99, 'warn'), (-2, 'action_required'))),
            ('crossover_phase_shift_deg', 5, ((14.99, 'ok'), (15, 'warn'), (34.99, 'warn'), (35, 'action_required'),
                                              (-4.99, 'ok'), (-5, 'warn'), (-24.99, 'warn'),
                                              (-25, 'action_required'))),
            ('usb_xruns_per_hour', 2, ((2.99, 'ok'), (3, 'warn'), (11.99, 'warn'), (12, 'action_required'))),
        )
        self.assertEqual([case[0] for case in cases], list(BASELINE))
        for metric, old, points in cases:
            for new, severity in points:
                with self.subTest(metric=metric, new=new):
                    self.assertEqual(self.severity(metric, old, new), severity)

    def test_rounding_does_not_hide_a_reached_limit(self):
        for metric, old, new in (('thd_pct', 0.6, 1.1), ('spl_db', 80.3, 78.8), ('channel_balance_db', 0.1, 1.1),
                                 ('channel_balance_db', 0.7, -0.3), ('noise_floor_dbfs', -70.1, -67.1)):
            with self.subTest(metric=metric, old=old):
                self.assertEqual(self.severity(metric, old, new), 'warn')

    def test_improvements_are_ok(self):
        for metric, old, new in (('thd_pct', 5, 0.1), ('noise_floor_dbfs', -60, -100), ('usb_xruns_per_hour', 50, 0)):
            with self.subTest(metric=metric):
                self.assertEqual(self.severity(metric, old, new), 'ok')

    def test_doubled_distortion(self):
        for old, new, severity in ((0.1, 0.2, 'ok'), (0.1, 0.201, 'warn'), (0.02, 0.06, 'ok'), (0.02, 0.07, 'warn'),
                                   (0, 0.049, 'ok'), (0, 0.05, 'warn'), (0.4, 0.8, 'ok'), (0.4, 0.85, 'warn'),
                                   (0.5, 2.5, 'action_required')):
            with self.subTest(old=old, new=new):
                self.assertEqual(self.severity('thd_pct', old, new), severity)

    def test_any_xruns_after_none_are_a_warning(self):
        for new, severity in ((0, 'ok'), (0.1, 'warn'), (9.9, 'warn'), (10, 'action_required')):
            self.assertEqual(self.severity('usb_xruns_per_hour', 0, new), severity)

    def test_phase_is_judged_around_the_circle(self):
        for old, new, severity in ((179, -179, 'ok'), (-179, 179, 'ok'), (0, 360, 'ok'), (-360, 360, 'ok'),
                                   (175, -175, 'warn'), (165, -165, 'action_required'),
                                   (0, 180, 'action_required')):
            with self.subTest(old=old, new=new):
                self.assertEqual(self.severity('crossover_phase_shift_deg', old, new), severity)
        report = ma.assess_acoustic_drift(pair('crossover_phase_shift_deg', 179, -179))
        self.assertEqual(report['metrics']['crossover_phase_shift_deg']['delta'], -358.0)

    def test_a_metric_missing_on_one_side_is_not_judged(self):
        payload = {'baseline': {'spl_db': 85, 'thd_pct': 0.1, 'noise_floor_dbfs': None},
                   'current': {'spl_db': 85, 'noise_floor_dbfs': -10, 'usb_xruns_per_hour': 500}}
        report = ma.assess_acoustic_drift(payload)
        missing = [name for name in BASELINE if name != 'spl_db']
        self.assertEqual(report['metrics_not_compared'], missing)
        self.assertEqual((report['severity'], report['verdict']), ('ok', 'healthy'))
        for name in missing:
            row = report['metrics'][name]
            self.assertEqual((row['delta'], row['severity'], row['compared']), (None, None, False))
        self.assertEqual({check['name'] for check in report['checks'] if check['status'] == 'skipped'}, set(missing))
        self.assertTrue(any(all(name in text for name in missing) for text in report['recommendations']))

    def test_the_worst_metric_decides(self):
        report = ma.assess_acoustic_drift(drift(spl_db=83, noise_floor_dbfs=-70))
        self.assertEqual((report['severity'], report['status']), ('action_required', 'fail'))
        self.assertEqual((len(report['warnings']), len(report['violations'])), (1, 1))
        self.assertIn('Do not play', report['recommendations'][0])

    def test_likely_causes(self):
        cases = (
            ({'channel_balance_db': -1.5}, ('binding posts', 'left channel')),
            ({'channel_balance_db': 1.5}, ('binding posts', 'right channel')),
            ({'thd_pct': 1.5, 'spl_db': 83}, ('Voice-coil rub',)),
            ({'thd_pct': 1.5}, ('clipping',)),
            ({'thd_pct': 1.5, 'spl_db': 89}, ('clipping', 'got louder')),
            ({'spl_db': 83}, ('Loose connections',)),
            ({'spl_db': 89}, ('got louder',)),
            ({'crossover_phase_shift_deg': 20}, ('polarity',)),
            ({'noise_floor_dbfs': -74}, ('ground loop', 'HVAC')),
            ({'usb_xruns_per_hour': 5}, ('USB DAC', 'USB cable')),
        )
        for changes, words in cases:
            with self.subTest(changes=changes):
                causes = ma.assess_acoustic_drift(drift(**changes))['likely_causes']
                for word in words:
                    self.assertTrue(any(word in cause for cause in causes), word)
        self.assertEqual(len(ma.assess_acoustic_drift(drift(thd_pct=1.5, spl_db=83))['likely_causes']), 1)

    def test_the_checklist_starts_with_the_power_off(self):
        drifted = ({'spl_db': 83}, {'thd_pct': 5}, {'noise_floor_dbfs': -70}, {'channel_balance_db': 2},
                   {'crossover_phase_shift_deg': 40}, {'usb_xruns_per_hour': 30},
                   {'spl_db': 70, 'thd_pct': 9, 'noise_floor_dbfs': -20, 'usb_xruns_per_hour': 99})
        for changes in drifted:
            with self.subTest(changes=changes):
                steps = ma.assess_acoustic_drift(drift(**changes))['inspection_checklist']
                self.assertIn('unplug', steps[0]['action'])
                self.assertIs(steps[0]['power_off'], True)
                self.assertEqual([step['priority'] for step in steps], list(range(1, len(steps) + 1)))
                power = [step['power_off'] for step in steps]
                self.assertEqual(power, sorted(power, reverse=True))  # never back to the wiring with the power on
                for step in steps:
                    self.assertTrue(step['metrics'])
                    self.assertLessEqual(set(step['metrics']), set(changes))


class ScheduleTests(unittest.TestCase):
    def test_intervals_and_limits_in_each_environment(self):
        for environment, factor in FACTORS.items():
            for task, (_, base, safety, scaled) in TASKS.items():
                interval = base * factor if scaled else base
                points = ((0, 'up_to_date', 'within_interval'),
                          (0.8 * interval - 0.01, 'up_to_date', 'within_interval'),
                          (0.8 * interval, 'due_soon', 'interval_almost_reached'),
                          (interval - 0.01, 'due_soon', 'interval_almost_reached'),
                          (interval, 'due_now', 'interval_reached'), (36500, 'due_now', 'interval_reached'))
                for value, status, reason in points:
                    with self.subTest(environment=environment, task=task, days=value):
                        report = ma.plan_maintenance_schedule(days(environment, **{task: value}))
                        row = row_of(report, task)
                        self.assertEqual((row['interval_days'], row['status'], row['reason'], row['safety']),
                                         (interval, status, reason, safety))
                        self.assertIn(row, report[status])
                        severity, verdict = {
                            'up_to_date': ('ok', 'up_to_date'), 'due_soon': ('warn', 'maintenance_due_soon'),
                            'due_now': (('action_required', 'safety_task_due') if safety
                                        else ('warn', 'maintenance_due'))}[status]
                        self.assertEqual((report['severity'], report['verdict']), (severity, verdict))
                        self.assertIs(report['ok'], severity != 'action_required')

    def test_the_environment_is_conditioned_unless_given(self):
        for payload in (days(), {**days(), 'environment_class': None}):
            report = ma.plan_maintenance_schedule(payload)
            self.assertEqual(report, ma.plan_maintenance_schedule(days('conditioned')))

    def test_missing_tasks_are_due_now(self):
        for task, (field, _, safety, _) in TASKS.items():
            for payload in ({**days(), field: None}, {key: 0 for key in days() if key != field}):
                with self.subTest(task=task):
                    report = ma.plan_maintenance_schedule(payload)
                    row = row_of(report, task)
                    self.assertEqual((row['status'], row['reason'], row['days_since']),
                                     ('due_now', 'not_recorded', None))
                    self.assertEqual(report['not_recorded'], [task])
                    self.assertEqual(report['verdict'], 'safety_task_due' if safety else 'maintenance_due')
        report = ma.plan_maintenance_schedule({'environment_class': 'conditioned'})
        self.assertEqual(report['not_recorded'], list(TASKS))
        self.assertEqual(len(report['due_now']), len(TASKS))

    def test_priorities(self):
        report = ma.plan_maintenance_schedule(days(gfci_test=25, config_backup=100, terminal_check=200,
                                                   amp_dust_clean=0, baseline_sweep=300))
        self.assertEqual([(row['task'], row['status'], row['priority']) for row in rows(report)],
                         [('config_backup', 'due_now', 1), ('terminal_check', 'due_now', 2),
                          ('gfci_test', 'due_soon', 3), ('baseline_sweep', 'due_soon', 4),
                          ('amp_dust_clean', 'up_to_date', 5)])
        everything = ma.plan_maintenance_schedule(days(**{task: 1000 for task in TASKS}))
        self.assertEqual([row['task'] for row in everything['due_now']], list(TASKS))

    def test_work_at_the_wiring_asks_for_the_power_off(self):
        for task in TASKS:
            advice = ma.plan_maintenance_schedule(days(**{task: 1000}))['recommendations']
            self.assertIs('unplug' in advice[0], task in ('terminal_check', 'amp_dust_clean'), task)


class ReportTests(unittest.TestCase):
    def reports(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            yield make(kind, payload)
            yield ma.audit_maintenance_plan(plan(index))
        for junk in JUNK:
            yield ma.audit_maintenance_plan(junk)

    def test_nothing_is_ever_applied(self):
        for report in self.reports():
            self.assertTrue(report['applied'] is False)
            self.assertTrue(report['live_sound_changed'] is False)

    def test_reports_are_plain_json(self):
        for report in self.reports():
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_same_input_gives_the_same_report_and_stays_unchanged(self):
        for kind, payload in PAYLOADS:
            before = copy.deepcopy(payload)
            first = json.dumps(make(kind, payload))
            self.assertEqual(first, json.dumps(make(kind, dict(reversed(payload.items())))))
            self.assertEqual(payload, before)
            self.assertEqual(first, json.dumps(make(kind, json.loads(first)['inputs'])))

    def test_no_negative_zero(self):
        zero = {name: -0.0 for name in BASELINE}
        payloads = [('acoustic_drift', {'baseline': zero, 'current': zero}),
                    ('acoustic_drift', pair('channel_balance_db', 1e-9, 0)),
                    ('acoustic_drift', pair('spl_db', 85.0000001, 85)),
                    ('maintenance_schedule', {field: -0.0 for field, *_ in TASKS.values()}), *PAYLOADS]
        for kind, payload in payloads:
            with self.subTest(payload=payload):
                result = make(kind, payload)
                audit = ma.audit_maintenance_plan({'inputs': payload, 'result': result})
                self.assertTrue(audit['ok'])
                for report in (result, audit):
                    text = json.dumps(report)
                    self.assertNotIn('-0.0', text)
                    self.assertNotRegex(text, r'-0(?![.\d])')


class ValidationTests(unittest.TestCase):
    def refused(self, function, payload, code=None):
        with self.assertRaises(ma.MaintenanceAdvisorError) as caught:
            function(payload)
        error = caught.exception
        self.assertEqual(ma.error_payload(error), {'code': error.code, 'message': error.message})
        if code:
            self.assertEqual(error.code, code)

    def test_payloads_that_are_no_objects(self):
        for function in (ma.assess_acoustic_drift, ma.plan_maintenance_schedule):
            for junk in (*JUNK, {}):
                with self.subTest(function=function.__name__, junk=str(junk)[:40]):
                    self.refused(function, junk)

    def test_drift_numbers(self):
        limits = {'spl_db': (0, 160), 'thd_pct': (0, 100), 'noise_floor_dbfs': (-200, 0),
                  'channel_balance_db': (-60, 60), 'crossover_phase_shift_deg': (-360, 360),
                  'usb_xruns_per_hour': (0, 1e6)}
        for name, (low, high) in limits.items():
            for good in (low, high):
                ma.assess_acoustic_drift(pair(name, good, good))
            for side in ('baseline', 'current'):
                for odd in (*NOT_NUMBERS, low - 0.001, high + 0.001):
                    with self.subTest(name=name, side=side, odd=str(odd)[:20]):
                        payload = drift()
                        payload[side][name] = odd
                        self.refused(ma.assess_acoustic_drift, payload)

    def test_schedule_numbers(self):
        for field, *_ in TASKS.values():
            for odd in (*NOT_NUMBERS, -1, -0.001, 36500.1):
                with self.subTest(field=field, odd=str(odd)[:20]):
                    self.refused(ma.plan_maintenance_schedule, {**days(), field: odd})

    def test_environment_class(self):
        for odd in ('', 'dusty', 'Conditioned', 1, True, [], ['conditioned'], {}, NAN):
            with self.subTest(odd=odd):
                self.refused(ma.plan_maintenance_schedule, days(odd), 'invalid_argument')

    def test_unknown_fields(self):
        self.refused(ma.assess_acoustic_drift, {**drift(), 'extra': None}, 'unknown_field')
        self.refused(ma.assess_acoustic_drift, drift(spl=85), 'unknown_field')
        self.refused(ma.assess_acoustic_drift, {**drift(), 'applied': False}, 'unknown_field')
        self.refused(ma.plan_maintenance_schedule, {**days(), 'days_since_gfci': 1}, 'unknown_field')

    def test_missing_fields(self):
        for payload in ({}, {'baseline': BASELINE}, {'current': BASELINE}, {**drift(), 'current': None},
                        {'baseline': {}, 'current': {}}, {'baseline': {'spl_db': 85}, 'current': {'thd_pct': 1}}):
            with self.subTest(payload=payload):
                self.refused(ma.assess_acoustic_drift, payload, 'missing_field')
        for payload in ({}, {'days_since_gfci_test': None}):
            self.refused(ma.plan_maintenance_schedule, payload, 'missing_field')

    def test_payloads_that_are_too_large(self):
        deep, endless = [], []
        for _ in range(50):
            deep = [deep]
        endless.append(endless)
        for odd in ([0] * 1000, deep, endless, 'x' * 10_000, {str(index): 0 for index in range(1000)}):
            self.refused(ma.assess_acoustic_drift, {**drift(), 'current': odd}, 'too_large')
            self.refused(ma.plan_maintenance_schedule, {**days(), 'days_since_gfci_test': odd}, 'too_large')
        self.refused(ma.plan_maintenance_schedule, {'x' * 100: 1}, 'invalid_argument')


class AuditTests(unittest.TestCase):
    def fails(self, payload):
        audit = ma.audit_maintenance_plan(payload)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['violations'])
        self.assertEqual([check['name'] for check in audit['checks']], ['structure', 'read_only', 'figures', 'verdict'])
        return audit

    def failed_check(self, payload, name):
        audit = self.fails(payload)
        self.assertEqual(next(check['status'] for check in audit['checks'] if check['name'] == name), 'fail')

    def test_genuine_results_pass_also_after_json(self):
        for index, (kind, _) in enumerate(PAYLOADS):
            honest = plan(index)
            whole = json.loads(json.dumps(honest), parse_float=lambda text: int(float(text)) if float(text).is_integer()
                               else float(text))   # a JSON writer that turns 85.0 into 85
            for payload in (honest, json.loads(json.dumps(honest)), whole):
                with self.subTest(index=index):
                    audit = ma.audit_maintenance_plan(payload)
                    self.assertTrue(audit['ok'], audit['violations'])
                    self.assertEqual((audit['kind'], audit['audited_kind']), ('audit', kind))
                    self.assertEqual(audit['recomputed_severity'], honest['result']['severity'])
                    self.assertEqual(audit['recomputed_verdict'], honest['result']['verdict'])
                    risks = honest['result']['violations'] + honest['result']['warnings']
                    self.assertEqual(audit['warnings'], [f'Stated risk: {text}' for text in risks])

    def test_every_field_is_checked(self):
        """Each value of each result, removed or replaced one at a time."""
        def spots(value, path=()):
            for key, item in value.items() if isinstance(value, dict) else enumerate(value):
                yield (*path, key)
                if isinstance(item, (dict, list)):
                    yield from spots(item, (*path, key))
        for index in range(len(PAYLOADS)):
            honest = plan(index)
            for path in spots(honest['result']):
                for change in ('remove', NAN, 'other'):
                    forged = copy.deepcopy(honest)
                    parent = forged['result']
                    for key in path[:-1]:
                        parent = parent[key]
                    if change == 'remove':
                        del parent[path[-1]]
                    else:
                        parent[path[-1]] = change
                    with self.subTest(index=index, path=path, change=change):
                        self.assertIs(ma.audit_maintenance_plan(forged)['ok'], False)

    def test_tampered_drift(self):
        for change, name in (({'delta': -0.1}, 'figures'), ({'severity': 'ok'}, 'figures'),
                             ({'current': 85.0}, 'figures'), ({'delta': True}, 'figures'),
                             ({'compared': 1}, 'figures'), ({'extra': 1}, 'figures')):
            with self.subTest(change=change):
                forged = plan(2)
                forged['result']['metrics']['spl_db'].update(change)
                self.failed_check(forged, name)
        for change in ({'severity': 'ok'}, {'severity': 'warn'}, {'verdict': 'healthy'}, {'ok': True},
                       {'status': 'pass'}, {'violations': []}, {'likely_causes': []}, {'inspection_checklist': []}):
            with self.subTest(change=change):
                forged = plan(2)
                forged['result'].update(change)
                self.failed_check(forged, 'verdict')
        forged = plan(2)
        forged['result']['severity'] = 'ok'
        self.assertTrue(any('does not state' in text for text in self.fails(forged)['violations']))

    def test_tampered_schedule(self):
        for change in ({'status': 'up_to_date'}, {'interval_days': 365.0}, {'days_since': 1.0}, {'safety': False},
                       {'priority': 2}, {'priority': True}, {'reason': 'within_interval'}):
            with self.subTest(change=change):
                forged = plan(6)
                forged['result']['due_now'][0].update(change)
                self.failed_check(forged, 'figures')
        forged = plan(6)
        forged['result']['up_to_date'].append(forged['result']['due_now'].pop(0))
        self.failed_check(forged, 'figures')

    def test_a_result_for_other_inputs(self):
        self.fails({'inputs': PAYLOADS[0][1], 'result': plan(2)['result']})
        self.fails({'inputs': PAYLOADS[4][1], 'result': plan(0)['result']})
        self.fails({'inputs': {}, 'result': plan(0)['result']})

    def test_unknown_fields(self):
        forged = plan(0)
        forged['result']['extra'] = None
        self.failed_check(forged, 'structure')
        for extra in ({'extra': 1}, {'applied': 0}, {'applied': False}, {'applied': True}, {'live_sound_changed': 0}):
            with self.subTest(extra=extra):
                self.failed_check({**plan(0), **extra}, 'structure')

    def test_flags_must_be_false_everywhere(self):
        for flag in ('applied', 'live_sound_changed'):
            for value in (True, 0, 0.0, 1, None, 'false', '', [], [False], {}):
                with self.subTest(flag=flag, value=value):
                    forged = plan(0)
                    forged['result'][flag] = value
                    self.failed_check(forged, 'read_only')
                    forged = plan(0)
                    forged['result']['metrics']['spl_db'][flag] = value
                    self.failed_check(forged, 'read_only')
            forged = plan(0)
            del forged['result'][flag]
            self.failed_check(forged, 'read_only')
            forged = plan(0)
            forged['inputs'][flag] = True
            self.fails(forged)

    def test_strange_numbers(self):
        for odd in (*NOT_NUMBERS, None):
            with self.subTest(odd=str(odd)[:20]):
                forged = plan(0)
                forged['result']['metrics']['spl_db']['current'] = odd
                self.fails(forged)
                forged = plan(0)
                forged['inputs']['current']['spl_db'] = odd
                self.fails(forged)
        for odd in (True, 1.0, 2, '1'):
            forged = plan(0)
            forged['result']['schema_version'] = odd
            self.failed_check(forged, 'structure')

    def test_what_cannot_be_read_fails_and_never_raises(self):
        endless = {}
        endless['result'] = endless
        honest = plan(0)
        for junk in (*JUNK, {}, endless, {'inputs': honest['inputs']}, {'result': honest['result']},
                     {**honest, 'result': [0] * 5000}, {**honest, 'inputs': [0] * 5000},
                     {**honest, 'result': {**honest['result'], 'kind': 'audit'}},
                     {**honest, 'result': {**honest['result'], 'kind': ['acoustic_drift']}},
                     {**honest, 'result': {**honest['result'], 'safety_note': 'x' * 10_000}},
                     *({**honest, 'result': odd} for odd in JUNK), *({**honest, 'inputs': odd} for odd in JUNK)):
            with self.subTest(junk=str(junk)[:60]):
                self.fails(junk)


class DocumentationTests(unittest.TestCase):
    TEXT = PAGE.read_text(encoding='utf-8')

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertGreaterEqual(len(examples), 5)
        for code, shown in examples:
            with self.subTest(code=code[:200]), contextlib.redirect_stdout(io.StringIO()) as printed:
                exec(compile(code, str(PAGE), 'exec'), {})
            self.assertEqual(printed.getvalue(), shown)

    def test_every_field_and_interval_is_described(self):
        for name in (*BASELINE, *(field for field, *_ in TASKS.values()), *FACTORS, *ma.SEVERITIES, *VERDICTS.values(),
                     *ma.AUDIT_CHECKS, 'safety_task_due', 'maintenance_due', 'maintenance_due_soon', 'up_to_date',
                     'not_recorded', 'invalid_argument', 'unknown_field', 'missing_field', 'too_large'):
            self.assertIn(f'`{name}`', self.TEXT)
        for task, (_, base, safety, scaled) in TASKS.items():
            cells = ' | '.join(f'{base * factor if scaled else base:g}' for factor in FACTORS.values())
            self.assertIn(f"| `{task}` | {'Yes' if safety else 'No'} | {cells} |", self.TEXT)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count('maintenance_advisor.py'), 1)


HEALTHY, WORN = drift(), drift(spl_db=80, thd_pct=3)
FRESH, NO_GFCI = days(), days(gfci_test=31)


def audited(kind, payload):
    """What the audit takes for this payload."""
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


def forged(made, **changes):
    return {**made, 'result': {**made['result'], **changes}}


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'drift': (ma.assess_acoustic_drift, HEALTHY), 'schedule': (ma.plan_maintenance_schedule, FRESH),
             'audit': (ma.audit_maintenance_plan, plan(0))}
    AUDITED = {'drift': 'acoustic_drift', 'schedule': 'maintenance_schedule'}   # action: the kind of its result
    FAILING = (('drift', WORN), ('schedule', NO_GFCI), ('schedule', {'environment_class': 'conditioned'}))
    UNSAFE = (*FAILING, ('audit', plan(0)['result']), ('audit', forged(plan(0), verdict='monitor')))
    REFUSED = (*((action, value, 'invalid_argument') for action in AUDITED for value in ([], None, '"x"', 1)),
               ('drift', {}, 'missing_field'), ('schedule', {}, 'missing_field'),
               ('drift', {'baseline': BASELINE}, 'missing_field'),
               ('drift', {'baseline': {'spl_db': 85}, 'current': {'thd_pct': 1}}, 'missing_field'),
               ('drift', drift(gain_db=1), 'unknown_field'), ('schedule', {**FRESH, 'x': 1}, 'unknown_field'),
               ('drift', drift(spl_db=NAN), 'invalid_argument'), ('drift', drift(thd_pct=101), 'invalid_argument'),
               ('schedule', days(gfci_test=True), 'invalid_argument'),
               ('schedule', days(gfci_test=-1), 'invalid_argument'), ('schedule', days('attic'), 'invalid_argument'))
    TEXTS = (('drift', HEALTHY, 0, ('Reference level: 85 to 85 dB, +0: ok', 'Verdict: healthy', 'Status: PASS')),
             ('drift', pair('thd_pct', 0.4, 1), 0, ('Distortion: 0.4 to 1 %, +0.6: warn', 'Noise floor: not compared',
                                                    'Verdict: monitor', 'Status: WARN')),
             ('drift', WORN, 1, ('85 to 80 dB, -5: action required', 'Likely causes:', '  1. (power off) Turn the whole',
                                 'Violation:', 'Verdict: inspect now', 'Status: FAIL')),
             ('schedule', FRESH, 0, ('Environment: conditioned', 'gfci test (safety): up to date, 0 days ago, every 30 days',
                                     'Verdict: up to date')),
             ('schedule', {'environment_class': 'unconditioned_mild'}, 1,
              ('Environment: unconditioned mild', 'due now, no record', 'Verdict: safety task due', 'Status: FAIL')),
             ('audit', plan(0), 0, ('figures', 'Verdict from the inputs: healthy', 'Status: PASS')),
             ('audit', {}, 1, ('Verdict from the inputs: not known', 'Violation:', 'Status: FAIL')))

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

    def file(self, value):
        path = self.directory / f'input-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. No file is written or changed."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'maintenance', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process_that_writes_nothing(self):
        work = self.directory / 'work'
        work.mkdir()
        action, (_, value) = next(iter(self.CALLS.items()))
        for argv, expected in (((action, '-'), 0), (('audit', self.file({})), 1), ((action,), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'maintenance',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'], expected == 0)
            self.assertEqual(list(work.iterdir()), [])

    def test_json_is_the_report_of_the_module(self):
        for action, (function, value) in self.CALLS.items():
            expected, path, data = json.loads(json.dumps(function(value))), self.file(value), json.dumps(value).encode()
            for argv, stdin in (((path,), b''), (('--input', path), b''), (('-',), data), (('--input', '-'), data)):
                with self.subTest(action=action, argv=argv):
                    self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_help(self):
        for argv in ((), *((action,) for action in self.CALLS)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn(' '.join(('usage: garage-audio maintenance', *argv)), out)
        self.assertIn('Read-only: writes nothing', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        broken = [(self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                  (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file'),
                  (self.file(' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)), 'invalid_file')]
        for action in self.CALLS:
            for path, code in broken:
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
            out, err = self.run_one(action, self.directory / 'gone.json', status=1)
            self.assertEqual(out, '')
            self.assertIn('[file_unreadable]', err)

    def test_usage_errors_are_status_2(self):
        for action, (_, value) in self.CALLS.items():
            path = self.file(value)
            for argv in ((), (path, '--input', path)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
                out, err = self.run_one(action, *argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('[missing_parameter]', err)
            for argv in ((action, path, path), (action, path, '--in', 'x'), (action, path, '--apply')):
                out, err = self.run_one(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('usage:', err)
        for argv in ((), ('apply',)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_an_unsafe_result_is_status_1(self):
        for action, value in self.UNSAFE:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one(action, self.file(value), status=1)
                self.assertIs(report['ok'], False)
                self.assertNotIn('error', report)
        for value in ([], {}, None, '"x"', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_what_is_printed_can_be_audited(self):
        for action, kind in self.AUDITED.items():
            value = self.CALLS[action][1]
            made = audited(kind, value)
            self.assertEqual(self.json_one(action, self.file(value)), json.loads(json.dumps(make(kind, value))))
            self.assertIs(self.json_one('audit', '-', stdin=json.dumps(made).encode())['ok'], True)
            self.assertEqual(self.json_one('audit', self.file({'plan': made})), self.json_one('audit', self.file(made)))
            for changes in ({'applied': True}, {'live_sound_changed': True}, {'status': 'fine'}):
                with self.subTest(action=action, changes=changes):
                    self.json_one('audit', self.file(forged(made, **changes)), status=1)

    def test_an_honest_audit_of_a_failure_is_status_0(self):
        for action, value in self.FAILING:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one('audit', self.file(audited(self.AUDITED[action], value)))
                self.assertEqual((report['ok'], report['status']), (True, 'warn'))
                self.assertIn(report['recomputed_verdict'], ('inspect_now', 'safety_task_due'))

    def test_null_is_not_given(self):
        action, value = ('drift', {'baseline': {**BASELINE, 'thd_pct': None}, 'current': BASELINE})
        self.assertEqual(self.json_one(action, self.file(value)), json.loads(json.dumps(self.CALLS[action][0](value))))

    def test_a_field_name_cannot_control_the_terminal(self):
        for action in self.AUDITED:
            for text in self.run_one(action, self.file({'\x1b[2J': 1}), status=2):
                self.assertNotIn('\x1b', text)

    def test_refused_values_are_status_2(self):
        for action, value, code in self.REFUSED:
            with self.subTest(action=action, value=str(value)[:200]):
                self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], code)
                out, err = self.run_one(action, self.file(value), status=2)
                self.assertEqual(out, '')
                self.assertIn(f'[{code}]', err)

    def test_text(self):
        for action, value, status, parts in self.TEXTS:
            with self.subTest(action=action, value=str(value)[:200]):
                out, err = self.run_one(action, self.file(value), status=status)
                self.assertEqual(err, '')
                for part in (*parts, ma.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, DAYS = {'type': 'object'}, bounded(0, 36_500)
RULES = {   # operation: (required, optional), each with its schema
    'maintenance.evaluate_drift': ({'baseline': OBJECT, 'current': OBJECT}, {}),
    'maintenance.plan_schedule': ({}, {**dict.fromkeys((field for field, *_ in TASKS.values()), DAYS),
                                       'environment_class': choice(*FACTORS)}),
    'maintenance.audit_plan': ({'plan': OBJECT}, {})}
CHOICES = {'maintenance.plan_schedule': {(name,) for name in RULES['maintenance.plan_schedule'][1]}}    # one is needed


def not_valid(rule):
    """Values that a schema like ``rule`` refuses."""
    if 'enum' in rule:
        return None, True, {}, [], '', 'x', 0, 1.5
    if rule['type'] in ('number', 'integer'):
        low, high = (rule.get(name, rule.get(other)) for name, other in (('minimum', 'exclusiveMinimum'),
                                                                         ('maximum', 'exclusiveMaximum')))
        return (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, low - 1, high + 1,
                *(rule[name] for name in ('exclusiveMinimum', 'exclusiveMaximum') if name in rule),
                *((1.5,) if rule['type'] == 'integer' else ()))
    return None, 'x', 1, True, [], [{}]


class Harness(unittest.TestCase):
    ARGUMENTS = {'maintenance.evaluate_drift': HEALTHY, 'maintenance.plan_schedule': FRESH,
                 'maintenance.audit_plan': {'plan': plan(0)}}
    FUNCTIONS = {'maintenance.evaluate_drift': 'assess_acoustic_drift',
                 'maintenance.plan_schedule': 'plan_maintenance_schedule',
                 'maintenance.audit_plan': 'audit_maintenance_plan'}
    CASES = (('maintenance.evaluate_drift', drift(spl_db=83), True), ('maintenance.evaluate_drift', WORN, False),
             ('maintenance.evaluate_drift', pair('thd_pct', 0.4, 0.3), True),
             ('maintenance.plan_schedule', days('unconditioned_dusty_humid', amp_dust_clean=100), True),
             ('maintenance.plan_schedule', NO_GFCI, False),
             *(('maintenance.plan_schedule', {field: 0}, False) for field, *_ in TASKS.values()),  # others: no record
             ('maintenance.plan_schedule', {'environment_class': 'conditioned'}, False),
             *(('maintenance.audit_plan', {'plan': plan(index)}, True) for index in range(len(PAYLOADS))),  # all genuine
             ('maintenance.audit_plan', {'plan': {}}, False))
    REFUSED = (*(('maintenance.evaluate_drift', args) for args in (
        {'baseline': {}, 'current': {}}, {'baseline': {'spl_db': 85}, 'current': {'thd_pct': 1}}, drift(x=1),
        drift(spl_db=NAN), drift(spl_db=True), drift(spl_db='85'), drift(spl_db=161), drift(noise_floor_dbfs=1),
        {'baseline': {'spl_db': None}, 'current': {'spl_db': 85}})),)
    BAD_PLANS = (plan(0)['result'], {'plan': plan(0)}, {**plan(0), 'inputs': {}}, {**plan(0), 'inputs': WORN},
                 {**plan(0), 'unknown': 1}, {'inputs': HEALTHY}, {**plan(0), 'result': None},
                 *(forged(plan(0), **change) for change in (
                     {'applied': True}, {'live_sound_changed': True}, {'severity': 'warn'}, {'unknown': 1}, {'kind': 'x'},
                     {'schema_version': NAN})), forged(plan(6), ok=True, status='pass', severity='ok'))
    NAMED = (*BASELINE, *TASKS, *FACTORS, *ma.SEVERITIES, *VERDICTS.values(), 'safety_task_due', 'maintenance_due',
             'maintenance_due_soon', 'up_to_date', 'inputs', 'result', 'pass', 'warn', 'fail')

    @staticmethod
    def direct(operation, args):
        return getattr(ma, Harness.FUNCTIONS[operation])(args['plan'] if operation == 'maintenance.audit_plan' else args)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.stored = self.files()

    def files(self):
        return sorted((str(path.relative_to(self.root)), path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))

    def run_op(self, operation, **args):
        """The result, without an application; nothing is stored, and the arguments stay as they are."""
        before = repr(args)
        result = self.store.execute(operation, args, None)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(repr(args), before)
        self.assertEqual(self.files(), self.stored)
        return result

    def invalid(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def failure(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.files(), self.stored)

    def unsafe(self, operation, report):
        """A result of the module that is not safe is never returned."""
        with self.subTest(operation=operation), \
                mock.patch.object(ma, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('maintenance')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(maintenance\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
        for name, (required, optional) in RULES.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), set(required))
                self.assertEqual(schema['properties'], {**required, **optional})
                self.assertEqual({tuple(item['required']) for item in schema.get('anyOf', ())}, CHOICES.get(name, set()))
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, others, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (optional, others)):
                    for argument, rule in arguments.items():
                        self.assertIn(f'`{argument}`', cell)
                        if 'minimum' in rule:
                            self.assertRegex(cell, rf"`{argument}` \({rule['minimum']:.10g} to {rule['maximum']:.10g}[,)]")
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_names_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Maintenance operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio maintenance ', section)

    def test_results_are_those_of_the_module(self):
        for operation, args, passed in self.CASES:
            with self.subTest(operation=operation, args=str(args)[:200]):
                result = self.run_op(operation, **args)
                self.assertEqual(result, self.direct(operation, args))
                self.assertIs(result['ok'], passed)

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            required, optional = RULES[name]
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in required:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            if name in CHOICES:
                needed = {field for names in CHOICES[name] for field in names}
                self.invalid(name, **{key: value for key, value in args.items() if key not in needed})
            for field, rule in {**required, **optional}.items():
                for value in not_valid(rule):
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, args in self.ARGUMENTS.items():
            honest = self.run_op(operation, **args)
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, {**honest, flag: value})
                self.unsafe(operation, {key: value for key, value in honest.items() if key != flag})

    def test_refused_values(self):
        for operation, args in self.REFUSED:
            self.failure(operation, **args)

    def test_bad_plans_are_results(self):
        for made in ({}, {'x': 1}, *self.BAD_PLANS):
            with self.subTest(str(made)[:200]):
                result = self.run_op('maintenance.audit_plan', plan=made)
                self.assertIs(result['ok'], False)
                self.assertTrue(result['violations'])


if __name__ == '__main__':
    unittest.main()
