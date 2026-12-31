"""Tests of plan_garage_rack.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/rack-thermal/test_garage_rack.py -v
"""
import ast
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'plan_garage_rack.py'

spec = importlib.util.spec_from_file_location('plan_garage_rack', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)    # also puts the root of the repository on sys.path

from garage_audio import power_grounding_advisor as power
from garage_audio import rack_thermal_advisor as thermal

OPEN, STUDIO, FILTERED = 'open-frame-class-d', 'quiet-fan-studio', 'filtered-cabinet-summer'
CLASS_AB, COMPRESSOR = 'class-ab-summer', 'shared-20a-compressor'
SEALED, SAW = 'sealed-class-ab', 'shared-15a-table-saw'
STATUS = {OPEN: 'PASS', STUDIO: 'PASS', FILTERED: 'WARN', CLASS_AB: 'WARN', COMPRESSOR: 'WARN', SEALED: 'FAIL',
          SAW: 'FAIL'}
# What each section counts as: thermal, ventilation, circuit.
COUNTS = {OPEN: ('PASS', 'PASS', 'PASS'), STUDIO: ('PASS', 'PASS', 'PASS'), FILTERED: ('PASS', 'WARN', 'PASS'),
          CLASS_AB: ('WARN', 'PASS', 'PASS'), COMPRESSOR: ('PASS', 'PASS', 'WARN'), SEALED: ('FAIL', 'FAIL', 'WARN'),
          SAW: ('PASS', 'PASS', 'FAIL')}
SECTIONS = ('thermal', 'ventilation', 'circuit')
ORDER = ('PASS', 'WARN', 'FAIL')


