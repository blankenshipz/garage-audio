"""The rack thermal advisor: heat, airflow, cabinet physics, fail-closed validation, the audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/rack_thermal_advisor.py.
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
from garage_audio import rack_thermal_advisor as rt
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

PAGE = ROOT / 'docs/rack-thermal-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {1: 2})

# Typed in here on their own.
DEVICE_FIELDS = ('kind', 'name', 'count', 'sub_class', 'rated_output_w', 'load_w', 'idle_w', 'duty_cycle',
                 'efficiency', 'heat_w')
DIMENSIONS = ('cabinet_width_mm', 'cabinet_height_mm', 'cabinet_depth_mm')
PLACE_FIELDS = ('ambient_c', 'ambient_f', *DIMENSIONS, 'cabinet_volume_l', 'cabinet_surface_m2', 'cabinet_material')
PLAN_FIELDS = ('total_heat_w', 'devices', *PLACE_FIELDS, 'target_max_internal_c', 'dust_filter_class',
               'intake_exhaust_layout', 'vent_area_cm2', 'fan_cfm', 'fan_count', 'fan_dba_at_1m')
KINDS = ('amp_class_ab', 'amp_class_d', 'sub_plate_amp', 'dsp_dac', 'sbc_host', 'power_supply', 'custom')
FILTERS = {'none': 1.0, 'coarse_mesh': 0.9, 'merv8': 0.75, 'merv11': 0.6, 'hepa': 0.35}
SURFACE_H = {'steel_sheet': 5.0, 'wood': 4.0, 'plastic': 3.0}
LAYOUTS = ('sealed', 'passive_vents', 'active_exhaust', 'push_pull')
METHODS = ('measured', 'amplifier_model', 'supply_loss_model', 'load_model')
LOAD_FLAGS = ('ambient_too_hot', 'passive_insufficient', 'high_heat_density')
PLAN_FAILURES = ('ambient_exceeds_target', 'insufficient_airflow', 'sealed_enclosure_overheat', 'thermal_shutdown_risk')
PLAN_WARNINGS = ('filter_choke_risk', 'fan_noise_high')
FLAGS = (*LOAD_FLAGS, *PLAN_FAILURES, *PLAN_WARNINGS)
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}
RANK = ('pass', 'warn', 'fail')

BOX = {'cabinet_width_mm': 600, 'cabinet_height_mm': 900, 'cabinet_depth_mm': 450}
BOX_M2 = 2 * (0.6 * 0.9 + 0.6 * 0.45 + 0.9 * 0.45)
AMP = {'kind': 'amp_class_d', 'rated_output_w': 200}
LOAD = {'devices': [AMP], **BOX}
FAN = {'total_heat_w': 100, 'ambient_c': 30, 'intake_exhaust_layout': 'active_exhaust', 'fan_cfm': 50}
VENTS = {'total_heat_w': 60, 'ambient_c': 30, 'intake_exhaust_layout': 'passive_vents', 'vent_area_cm2': 200, **BOX}
SEALED = {'total_heat_w': 60, 'ambient_c': 30, 'intake_exhaust_layout': 'sealed', **BOX}


def load(*devices, **changes):
    return rt.evaluate_rack_heat_load({'devices': list(devices) or [AMP], **changes})


def heat(kind, **fields):
    """The heat of one entry."""
    return load({'kind': kind, **fields})['devices'][0]['heat_w']


def fan(**changes):
    return rt.plan_cabinet_ventilation({**FAN, **changes})


def vents(**changes):
    return rt.plan_cabinet_ventilation({**VENTS, **changes})


def sealed(**changes):
    return rt.plan_cabinet_ventilation({**SEALED, **changes})


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def floats(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from floats(item)
    elif isinstance(value, float):
        yield value


PAYLOADS = (
    ('rack_heat_load', LOAD),
    ('rack_heat_load', {'devices': [
        {'kind': 'amp_class_ab', 'name': 'Mains', 'count': 2, 'rated_output_w': 400, 'duty_cycle': 0.33},
        {'kind': 'sub_plate_amp', 'sub_class': 'class_ab', 'rated_output_w': 300},
        {'kind': 'power_supply', 'load_w': 60}, {'kind': 'custom', 'heat_w': 12.5}],
        'ambient_f': 104, 'cabinet_volume_l': 90, 'cabinet_material': 'wood'}),
    ('rack_heat_load', {'devices': [{'kind': 'sbc_host', 'load_w': 0}], 'ambient_c': 0}),
    ('rack_heat_load', {'devices': [AMP], 'ambient_c': 50}),
    ('cabinet_ventilation', {**FAN, 'dust_filter_class': 'merv8', 'fan_count': 2, 'fan_dba_at_1m': 25}),
    ('cabinet_ventilation', {**FAN, 'intake_exhaust_layout': 'push_pull', 'fan_cfm': 9, 'fan_count': 2,
                             'fan_dba_at_1m': 38, 'dust_filter_class': 'hepa', 'vent_area_cm2': 5}),
    ('cabinet_ventilation', VENTS),
    ('cabinet_ventilation', {**SEALED, 'total_heat_w': 400, 'ambient_c': 40}),
    ('cabinet_ventilation', {'devices': [AMP, {'kind': 'dsp_dac', 'load_w': 20}], 'ambient_f': 113}),
    ('cabinet_ventilation', {'total_heat_w': 0, 'ambient_c': -20, 'intake_exhaust_layout': 'sealed', **BOX}),
)


def make(kind, payload):
    return (rt.evaluate_rack_heat_load if kind == 'rack_heat_load' else rt.plan_cabinet_ventilation)(payload)


def plan(index):
    kind, payload = PAYLOADS[index]
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


class ReportTests(unittest.TestCase):
    def reports(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            yield kind, make(kind, payload)
            yield 'audit', rt.audit_rack_thermal_plan(plan(index))
        yield 'audit', rt.audit_rack_thermal_plan(None)

    def test_every_report_is_read_only_plain_json(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind):
                self.assertEqual((report['kind'], report['schema_version']), (kind, 1))
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_no_figure_is_a_negative_zero(self):
        zeros = [load({'kind': 'custom', 'load_w': -0.0, 'duty_cycle': -0.0}, ambient_c=-0.0),
                 load({'kind': 'custom', 'heat_w': -0.0}, ambient_c=-1e-9), fan(total_heat_w=-0.0, ambient_c=-1e-9),
                 fan(ambient_f=32 - 1e-9, ambient_c=None), sealed(total_heat_w=-0.0, ambient_c=45)]
        for report in (*(report for _, report in self.reports()), *zeros):
            for number in floats(report):
                self.assertFalse(number == 0 and math.copysign(1, number) < 0)
            self.assertIsNone(re.search(r'[:\[] ?-0(\.0+)?[,}\]]', json.dumps(report)))

    def test_every_report_is_consistent(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind, status=report['status']):
                self.assertIs(report['ok'], report['status'] != 'fail')
                self.assertEqual(report['status'], 'fail' if report['violations'] else
                                 'warn' if report['warnings'] else 'pass')
                if kind != 'audit':
                    self.assertEqual(report['status'], STATUS[report['severity']])
                    self.assertEqual(report['verdict'], VERDICTS[report['severity']])
                    statuses = [item['status'] for item in report['checks'] if item['status'] != 'skipped']
                    self.assertEqual(max(statuses, key=RANK.index), report['status'])
                    self.assertTrue(set(report['flags']) <= set(FLAGS))
                    self.assertEqual(len(report['recommendations']), len(set(report['recommendations'])))
                    self.assertTrue(report['recommendations'])

    def test_the_payload_stays_as_it_was_and_the_result_is_repeatable(self):
        for kind, payload in PAYLOADS:
            before = copy.deepcopy(payload)
            report = make(kind, payload)
            self.assertEqual(payload, before)
            self.assertEqual(make(kind, payload), report)
            self.assertEqual(make(kind, report['inputs']), report)     # the normalised inputs give the same


class HeatLoadTests(unittest.TestCase):
    def test_the_amplifier_model(self):
        # Class AB at 1/8 of the rated power: pi / 4 * sqrt(1 / 8) = 0.27768..., rounded down.
        for kind, idle, efficiency in (('amp_class_ab', 15, 0.27768), ('amp_class_d', 8, 0.85), ('sub_plate_amp', 10, 0.85)):
            for rated in (50, 400, 2000):
                with self.subTest(kind=kind, rated=rated):
                    entry = load({'kind': kind, 'rated_output_w': rated})['devices'][0]
                    output = rated / 8
                    drawn = output / efficiency
                    self.assertAlmostEqual(entry['heat_w'], idle + drawn - output, places=5)
                    self.assertAlmostEqual(entry['output_w_avg'], output, places=6)
                    self.assertEqual((entry['method'], entry['duty_cycle'], entry['efficiency']),
                                     ('amplifier_model', 0.125, efficiency))

    def test_class_ab_is_clearly_warmer_than_class_d(self):
        for rated in (100, 400, 1000):
            for duty in (0.125, 0.33, 1):
                with self.subTest(rated=rated, duty=duty):
                    warm = heat('amp_class_ab', rated_output_w=rated, duty_cycle=duty)
                    self.assertGreater(warm, 1.8 * heat('amp_class_d', rated_output_w=rated, duty_cycle=duty))
        # Without the idle power, near full output: (1 / 0.55 - 1) / (1 / 0.85 - 1) = 4.64
        ratio = (heat('amp_class_ab', rated_output_w=500, idle_w=0, duty_cycle=1)
                 / heat('amp_class_d', rated_output_w=500, idle_w=0, duty_cycle=1))
        self.assertAlmostEqual(ratio, (0.45 / 0.55) / (0.15 / 0.85), places=5)
        # At music levels class AB is far less efficient: (1 / 0.27768 - 1) / (1 / 0.85 - 1) = 14.7
        ratio = (heat('amp_class_ab', rated_output_w=500, idle_w=0) / heat('amp_class_d', rated_output_w=500, idle_w=0))
        self.assertAlmostEqual(ratio, (1 / 0.27768 - 1) / (0.15 / 0.85), places=4)

    def test_the_default_efficiency_of_class_ab_falls_with_the_output(self):
        """Regression: a fixed 0.55 stated about a third of the heat of a class AB amplifier at 1/8 of its power."""
        def used(**fields):
            return load({'kind': 'amp_class_ab', 'rated_output_w': 400, **fields})['devices'][0]['efficiency']
        for duty in (0.01, 0.05, 1 / 8, 0.2, 1 / 3, 0.45):
            with self.subTest(duty=duty):
                limit = math.pi / 4 * math.sqrt(duty)
                self.assertLessEqual(used(duty_cycle=duty), limit)                 # never above an ideal class B stage
                self.assertAlmostEqual(used(duty_cycle=duty), limit, delta=1e-6)
        self.assertEqual(used(), 0.27768)
        self.assertTrue(0.25 <= used() <= 0.30)
        self.assertAlmostEqual(used(duty_cycle=1 / 3), 0.45345, places=5)
        for duty in (0.5, 0.75, 1):                                               # and never above 0.55
            self.assertEqual(used(duty_cycle=duty), 0.55)
        self.assertEqual(used(efficiency=0.55), 0.55)                              # a stated value is taken as it is
        self.assertEqual(used(duty_cycle=0), 0.01)                                 # no output, so no losses to scale
        self.assertEqual(heat('amp_class_ab', rated_output_w=400, duty_cycle=0), 15)
        self.assertEqual(load({'kind': 'sub_plate_amp', 'sub_class': 'class_ab', 'rated_output_w': 300})
                         ['devices'][0]['efficiency'], 0.27768)
        for kind in ('amp_class_d', 'sub_plate_amp'):                              # class D stays as it was
            for duty in (0.01, 1 / 8, 1):
                self.assertEqual(load({'kind': kind, 'rated_output_w': 400, 'duty_cycle': duty})['devices'][0]
                                 ['efficiency'], 0.85)
        # 2 x 200 W: 15 + 50 * (1 / 0.27768 - 1) = 145 W, not the 56 W of a fixed 0.55.
        warm = heat('amp_class_ab', rated_output_w=400)
        self.assertAlmostEqual(warm, 15 + 50 * (1 / 0.27768 - 1), places=5)
        self.assertGreater(warm, 2.5 * (15 + 50 * (1 / 0.55 - 1)))
        self.assertAlmostEqual(warm, heat('amp_class_ab', rated_output_w=400, efficiency=0.27768), places=6)

    def test_a_fan_that_is_too_small_for_class_ab_is_not_passed_by_the_default(self):
        """Regression: with the fixed 0.55 this plan was ``ok`` at 34.8 C; the amplifier really brings it over 50 C."""
        plan = {'devices': [{'kind': 'amp_class_ab', 'rated_output_w': 400}], 'intake_exhaust_layout': 'active_exhaust',
                'fan_cfm': 10}
        report = rt.plan_cabinet_ventilation(plan)
        self.assertEqual((report['ok'], report['severity'], report['verdict']),
                         (False, 'action_required', 'do_not_use_as_is'))
        self.assertEqual(report['flags'], ['insufficient_airflow', 'thermal_shutdown_risk'])
        self.assertGreater(report['total_heat_w'], 140)
        self.assertGreater(report['required_cfm'], 10)
        self.assertGreater(report['internal_c'], 50)
        stated = rt.plan_cabinet_ventilation({**plan, 'devices': [{**plan['devices'][0], 'efficiency': 0.27768}]})
        self.assertEqual((stated['flags'], stated['internal_c']), (report['flags'], report['internal_c']))
        # The audit works the default out again: a result with the heat of the old default is refused.
        forged = copy.deepcopy(report)
        forged.update(total_heat_w=55.909091, required_cfm=4.92, internal_c=34.84, thermal_headroom_c=10.16, ok=True,
                      status='pass', severity='ok', verdict='suitable', flags=[], violations=[])
        audit = rt.audit_rack_thermal_plan({'inputs': plan, 'result': forged})
        self.assertFalse(audit['ok'])
        self.assertEqual(audit['recomputed_severity'], 'action_required')
        self.assertTrue(rt.audit_rack_thermal_plan({'inputs': plan, 'result': report})['ok'])

    def test_the_class_of_a_plate_amplifier(self):
        default, warm = (heat('sub_plate_amp', rated_output_w=300, **extra) for extra in ({}, {'sub_class': 'class_ab'}))
        self.assertEqual(default, heat('sub_plate_amp', rated_output_w=300, sub_class='class_d'))
        self.assertAlmostEqual(warm, 10 + 37.5 * (1 / 0.27768 - 1), places=5)
        self.assertGreater(warm, 2 * default)

    def test_the_duty_cycle(self):
        idle, eighth, third, full = (heat('amp_class_ab', rated_output_w=400, duty_cycle=duty, efficiency=0.55)
                                     for duty in (0, 1 / 8, 1 / 3, 1))
        self.assertEqual(idle, 15)
        self.assertEqual(heat('amp_class_ab', rated_output_w=400, duty_cycle=0), 15)
        self.assertAlmostEqual((full - idle) / (eighth - idle), 8, places=5)
        self.assertAlmostEqual((full - idle) / (third - idle), 3, places=5)

    def test_the_idle_power(self):
        for kind in ('amp_class_ab', 'amp_class_d', 'sub_plate_amp'):
            cold = heat(kind, rated_output_w=200, idle_w=0)
            self.assertAlmostEqual(heat(kind, rated_output_w=200, idle_w=42) - cold, 42, places=5)
        self.assertEqual(heat('sbc_host', idle_w=4), 4)
        self.assertEqual(heat('sbc_host', idle_w=4, load_w=12, duty_cycle=0.25), 6)
        self.assertEqual(heat('sbc_host', idle_w=4, load_w=12, duty_cycle=0), 4)

    def test_everything_else_turns_all_it_draws_into_heat(self):
        for kind in ('dsp_dac', 'sbc_host', 'custom'):
            entry = load({'kind': kind, 'load_w': 20})['devices'][0]
            self.assertEqual((entry['heat_w'], entry['method'], entry['output_w_avg'], entry['efficiency']),
                             (20, 'load_model', None, None))

    def test_a_power_supply_gives_off_its_losses_only(self):
        entry = load({'kind': 'power_supply', 'load_w': 85, 'idle_w': 2})['devices'][0]
        self.assertAlmostEqual(entry['heat_w'], 2 + 100 - 85, places=5)
        self.assertEqual((entry['method'], entry['output_w_avg']), ('supply_loss_model', 85))
        self.assertAlmostEqual(heat('power_supply', load_w=90, efficiency=0.9, duty_cycle=0.5), 5, places=5)

    def test_count_multiplies_heat_and_output(self):
        for device in (AMP, {'kind': 'sbc_host', 'load_w': 8}, {'kind': 'custom', 'heat_w': 30},
                       {'kind': 'power_supply', 'load_w': 60}):
            with self.subTest(kind=device['kind']):
                one, four = (load({**device, 'count': count})['devices'][0] for count in (1, 4))
                self.assertAlmostEqual(four['heat_w'], 4 * one['heat_w'], places=5)
                self.assertEqual(four['count'], 4)
                if one['output_w_avg'] is not None:
                    self.assertAlmostEqual(four['output_w_avg'], 4 * one['output_w_avg'], places=5)

    def test_measured_heat_replaces_the_model(self):
        for kind in KINDS:
            entry = load({'kind': kind, 'heat_w': 33.5, 'count': 2})['devices'][0]
            self.assertEqual((entry['heat_w'], entry['method'], entry['duty_cycle'], entry['efficiency']),
                             (67, 'measured', None, None))
        self.assertEqual(heat('amp_class_ab', heat_w=33.5, rated_output_w=1000, duty_cycle=1), 33.5)

    def test_totals_by_kind(self):
        report = load({'kind': 'custom', 'heat_w': 10}, {'kind': 'dsp_dac', 'load_w': 20, 'name': 'UMC1820'},
                      {'kind': 'custom', 'heat_w': 5, 'count': 3})
        self.assertEqual(report['total_heat_w'], 45)
        self.assertEqual(report['heat_by_kind_w'], {'dsp_dac': 20, 'custom': 25})
        self.assertEqual([device['name'] for device in report['devices']], [None, 'UMC1820', None])

    def test_the_efficiency_of_class_ab_at_music_levels_is_questioned(self):
        def questioned(**fields):
            return any('understated' in text for text in load({'rated_output_w': 200, **fields})['recommendations'])
        self.assertTrue(questioned(kind='amp_class_ab', efficiency=0.55))
        self.assertTrue(questioned(kind='sub_plate_amp', sub_class='class_ab', efficiency=0.55))
        self.assertTrue(questioned(kind='amp_class_ab', efficiency=0.28))
        self.assertTrue(questioned(kind='amp_class_ab', duty_cycle=1 / 3, efficiency=0.5))
        for duty in (0.01, 1 / 8, 1 / 3, 0.5, 1):       # the default is never above the limit, so it is not questioned
            self.assertFalse(questioned(kind='amp_class_ab', duty_cycle=duty))
            self.assertFalse(questioned(kind='sub_plate_amp', sub_class='class_ab', duty_cycle=duty))
        self.assertFalse(questioned(kind='amp_class_ab', efficiency=math.pi / 4 * math.sqrt(1 / 8) - 0.001))
        self.assertFalse(questioned(kind='amp_class_ab', heat_w=80))
        self.assertFalse(questioned(kind='amp_class_d'))
        self.assertFalse(questioned(kind='sub_plate_amp'))

    def test_the_passive_capacity(self):
        for material, h in SURFACE_H.items():
            with self.subTest(material=material):
                report = load(ambient_c=35, cabinet_material=material, **BOX)
                self.assertAlmostEqual(report['passive_capacity_w'], BOX_M2 * h * 10, places=5)
                self.assertEqual((report['passive_sufficient'], report['cooling_needed']), (True, 'passive'))
        report = load({'kind': 'custom', 'heat_w': 122}, ambient_c=35, **BOX)      # 121.5 W are lost
        self.assertEqual((report['flags'], report['ok'], report['cooling_needed'], report['passive_sufficient']),
                         (['passive_insufficient'], False, 'active', False))

    def test_without_a_cabinet_the_cooling_is_unknown(self):
        report = load()
        self.assertEqual((report['verdict'], report['cooling_needed'], report['flags']), ('improve', 'unknown', []))
        for name in ('passive_capacity_w', 'passive_sufficient', 'heat_density_w_per_l', 'cabinet_volume_l',
                     'cabinet_surface_m2'):
            self.assertIsNone(report[name], name)

    def test_a_room_that_is_too_hot(self):
        for ambient, flags in ((44.9, []), (45, ['passive_insufficient']), (49.9, ['passive_insufficient']),
                               (50, ['ambient_too_hot', 'passive_insufficient']),
                               (60, ['ambient_too_hot', 'passive_insufficient'])):
            with self.subTest(ambient=ambient):
                report = load({'kind': 'custom', 'heat_w': 1}, ambient_c=ambient, **BOX)
                self.assertEqual((report['flags'], report['ok']), (flags, not flags))
                self.assertIs(report['passive_capacity_w'] is None, ambient >= 45)

    def test_heat_density_is_only_a_warning(self):
        for watts, dense in ((100, False), (101, True)):
            report = load({'kind': 'custom', 'heat_w': watts}, cabinet_volume_l=100, ambient_c=0)
            self.assertAlmostEqual(report['heat_density_w_per_l'], watts / 100, places=6)
            self.assertEqual((report['flags'], report['ok'], report['severity']),
                             (['high_heat_density'] if dense else [], True, 'warn' if dense else 'ok'))


class AirflowTests(unittest.TestCase):
    CASES = ((100, 25, 45), (143.57, 38, 45), (55, 30, 40), (1000, 40, 50), (0.5, -10, 25))

    def test_required_airflow(self):
        for watts, ambient, target in self.CASES:
            with self.subTest(watts=watts):
                report = fan(total_heat_w=watts, ambient_c=ambient, target_max_internal_c=target)
                cfm = 1.76 * watts / (target - ambient)
                self.assertAlmostEqual(report['required_cfm'], cfm, places=5)
                self.assertAlmostEqual(report['required_m3_per_hr'], cfm * 1.699, places=5)
                self.assertAlmostEqual(report['delta_t_c'], target - ambient, places=6)

    def test_the_fahrenheit_rule_gives_the_same(self):
        for watts, ambient, target in self.CASES:
            metric = fan(total_heat_w=watts, ambient_c=ambient, target_max_internal_c=target)['required_cfm']
            self.assertAlmostEqual(metric / (3.16 * watts / ((target - ambient) * 9 / 5)), 1, delta=0.005)

    def test_the_constant_agrees_with_the_properties_of_air(self):
        cubic_metres_per_s = 0.3048 ** 3 / 60
        self.assertAlmostEqual(1 / (1.2 * 1005 * cubic_metres_per_s), 1.76, delta=0.01)
        self.assertAlmostEqual(cubic_metres_per_s * 3600, 1.699, places=3)

    def test_the_rise_with_fans(self):
        for layout in ('active_exhaust', 'push_pull'):
            for name, factor in FILTERS.items():
                with self.subTest(layout=layout, filter=name):
                    report = fan(intake_exhaust_layout=layout, dust_filter_class=name, fan_count=2, **BOX)
                    effective = 2 * 50 * factor
                    self.assertAlmostEqual(report['effective_cfm'], effective, places=5)
                    self.assertAlmostEqual(report['internal_c'] - 30, 1.76 * 100 / effective, places=5)
                    self.assertAlmostEqual(report['thermal_headroom_c'], 45 - report['internal_c'], places=5)
                    self.assertTrue(report['ok'])

    def test_too_little_air(self):
        report = fan(fan_cfm=5)
        self.assertEqual(report['flags'], ['insufficient_airflow', 'thermal_shutdown_risk'])
        self.assertIs(report['ok'], False)
        self.assertAlmostEqual(report['internal_c'], 30 + 1.76 * 100 / 5, places=5)
        self.assertTrue(any('12 CFM' in text for text in report['recommendations']))     # 11.73

    def test_the_rating_that_is_asked_for_is_enough(self):
        for watts in (50, 100, 300, 1000):
            for name in FILTERS:
                with self.subTest(watts=watts, filter=name):
                    rating = fan(total_heat_w=watts, dust_filter_class=name)['required_free_air_cfm']
                    for share, enough in ((1.001, True), (0.999, False)):
                        report = fan(total_heat_w=watts, dust_filter_class=name, fan_cfm=rating * share)
                        self.assertIs(report['ok'], enough)
                        self.assertIs('insufficient_airflow' in report['flags'], not enough)

    def test_an_unknown_fan_is_a_warning(self):
        report = fan(fan_cfm=None)
        self.assertEqual((report['effective_cfm'], report['internal_c'], report['thermal_headroom_c']), (None,) * 3)
        self.assertEqual((report['verdict'], report['flags']), ('improve', []))

    def test_devices_give_the_same_as_their_total(self):
        devices = [{'kind': 'amp_class_ab', 'rated_output_w': 400}, {'kind': 'dsp_dac', 'load_w': 20}]
        total = load(*devices)['total_heat_w']
        by_devices = rt.plan_cabinet_ventilation({**without(FAN, 'total_heat_w'), 'devices': devices})
        by_total = fan(total_heat_w=total)
        for name in ('total_heat_w', 'required_cfm', 'internal_c', 'flags', 'verdict', 'checks'):
            self.assertEqual(by_devices[name], by_total[name], name)

    def test_inputs_the_layout_does_not_use(self):
        for report, name in ((fan(vent_area_cm2=50), 'vent_area_cm2'), (vents(fan_cfm=100), 'fan_cfm'),
                             (sealed(fan_cfm=100), 'fan_cfm'), (sealed(vent_area_cm2=100), 'vent_area_cm2')):
            self.assertEqual(check(report, 'unused_inputs')['status'], 'warn')
            self.assertIn(name, check(report, 'unused_inputs')['message'])
            self.assertTrue(report['ok'])
        self.assertEqual(vents(fan_cfm=1e5)['internal_c'], vents()['internal_c'])


class AmbientTests(unittest.TestCase):
    def test_a_summer_garage_of_40_degrees(self):
        report = fan(ambient_c=40)
        self.assertAlmostEqual(report['required_cfm'], 1.76 * 100 / 5, places=5)
        self.assertAlmostEqual(report['required_cfm'] / fan(ambient_c=25)['required_cfm'], 4, places=5)
        self.assertTrue(report['ok'])
        self.assertIs(fan(ambient_c=40, fan_cfm=30)['ok'], False)
        self.assertTrue(fan(ambient_c=30, fan_cfm=30)['ok'])

    def test_fahrenheit(self):
        for fahrenheit, celsius in ((104, 40), (32, 0), (-4, -20), (77, 25), (100.4, 38)):
            for metric, imperial in ((fan(ambient_c=celsius), fan(ambient_c=None, ambient_f=fahrenheit)),
                                     (load(ambient_c=celsius, **BOX), load(ambient_f=fahrenheit, **BOX))):
                with self.subTest(fahrenheit=fahrenheit, kind=metric['kind']):
                    self.assertAlmostEqual(metric['ambient_f'], fahrenheit, places=5)
                    self.assertAlmostEqual(imperial['ambient_c'], celsius, places=5)
                    for name in set(metric) - {'inputs'}:
                        self.assertEqual(metric[name], imperial[name], name)

    def test_the_default_ambient_and_target(self):
        report = fan(ambient_c=None)
        self.assertEqual((report['ambient_c'], report['target_max_internal_c'], report['delta_t_c']), (25, 45, 20))
        self.assertEqual(load()['ambient_c'], 25)

    def test_a_room_that_is_not_cooler_than_the_target(self):
        for ambient, target in ((45, 45), (46, 45), (60, 50), (30, 30), (50, 50)):
            for make_plan in (fan, vents, sealed):
                with self.subTest(ambient=ambient, target=target, layout=make_plan.__name__):
                    report = make_plan(ambient_c=ambient, target_max_internal_c=target)
                    self.assertIn('ambient_exceeds_target', report['flags'])
                    self.assertIs(report['ok'], False)
                    for name in ('required_cfm', 'required_m3_per_hr', 'required_free_air_cfm', 'surface_capacity_w'):
                        self.assertIsNone(report[name], name)
                    self.assertEqual(check(report, 'airflow')['status'], 'skipped')
        self.assertIs(fan(total_heat_w=0, ambient_c=45)['ok'], False)       # even without any heat


class FilterTests(unittest.TestCase):
    def test_the_derating_of_every_filter(self):
        for name, factor in FILTERS.items():
            with self.subTest(filter=name):
                report = fan(dust_filter_class=name)
                self.assertEqual(report['filter_derating'], factor)
                self.assertAlmostEqual(report['effective_cfm'], 50 * factor, places=5)
                self.assertAlmostEqual(report['required_cfm'], 1.76 * 100 / 15, places=5)    # the filter changes nothing
                self.assertAlmostEqual(report['required_free_air_cfm'], 1.76 * 100 / 15 / factor, places=5)

    def test_dense_filters_are_a_warning(self):
        for name in FILTERS:
            report = fan(dust_filter_class=name)
            dense = name in ('merv11', 'hepa')
            self.assertEqual((report['flags'], report['ok'], report['verdict']),
                             (['filter_choke_risk'] if dense else [], True, 'improve' if dense else 'suitable'))

    def test_a_filter_that_costs_the_airflow_that_was_enough(self):
        self.assertTrue(fan(fan_cfm=12)['ok'])                              # 11.73 CFM are needed
        for name in ('coarse_mesh', 'merv8'):
            report = fan(fan_cfm=12, dust_filter_class=name)
            self.assertEqual(report['flags'], ['insufficient_airflow', 'thermal_shutdown_risk', 'filter_choke_risk'])
            self.assertIs(report['ok'], False)
        self.assertNotIn('filter_choke_risk', fan(fan_cfm=5, dust_filter_class='merv8')['flags'])    # never enough

    def test_a_filter_also_slows_the_air_of_passive_vents(self):
        self.assertAlmostEqual(vents(dust_filter_class='merv8')['effective_cfm'], 0.75 * vents()['effective_cfm'], places=5)
        self.assertGreater(vents(dust_filter_class='merv8')['internal_c'], vents()['internal_c'])


class FanNoiseTests(unittest.TestCase):
    def test_equal_fans_add_up(self):
        for count in (1, 2, 3, 4, 10, 64):
            for level in (0, 22.5, 30):
                with self.subTest(count=count, level=level):
                    noise = fan(fan_count=count, fan_dba_at_1m=level)['fan_noise_dba']
                    self.assertAlmostEqual(noise, level + 10 * math.log10(count), places=5)
                    self.assertAlmostEqual(10 ** (noise / 10), count * 10 ** (level / 10), delta=1e-3 * count * 10 ** (level / 10))

    def test_loud_fans_are_only_a_warning(self):
        for level, count, loud in ((35, 1, False), (35.1, 1, True), (31.9, 2, False), (32, 2, True)):
            with self.subTest(level=level, count=count):
                report = fan(fan_dba_at_1m=level, fan_count=count)
                self.assertEqual((report['flags'], report['ok']), (['fan_noise_high'] if loud else [], True))
        report = fan()
        self.assertIsNone(report['fan_noise_dba'])
        self.assertEqual(check(report, 'fan_noise')['status'], 'skipped')


class CabinetTests(unittest.TestCase):
    def test_the_rise_of_a_sealed_cabinet(self):
        for material, h in SURFACE_H.items():
            for width, height, depth in ((600, 900, 450), (483, 1200, 600), (300, 200, 250)):
                with self.subTest(material=material, width=width):
                    report = sealed(total_heat_w=10, cabinet_material=material, cabinet_width_mm=width,
                                    cabinet_height_mm=height, cabinet_depth_mm=depth)
                    area = 2 * (width * height + width * depth + height * depth) / 1e6
                    self.assertAlmostEqual(report['cabinet_surface_m2'], area, places=6)
                    self.assertAlmostEqual(report['cabinet_volume_l'], width * height * depth / 1e6, places=5)
                    self.assertAlmostEqual(report['internal_c'] - 30, 10 / (area * h), places=5)
                    self.assertAlmostEqual(report['surface_capacity_w'], area * h * 15, places=5)
                    self.assertEqual(report['effective_cfm'], 0)

    def test_volume_and_surface(self):
        self.assertAlmostEqual(load(cabinet_volume_l=1000)['cabinet_surface_m2'], 6, places=6)       # a cube of 1 m
        self.assertAlmostEqual(load(cabinet_volume_l=125)['cabinet_surface_m2'], 1.5, places=6)
        for size in (BOX, {'cabinet_volume_l': 243}, {}):
            report = sealed(**{**dict.fromkeys(DIMENSIONS), **size}, cabinet_surface_m2=1.2)
            self.assertEqual(report['cabinet_surface_m2'], 1.2)
            self.assertAlmostEqual(report['internal_c'], 30 + 60 / (1.2 * 5), places=5)

    def test_a_sealed_cabinet_that_overheats(self):
        limit = BOX_M2 * 5 * 15
        report = sealed(total_heat_w=limit * 1.01)
        self.assertEqual(report['flags'], ['insufficient_airflow', 'sealed_enclosure_overheat', 'thermal_shutdown_risk'])
        self.assertEqual((report['ok'], report['verdict']), (False, 'do_not_use_as_is'))
        self.assertTrue(any('Do not run amplifiers in this sealed cabinet' in text for text in report['recommendations']))
        report = sealed(total_heat_w=limit * 0.99)
        self.assertEqual((report['ok'], report['flags']), (True, []))

    def test_a_sealed_cabinet_of_unknown_size_counts_as_too_hot(self):
        report = sealed(**dict.fromkeys(DIMENSIONS))
        self.assertIsNone(report['internal_c'])
        self.assertIn('sealed_enclosure_overheat', report['flags'])
        self.assertIs(report['ok'], False)

    def test_the_stack_effect(self):
        for ambient, target, height in ((30, 45, 900), (43, 45, 900), (20, 45, 2000), (30, 45, None)):
            with self.subTest(ambient=ambient, height=height):
                size = {'cabinet_height_mm': height} if height else dict.fromkeys(DIMENSIONS)
                report = vents(ambient_c=ambient, target_max_internal_c=target, **size)
                rise = min(5, target - ambient)
                stack = 0.7 * height / 1000 if height else 0.5
                flow = 0.6 * 0.01 * math.sqrt(2 * 9.81 * stack * rise / (ambient + 273.15))     # 100 cm2 each, in m3/s
                self.assertAlmostEqual(report['effective_cfm'], flow * 3600 / 1.699, places=5)

    def test_surface_and_vents_work_together(self):
        report = vents()
        conductance = BOX_M2 * 5 + report['effective_cfm'] / 1.76
        self.assertAlmostEqual(report['internal_c'], 30 + 60 / conductance, places=4)
        self.assertLess(report['internal_c'], sealed()['internal_c'])
        alone = vents(**dict.fromkeys(DIMENSIONS), vent_area_cm2=2000)
        self.assertAlmostEqual(alone['internal_c'], 30 + 60 * 1.76 / alone['effective_cfm'], places=4)

    def test_passive_vents_that_are_not_enough(self):
        report = vents(total_heat_w=1000)
        self.assertEqual(report['flags'], ['insufficient_airflow', 'thermal_shutdown_risk'])
        self.assertIs(report['ok'], False)
        self.assertTrue(any('more free vent area' in text for text in report['recommendations']))

    def test_unknown_vents_are_a_warning(self):
        report = vents(vent_area_cm2=None)
        self.assertEqual((report['effective_cfm'], report['verdict'], report['flags']), (None, 'improve', []))
        self.assertAlmostEqual(report['internal_c'], 30 + 60 / (BOX_M2 * 5), places=5)       # by the surface alone
        self.assertIsNone(vents(vent_area_cm2=None, **dict.fromkeys(DIMENSIONS))['internal_c'])

    def test_ok_follows_the_target_and_the_flags(self):
        seen = set()
        for make_plan in (fan, vents, sealed):
            for watts in (0, 20, 80, 200, 1000):
                for ambient in (10, 30, 42, 47):
                    for target in (30, 45, 50):
                        report = make_plan(total_heat_w=watts, ambient_c=ambient, target_max_internal_c=target)
                        seen |= set(report['flags'])
                        with self.subTest(layout=make_plan.__name__, watts=watts, ambient=ambient, target=target):
                            hot = report['internal_c'] > target
                            self.assertIs('thermal_shutdown_risk' in report['flags'], hot)
                            self.assertIs(report['ok'], not set(report['flags']) & set(PLAN_FAILURES))
                            self.assertIs(report['ok'], not hot and ambient < target)
        self.assertEqual(seen, set(PLAN_FAILURES))


class ValidationTests(unittest.TestCase):
    LOAD_FIELDS = ('devices', *PLACE_FIELDS)
    CASES = ((rt.evaluate_rack_heat_load, {'devices': [AMP]}, LOAD_FIELDS),
             (rt.plan_cabinet_ventilation, {'total_heat_w': 50}, PLAN_FIELDS))

    def refused(self, evaluate, payload, code=None):
        with self.assertRaises(rt.RackThermalAdvisorError) as caught:
            evaluate(payload)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual(rt.error_payload(caught.exception),
                         {'code': caught.exception.code, 'message': str(caught.exception)})
        if code:
            self.assertEqual(caught.exception.code, code)

    @staticmethod
    def base(payload, field):
        """The payload with what the field needs, and without what excludes it."""
        payload = dict(payload)
        if field in DIMENSIONS:
            payload |= BOX
        if field == 'devices':
            payload.pop('total_heat_w', None)
        return payload

    def test_strange_values_are_refused_in_every_field(self):
        for evaluate, payload, fields in self.CASES:
            for field in fields:
                for odd in (*NOT_NUMBERS, -1000, 'steel ', '', (), set(), object(), b'1'):
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        self.refused(evaluate, {**self.base(payload, field), field: odd})

    def test_strange_values_are_refused_in_every_device_field(self):
        for field in DEVICE_FIELDS:
            kind = 'sub_plate_amp' if field not in ('load_w',) else 'power_supply'
            device = {'kind': kind, ('load_w' if kind == 'power_supply' else 'rated_output_w'): 100}
            for odd in (*(value for value in NOT_NUMBERS if not (field == 'name' and value == '2')), -1, '', (), set(),
                        object(), b'1'):
                with self.subTest(field=field, odd=str(odd)[:20]):
                    self.refused(rt.evaluate_rack_heat_load, {'devices': [{**device, field: odd}]})

    def test_limits(self):
        cases = (('total_heat_w', 0, 1e6, -0.1, 1_000_001), ('ambient_c', -20, 60, -20.1, 60.1),
                 ('ambient_f', -4, 140, -4.1, 140.1), ('target_max_internal_c', 25, 50, 24.9, 50.01),
                 *((name, 10, 10_000, 9.9, 10_001) for name in DIMENSIONS),
                 ('cabinet_volume_l', 0.1, 1e6, 0.09, 1_000_001), ('cabinet_surface_m2', 0.001, 1000, 0.0009, 1000.1),
                 ('vent_area_cm2', 0.1, 1e5, 0.09, 100_001), ('fan_cfm', 0.1, 1e5, 0.09, 100_001),
                 ('fan_count', 1, 64, 0, 65), ('fan_dba_at_1m', 0, 120, -0.1, 120.1))
        for field, low, high, below, above in cases:
            base = self.base({'total_heat_w': 50}, field)
            for value in (low, high):
                with self.subTest(field=field, value=value):
                    self.assertEqual(rt.plan_cabinet_ventilation({**base, field: value})['inputs'][field], value)
            for value in (below, above):
                with self.subTest(field=field, value=value):
                    self.refused(rt.plan_cabinet_ventilation, {**base, field: value}, 'invalid_argument')

    def test_device_limits(self):
        amp, supply = {'kind': 'amp_class_ab', 'rated_output_w': 100}, {'kind': 'power_supply', 'load_w': 100}
        for device, field, low, high, below, above in (
                (amp, 'rated_output_w', 0.001, 1e5, 0.0009, 100_001), (amp, 'duty_cycle', 0, 1, -0.01, 1.01),
                (amp, 'efficiency', 0.01, 0.99, 0.009, 0.991), (amp, 'idle_w', 0, 1e5, -0.1, 100_001),
                (amp, 'heat_w', 0, 1e5, -0.1, 100_001), (amp, 'count', 1, 32, 0, 33),
                (supply, 'load_w', 0, 1e5, -0.1, 100_001), (amp, 'name', 'x', 'x' * 80, '', 'x' * 81)):
            for value in (low, high):
                with self.subTest(field=field, value=value):
                    self.assertEqual(load({**device, field: value})['inputs']['devices'][0][field], value)
            for value in (below, above):
                with self.subTest(field=field, value=value):
                    self.refused(rt.evaluate_rack_heat_load, {'devices': [{**device, field: value}]}, 'invalid_argument')

    def test_the_hard_ceiling_cannot_be_raised(self):
        for target in (50.0001, 55, 60, 1e6):
            self.refused(rt.plan_cabinet_ventilation, {**FAN, 'target_max_internal_c': target}, 'invalid_argument')

    def test_counts_are_whole_numbers(self):
        for odd in (2.0, 1.5, '2', True):
            self.refused(rt.plan_cabinet_ventilation, {**FAN, 'fan_count': odd}, 'invalid_argument')
            self.refused(rt.evaluate_rack_heat_load, {'devices': [{**AMP, 'count': odd}]}, 'invalid_argument')

    def test_the_number_of_devices(self):
        self.assertEqual(len(load(*[AMP] * 64)['devices']), 64)
        for devices in ([], [AMP] * 65, AMP, 'amp'):
            self.refused(rt.evaluate_rack_heat_load, {'devices': devices}, 'invalid_argument')

    def test_unknown_fields(self):
        for evaluate, payload, _ in self.CASES:
            for field in ('ambient', 'Ambient_C', 'applied', '', 'x' * 60):
                for value in (1, None):
                    with self.subTest(field=field, value=value):
                        self.refused(evaluate, {**payload, field: value}, 'unknown_field')
                        self.refused(evaluate, {**without(payload, 'total_heat_w'), 'devices': [{**AMP, field: value}]},
                                     'unknown_field')
            self.refused(evaluate, {**payload, 1: 2})
            self.refused(evaluate, {**payload, 'x' * 100: 2})
        self.refused(rt.evaluate_rack_heat_load, {**LOAD, 'fan_cfm': 10}, 'unknown_field')

    def test_missing_fields(self):
        for payload in ({}, {'devices': None}, {'ambient_c': 30}):
            self.refused(rt.evaluate_rack_heat_load, payload, 'missing_field')
            self.refused(rt.plan_cabinet_ventilation, payload, 'missing_field')
        for device in ({}, {'kind': None}, {'rated_output_w': 100}, *({'kind': kind} for kind in KINDS)):
            with self.subTest(device=device):
                self.refused(rt.evaluate_rack_heat_load, {'devices': [device]}, 'missing_field')
        for count in (1, 2):
            for evaluate, payload, _ in self.CASES:
                self.refused(evaluate, {**payload, **{name: 500 for name in DIMENSIONS[:count]}}, 'missing_field')

    def test_values_that_exclude_each_other(self):
        for evaluate, payload, _ in self.CASES:
            self.refused(evaluate, {**payload, 'ambient_c': 25, 'ambient_f': 77}, 'invalid_argument')
            self.refused(evaluate, {**payload, **BOX, 'cabinet_volume_l': 243}, 'invalid_argument')
        self.refused(rt.plan_cabinet_ventilation, {'total_heat_w': 50, 'devices': [AMP]}, 'invalid_argument')
        self.refused(rt.evaluate_rack_heat_load,
                     {'devices': [{'kind': 'custom', 'idle_w': 10, 'load_w': 9}]}, 'invalid_argument')

    def test_fields_of_another_kind(self):
        for kind, fields in {'amp_class_ab': ('load_w', 'sub_class'), 'amp_class_d': ('load_w', 'sub_class'),
                             'sub_plate_amp': ('load_w',), 'power_supply': ('rated_output_w', 'sub_class'),
                             'dsp_dac': ('rated_output_w', 'efficiency', 'sub_class'),
                             'sbc_host': ('rated_output_w', 'efficiency', 'sub_class'),
                             'custom': ('rated_output_w', 'efficiency', 'sub_class')}.items():
            for field in fields:
                with self.subTest(kind=kind, field=field):
                    value = 'class_d' if field == 'sub_class' else 0.5
                    self.refused(rt.evaluate_rack_heat_load, {'devices': [{'kind': kind, 'heat_w': 5, field: value}]},
                                 'invalid_argument')

    def test_choices(self):
        for odd in ('amp', 'AMP_CLASS_AB', 'class_d', 'MERV8', 'merv13', 'open', 'None', 'steel', ['none'], {'none': 1}):
            with self.subTest(odd=odd):
                self.refused(rt.evaluate_rack_heat_load, {'devices': [{'kind': odd, 'heat_w': 1}]}, 'invalid_argument')
                for field in ('dust_filter_class', 'intake_exhaust_layout', 'cabinet_material'):
                    self.refused(rt.plan_cabinet_ventilation, {**FAN, field: odd}, 'invalid_argument')
        for odd in ('class_a', 'amp_class_d', 'D'):
            self.refused(rt.evaluate_rack_heat_load,
                         {'devices': [{'kind': 'sub_plate_amp', 'rated_output_w': 100, 'sub_class': odd}]}, 'invalid_argument')

    def test_what_is_no_object(self):
        endless = {}
        endless['devices'] = [endless]
        for evaluate, *_ in self.CASES:
            for odd in (*JUNK, {}, endless):
                with self.subTest(odd=str(odd)[:20]):
                    self.refused(evaluate, odd)

    def test_payloads_that_are_too_large(self):
        for evaluate, payload, _ in self.CASES:
            for odd in ('x' * (1024 * 1024 + 1), [0] * 5000, ['\u20ac' * 8000] * 30, 2 ** 65):
                for field in ('ambient_c', 'cabinet_material'):
                    with self.subTest(kind=type(odd).__name__, field=field):
                        self.refused(evaluate, {**payload, field: odd}, 'too_large')


class AuditTests(unittest.TestCase):
    def fails(self, payload):
        audit = rt.audit_rack_thermal_plan(payload)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['violations'])
        self.assertIs(audit['applied'], False)
        self.assertIs(audit['live_sound_changed'], False)
        self.assertEqual([item['name'] for item in audit['checks']], ['structure', 'read_only', 'figures', 'verdict'])
        json.dumps(audit, allow_nan=False)
        return audit

    def failed_check(self, payload, name):
        audit = self.fails(payload)
        self.assertEqual(check(audit, name)['status'], 'fail')
        return audit

    def test_genuine_results_pass_also_after_json(self):
        for index, (kind, _) in enumerate(PAYLOADS):
            honest = plan(index)
            whole = json.loads(json.dumps(honest), parse_float=lambda text: int(float(text)) if float(text).is_integer()
                               else float(text))   # a JSON writer that turns 60.0 into 60
            normalised = {'inputs': honest['result']['inputs'], 'result': honest['result']}
            for payload in (honest, json.loads(json.dumps(honest)), whole, normalised):
                with self.subTest(index=index):
                    audit = rt.audit_rack_thermal_plan(payload)
                    self.assertTrue(audit['ok'], audit['violations'])
                    self.assertEqual((audit['kind'], audit['audited_kind']), ('audit', kind))
                    self.assertEqual(audit['recomputed_severity'], honest['result']['severity'])
                    self.assertEqual(audit['recomputed_verdict'], honest['result']['verdict'])
                    risks = honest['result']['violations'] + honest['result']['warnings']
                    self.assertEqual(audit['warnings'], [f'Stated risk: {text}' for text in risks])

    def test_the_largest_rack_can_be_audited(self):
        inputs = {'devices': [{**AMP, 'name': 'x' * 80}] * 64, **BOX}
        for evaluate in (rt.evaluate_rack_heat_load, rt.plan_cabinet_ventilation):
            result = evaluate(inputs)
            self.assertTrue(rt.audit_rack_thermal_plan({'inputs': result['inputs'], 'result': result})['ok'])

    def test_every_field_is_checked(self):
        """Each value of each result, removed or replaced one at a time."""
        def spots(value, path=()):
            for key, item in value.items() if isinstance(value, dict) else enumerate(value):
                yield (*path, key), item
                if isinstance(item, (dict, list)):
                    yield from spots(item, (*path, key))
        for index in range(len(PAYLOADS)):
            honest = plan(index)
            for path, old in spots(honest['result']):
                changes = ['remove', NAN, INF, 'other']
                if type(old) is not bool:
                    changes.append(True)
                if type(old) in (int, float):
                    changes += [old * 1.001 + 0.001, -old - 1]
                for change in changes:
                    forged = copy.deepcopy(honest)
                    parent = forged['result']
                    for key in path[:-1]:
                        parent = parent[key]
                    if change == 'remove':
                        del parent[path[-1]]
                    else:
                        parent[path[-1]] = change
                    with self.subTest(index=index, path=path, change=change):
                        self.assertIs(rt.audit_rack_thermal_plan(forged)['ok'], False)

    def test_tampered_figures(self):
        for index, changes in ((1, {'total_heat_w': 10.0, 'passive_capacity_w': 9999.0, 'passive_sufficient': True,
                                    'cooling_needed': 'passive', 'heat_by_kind_w': {}, 'devices': [], 'ambient_c': 25.0}),
                               (7, {'internal_c': 44.0, 'required_cfm': 1.0, 'required_m3_per_hr': 1.0,
                                    'required_free_air_cfm': 1.0, 'effective_cfm': 500.0, 'filter_derating': 0.9,
                                    'thermal_headroom_c': 5.0, 'fan_noise_dba': 20.0, 'target_max_internal_c': 50.0})):
            for field, value in changes.items():
                with self.subTest(field=field):
                    forged = plan(index)
                    forged['result'][field] = value
                    self.failed_check(forged, 'figures')

    def test_tampered_verdicts(self):
        for index in (1, 7):
            for change in ({'severity': 'ok'}, {'severity': 'warn'}, {'verdict': 'suitable'}, {'ok': True}, {'ok': 0},
                           {'status': 'pass'}, {'flags': []}, {'violations': []}, {'recommendations': []},
                           {'warnings': ['none']}, {'checks': []}):
                with self.subTest(index=index, change=change):
                    forged = plan(index)
                    forged['result'].update(change)
                    self.failed_check(forged, 'verdict')
        forged = plan(7)
        forged['result']['severity'] = 'ok'
        self.assertTrue(any('does not state' in text for text in self.fails(forged)['violations']))
        forged = plan(0)
        forged['result']['flags'].append('ambient_too_hot')     # a trouble that is not there is no better
        self.failed_check(forged, 'verdict')

    def test_a_result_for_other_inputs(self):
        self.fails({'inputs': PAYLOADS[0][1], 'result': plan(1)['result']})
        self.fails({'inputs': PAYLOADS[4][1], 'result': plan(0)['result']})
        self.fails({'inputs': {}, 'result': plan(0)['result']})
        self.failed_check({'inputs': {**FAN, 'fan_cfm': 51}, 'result': fan()}, 'structure')

    def test_unknown_fields(self):
        for value in (None, 1, False):
            for index in (0, 4):
                forged = plan(index)
                forged['result']['extra'] = value
                self.failed_check(forged, 'structure')
        for extra in ({'extra': 1}, {'extra': None}, {'applied': 0}, {'applied': False}, {'applied': True}):
            with self.subTest(extra=extra):
                self.failed_check({**plan(0), **extra}, 'structure')

    def test_flags_must_be_false_everywhere(self):
        for index in (0, 4):
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, 0, 0.0, 1, None, 'false', '', [], [False], {}):
                    for place in (lambda result: result, lambda result: result['inputs'],
                                  lambda result: result['checks'][0]):
                        with self.subTest(index=index, flag=flag, value=value):
                            forged = plan(index)
                            place(forged['result'])[flag] = value
                            self.failed_check(forged, 'read_only')
                forged = plan(index)
                del forged['result'][flag]
                self.failed_check(forged, 'read_only')
                for value in (True, False):
                    forged = plan(index)
                    forged['inputs'][flag] = value
                    self.fails(forged)

    def test_strange_inputs(self):
        for index in (0, 4):
            for field in PAYLOADS[index][1]:
                for odd in (*NOT_NUMBERS, *JUNK):
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        forged = plan(index)
                        forged['inputs'][field] = odd
                        self.fails(forged)
        for odd in (True, 1.0, 2, '1'):
            forged = plan(0)
            forged['result']['schema_version'] = odd
            self.failed_check(forged, 'structure')

    def test_what_cannot_be_read_fails_and_never_raises(self):
        endless = {}
        endless['result'] = endless
        honest = plan(0)
        result = honest['result']
        large = ['\u20ac' * 8000] * 30        # over 1 MiB as JSON, but each text is short enough
        for junk in (*JUNK, {}, endless, {'inputs': honest['inputs']}, {'result': result},
                     {**honest, 'result': [0] * 5000}, {**honest, 'inputs': [0] * 5000},
                     {**honest, 'result': {**result, 'kind': 'audit'}},
                     {**honest, 'result': {**result, 'kind': ['rack_heat_load']}},
                     {**honest, 'result': {**result, 'safety_note': 'x' * (1024 * 1024 + 1)}},
                     {**honest, 'result': {**result, 'warnings': large}}, {**honest, 'inputs': {'devices': large}},
                     *({**honest, 'result': odd} for odd in JUNK), *({**honest, 'inputs': odd} for odd in JUNK)):
            with self.subTest(junk=str(junk)[:60]):
                self.fails(junk)

    def test_junk_in_every_field_never_raises(self):
        for index in (1, 5):
            for field in plan(index)['result']:
                for odd in (*JUNK, *NOT_NUMBERS):
                    forged = plan(index)
                    old = forged['result'][field]
                    if odd == old and type(odd) is type(old) or odd == () and old == []:
                        continue        # no change; a tuple is a list in JSON
                    with self.subTest(index=index, field=field, odd=str(odd)[:20]):
                        forged['result'][field] = odd
                        self.fails(forged)

    def test_many_differences_are_summarised(self):
        forged = plan(4)
        for field, value in forged['result'].items():
            if type(value) is float:
                forged['result'][field] = value + 1
        audit = self.failed_check(forged, 'figures')
        self.assertTrue(any('more differences' in text for text in audit['violations']))


class DocumentationTests(unittest.TestCase):
    TEXT = PAGE.read_text(encoding='utf-8')

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertGreaterEqual(len(examples), 6)
        for code, shown in examples:
            with self.subTest(code=code[:200]), contextlib.redirect_stdout(io.StringIO()) as printed:
                exec(compile(code, str(PAGE), 'exec'), {})
            self.assertEqual(printed.getvalue(), shown)

    def test_the_sizing_tables_agree_with_the_module(self):
        for watts in (25, 50, 100, 200, 400):
            cells = [fan(total_heat_w=watts, ambient_c=45 - rise)['required_cfm'] for rise in (5, 7, 10, 15, 20)]
            row = f'| {watts} W | ' + ' | '.join(f'{cell:.1f}' for cell in cells) + ' |'
            self.assertIn(row, self.TEXT)
        for name in FILTERS:
            cells = [fan(total_heat_w=watts, ambient_c=38, dust_filter_class=name)['required_free_air_cfm']
                     for watts in (50, 100, 200, 400)]
            self.assertIn(f'| `{name}` | ' + ' | '.join(str(math.ceil(cell)) for cell in cells) + ' |', self.TEXT)

    def test_every_name_is_described(self):
        names = {*DEVICE_FIELDS, *PLAN_FIELDS, *FLAGS, *VERDICTS, *VERDICTS.values(), *STATUS.values(), 'skipped',
                 *KINDS, *FILTERS, *SURFACE_H, *LAYOUTS, *METHODS, 'class_ab', 'class_d', 'passive', 'active', 'unknown',
                 *rt.DEVICE_KINDS, *rt.FILTER_FACTORS, *rt.SURFACE_W_PER_M2K, *rt.LAYOUTS, *rt.SUB_CLASSES,
                 *rt.AUDIT_CHECKS, 'invalid_argument', 'unknown_field', 'missing_field', 'too_large',
                 'RackThermalAdvisorError'}
        for index in range(len(PAYLOADS)):
            report = plan(index)
            for result in (report['result'], rt.audit_rack_thermal_plan(report)):
                names |= {*result, result['kind'], *(item['name'] for item in result['checks']), *result['checks'][0]}
            for device in report['result'].get('devices', ()):
                names |= set(device)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)
        for name in ('evaluate_rack_heat_load', 'plan_cabinet_ventilation', 'audit_rack_thermal_plan'):
            self.assertIn(f'`{name}(payload)`', self.TEXT)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count('rack_thermal_advisor.py'), 1)


HOT = {**SEALED, 'total_heat_w': 400, 'ambient_c': 40}


def forged(made, **changes):
    return {**made, 'result': {**made['result'], **changes}}


def audited(kind, payload):
    """What the audit takes for this payload."""
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'heat-load': (rt.evaluate_rack_heat_load, LOAD), 'ventilation': (rt.plan_cabinet_ventilation, FAN),
             'audit': (rt.audit_rack_thermal_plan, plan(0))}
    AUDITED = {'heat-load': 'rack_heat_load', 'ventilation': 'cabinet_ventilation'}     # action: the kind of its result
    FAILING = (('heat-load', {**LOAD, 'ambient_c': 50}), ('ventilation', HOT), ('ventilation', {**FAN, 'fan_cfm': 1}))
    UNSAFE = (*FAILING, ('audit', plan(0)['result']), ('audit', forged(plan(0), verdict='improve')))
    REFUSED = (*((action, value, 'invalid_argument') for action in AUDITED for value in ([], None, '"x"', 1)),
               ('heat-load', {}, 'missing_field'), ('ventilation', {}, 'missing_field'),
               ('ventilation', {'devices': [AMP], 'total_heat_w': 10}, 'invalid_argument'),
               ('heat-load', {'devices': [{'kind': 'amp_class_d'}]}, 'missing_field'),
               ('heat-load', {**LOAD, 'fan_cfm': 1}, 'unknown_field'), ('ventilation', {**FAN, 'x': 1}, 'unknown_field'),
               ('heat-load', {'devices': []}, 'invalid_argument'),
               ('heat-load', {'devices': [{**AMP, 'name': '\x1b[2J'}]}, 'invalid_argument'),
               ('ventilation', {**FAN, 'total_heat_w': NAN}, 'invalid_argument'),
               ('ventilation', {**FAN, 'target_max_internal_c': 51}, 'invalid_argument'),
               ('ventilation', {**FAN, 'fan_count': True}, 'invalid_argument'))
    TEXTS = (('heat-load', LOAD, 0, ('W in a room of 25.0 C', 'amp_class_d: ', 'The closed cabinet loses up to ',
                                     'Heat density: ', 'Cooling needed: passive', 'Verdict: suitable', 'Status: PASS')),
             ('heat-load', {'devices': [{'kind': 'custom', 'name': 'Radio', 'count': 2, 'heat_w': 12.5}]}, 0,
              ('Heat: 25.0 W', 'Radio x 2: 25.0 W (measured)', 'Cooling needed: unknown', 'Status: WARN')),
             ('heat-load', {**LOAD, 'ambient_c': 50}, 1, ('Verdict: do not use as is', 'Violation:', 'Status: FAIL')),
             ('ventilation', {**FAN, 'fan_dba_at_1m': 25}, 0,
              ('Ventilation: active exhaust, filter none', 'Airflow needed: 11.7 CFM', 'Airflow planned: 50.0 CFM',
               'Temperature inside: 33.5 C, target 45 C', 'Fan noise: 25.0 dBA at 1 m', 'Status: PASS')),
             ('ventilation', {'total_heat_w': 60}, 0, ('Airflow planned: not known', 'Temperature inside: not known')),
             ('ventilation', HOT, 1, ('Ventilation: sealed', 'Violation:', 'Status: FAIL')),
             ('audit', plan(0), 0, ('figures', 'Verdict from the inputs: suitable', 'Status: PASS')),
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
        with mock.patch.object(sys, 'argv', ['garage-audio', 'rack-thermal', *map(str, argv)]), \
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
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'rack-thermal',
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
            self.assertIn(' '.join(('usage: garage-audio rack-thermal', *argv)), out)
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
                self.assertIn(report['recomputed_verdict'], ('do_not_use_as_is',))

    def test_null_is_not_given(self):
        action, value = ('ventilation', {**FAN, 'ambient_f': None, 'devices': None})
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
                for part in (*parts, rt.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, OBJECTS = {'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}
PLACE = {'ambient_c': bounded(-20, 60), 'ambient_f': bounded(-4, 140), **dict.fromkeys(DIMENSIONS, bounded(10, 10_000)),
         'cabinet_volume_l': bounded(0.1, 1_000_000), 'cabinet_surface_m2': bounded(0.001, 1000),
         'cabinet_material': choice(*SURFACE_H)}
RULES = {   # operation: (required, optional), each with its schema
    'rack_thermal.evaluate_heat_load': ({'devices': OBJECTS}, PLACE),
    'rack_thermal.plan_ventilation': ({}, {
        'devices': OBJECTS, 'total_heat_w': bounded(0, 1_000_000), **PLACE, 'target_max_internal_c': bounded(25, 50),
        'dust_filter_class': choice(*FILTERS), 'intake_exhaust_layout': choice(*LAYOUTS),
        'vent_area_cm2': bounded(0.1, 100_000), 'fan_cfm': bounded(0.1, 100_000), 'fan_count': bounded(1, 64, 'integer'),
        'fan_dba_at_1m': bounded(0, 120)}),
    'rack_thermal.audit_plan': ({'plan': OBJECT}, {})}
CHOICES = {'rack_thermal.plan_ventilation': {('devices',), ('total_heat_w',)}}      # one of them is needed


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
    return {'object': (None, 'x', 1, True, [], [{}]), 'array': (None, 'x', 1, True, {}, [1], [None])}[rule['type']]


OPERATIONS = {'rack_heat_load': 'rack_thermal.evaluate_heat_load',
              'cabinet_ventilation': 'rack_thermal.plan_ventilation'}


class Harness(unittest.TestCase):
    ARGUMENTS = {'rack_thermal.evaluate_heat_load': LOAD, 'rack_thermal.plan_ventilation': FAN,
                 'rack_thermal.audit_plan': {'plan': plan(0)}}
    FUNCTIONS = {'rack_thermal.evaluate_heat_load': 'evaluate_rack_heat_load',
                 'rack_thermal.plan_ventilation': 'plan_cabinet_ventilation',
                 'rack_thermal.audit_plan': 'audit_rack_thermal_plan'}
    CASES = (*((OPERATIONS[kind], payload, make(kind, payload)['ok']) for kind, payload in PAYLOADS),
             ('rack_thermal.evaluate_heat_load', LOAD, True),
             ('rack_thermal.evaluate_heat_load', {**LOAD, 'ambient_c': 50}, False),
             ('rack_thermal.plan_ventilation', {'devices': [AMP]}, True), ('rack_thermal.plan_ventilation', HOT, False),
             *(('rack_thermal.audit_plan', {'plan': plan(index)}, True) for index in range(len(PAYLOADS))),  # all genuine
             ('rack_thermal.audit_plan', {'plan': {}}, False))
    REFUSED = (*((operation, {'devices': devices}) for operation in OPERATIONS.values() for devices in (
        [], [{}], [AMP] * 65, [{**AMP, 'x': 1}], [{**AMP, 'kind': 'heater'}], [{'kind': 'amp_class_d'}],
        [{**AMP, 'rated_output_w': NAN}], [{**AMP, 'rated_output_w': True}], [{**AMP, 'count': 33}],
        [{**AMP, 'load_w': 5}], [{'kind': 'custom'}])),
               ('rack_thermal.plan_ventilation', {'devices': [AMP], 'total_heat_w': 10}),
               *(('rack_thermal.plan_ventilation', {**FAN, **more}) for more in (
                   {'ambient_f': 80}, {'cabinet_width_mm': 600}, {**BOX, 'cabinet_volume_l': 90})))
    BAD_PLANS = (plan(0)['result'], {'plan': plan(0)}, {**plan(0), 'inputs': {}},
                 {**plan(0), 'inputs': {**LOAD, 'ambient_c': 30}}, {**plan(0), 'unknown': 1}, {'inputs': LOAD},
                 {**plan(0), 'result': None},
                 *(forged(plan(0), **change) for change in (
                     {'applied': True}, {'live_sound_changed': True}, {'severity': 'warn'}, {'unknown': 1}, {'kind': 'x'},
                     {'total_heat_w': 1.0}, {'schema_version': NAN})),
                 forged(plan(7), ok=True, status='pass', severity='ok'))
    NAMED = (*DEVICE_FIELDS, *PLAN_FIELDS, *KINDS, *FILTERS, *SURFACE_H, *LAYOUTS, *FLAGS, *VERDICTS, *VERDICTS.values(),
             'class_ab', 'class_d', 'passive', 'active', 'unknown', 'inputs', 'result', *RANK)

    @staticmethod
    def direct(operation, args):
        return getattr(rt, Harness.FUNCTIONS[operation])(args['plan'] if operation == 'rack_thermal.audit_plan' else args)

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
                mock.patch.object(rt, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('rack_thermal')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(rack_thermal\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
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
        section = re.split(r'\n##+ ', contract.split('### Rack thermal operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio rack-thermal ', section)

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
                result = self.run_op('rack_thermal.audit_plan', plan=made)
                self.assertIs(result['ok'], False)
                self.assertTrue(result['violations'])


if __name__ == '__main__':
    unittest.main()