def run(*arguments, cwd=ROOT, script=SCRIPT, flags=()):
    return subprocess.run([sys.executable, *flags, str(script), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def call(*arguments):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = planner.main([str(item) for item in arguments])
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None):
        """The JSON report, after the checks that hold for every report."""
        code, out, err = call('--preset', preset, '--json', *arguments)
        self.assertEqual(err, '')
        report = strict_json(out)
        if status:
            self.assertEqual(report['status'], status)
        self.assertEqual((code, report['exit_code']), (1 if report['status'] == 'FAIL' else 0,) * 2)
        self.assertEqual(report['status'], max((part['counts_as'] for part in report['sections'].values()),
                                               key=ORDER.index))
        self.assertTrue(all(part['audit_genuine'] is True for part in report['sections'].values()))
        self.assert_direct(report)
        return report

    def assert_direct(self, report):
        """The results are exactly those of direct calls of the advisors."""
        inputs, sections = report['inputs'], report['sections']
        self.assertEqual(sections['thermal']['result'], thermal.evaluate_rack_heat_load(inputs['thermal']))
        self.assertEqual(sections['ventilation']['result'], thermal.plan_cabinet_ventilation(inputs['ventilation']))
        self.assertEqual(sections['circuit']['result'], power.evaluate_circuit_budget(**inputs['circuit']))

    def figures(self, report, section):
        return report['sections'][section]['figures']

    def check(self, report, section, name):
        return next(check['status'] for check in report['sections'][section]['checks'] if check['name'] == name)

    def assert_refused(self, result, text=''):
        status, out, err = result
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: '), err)
        self.assertEqual((err.count('\n'), err[-1]), (1, '\n'), err)
        self.assertNotIn('Traceback', err)
        self.assertIn(text, err)

    def refuse(self, option, *values, preset=OPEN):
        for value in values:
            with self.subTest(option=option, value=value):
                self.assert_refused(call('--preset', preset, f'{option}={value}'), option)

    def limits(self, option, limits, below, above, read):
        """Both limits are accepted and reach the advisor; just outside is refused."""
        for value in limits:
            with self.subTest(option=option, value=value):
                self.assertEqual(read(self.report(STUDIO, option, value)), value)
        self.refuse(option, below, above, preset=STUDIO)


class Presets(Case):
    def preset(self, name):
        report = self.report(name, status=STATUS[name])
        self.assertEqual(tuple(report['sections'][section]['counts_as'] for section in SECTIONS), COUNTS[name])
        return report

    def test_all_presets_are_tested_and_every_status_appears(self):
        self.assertEqual(set(planner.PRESETS), set(STATUS))
        self.assertEqual(set(STATUS.values()), set(ORDER))

    def test_exit_codes_as_a_process(self):
        for name, status in STATUS.items():
            for output in ('table', 'json'):
                with self.subTest(preset=name, output=output):
                    done = run('--preset', name, '--format', output)
                    self.assertEqual((done.returncode, done.stderr), (1 if status == 'FAIL' else 0, ''))
                    self.assertIn(f'Overall: {status} ' if output == 'table' else f'"status": "{status}"', done.stdout)

    def test_open_frame(self):
        report = self.preset(OPEN)
        circuit = report['sections']['circuit']['result']['circuit']
        self.assertEqual((circuit['breaker_amps'], circuit['gfci']), (20.0, True))
        self.assertEqual(self.figures(report, 'circuit')['gfci_risks'], [])
        self.assertEqual(report['notes'], [])

    def test_quiet_fan_studio(self):
        report = self.preset(STUDIO)
        self.assertEqual(report['inputs']['ventilation']['intake_exhaust_layout'], 'active_exhaust')
        self.assertLessEqual(self.figures(report, 'ventilation')['fan_noise_dba'], 25)

    def test_filtered_cabinet(self):
        report = self.preset(FILTERED)
        self.assertEqual(report['inputs']['ventilation']['ambient_c'], 35.0)
        self.assertEqual(report['sections']['ventilation']['result']['flags'], ['filter_choke_risk'])

    def test_class_ab_summer_depends_on_its_airflow(self):
        report = self.preset(CLASS_AB)
        self.assertEqual(report['sections']['thermal']['status'], 'FAIL')
        self.assertIn(planner.AIRFLOW_NOTE, report['notes'])

    def test_shared_compressor(self):
        report = self.preset(COMPRESSOR)
        self.assertEqual(self.figures(report, 'circuit')['gfci_risks'], ['air_compressor'])

    def test_sealed_class_ab(self):
        report = self.preset(SEALED)
        self.assertIn('sealed_enclosure_overheat', report['sections']['ventilation']['result']['flags'])
        self.assertGreater(self.figures(report, 'ventilation')['internal_c'], 50)
        self.assertTrue(any('does not count the hepa' in note for note in report['notes']))

    def test_shared_table_saw(self):
        report = self.preset(SAW)
        self.assertEqual(self.figures(report, 'circuit')['gfci_risks'], ['table_saw', 'dust collector'])
        self.assertGreater(self.figures(report, 'circuit')['breaker_load_pct'], 100)

    def test_wire_of_every_preset_is_stated(self):
        for name, preset in planner.PRESETS.items():
            self.assertIn(preset['branch']['wire_awg'], (12, 14), name)

    def test_class_ab_efficiency_avoids_the_advice_of_the_advisor(self):
        for name in (CLASS_AB, SEALED):
            advice = ' '.join(self.report(name)['sections']['thermal']['advice'])
            self.assertNotIn('may be understated', advice)

    def test_running_does_not_change_the_presets(self):
        before = repr(planner.PRESETS)
        self.report(SAW, '--no-shared-loads', '--duty-cycle', 0.3, '--layout', 'sealed', '--breaker-amps', 10)
        self.assertEqual(repr(planner.PRESETS), before)


class Listing(Case):
    def test_text(self):
        status, out, err = call('--list-presets')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(planner.PRESETS))
        for item in planner.PRESETS.values():
            self.assertIn(item['description'], out)

    def test_json(self):
        for arguments in (['--json'], ['--format', 'json']):
            status, out, _ = call('--list-presets', *arguments)
            listed = strict_json(out)
            self.assertEqual((status, listed['schema_version']), (0, 1))
            self.assertEqual(listed['presets'], {name: item['description'] for name, item in planner.PRESETS.items()})

    def test_format_table_is_the_text(self):
        self.assertEqual(call('--list-presets', '--format', 'table'), call('--list-presets'))

    def test_does_not_go_with_a_preset(self):
        self.assert_refused(call('--list-presets', '--preset', OPEN), '--preset')

    def test_does_not_go_with_an_override(self):
        self.assert_refused(call('--list-presets', '--ambient-c', 30), '--list-presets')
        self.assert_refused(call('--list-presets', '--no-gfci'), '--list-presets')


class Output(Case):
    def test_json_top_level(self):
        for name in STATUS:
            report = self.report(name)
            self.assertEqual(set(report), {'schema_version', 'preset', 'description', 'applied', 'live_sound_changed',
                                           'status', 'exit_code', 'status_rule', 'overrides', 'inputs', 'sections',
                                           'notes', 'safety_note'})
            self.assertEqual((report['schema_version'], report['preset']), (1, name))
            self.assertIs(report['applied'], False)
            self.assertIs(report['live_sound_changed'], False)

    def test_json_sections(self):
        report = self.report(SAW)
        self.assertEqual(tuple(report['sections']), SECTIONS)
        self.assertEqual(set(report['inputs']), set(SECTIONS))
        for name, part in report['sections'].items():
            self.assertEqual(set(part), {'status', 'counts_as', 'audit_genuine', 'audit_violations', 'figures', 'checks',
                                         'advice', 'result'})
            self.assertEqual(set(part['figures']), {field for field, *_ in planner.SECTIONS[name][1]})

    def test_json_flag_is_format_json(self):
        self.assertEqual(call('--preset', OPEN, '--json'), call('--preset', OPEN, '--format', 'json'))
        self.assertEqual(call('--preset', OPEN, '--json'), call('--preset', OPEN, '--json', '--format', 'json'))

    def test_json_and_table_exclude_each_other(self):
        self.assert_refused(call('--preset', OPEN, '--json', '--format', 'table'), '--json')

    def test_same_input_same_output(self):
        self.assertEqual(run('--preset', SAW, '--json').stdout, run('--preset', SAW, '--json').stdout)

    def test_overrides_are_repeated(self):
        report = self.report(OPEN, '--ambient-c', 31, '--no-gfci', '--add-shared-load', 'led_shop_lights')
        self.assertEqual(report['overrides'], {'ambient_c': 31.0, 'gfci': False, 'add_shared_load': ['led_shop_lights']})

    def test_table_is_the_default(self):
        self.assertEqual(call('--preset', OPEN), call('--preset', OPEN, '--format', 'table'))

    def test_table_has_the_key_figures(self):
        out = call('--preset', SAW)[1]
        for title, fields in planner.SECTIONS.values():
            self.assertIn(f'== {title}: ', out)
            for _, label, _ in fields:
                self.assertIn(f'  {label}', out)
        self.assertRegex(out, r'Rack heat +39\.62 W')
        self.assertRegex(out, r'GFCI trip risks +table_saw, dust collector')

    def test_table_has_every_check_and_advice(self):
        for name in STATUS:
            out, report = call('--preset', name)[1], self.report(name)
            for part in report['sections'].values():
                for check in part['checks']:
                    self.assertIn(f"[{check['status'].upper()}] {check['name']}: {check['message']}", out)
                for text in part['advice']:
                    self.assertIn(f'- {text}', out)

    def test_table_ends_with_safety_and_status(self):
        lines = call('--preset', CLASS_AB)[1].splitlines()
        self.assertEqual(lines[-3], f'Safety: {planner.SAFETY_NOTE}')
        self.assertEqual(lines[-1], 'Overall: WARN (thermal WARN, ventilation PASS, circuit PASS)')

    def test_table_says_that_a_fail_counts_as_a_warning(self):
        self.assertIn('without airflow: FAIL (counts as WARN) ==', call('--preset', CLASS_AB)[1])

    def test_table_shows_unknown_figures(self):
        self.assertRegex(call('--preset', OPEN)[1], r'Fan noise at 1 m +n/a\n')

    def test_table_lists_the_changes(self):
        out = call('--preset', OPEN, '--ambient-c', 31.5, '--no-gfci')[1]
        self.assertIn('Changed by options: ambient_c 31.5; gfci no\n', out)

    def test_help(self):
        status, out, err = call('--help')
        self.assertEqual((status, err), (0, ''))
        for option in ('--preset', '--fan-cfm', '--dust-collector', '--no-gfci', '--add-shared-load'):
            self.assertIn(option, out)


class RackOptions(Case):
    def air(self, preset, *arguments, status=None):
        return self.report(preset, *arguments, status=status)['inputs']['ventilation']

    def test_ambient_reaches_both_functions(self):
        report = self.report(OPEN, '--ambient-c', 33)
        self.assertEqual([report['inputs'][name]['ambient_c'] for name in SECTIONS[:2]], [33.0, 33.0])

    def test_ambient_changes_the_status(self):
        self.report(OPEN, '--ambient-c', 45, status='FAIL')
        self.report(CLASS_AB, '--ambient-c', 20, status='PASS')

    def test_a_room_at_the_target_has_no_required_airflow(self):
        report = self.report(STUDIO, '--ambient-c', 35, status='FAIL')
        self.assertIsNone(self.figures(report, 'ventilation')['required_cfm'])
        self.assertRegex(call('--preset', STUDIO, '--ambient-c', 35)[1], r'Required airflow +n/a\n')

    def test_a_freezing_garage(self):
        self.report(OPEN, '--ambient-c', -10, status='PASS')

    def test_target(self):
        report = self.report(FILTERED, '--target-c', 38, status='FAIL')
        self.assertEqual(self.figures(report, 'ventilation')['target_max_internal_c'], 38.0)

    def test_layout_sealed(self):
        report = self.report(CLASS_AB, '--layout', 'sealed', status='FAIL')
        self.assertEqual(report['sections']['thermal']['counts_as'], 'FAIL')

    def test_layout_drops_fans_of_the_preset(self):
        report = self.report(STUDIO, '--layout', 'passive_vents', '--vent-area-cm2', 400)
        air = report['inputs']['ventilation']
        self.assertEqual([air[name] for name in planner.FAN_FIELDS], [None] * 3)
        self.assertTrue(any('fan_cfm, fan_count, fan_dba_at_1m' in note for note in report['notes']))
        self.assertEqual(report['status'], 'PASS')

    def test_layout_drops_vents_of_the_preset(self):
        report = self.report(OPEN, '--layout', 'active_exhaust', '--fan-cfm', 50, status='PASS')
        self.assertIsNone(report['inputs']['ventilation']['vent_area_cm2'])
        self.assertTrue(any('vent_area_cm2' in note for note in report['notes']))

    def test_layout_of_the_preset_changes_nothing(self):
        report = self.report(STUDIO, '--layout', 'active_exhaust')
        self.assertEqual(report['inputs'], self.report(STUDIO)['inputs'])
        self.assertEqual(report['notes'], [])

    def test_fan_layout_without_a_fan_is_a_warning(self):
        report = self.report(OPEN, '--layout', 'active_exhaust', status='WARN')
        self.assertIsNone(self.figures(report, 'ventilation')['effective_cfm'])

    def test_fan_layout_without_a_fan_does_not_soften_a_failing_closed_cabinet(self):
        for layout in ('active_exhaust', 'push_pull'):
            report = self.report(SEALED, '--layout', layout, status='FAIL')
            self.assertEqual(report['sections']['thermal']['counts_as'], 'FAIL')
            self.assertIsNone(self.figures(report, 'ventilation')['effective_cfm'])
            self.assertNotIn(planner.AIRFLOW_NOTE, report['notes'])

    def test_push_pull(self):
        self.assertEqual(self.air(STUDIO, '--layout', 'push_pull', status='PASS')['fan_cfm'], 35.0)

    def test_filter(self):
        for name, factor in thermal.FILTER_FACTORS.items():
            report = self.report(STUDIO, '--filter', name)
            self.assertEqual(report['sections']['ventilation']['result']['filter_derating'], factor)
            self.assertEqual(report['status'], 'WARN' if name in thermal.DENSE_FILTERS else 'PASS')

    def test_coarser_filter_clears_the_warning(self):
        self.report(FILTERED, '--filter', 'merv8', status='PASS')

    def test_dense_filter_needs_a_larger_fan(self):
        coarse, dense = (self.figures(self.report(FILTERED, '--filter', name), 'ventilation')
                         for name in ('coarse_mesh', 'hepa'))
        self.assertEqual(coarse['required_cfm'], dense['required_cfm'])
        self.assertGreater(dense['required_free_air_cfm'], 2 * coarse['required_free_air_cfm'])

    def test_fan_cfm(self):
        report = self.report(FILTERED, '--fan-cfm', 10, status='FAIL')
        self.assertIn('insufficient_airflow', report['sections']['ventilation']['result']['flags'])

    def test_fan_count(self):
        one, four = (self.figures(self.report(STUDIO, '--fan-count', count), 'ventilation') for count in (1, 4))
        self.assertAlmostEqual(four['effective_cfm'], 4 * one['effective_cfm'])
        self.assertGreater(four['fan_noise_dba'], one['fan_noise_dba'])

    def test_fan_noise(self):
        self.report(STUDIO, '--fan-dba', 45, status='WARN')

    def test_fan_without_a_fan_layout_is_a_warning_of_the_advisor(self):
        report = self.report(OPEN, '--fan-cfm', 50, status='WARN')
        self.assertEqual(self.check(report, 'ventilation', 'unused_inputs'), 'warn')

    def test_fan_count_without_a_fan_layout_is_noted(self):
        self.assertTrue(any('--fan-count' in note for note in self.report(OPEN, '--fan-count', 2)['notes']))

    def test_vent_area(self):
        self.report(CLASS_AB, '--layout', 'passive_vents', '--vent-area-cm2', 20, status='FAIL')
        self.assertEqual(self.air(OPEN, '--vent-area-cm2', 600, status='PASS')['vent_area_cm2'], 600.0)

    def test_cabinet_size(self):
        report = self.report(OPEN, '--cabinet-width-mm', 500, '--cabinet-height-mm', 600, '--cabinet-depth-mm', 400)
        result = report['sections']['thermal']['result']
        self.assertAlmostEqual(result['cabinet_volume_l'], 120)

    def test_one_side_of_the_cabinet(self):
        air = self.air(OPEN, '--cabinet-width-mm', 700)
        self.assertEqual((air['cabinet_width_mm'], air['cabinet_height_mm']), (700.0, 900.0))

    def test_larger_cabinet_changes_the_status(self):
        self.report(CLASS_AB, '--cabinet-width-mm', 1200, '--cabinet-height-mm', 1500, status='PASS')

    def test_cabinet_material(self):
        steel, plastic = (self.figures(self.report(OPEN, '--cabinet-material', name), 'thermal')['passive_capacity_w']
                          for name in ('steel_sheet', 'plastic'))
        self.assertAlmostEqual(plastic, steel * 3 / 5, places=4)

    def test_duty_cycle_heats_all_amplifiers_of_the_rack(self):
        report = self.report(FILTERED, '--duty-cycle', 0.33)
        devices = report['inputs']['ventilation']['devices']
        self.assertEqual([device.get('duty_cycle') for device in devices], [0.33, 0.33, None, None])
        self.assertGreater(self.figures(report, 'thermal')['total_heat_w'],
                           self.figures(self.report(FILTERED), 'thermal')['total_heat_w'])

    def test_duty_cycle_changes_the_status(self):
        self.report(CLASS_AB, '--duty-cycle', 0.5, status='FAIL')
        self.report(SEALED, '--duty-cycle', 0, status='WARN')


class CircuitOptions(Case):
    def circuit(self, preset, *arguments, status=None):
        return self.report(preset, *arguments, status=status)['sections']['circuit']['result']

    def test_circuit_preset(self):
        for name, preset in power.CIRCUIT_PRESETS.items():
            circuit = self.circuit(OPEN, '--circuit', name)['circuit']
            self.assertEqual((circuit['preset'], circuit['voltage_v'], circuit['breaker_amps']),
                             (name, preset['voltage_v'], preset['breaker_amps']))

    def test_other_circuit_gets_its_usual_wire(self):
        self.assertEqual(self.circuit(OPEN, '--circuit', 'us_15a_120v')['voltage_drop']['wire_awg'], 14)
        self.assertEqual(self.circuit(SAW, '--circuit', 'us_20a_120v')['voltage_drop']['wire_awg'], 12)

    def test_breaker_amps_keeps_voltage_and_wire(self):
        result = self.circuit(OPEN, '--breaker-amps', 15)
        self.assertEqual((result['circuit']['voltage_v'], result['circuit']['breaker_amps']), (120.0, 15.0))
        self.assertEqual(result['voltage_drop']['wire_awg'], 12)

    def test_a_larger_breaker_on_the_same_wire_fails(self):
        report = self.report(SAW, '--no-shared-loads', '--breaker-amps', 20, status='FAIL')
        self.assertEqual(self.check(report, 'circuit', 'wire_size'), 'fail')
        self.report(SAW, '--no-shared-loads', '--breaker-amps', 20, '--wire-awg', 12, status='PASS')

    def test_breaker_amps_with_a_circuit(self):
        result = self.circuit(OPEN, '--circuit', 'eu_16a_230v', '--breaker-amps', 10)
        self.assertEqual((result['circuit']['voltage_v'], result['circuit']['breaker_amps']), (230.0, 10.0))
        self.assertEqual(result['voltage_drop']['wire_awg'], 12)

    def test_larger_breaker_on_named_thin_wire_circuit_fails(self):
        for circuit_name in ('us_15a_120v', 'uk_13a_230v'):
            report = self.report(SAW, '--no-shared-loads', '--circuit', circuit_name, '--breaker-amps', 20, status='FAIL')
            self.assertEqual(self.figures(report, 'circuit')['wire_awg'], 14)
            self.assertEqual(self.check(report, 'circuit', 'wire_size'), 'fail')
        self.report(SAW, '--no-shared-loads', '--circuit', 'us_15a_120v', '--breaker-amps', 20, '--wire-awg', 12,
                    status='PASS')

    def test_small_breaker_changes_the_status(self):
        self.report(CLASS_AB, '--breaker-amps', 5, status='FAIL')

    def test_no_gfci_changes_the_status(self):
        report = self.report(OPEN, '--no-gfci', status='WARN')
        self.assertEqual(self.check(report, 'circuit', 'gfci'), 'warn')

    def test_gfci(self):
        self.assertEqual(self.report(OPEN, '--gfci')['inputs'], self.report(OPEN)['inputs'])
        self.report(OPEN, '--no-gfci', '--gfci', status='PASS')

    def test_wire_awg(self):
        self.report(OPEN, '--wire-awg', 14, status='FAIL')
        self.report(OPEN, '--wire-awg', 14, '--breaker-amps', 15, status='PASS')

    def test_length(self):
        result = self.circuit(OPEN, '--length-m', 150, status='WARN')
        self.assertEqual(result['voltage_drop']['length_m'], 150.0)

    def test_add_shared_load(self):
        for name in power.LOAD_PRESETS:
            loads = self.circuit(OPEN, '--add-shared-load', name)['loads']
            self.assertEqual((len(loads), loads[-1]['name']), (5, name))

    def test_add_shared_load_changes_the_status(self):
        self.report(OPEN, '--add-shared-load', 'air_compressor', status='WARN')
        self.report(OPEN, '--add-shared-load', 'table_saw', '--add-shared-load', 'space_heater_1500w', status='FAIL')

    def test_add_shared_load_keeps_those_of_the_preset(self):
        names = [load['name'] for load in self.circuit(COMPRESSOR, '--add-shared-load', 'miter_saw')['loads']]
        self.assertEqual(names[-2:], ['air_compressor', 'miter_saw'])

    def test_shared_loads_do_not_heat_the_rack(self):
        report = self.report(OPEN, '--add-shared-load', 'space_heater_1500w')
        self.assertEqual(report['inputs']['thermal'], self.report(OPEN)['inputs']['thermal'])

    def test_dust_collector_default(self):
        load = self.circuit(OPEN, '--dust-collector', status='WARN')['loads'][-1]
        self.assertEqual((load['name'], load['preset'], load['category'], load['continuous_watts']),
                         ('dust collector', None, 'workshop_motor', planner.DUST_COLLECTOR_W))

    def test_dust_collector_watts(self):
        self.assertEqual(self.circuit(OPEN, '--dust-collector', 700)['loads'][-1]['continuous_watts'], 700.0)

    def test_dust_collector_replaces_that_of_the_preset(self):
        loads = self.circuit(SAW, '--dust-collector', 700)['loads']
        self.assertEqual([load['continuous_watts'] for load in loads if load['name'] == 'dust collector'], [700.0])

    def test_no_shared_loads_changes_the_status(self):
        self.assertEqual(len(self.circuit(SAW, '--no-shared-loads', status='PASS')['loads']), 4)
        self.report(COMPRESSOR, '--no-shared-loads', status='PASS')

    def test_no_shared_loads_keeps_those_of_the_options(self):
        loads = self.circuit(SAW, '--no-shared-loads', '--add-shared-load', 'led_shop_lights', '--dust-collector')['loads']
        self.assertEqual([load['name'] for load in loads[4:]], ['led_shop_lights', 'dust collector'])

    def test_amplifier_draws_its_heat_and_its_output(self):
        report = self.report(CLASS_AB, '--duty-cycle', 0.3)
        device = report['sections']['thermal']['result']['devices'][0]
        load = report['inputs']['circuit']['loads'][0]
        self.assertAlmostEqual(load['continuous_watts'], device['heat_w'] + device['output_w_avg'])

    def test_draw_is_that_of_one_amplifier(self):
        report = self.report(SEALED, '--duty-cycle', 0.3)
        device = report['sections']['thermal']['result']['devices'][0]
        load = report['inputs']['circuit']['loads'][0]
        self.assertEqual((device['count'], load['quantity']), (2, 2))
        self.assertAlmostEqual(2 * load['continuous_watts'], device['heat_w'] + device['output_w_avg'])

    def test_amplifier_never_draws_less_than_its_preset(self):
        loads = self.circuit(OPEN, '--duty-cycle', 0)['loads']
        self.assertEqual(loads[0]['continuous_watts'], power.LOAD_PRESETS['class_d_stereo_amp']['continuous_watts'])


class Refused(Case):
    NUMBERS = ('--ambient-c', '--target-c', '--cabinet-width-mm', '--cabinet-height-mm', '--cabinet-depth-mm',
               '--vent-area-cm2', '--fan-cfm', '--fan-count', '--fan-dba', '--duty-cycle', '--breaker-amps', '--length-m',
               '--dust-collector')

    def test_not_a_number(self):
        for option in self.NUMBERS:
            self.refuse(option, 'warm', '', '1,5', '0x10')

    def test_not_finite(self):
        for option in self.NUMBERS:
            self.refuse(option, 'nan', 'inf', '-inf', '1e999')

    def test_missing_value(self):
        for option in ('--ambient-c', '--layout', '--circuit', '--add-shared-load', '--preset'):
            with self.subTest(option=option):
                self.assert_refused(call('--preset', OPEN, option), option)

    def test_no_arguments(self):
        self.assert_refused(call(), '--preset')

    def test_unknown_preset(self):
        self.assert_refused(call('--preset', 'garage'), '--preset')

    def test_unknown_option_and_no_abbreviations(self):
        self.assert_refused(call('--preset', OPEN, '--turbo'), '--turbo')
        self.assert_refused(call('--preset', OPEN, '--ambient', 30), '--ambient')

    def test_unknown_choices(self):
        for option in ('--layout', '--filter', '--cabinet-material', '--circuit', '--add-shared-load', '--format',
                       '--wire-awg'):
            self.refuse(option, 'other', '')

    def test_wire_awg(self):
        self.refuse('--wire-awg', 10, 13, 16, '12.0', -12)

    def test_fan_count_is_whole(self):
        self.refuse('--fan-count', 1.5, '2.0')

    def test_too_many_loads_are_refused_by_the_advisor(self):
        extra = ['--add-shared-load', 'led_shop_lights']
        self.assertEqual(call('--preset', OPEN, *extra * (power.MAX_LOADS - 4))[2], '')
        self.assert_refused(call('--preset', OPEN, *extra * (power.MAX_LOADS - 3)), 'loads')

    def test_error_of_the_thermal_advisor(self):
        with mock.patch.object(thermal, 'plan_cabinet_ventilation',
                               side_effect=thermal.RackThermalAdvisorError('payload.x: refused\nhere')):
            self.assert_refused(call('--preset', OPEN), 'payload.x: refused here')

    def test_line_breaks_and_control_characters_stay_on_one_line(self):
        self.assert_refused(call('--preset', OPEN, 'a\nb\x1b[31m\x85c'))
        self.assertNotIn('\x1b', call('--preset', OPEN, 'a\x1b[31m')[2])

    def test_as_a_process(self):
        for arguments in (['--preset', 'garage'], ['--preset', OPEN, '--ambient-c', 'nan'], []):
            done = run(*arguments)
            self.assert_refused((done.returncode, done.stdout, done.stderr))


class Limits(Case):
    """The limits are inclusive, and those of the advisors."""

    def rack(self, option, field, limits, below, above):
        self.limits(option, limits, below, above, lambda report: report['inputs']['ventilation'][field])

    def test_ambient(self):
        self.rack('--ambient-c', 'ambient_c', (-20, 60), -20.01, 60.01)

    def test_target(self):
        self.rack('--target-c', 'target_max_internal_c', (25, 50), 24.99, 50.01)

    def test_cabinet(self):
        for side in ('width', 'height', 'depth'):
            self.rack(f'--cabinet-{side}-mm', f'cabinet_{side}_mm', (10, 10_000), 9.99, 10_000.1)

    def test_vent_area(self):
        self.rack('--vent-area-cm2', 'vent_area_cm2', (0.1, 100_000), 0.09, 100_001)

    def test_fan_cfm(self):
        self.rack('--fan-cfm', 'fan_cfm', (0.1, 100_000), 0, 100_001)

    def test_fan_count(self):
        self.rack('--fan-count', 'fan_count', (1, 64), 0, 65)

    def test_fan_dba(self):
        self.rack('--fan-dba', 'fan_dba_at_1m', (0, 120), -0.1, 120.1)

    def test_duty_cycle(self):
        self.limits('--duty-cycle', (0, 1), -0.01, 1.01,
                    lambda report: report['inputs']['thermal']['devices'][0]['duty_cycle'])

    def test_breaker_amps(self):
        self.limits('--breaker-amps', (5, 20), 4.99, 20.01, lambda report: report['inputs']['circuit']['breaker_amps'])

    def test_length(self):
        self.limits('--length-m', (0.5, 150), 0.49, 150.1, lambda report: report['inputs']['circuit']['length_m'])

    def test_dust_collector(self):
        self.limits('--dust-collector', (0.1, 10_000), 0.09, 10_001,
                    lambda report: report['inputs']['circuit']['loads'][-1]['continuous_watts'])


class Audits(Case):
    def test_audits_confirm_every_preset(self):
        for name in STATUS:
            report = self.report(name)
            for section in SECTIONS[:2]:
                audit = thermal.audit_rack_thermal_plan({'inputs': report['inputs'][section],
                                                         'result': report['sections'][section]['result']})
                self.assertTrue(audit['ok'], audit['violations'])
            audit = power.audit_power_plan(report['sections']['circuit']['result'])
            self.assertTrue(planner.power_audit_genuine(audit), audit['violations'])

    def test_a_result_that_the_thermal_audit_rejects_is_a_fail(self):
        real = thermal.plan_cabinet_ventilation

        with mock.patch.object(planner.thermal, 'audit_rack_thermal_plan', side_effect=lambda payload: {
                'ok': payload['result']['kind'] != 'cabinet_ventilation', 'violations': ['does not match']}):
            report = planner.build_report(OPEN, {})
        self.assertIs(thermal.plan_cabinet_ventilation, real)
        self.assertEqual((report['status'], report['exit_code']), ('FAIL', 1))
        self.assertEqual(report['sections']['ventilation']['audit_violations'], ['does not match'])
        self.assertIn('[FAIL] audit: does not match', planner.as_table(report))

    def test_a_closed_cabinet_that_the_audit_rejects_is_not_softened(self):
        with mock.patch.object(planner.thermal, 'audit_rack_thermal_plan', side_effect=lambda payload: {
                'ok': payload['result']['kind'] != 'rack_heat_load', 'violations': ['does not match']}):
            report = planner.build_report(CLASS_AB, {})
        self.assertEqual((report['sections']['thermal']['counts_as'], report['status']), ('FAIL', 'FAIL'))

    def test_a_forged_circuit_is_a_fail(self):
        real = power.evaluate_circuit_budget
        with mock.patch.object(planner.power, 'evaluate_circuit_budget',
                               side_effect=lambda **inputs: {**real(**inputs), 'verdict': 'pass'}):
            with mock.patch.object(planner.power, 'audit_power_plan', return_value={
                    'checks': [{'name': 'results', 'status': 'fail'}], 'violations': ['forged']}):
                report = planner.build_report(OPEN, {})
        self.assertEqual(report['sections']['circuit']['status'], 'FAIL')
        self.assertEqual(report['status'], 'FAIL')

    def test_an_unknown_status_word_is_a_fail(self):
        self.assertEqual([planner.to_status(word) for word in ('pass', 'warn', 'fail', 'fine', None, 1)],
                         ['PASS', 'WARN', 'FAIL', 'FAIL', 'FAIL', 'FAIL'])


class SideEffects(Case):
    def test_only_the_standard_library_and_the_advisors(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module.split('.')[0])
        self.assertEqual(names, {'argparse', 'json', 'math', 'pathlib', 'sys', 'garage_audio'})

    def test_no_file_network_or_process(self):
        blocked = AssertionError('side effect')
        with mock.patch('builtins.open', side_effect=blocked), mock.patch('socket.socket', side_effect=blocked), \
                mock.patch('subprocess.Popen', side_effect=blocked), mock.patch('os.open', side_effect=blocked):
            for name, status in STATUS.items():
                self.assertEqual(call('--preset', name)[0], 1 if status == 'FAIL' else 0)

    def test_from_another_directory_which_stays_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--preset', OPEN, '--json', cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(done.stdout, call('--preset', OPEN, '--json')[1])
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_no_bytecode_is_written(self):
        with tempfile.TemporaryDirectory() as folder:       # a copy, so that other runs cannot disturb the test
            root = Path(folder)
            files = ['examples/rack-thermal/plan_garage_rack.py',
                     *(f'garage_audio/{name}.py' for name in ('__init__', 'power_grounding_advisor',
                                                             'rack_thermal_advisor'))]
            for name in files:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes((ROOT / name).read_bytes())
            done = run('--preset', OPEN, script=root / files[0], cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(sorted(str(path.relative_to(root)) for path in root.rglob('*') if path.is_file()),
                             sorted(files))


if __name__ == '__main__':
    unittest.main()
