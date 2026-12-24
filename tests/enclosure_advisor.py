"""Speaker enclosures: the engine, and the three Ops MCP tools through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the dashboard.
Nothing here opens a sound device or a network socket. The expected numbers are worked out here from the formulas, not
taken from the module. Run it with PYTHONPATH=. python3 -B tests/enclosure_advisor.py.
"""
import ast
import contextlib
import copy
import importlib.util
import inspect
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
from garage_audio import enclosure_advisor as ea
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, enclosure_ops, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema, validate

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

NAN, INF = math.nan, math.inf
NOT_NUMBERS = (True, False, NAN, INF, -INF, '8', '', [8], {}, 10 ** 400, -10 ** 400)  # None is "not given"
SOUND_SPEED = 343.0
PRESETS = ('mini_workshop_5in', 'compact_bookshelf_6in', 'garage_two_way_8in', 'pa_midbass_10in', 'sealed_sub_12in',
           'ported_sub_15in')
REQUIRED = ('fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm', 'pe_watts', 're_ohm', 'sensitivity_db_1w1m')
DRIVER = {'fs_hz': 28, 'qts': 0.45, 'vas_liters': 60, 'sd_cm2': 480, 'xmax_mm': 14, 'pe_watts': 300, 're_ohm': 3.4,
          'sensitivity_db_1w1m': 86}
TUBE = {'port_diameter_mm': 125}
SLOT = {'port_width_mm': 300, 'port_height_mm': 40}
SEALED = {'preset': 'sealed_sub_12in', 'alignment': 'sealed', 'vb_liters': 41, 'input_power_watts': 75}
PORTED = {'preset': 'ported_sub_15in', 'alignment': 'ported', 'vb_liters': 150, 'fb_hz': 24, 'port': TUBE,
          'input_power_watts': 100, 'subsonic_hpf_hz': 19.2}
PAIR = [{'name': 'closed', 'preset': 'sealed_sub_12in'}, {'name': 'vented', 'preset': 'ported_sub_15in'}]
OVERDRIVEN = {'name': 'overdriven', 'preset': 'garage_two_way_8in', 'input_power_watts': 150}

DESIGN, COMPARE, AUDIT = NAMES = ('enclosure_design', 'enclosure_compare', 'enclosure_audit')
FIELDS = {DESIGN: set(inspect.signature(ea.design_enclosure).parameters),
          COMPARE: set(inspect.signature(ea.compare_enclosures).parameters), AUDIT: {'plan'}}
NEEDED = {DESIGN: [], COMPARE: ['candidates'], AUDIT: ['plan']}
VALID = {DESIGN: PORTED, COMPARE: {'candidates': PAIR}, AUDIT: {'plan': PORTED}}
RESULTS = {DESIGN: 'design', COMPARE: 'comparison', AUDIT: 'audit'}


def without(data, *keys):
    return {name: value for name, value in data.items() if name not in keys}


def replaced(value, path, new):
    """A deep copy with the value at ``path`` replaced."""
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


def nested(depth):
    leaf = 0
    for _ in range(depth):
        leaf = {'a': leaf}
    return leaf


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


def helmholtz(area_m2, vb_liters, length_mm, end_mm):
    """The tuning in Hz of ports with this total area; both lengths are those of one port."""
    return SOUND_SPEED / (2 * math.pi) * math.sqrt(area_m2 / (vb_liters * 1e-3 * (length_mm + end_mm) * 1e-3))


class Case(unittest.TestCase):
    def near(self, value, expected, relative=1e-3):
        self.assertAlmostEqual(value, expected, delta=abs(expected) * relative)

    def nothing_applied(self, value):
        """The marks are False wherever they occur, and the whole result is strict JSON."""
        json.dumps(value, allow_nan=False)
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for name in ('applied', 'live_sound_changed', 'playback_started'):
                    self.assertIs(item.get(name, False), False)
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)

    def consistent(self, report):
        """What holds for every design and every audit."""
        self.nothing_applied(report)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertIs(report['ok'], True)
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual([check['name'] for check in report['checks']], list(ea.CHECKS))
        found = set(statuses(report).values())
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        self.assertEqual(report['verdict'], next((name for name in ('fail', 'warn') if name in found), 'pass'))
        self.assertIs(report['safe'], report['verdict'] != 'fail')
        self.assertEqual((bool(report['violations']), bool(report['warnings'])), ('fail' in found, 'warn' in found))
        self.assertTrue(report['recommendations'] or report['verdict'] == 'pass')
        self.assertIn('Read-only', report['safety_note'])
        return report

    def design(self, preset=None, **args):
        before = repr(args)
        report = self.consistent(ea.design_enclosure(preset, **args))
        self.assertEqual(repr(args), before)
        return report

    def audit(self, plan):
        return self.consistent(ea.audit_enclosure_plan(plan))

    def fails(self, plan, check, text=''):
        report = self.audit(plan)
        self.assertEqual((report['verdict'], statuses(report)[check]), ('fail', 'fail'), report['checks'])
        self.assertIn(text, ' '.join(report['violations']))
        return report

    def refused(self, text, code='invalid_argument', function=ea.design_enclosure, **args):
        with self.assertRaises(ea.EnclosureAdvisorError) as caught:
            function(**args)
        self.assertEqual(ea.error_payload(caught.exception), {'code': code, 'message': str(caught.exception)})
        self.assertIn(text, str(caught.exception))
        return str(caught.exception)


class Presets(Case):
    def test_all_exist_with_the_required_values(self):
        self.assertEqual(tuple(ea.DRIVER_PRESETS), PRESETS)
        self.assertEqual(ea.REQUIRED_DRIVER_FIELDS, REQUIRED)
        for name, preset in ea.DRIVER_PRESETS.items():
            with self.subTest(name=name):
                self.assertTrue(preset['description'])
                self.assertIn(preset['alignment'], ea.ALIGNMENTS)
                for field in REQUIRED:
                    self.assertIs(type(preset[field]), float)
                    self.assertGreater(preset[field], 0)

    def test_each_one_sealed_and_ported(self):
        for name in PRESETS:
            for alignment in ea.ALIGNMENTS:
                with self.subTest(name=name, alignment=alignment):
                    report = self.design(name, alignment=alignment)
                    self.assertEqual((report['verdict'], report['alignment']), ('pass', alignment))
                    self.assertEqual(report['port'] is None, alignment == 'sealed')
                    self.assertEqual(report['subsonic_hpf_hz'] is None, alignment == 'sealed')
                    self.assertEqual(self.audit(report)['verdict'], 'pass')
            self.assertEqual(self.design(name)['alignment'], ea.DRIVER_PRESETS[name]['alignment'])

    def test_the_sensitivity_fits_the_other_values(self):
        """eta0 = 4 pi^2 / c^3 * fs^3 * Vas / Qes, and 1 acoustic watt into half space is 112.1 dB at 1 m."""
        for name, preset in ea.DRIVER_PRESETS.items():
            qes = preset['qts'] * preset['qms'] / (preset['qms'] - preset['qts'])
            eta = 4 * math.pi ** 2 / SOUND_SPEED ** 3 * preset['fs_hz'] ** 3 * preset['vas_liters'] / 1000 / qes
            level = 112.1 + 10 * math.log10(eta)
            with self.subTest(name=name):
                self.assertAlmostEqual(self.design(name)['driver']['calculated_sensitivity_db'], level, places=1)
                self.assertLess(abs(level - preset['sensitivity_db_1w1m']), 2)

    def test_a_driver_value_wins_over_the_preset(self):
        report = self.design('sealed_sub_12in', driver={'xmax_mm': 9, 'name': ' mine '}, vb_liters=41)
        self.assertEqual((report['driver']['xmax_mm'], report['driver']['name'], report['driver']['fs_hz']), (9, 'mine', 28))
        self.assertNotIn('qms', self.design('sealed_sub_12in', driver={'qts': 0.5})['inputs']['driver'])
        self.assertNotIn('driver', report['defaults_used'])


class Sealed(Case):
    def test_against_a_calculation_by_hand(self):
        for preset, vb in (('sealed_sub_12in', 20), ('sealed_sub_12in', 41), ('sealed_sub_12in', 200),
                           ('garage_two_way_8in', 15), ('mini_workshop_5in', 3)):
            driver = ea.DRIVER_PRESETS[preset]
            rise = math.sqrt(driver['vas_liters'] / vb + 1)
            fc, qtc = driver['fs_hz'] * rise, driver['qts'] * rise
            part = 1 / qtc ** 2 - 2
            f3 = fc * math.sqrt((part + math.sqrt(part ** 2 + 4)) / 2)
            with self.subTest(preset=preset, vb=vb):
                report = self.design(preset, alignment='sealed', vb_liters=vb)
                self.near(report['fc_hz'], fc)
                self.near(report['qtc'], qtc)
                self.near(report['f3_hz'], f3)
                self.near(report['alpha'], driver['vas_liters'] / vb)

    def test_known_numbers(self):
        # Vas / Vb = 3 doubles both: 28 to 56 Hz, and 0.45 to 0.9.
        report = self.design('sealed_sub_12in', vb_liters=20)
        self.assertEqual((report['fc_hz'], report['qtc']), (56, 0.9))
        # Butterworth: f3 is fc.
        flat = self.design(driver={**DRIVER, 'qts': math.sqrt(0.5) / 2}, vb_liters=20)
        self.near(flat['f3_hz'], 56)
        self.assertEqual(flat['response_peak_db'], 0)

    def test_the_labels(self):
        for qtc, label in ((0.5, 'critically_damped'), (0.59, 'critically_damped'), (0.61, 'bessel'), (0.67, 'bessel'),
                           (0.69, 'butterworth'), (0.707, 'butterworth'), (0.74, 'butterworth'), (0.76, 'underdamped'),
                           (1.1, 'underdamped')):
            with self.subTest(qtc=qtc):
                report = self.design('sealed_sub_12in', target_qtc=qtc)
                self.near(report['qtc'], qtc)
                self.assertEqual(report['alignment_label'], label)
                self.near(report['vb_liters'], 60 / ((qtc / 0.45) ** 2 - 1))
                self.assertEqual(statuses(report)['response'], 'warn' if qtc > 1 else 'pass')

    def test_the_peak_of_an_underdamped_cabinet(self):
        report = self.design('sealed_sub_12in', target_qtc=1.1)
        self.assertAlmostEqual(report['response_peak_db'], 20 * math.log10(1.1 ** 2 / math.sqrt(1.1 ** 2 - 0.25)), delta=0.02)

    def test_the_response_and_the_excursion(self):
        """The second-order high-pass, and x = 2 pi r p / (rho omega^2 Sd) from the level at 1 m."""
        report = self.design(**SEALED)
        fc, qtc = report['fc_hz'], report['qtc']
        for row in report['frequency_response']:
            ratio = (row['frequency_hz'] / fc) ** 2
            level = 20 * math.log10(ratio / math.sqrt((1 - ratio) ** 2 + ratio / qtc ** 2))
            self.assertAlmostEqual(row['response_db'], level, delta=0.02)
            self.assertEqual(row['response_with_hpf_db'], row['response_db'])
            pressure = 2e-5 * 10 ** ((report['driver']['calculated_sensitivity_db'] + level + 10 * math.log10(75)) / 20)
            omega = 2 * math.pi * row['frequency_hz']
            travel = math.sqrt(2) * pressure * 2 * math.pi / (1.204 * omega ** 2 * 480e-4) * 1000
            self.near(row['excursion_mm'], travel, 0.02)

    def test_there_is_no_port_and_no_required_filter(self):
        report = self.design(**SEALED)
        self.assertEqual([report[name] for name in ('port', 'fb_hz', 'port_velocity_mps', 'subsonic_hpf_hz')], [None] * 4)
        self.assertIs(report['subsonic_filter']['required'], False)
        self.assertEqual({name for name, status in statuses(report).items() if status == 'skipped'},
                         {'subsonic_filter', 'port_velocity', 'port_length'})
        filtered = self.design(**SEALED, subsonic_hpf_hz=20)
        self.assertLess(filtered['excursion']['peak_mm'], report['excursion']['peak_mm'])


class Ported(Case):
    def test_the_length_gives_the_tuning(self):
        one, slot = math.pi * 0.0625 ** 2, 0.3 * 0.04
        for port, area, count, factor in ((TUBE, one, 1, 0.732), ({**TUBE, 'flared': True}, one, 1, 0.85),
                                          ({'port_diameter_mm': 100, 'port_count': 2}, math.pi * 0.05 ** 2, 2, 0.732),
                                          (SLOT, slot, 1, 0.732), ({**SLOT, 'flared': True}, slot, 1, 0.85),
                                          ({'port_width_mm': 150, 'port_height_mm': 40, 'port_count': 2}, slot / 2, 2, 0.732)):
            with self.subTest(port=port):
                report = self.design(**{**PORTED, 'port': port})
                part = report['port']
                end = 2 * factor * math.sqrt(area / math.pi) * 1000
                self.assertAlmostEqual(part['end_correction_mm'], end, delta=0.06)
                self.near(part['total_area_cm2'], area * count * 1e4)
                self.assertAlmostEqual(helmholtz(area * count, 150, part['length_mm'], end), 24, delta=0.02)
                self.assertAlmostEqual(part['actual_tuning_hz'], 24, delta=0.02)
                self.assertEqual(part['length_mm'], part['required_length_mm'])
                self.assertEqual(part['shape'], 'slot' if 'port_width_mm' in port else 'circular')
                self.assertEqual((part['port_count'], part['flared']), (count, port.get('flared', False)))

    def test_shape_count_and_flare(self):
        def length(**port):
            return self.design(**{**PORTED, 'port': port})['port']['length_mm']
        round_one = length(port_diameter_mm=100)
        side = 50 * math.sqrt(math.pi)      # a square of the same area
        self.assertAlmostEqual(length(port_width_mm=side, port_height_mm=side), round_one, delta=0.1)
        self.assertGreater(length(port_diameter_mm=100, port_count=2), 2 * round_one)
        self.assertLess(length(port_diameter_mm=100, flared=True), round_one)

    def test_a_stated_length_decides_the_tuning(self):
        port = {**TUBE, 'port_length_mm': 300}
        report = self.design(**{**without(PORTED, 'fb_hz', 'subsonic_hpf_hz'), 'port': port})
        tuning = helmholtz(math.pi * 0.0625 ** 2, 150, 300, 2 * 0.732 * 62.5)
        self.assertAlmostEqual(report['fb_hz'], tuning, delta=0.05)
        self.assertEqual((report['port']['length_mm'], statuses(report)['port_length']), (300, 'pass'))
        self.assertAlmostEqual(report['subsonic_hpf_hz'], 0.8 * tuning, delta=0.1)

    def test_a_stated_length_that_misses_the_tuning(self):
        needed = self.design(**PORTED)['port']['length_mm']
        for part, status in ((1, 'pass'), (0.95, 'pass'), (0.85, 'warn'), (0.5, 'fail')):
            with self.subTest(part=part):
                port = {**TUBE, 'port_length_mm': needed * part}
                self.assertEqual(statuses(self.design(**{**PORTED, 'port': port}))['port_length'], status)

    def test_the_length_of_the_port_decides_what_is_safe(self):
        """F-01: 105.6 mm tunes this cabinet to 45.28 Hz, whatever is stated within the 15 % that only warn."""
        port = {'port_diameter_mm': 75, 'port_count': 1, 'flared': False, 'port_length_mm': 105.6}
        plan = {'preset': 'garage_two_way_8in', 'alignment': 'ported', 'vb_liters': 40, 'input_power_watts': 15, 'fb_hz': 40,
                'subsonic_hpf_hz': 26.1, 'port': port}
        tuning = helmholtz(math.pi * 0.0375 ** 2, 40, 105.6, 2 * 0.732 * 37.5)
        self.near(tuning, 45.28)
        report = self.fails(plan, 'subsonic_filter', 'is too low for a tuning of 45.28 Hz: it must be at least 29.4 Hz')
        self.assertEqual(statuses(report)['port_length'], 'warn')
        self.fails({**plan, 'input_power_watts': 25}, 'subsonic_filter', 'at least 29.4 Hz')      # as in the review
        exact = self.design(**{**plan, 'fb_hz': tuning})
        for stated in (40, 43, 47, 51):
            with self.subTest(stated=stated):
                design = self.design(**{**plan, 'fb_hz': stated})
                self.assertEqual((design['fb_hz'], design['verdict']), (stated, 'fail'))
                for name in ('f3_hz', 'excursion', 'power', 'port_velocity_mps', 'subsonic_filter', 'frequency_response'):
                    self.assertEqual(design[name], exact[name])

    def test_the_default_filter_follows_the_length_of_the_port(self):
        """The filter that is filled in is 0.8 times the tuning that the port really gives, not times a stated fb_hz."""
        port = {'port_diameter_mm': 75, 'port_count': 1, 'flared': False, 'port_length_mm': 105.6}
        plan = {'preset': 'garage_two_way_8in', 'alignment': 'ported', 'vb_liters': 40, 'input_power_watts': 15, 'port': port}
        tuning = helmholtz(math.pi * 0.0375 ** 2, 40, 105.6, 2 * 0.732 * 37.5)
        exact = self.design(**plan)
        for stated in (40, 43, 47, 51):
            with self.subTest(stated=stated):
                design = self.design(**{**plan, 'fb_hz': stated})
                self.assertIn('subsonic_hpf_hz', design['defaults_used'])
                self.assertAlmostEqual(design['subsonic_hpf_hz'], 0.8 * tuning, delta=0.1)
                self.assertEqual(statuses(design)['subsonic_filter'], 'pass')
                self.assertEqual(design['subsonic_filter']['recommended_hz'], design['subsonic_hpf_hz'])
                for name in ('subsonic_hpf_hz', 'excursion', 'power', 'port_velocity_mps', 'frequency_response'):
                    self.assertEqual(design[name], exact[name])
                self.assertEqual(statuses(ea.audit_enclosure_plan(design))['structure'], 'pass')
        # Far outside the limits of fb_hz the filter stays a value that a plan may state, and is never called safe.
        for wide in ({'port_diameter_mm': 5, 'port_length_mm': 5000}, {'port_diameter_mm': 1000, 'port_length_mm': 1}):
            with self.subTest(port=wide):
                design = self.design(**{**plan, 'fb_hz': 40, 'port': wide})
                self.assertTrue(5 <= design['subsonic_hpf_hz'] <= 200)
                self.assertFalse(design['safe'])
                self.assertEqual(statuses(ea.audit_enclosure_plan(design))['structure'], 'pass')

    def test_a_tuning_that_is_far_off(self):
        """F-01: far outside the limits of fb_hz the report is still finite, and never safe."""
        for port in ({'port_diameter_mm': 5, 'port_length_mm': 5000}, {'port_diameter_mm': 1000, 'port_length_mm': 1},
                     {'port_diameter_mm': 1000, 'port_count': 8, 'port_length_mm': 1}):
            for vb in (0.5, 150, 3000):
                for fb in (10, 24, 200):
                    with self.subTest(port=port, vb=vb, fb=fb):
                        report = self.audit({**PORTED, 'vb_liters': vb, 'fb_hz': fb, 'port': port})
                        self.assertIs(report['safe'], False)
                        self.assertEqual(statuses(report)['structure'], 'pass')

    def test_port_velocity(self):
        quiet = self.design(**PORTED)
        self.assertLess(quiet['port_velocity_mps'], 17)
        for diameter, status in ((125, 'pass'), (100, 'warn'), (75, 'fail'), (50, 'fail')):
            with self.subTest(diameter=diameter):
                report = self.design(**{**PORTED, 'port': {'port_diameter_mm': diameter}})
                velocity = report['port_velocity_mps']
                self.assertEqual(statuses(report)['port_velocity'], status)
                self.assertEqual(status, 'fail' if velocity > 25 else 'warn' if velocity > 17 else 'pass')
                self.near(velocity, quiet['port_velocity_mps'] * (125 / diameter) ** 2)   # the same air, another area
                self.near(report['port']['peak_velocity_mach'], velocity / SOUND_SPEED)
        self.assertEqual((quiet['port']['warn_above_mps'], quiet['port']['fail_above_mps']), (17, 25))

    def test_port_velocity_and_power(self):
        """The velocity follows the voltage. Each limit is crossed at the power that the report names."""
        report = self.design(**PORTED)
        self.near(self.design(**{**PORTED, 'input_power_watts': 25})['port_velocity_mps'], report['port_velocity_mps'] / 2)
        for watts, below, above in ((report['port']['quiet_power_watts'], 'pass', 'warn'),
                                    (report['power']['port_limit_watts'], 'warn', 'fail')):
            for power, status in ((watts, below), (watts + 0.02, above)):
                with self.subTest(power=power):
                    found = self.design(**{**PORTED, 'input_power_watts': power})
                    self.assertEqual(statuses(found)['port_velocity'], status)

    def test_the_velocity_near_the_tuning(self):
        """At the tuning the cone hardly moves, so the port makes the sound: v = 2 pi r p / (rho omega S)."""
        report = self.design(**{**PORTED, 'fb_hz': 25, 'subsonic_hpf_hz': 5})
        row = next(row for row in report['frequency_response'] if row['frequency_hz'] == 25)
        level = report['driver']['calculated_sensitivity_db'] + row['response_with_hpf_db'] + 20
        flow = math.sqrt(2) * 2e-5 * 10 ** (level / 20) / (1.204 * 25)
        self.near(flow / (math.pi * 0.0625 ** 2), report['port_velocity_mps'], 0.15)

    def test_the_recommended_filter(self):
        for name in PRESETS:
            with self.subTest(name=name):
                report = self.design(name, alignment='ported')
                part, fb = report['subsonic_filter'], report['fb_hz']
                self.assertTrue(0.75 * fb <= part['recommended_hz'] <= 0.85 * fb)
                self.assertEqual((part['required'], part['slope_db_per_octave'], part['type']), (True, 24, 'butterworth_24'))
                self.assertEqual((part['frequency_hz'], report['subsonic_hpf_hz']), (part['recommended_hz'],) * 2)
                for value, factor in zip(part['recommended_range_hz'], (0.75, 0.85)):
                    self.assertAlmostEqual(value, factor * fb, delta=0.006)

    def test_the_range_of_the_filter(self):
        for factor, status in ((0.6, 'fail'), (0.649, 'fail'), (0.65, 'warn'), (0.74, 'warn'), (0.75, 'pass'), (0.8, 'pass'),
                               (0.85, 'pass'), (0.86, 'warn'), (1.2, 'warn')):
            with self.subTest(factor=factor):
                report = self.design(**{**PORTED, 'subsonic_hpf_hz': 24 * factor})
                self.assertEqual(statuses(report)['subsonic_filter'], status)

    def test_the_filter_types(self):
        for kind, gain in (('butterworth_24', lambda r: r / math.sqrt(1 + r * r)), ('linkwitz_riley_24', lambda r: r / (1 + r))):
            report = self.design(**PORTED, subsonic_hpf_type=kind)
            for row in report['frequency_response'][:4]:
                with self.subTest(kind=kind, frequency=row['frequency_hz']):
                    loss = 20 * math.log10(gain((row['frequency_hz'] / 19.2) ** 4))
                    self.assertAlmostEqual(row['response_with_hpf_db'] - row['response_db'], loss, delta=0.02)

    def test_the_filter_holds_the_cone(self):
        for name in PRESETS:
            with self.subTest(name=name):
                part = self.design(name, alignment='ported')['excursion']
                self.assertGreater(part['peak_without_hpf_mm'], 1.5 * part['peak_mm'])
        rows = {row['frequency_hz']: row for row in self.design('mini_workshop_5in')['frequency_response']}
        self.assertGreater(rows[20]['excursion_without_hpf_mm'], 50 * rows[20]['excursion_mm'])
        # The bare cone moves least near the tuning of 67 Hz, and far more below it.
        self.assertGreater(rows[31.5]['excursion_without_hpf_mm'], 3 * rows[63]['excursion_without_hpf_mm'])
        self.assertGreater(rows[31.5]['max_power_watts'], rows[31.5]['max_power_without_hpf_watts'])

    def test_a_port_that_cannot_be_built(self):
        for port, text in (({'port_diameter_mm': 200}, 'mm deep inside'), ({'port_diameter_mm': 40}, 'too short to build'),
                           ({'port_diameter_mm': 10}, 'No port of this area'),
                           ({**TUBE, 'port_length_mm': 5}, 'too short to build')):
            with self.subTest(port=port):
                report = self.design(**{**PORTED, 'port': port})
                self.assertEqual(statuses(report)['port_length'], 'fail')
                self.assertIn(text, ' '.join(report['violations']))
        wide = self.design(**{**PORTED, 'port': {'port_width_mm': 1000, 'port_height_mm': 12}})
        self.assertEqual(statuses(wide)['cabinet'], 'fail')


class Limits(Case):
    def test_heat(self):
        for watts, status in ((300, 'pass'), (300.1, 'fail')):
            self.assertEqual(statuses(self.design(**{**SEALED, 'input_power_watts': watts}))['thermal_power'], status)

    def test_excursion_in_and_below_the_usable_range(self):
        sealed = self.design('garage_two_way_8in', alignment='sealed', input_power_watts=100)
        self.assertEqual((statuses(sealed)['cone_excursion'], sealed['excursion']['usable_from_hz']), ('fail', sealed['f3_hz']))
        ported = self.design('garage_two_way_8in', input_power_watts=100)
        self.assertEqual((statuses(ported)['cone_excursion'], ported['excursion']['usable_from_hz']), ('fail', ported['fb_hz']))
        for report in (sealed, ported):
            self.assertGreater(report['excursion']['peak_in_usable_range_mm'], report['excursion']['xmax_mm'])
        below = self.design('sealed_sub_12in', input_power_watts=300)       # only at 10 Hz, far below f3
        self.assertEqual(statuses(below)['cone_excursion'], 'fail')
        self.assertLess(below['excursion']['peak_in_usable_range_mm'], 14)

    def test_excursion_below_the_usable_range_fails(self):
        """F-03: the two cabinets of the review, that move too far only below the tuning and below f3."""
        ported = {'preset': 'ported_sub_15in', 'alignment': 'ported', 'vb_liters': 250, 'fb_hz': 20, 'subsonic_hpf_hz': 13.0,
                  'port': {'port_diameter_mm': 150, 'port_count': 2}, 'input_power_watts': 400}
        sealed = {'preset': 'garage_two_way_8in', 'alignment': 'sealed', 'vb_liters': 12, 'input_power_watts': 70}
        for plan, peak, xmax, where in ((ported, 22.4, 14, 'below its tuning'), (sealed, 7.2, 6.5, 'below f3')):
            with self.subTest(where=where):
                part = self.design(**plan)['excursion']
                self.assertAlmostEqual(part['peak_mm'], peak, delta=0.1)
                self.assertLess(part['peak_in_usable_range_mm'], xmax)
                self.assertLess(part['peak_at_hz'], part['usable_from_hz'])
                self.fails(plan, 'cone_excursion', f'{where}, above the {xmax:g} mm of xmax')

    def test_the_excursion_limit_is_the_limit(self):
        for name in PRESETS:
            for alignment in ea.ALIGNMENTS:
                design = self.design(name, alignment=alignment)
                watts = design['power']['excursion_limit_watts']
                for power, status in ((watts, 'pass'), (watts + 0.05, 'fail')):
                    with self.subTest(name=name, alignment=alignment, power=power):
                        again = self.audit({**design['inputs'], 'input_power_watts': power})
                        self.assertEqual(statuses(again)['cone_excursion'], status)

    def test_a_peak_below_10_hz(self):
        """F-06: a filter at 7.5 Hz lets the cone move most at 8 Hz."""
        plan = {'preset': 'ported_sub_15in', 'alignment': 'ported', 'vb_liters': 600, 'fb_hz': 10, 'subsonic_hpf_hz': 7.5,
                'port': {'port_diameter_mm': 150, 'port_count': 1}, 'input_power_watts': 140}
        design = self.design(**plan)
        self.assertAlmostEqual(design['excursion']['peak_at_hz'], 8, delta=0.2)
        self.near(design['excursion']['peak_mm'], 20.5, 0.01)
        self.near(design['power']['excursion_limit_watts'], 65, 0.02)
        self.fails(plan, 'cone_excursion', 'of xmax')

    def test_a_peak_above_500_hz(self):
        """F-06: x = x0 / sqrt((1 - r^2)^2 + (r / Qtc)^2) with r = f / fc, so the top is Qtc / sqrt(1 - 1 / (4 Qtc^2))."""
        driver = {'fs_hz': 100, 'qts': 1.0, 'vas_liters': 100, 'sd_cm2': 130, 'xmax_mm': 1.0, 'pe_watts': 50, 're_ohm': 6,
                  'sensitivity_db_1w1m': 88}
        plan = {'driver': driver, 'alignment': 'sealed', 'vb_liters': 1, 'input_power_watts': 50}
        design = self.design(**plan)
        self.near(design['fc_hz'], 100 * math.sqrt(101))
        self.near(design['excursion']['peak_at_hz'], design['fc_hz'], 0.01)
        qtc, rows = design['qtc'], design['frequency_response']
        rise = qtc / math.sqrt(1 - 1 / (4 * qtc ** 2))
        self.near(design['excursion']['peak_mm'], rows[0]['excursion_mm'] * rise, 0.01)
        self.near(design['excursion']['peak_mm'], 2.29, 0.01)
        self.fails(plan, 'cone_excursion', 'of xmax')

    def test_no_peak_is_missed(self):
        """F-06: against a much finer scan. Inductance and ports move a sharp peak away from fc and from the tuning."""
        base = {'fs_hz': 100, 'qts': 1.0, 'vas_liters': 100, 'sd_cm2': 130, 'xmax_mm': 1, 'pe_watts': 50, 're_ohm': 6,
                'sensitivity_db_1w1m': 100}
        for changes, vb, fb, hpf in (({}, 1, None, None), ({'le_mh': 2}, 1, None, None), ({'le_mh': 20}, 5, None, 20),
                                     ({}, 1, 60, 48), ({'le_mh': 2}, 0.5, 180, 130), ({'fs_hz': 25, 'qts': 1.4}, 2, 19, 14),
                                     ({'fs_hz': 25, 'qts': 0.3}, 100, 10, 7.5)):
            driver = {**base, **changes}
            motor = ea._motor(driver)
            finest = max(ea._respond(motor, vb, fb, f)[1] * ea._filter_gain(hpf, 'butterworth_24', f)
                         for f in (1.5 * 2 ** (step / 600) for step in range(7200)))
            args = {'alignment': 'ported', 'fb_hz': fb, 'port': {'port_diameter_mm': 50}} if fb else {'alignment': 'sealed'}
            report = self.design(driver=driver, vb_liters=vb, input_power_watts=1, subsonic_hpf_hz=hpf, **args)
            with self.subTest(changes=changes, vb=vb, fb=fb):
                self.assertGreater(report['excursion']['peak_mm'], 0.98 * 1000 * finest)

    def test_the_safe_power_is_safe(self):
        """A limit that was rounded up would fail its own check."""
        for name in PRESETS:
            for alignment in ea.ALIGNMENTS:
                with self.subTest(name=name, alignment=alignment):
                    first = self.design(name, alignment=alignment)
                    power = first['power']
                    limits = [power[key] for key in ('thermal_limit_watts', 'excursion_limit_watts', 'port_limit_watts')]
                    self.assertEqual(power['max_safe_power_watts'], min(value for value in limits if value is not None))
                    again = self.design(name, alignment=alignment, port=first['inputs']['port'],
                                        input_power_watts=first['max_safe_power_watts'])
                    self.assertEqual((again['safe'], statuses(again)['cone_excursion']), (True, 'pass'))
                    self.assertAlmostEqual(first['max_spl_db'], first['driver']['sensitivity_db_1w1m']
                                           + 10 * math.log10(first['max_safe_power_watts']), delta=0.02)

    def test_the_cabinet(self):
        for name in PRESETS:
            for alignment in ea.ALIGNMENTS:
                with self.subTest(name=name, alignment=alignment):
                    report = self.design(name, alignment=alignment)
                    box = report['cabinet']
                    sides = [box[f'{side}_mm'] for side in ('width', 'height', 'depth')]
                    self.near(math.prod(sides) / 1e6, box['gross_volume_liters'], 2e-3)
                    self.assertAlmostEqual(box['gross_volume_liters'], box['net_volume_liters']
                                           + box['driver_displacement_liters'] + box['port_displacement_liters'], places=3)
                    self.assertEqual(box['net_volume_liters'], report['vb_liters'])
                    sides.sort()
                    self.assertGreater(sides[1] / sides[0], 1.1)
                    self.assertGreater(sides[2] / sides[1], 1.1)
                    self.assertGreaterEqual(min(box['width_mm'], box['height_mm']), box['driver_frame_mm'])
                    if alignment == 'ported':
                        self.assertGreater(box['port_displacement_liters'], 0)
                        self.assertLess(report['port']['length_mm'], box['depth_mm'])

    def test_a_driver_that_does_not_fit(self):
        self.assertEqual(statuses(self.design('ported_sub_15in', alignment='sealed', vb_liters=10))['cabinet'], 'warn')

    def test_a_sensitivity_that_does_not_fit(self):
        self.assertEqual(statuses(self.design(driver={**DRIVER, 'sensitivity_db_1w1m': 95}))['driver'], 'warn')


class Validation(Case):
    def test_numbers(self):
        limits = {'vb_liters': (0.4, 3001), 'fb_hz': (9.9, 201), 'input_power_watts': (0.09, 10_001),
                  'subsonic_hpf_hz': (4.9, 201)}
        for name, outside in limits.items():
            for value in (*NOT_NUMBERS, 0, -1, *outside):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.refused(name, **{**PORTED, name: value})
        for value in (*NOT_NUMBERS, 0, -1, 0.49, 1.21):
            with self.subTest(value=repr(value)[:20]):
                self.refused('target_qtc', preset='sealed_sub_12in', target_qtc=value)

    def test_driver_numbers(self):
        for name in (*REQUIRED, 'qes', 'qms', 'le_mh'):
            for value in (*NOT_NUMBERS, -1, 1e9, *(() if name == 'le_mh' else (0,))):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.refused(f'driver.{name}', driver={**DRIVER, name: value})

    def test_the_driver(self):
        self.assertIs(self.design(driver=DRIVER)['safe'], True)
        for name in REQUIRED:
            for driver in (without(DRIVER, name), {**DRIVER, name: None}):
                self.refused(f'is missing {name}', driver=driver)
        self.refused('needs a preset, a driver or both')
        self.refused('is missing', driver={})
        for driver in ([], 'woofer', 5, True, [DRIVER]):
            self.refused('driver: must be an object', driver=driver)
        for name in ('', ' ', 'x' * 65, 'a\nb', 5, True, []):
            self.refused('driver.name', driver={**DRIVER, 'name': name})
        self.refused('driver.qms: must be above qts', driver={**DRIVER, 'qms': 0.4})
        self.refused('does not match qes and qms', driver={**DRIVER, 'qes': 0.9, 'qms': 6})
        self.design(driver={**DRIVER, 'qes': 0.4865, 'qms': 6, 'le_mh': 1.5, 'name': 'woofer'})

    def test_a_q_that_is_worked_out_has_the_same_limits(self):
        """F-02: a qms just above qts gave a qes of 1225, a motor without force that moves neither the cone nor the air."""
        values = {name: ea.DRIVER_PRESETS['ported_sub_15in'][name] for name in REQUIRED}
        plan = {**without(PORTED, 'preset'), 'port': {'port_diameter_mm': 100}, 'input_power_watts': 400}
        self.fails({**plan, 'driver': {**values, 'qms': 6}}, 'port_velocity', 'above 25 m/s')
        for changes, field in (({'qms': 0.3501}, 'driver.qes'), ({'qms': 0.3626}, 'driver.qes'), ({'qes': 0.3501}, 'driver.qms'),
                               ({'qts': 0.1, 'qes': 5}, 'driver.qms')):
            driver = {**values, **changes}
            with self.subTest(changes=changes):
                self.refused(f'{field}: must be a number from', driver=driver)
                self.assertIsNone(self.fails({**plan, 'driver': driver}, 'structure', field)['recalculated'])
                self.refused(field, preset='ported_sub_15in', driver=changes)
        for changes in ({'qms': 0.363}, {'qes': 0.3525}, {'qts': 1.5}, {'qts': 0.1}):     # just inside, and the default qms
            self.design(driver={**values, **changes}, vb_liters=150)

    def test_unknown_fields(self):
        for args in ({'driver': {**DRIVER, 'foo': 1}}, {'driver': {**DRIVER, 'foo': None}},
                     {**PORTED, 'port': {**TUBE, 'foo': 1}}):
            self.refused('.foo: unknown field', 'unknown_field', **args)
        self.refused('driver.1: unknown field', 'unknown_field', driver={**DRIVER, 1: 1})
        self.assertLess(len(self.refused('unknown field', 'unknown_field', driver={'x' * 10_000: 1})), 400)
        with self.assertRaises(TypeError):
            ea.design_enclosure('sealed_sub_12in', foo=1)

    def test_choices(self):
        for value in ('', 'sub', 'SEALED_SUB_12IN', 5, True, [], {}):
            self.refused('preset: must be one of', preset=value)
        for value in ('', 'bandpass', 'Sealed', 5, True, [], {}):
            self.refused('alignment: must be one of', preset='sealed_sub_12in', alignment=value)
        for value in ('', 'butterworth_12', 24, True, []):
            self.refused('subsonic_hpf_type: must be one of', **PORTED, subsonic_hpf_type=value)

    def test_the_port(self):
        for port in ({}, {'port_width_mm': 300}, {'port_height_mm': 40}, {**TUBE, **SLOT}, {**TUBE, 'port_width_mm': 300},
                     {'port_count': 2}, {'port_diameter_mm': None}):
            with self.subTest(port=port):
                self.refused('port: needs either port_diameter_mm, or', **{**PORTED, 'port': port})
        for name in ('port_diameter_mm', 'port_width_mm', 'port_height_mm', 'port_length_mm'):
            for value in (*NOT_NUMBERS, 0, -1, 5001):
                with self.subTest(name=name, value=repr(value)[:20]):
                    good = TUBE if name in ('port_diameter_mm', 'port_length_mm') else SLOT
                    self.refused(f'port.{name}', **{**PORTED, 'port': {**good, name: value}})
        for value in (0, 9, -1, 1.0, 2.5, True, '2', NAN, []):
            self.refused('port.port_count', **{**PORTED, 'port': {**TUBE, 'port_count': value}})
        for value in (0, 1, 'true', 'false', [], NAN):
            self.refused('port.flared', **{**PORTED, 'port': {**TUBE, 'flared': value}})
        for port in ([], 'tube', 125, True, [TUBE]):
            self.refused('port: must be an object', **{**PORTED, 'port': port})

    def test_contradictions(self):
        self.refused('fb_hz: is only for a ported', **SEALED, fb_hz=30)
        self.refused('port: is only for a ported', **SEALED, port=TUBE)
        self.refused('target_qtc: is only for a sealed', **PORTED, target_qtc=0.7)
        self.refused('target_qtc: not together with vb_liters', **SEALED, target_qtc=0.7)
        self.refused('needs subsonic_hpf_hz', **SEALED, subsonic_hpf_type='butterworth_24')
        self.refused('tunes the cabinet to', **{**without(PORTED, 'fb_hz'), 'port': {'port_diameter_mm': 5,
                                                                                    'port_length_mm': 5000}})

    def test_infeasible(self):
        self.refused('cannot be reached', 'infeasible', driver={**DRIVER, 'qts': 0.8})
        self.refused('cannot be reached', 'infeasible', driver={**DRIVER, 'qts': 0.6}, target_qtc=0.6)
        self.refused('is outside', 'infeasible', driver={**DRIVER, 'vas_liters': 0.2})


class Compare(Case):
    def compare(self, candidates, goal='balanced'):
        before = repr(candidates)
        result = ea.compare_enclosures(candidates, goal)
        self.assertEqual(repr(candidates), before)
        self.nothing_applied(result)
        self.assertEqual((result['applied'], result['live_sound_changed'], result['ok']), (False, False, True))
        rows = sorted(result['candidates'], key=lambda row: row['rank'])
        self.assertEqual([row['name'] for row in rows], result['ranking'])
        self.assertEqual([row['rank'] for row in rows], list(range(1, len(candidates) + 1)))
        safe = [row['safe'] for row in rows]
        self.assertEqual(safe, sorted(safe, reverse=True))
        self.assertEqual((result['best'], result['safe']), (rows[0]['name'] if safe[0] else None, safe[0]))
        return result, rows

    def test_the_number_of_candidates(self):
        for count in range(2, 7):
            self.assertEqual(len(self.compare([{'preset': 'sealed_sub_12in'}] * count)[1]), count)
        for bad in ([], PAIR[:1], [{'preset': 'sealed_sub_12in'}] * 7, None, {}, 'ab', 5):
            self.refused('candidates: must be a list of 2 to 6', function=ea.compare_enclosures, candidates=bad)

    def test_each_goal(self):
        candidates = [*PAIR, {'name': 'shelf', 'preset': 'compact_bookshelf_6in'}, {'name': 'pa', 'preset': 'pa_midbass_10in'}]
        keys = {'deepest_bass': lambda row: row['f3_hz'], 'compact': lambda row: row['vb_liters'],
                'max_spl': lambda row: -row['max_spl_db'], 'balanced': lambda row: -row['balance_score']}
        self.assertEqual(set(ea.GOALS), set(keys))
        for goal, key in keys.items():
            with self.subTest(goal=goal):
                result, rows = self.compare(candidates, goal)
                self.assertEqual(result['goal'], goal)
                self.assertEqual(rows, sorted(rows, key=key))
        self.assertEqual(self.compare(candidates, 'deepest_bass')[0]['best'], 'vented')
        self.assertEqual(self.compare(candidates, 'compact')[0]['best'], 'shelf')
        self.assertEqual(ea.compare_enclosures(candidates)['goal'], 'balanced')

    def test_the_balance(self):
        for row in self.compare(PAIR)[1]:
            score = row['max_spl_db'] / 6 - math.log2(row['f3_hz']) - math.log2(row['vb_liters']) / 2
            self.assertAlmostEqual(row['balance_score'], score, places=2)

    def test_an_unsafe_candidate_is_last(self):
        for goal in ea.GOALS:
            with self.subTest(goal=goal):
                result, rows = self.compare([OVERDRIVEN, *PAIR], goal)    # it would win for compact
                self.assertEqual(rows[-1]['name'], 'overdriven')
                self.assertTrue(rows[-1]['violations'])
                self.assertIn('Do not build as proposed: overdriven.', result['recommendations'])
        result, _ = self.compare([OVERDRIVEN, {**OVERDRIVEN, 'name': 'also'}])
        self.assertEqual((result['best'], result['safe']), (None, False))

    def test_the_rows_are_those_of_the_designs(self):
        for candidate, row in zip(PAIR, ea.compare_enclosures(PAIR)['candidates']):
            design = self.design(**without(candidate, 'name'))
            for name in ea.COMPARED:
                self.assertEqual(row[name], design[name])

    def test_refusals(self):
        for goal in ('', 'loudest', None, 5, True, []):
            self.refused('goal: must be one of', function=ea.compare_enclosures, candidates=PAIR, goal=goal)
        for bad, text, code in ((5, 'candidates[1]: must be an object', 'invalid_argument'),
                                ({}, 'candidates[1]: driver', 'invalid_argument'),
                                ({**PAIR[1], 'foo': 1}, 'candidates[1].foo', 'unknown_field'),
                                ({**PAIR[1], 'vb_liters': True}, 'candidates[1]: vb_liters', 'invalid_argument'),
                                ({**PAIR[1], 'port': {'a': 1}}, 'candidates[1]: port.a', 'unknown_field'),
                                ({**PAIR[1], 'name': 'closed'}, 'candidates[1].name: is used twice', 'invalid_argument'),
                                ({**PAIR[1], 'name': ''}, 'candidates[1].name', 'invalid_argument')):
            with self.subTest(bad=bad):
                self.refused(text, code, function=ea.compare_enclosures, candidates=[PAIR[0], bad])


class Audit(Case):
    def test_a_design_passes_its_own_audit(self):
        for args in (SEALED, PORTED, {**PORTED, 'port': {**SLOT, 'flared': True}}, {'driver': DRIVER},
                     {'preset': 'ported_sub_15in', 'driver': {'qts': 0.4, 'le_mh': 1}},
                     {**SEALED, 'subsonic_hpf_hz': 20, 'subsonic_hpf_type': 'linkwitz_riley_24'}):
            design = self.design(**args)
            self.assertIs(design['safe'], True)
            for plan in (design, design['inputs'], json.loads(json.dumps(design)), {'design': design, 'ok': True, 'safe': True}):
                with self.subTest(args=str(args)[:60]):
                    report = self.audit(plan)
                    self.assertEqual((report['verdict'], report['violations']), (design['verdict'], []))
                    self.assertEqual(report['recalculated'], {name: design[name] for name in ea.SUMMARY})
        for plan in (SEALED, PORTED):
            self.assertEqual(self.audit(plan)['verdict'], 'pass')

    def test_a_passed_in_verdict_does_not_count(self):
        bad = self.design(**{**PORTED, 'port': {'port_diameter_mm': 50}})
        self.assertIs(bad['safe'], False)
        claimed = {**bad, 'safe': True, 'verdict': 'pass', 'violations': [], 'warnings': [], 'checks': []}
        for plan in (claimed, {'design': claimed, 'ok': True, 'safe': True}, {**bad, 'violations': []}):
            report = self.fails(plan, 'port_velocity', 'm/s')
        self.assertEqual(statuses(report)['structure'], 'pass')     # texts are ignored, not compared
        self.fails(claimed, 'structure', 'safe, verdict')
        self.fails({'design': bad, 'safe': True}, 'structure', 'safe')

    def test_changed_results(self):
        design = self.design(**PORTED)
        for path, new in ((('f3_hz',), 15), (('port', 'length_mm'), 200), (('port_velocity_mps',), 5), (('port_velocity_mps',), None),
                          (('excursion', 'peak_mm'), 1), (('max_spl_db',), NAN), (('max_safe_power_watts',), 10 ** 400),
                          (('cabinet', 'depth_mm'), 900), (('subsonic_filter',), None), (('frequency_response',), []),
                          (('safe',), 1), (('driver', 'xmax_mm'), 30), (('port',), nested(5000)),
                          (('inputs', 'subsonic_hpf_hz'), 20), (('inputs', 'vb_liters'), 100)):
            with self.subTest(path=path):
                self.fails(replaced(design, path, new), 'structure')
        self.assertEqual(self.audit(replaced(design, ('max_spl_db',), round(design['max_spl_db'], 1)))['verdict'], 'pass')

    def test_marked_as_applied(self):
        design = self.design(**PORTED)
        for name in ('applied', 'live_sound_changed', 'playback_started'):
            for value in (True, None, 0, 'false'):
                for plan in ({**design, name: value}, {**PORTED, name: value}, {'design': design, name: value}):
                    self.fails(plan, 'structure', name)
        for version in (2, 1.0, True, None):
            self.fails({**design, 'schema_version': version}, 'structure', 'schema_version')

    def test_the_subsonic_filter(self):
        for plan in (without(PORTED, 'subsonic_hpf_hz'), {**PORTED, 'subsonic_hpf_hz': None},
                     {**without(PORTED, 'subsonic_hpf_hz'), 'subsonic_hpf_type': 'butterworth_24'}):
            self.fails(plan, 'subsonic_filter', 'has no subsonic high-pass filter')
        self.fails({**PORTED, 'subsonic_hpf_hz': 0.64 * 24}, 'subsonic_filter', 'is too low')
        self.assertEqual(self.audit({**PORTED, 'subsonic_hpf_hz': 0.7 * 24})['verdict'], 'warn')

    def test_other_failures(self):
        self.fails({**PORTED, 'port': {'port_diameter_mm': 75}}, 'port_velocity', 'above 25 m/s')
        self.fails({**PORTED, 'input_power_watts': 401}, 'thermal_power', 'above the 400 W')
        for alignment in ea.ALIGNMENTS:
            inputs = self.design('garage_two_way_8in', alignment=alignment)['inputs']
            self.fails({**inputs, 'input_power_watts': 100}, 'cone_excursion', 'of xmax')

    def test_port_lengths(self):
        self.fails({**PORTED, 'port': {**TUBE, 'port_length_mm': 2000}}, 'port_length', 'deep inside')
        self.fails({**PORTED, 'port': {'port_diameter_mm': 200}}, 'port_length', 'deep inside')
        self.fails({**PORTED, 'port': {'port_diameter_mm': 10}}, 'port_length', 'No port of this area')
        for length in (-100, 0):
            self.fails({**PORTED, 'port': {**TUBE, 'port_length_mm': length}}, 'structure', 'port.port_length_mm')

    def test_nothing_is_filled_in(self):
        for plan, names in ((SEALED, ('preset', 'alignment', 'vb_liters', 'input_power_watts')),
                            (PORTED, ('preset', 'alignment', 'vb_liters', 'input_power_watts', 'fb_hz', 'port'))):
            for name in names:
                for broken in (without(plan, name), {**plan, name: None}, {'inputs': without(plan, name)}):
                    with self.subTest(name=name):
                        report = self.fails(broken, 'structure', name)
                        self.assertIsNone(report['recalculated'])
                        self.assertEqual(set(list(statuses(report).values())[1:]), {'skipped'})

    def test_malformed_plans(self):
        cycle = {}
        cycle['design'] = cycle
        plans = [None, [], [PORTED], 'plan', 5, True, NAN, {}, {'inputs': None}, {'inputs': []}, {'inputs': {}}, {'design': None},
                 {'design': {}}, {'design': [PORTED]}, {'plan': PORTED}, {**PORTED, 'gain_db': 3}, {1: 2}, {None: None},
                 nested(5000), {'inputs': nested(5000)}, {**PORTED, 'port': nested(5000)}, {**PORTED, 'driver': nested(5000)},
                 {**PORTED, 'port': []}, {**PORTED, 'alignment': ['ported']}, {**PORTED, 'preset': {}},
                 {**PORTED, 'driver': 'woofer'}, {'design': PORTED, 'extra': 1}, cycle, object(), {10 ** 5000: 1}]
        plans += [{**PORTED, name: bad} for bad in (*NOT_NUMBERS, 0, -1)
                  for name in ('vb_liters', 'fb_hz', 'input_power_watts', 'subsonic_hpf_hz')]
        for index, plan in enumerate(plans):
            with self.subTest(index=index):
                report = self.consistent(ea.audit_enclosure_plan(plan))
                self.assertEqual((report['verdict'], statuses(report)['structure']), ('fail', 'fail'))
                self.assertIsNone(report['recalculated'])


class ToolCase(Case):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def call(self, tool, h=None, **args):
        h, before = h or fakes.Harness(self, fakes.READ_ONLY), repr(args)
        result = tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.assertEqual(set(result), {'ok', 'safe', RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        self.assertIs(result['safe'], result[RESULTS[tool]]['safe'])
        self.nothing_applied(result)
        self.silent(h)
        return result

    def denied(self, tool, code='invalid_argument', **args):
        h = fakes.Harness(self, fakes.READ_ONLY)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        self.silent(h)
        return caught.exception


class Tools(ToolCase):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                with self.subTest(name=name):
                    self.assertIs(listed[name]['enabled'], True)
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertIs(self.call(name, h, **VALID[name])['safe'], True)

    def test_same_result_as_the_engine(self):
        for args in (SEALED, PORTED, {'driver': DRIVER}, {**PORTED, 'port': {'port_diameter_mm': 50}}):
            design = ea.design_enclosure(**args)
            self.assertEqual(self.call(DESIGN, **args)['design'], design)
            self.assertEqual(self.call(AUDIT, plan=args)['audit'], ea.audit_enclosure_plan(args))
        self.assertEqual(self.call(COMPARE, candidates=PAIR, goal='compact')['comparison'],
                         ea.compare_enclosures(PAIR, 'compact'))

    def test_the_audit_takes_every_form_of_a_design(self):
        result = self.call(DESIGN, preset='ported_sub_15in')
        for plan in (result, result['design'], result['design']['inputs']):
            self.assertEqual(self.call(AUDIT, plan=plan)['audit']['verdict'], 'pass')

    def test_an_unsafe_cabinet_is_a_result(self):
        self.assertIs(self.call(DESIGN, **{**PORTED, 'input_power_watts': 500})['safe'], False)
        self.assertIs(self.call(COMPARE, candidates=[OVERDRIVEN, PAIR[0]])['safe'], True)
        self.assertIs(self.call(COMPARE, candidates=[OVERDRIVEN, {**OVERDRIVEN, 'name': 'b'}])['safe'], False)
        for plan in ({}, {'a': 1}, without(PORTED, 'subsonic_hpf_hz'), nested(50)):
            self.assertIs(self.call(AUDIT, plan=plan)['safe'], False)

    def test_wrong_types(self):
        text, number, item = (None, 5, True, [], {}), (None, True, '8', NAN, INF, [], {}), (None, [], 'a', 5, True)
        cases = {'preset': text, 'alignment': text, 'subsonic_hpf_type': text, 'driver': item, 'port': item,
                 **dict.fromkeys(('vb_liters', 'fb_hz', 'input_power_watts', 'subsonic_hpf_hz', 'target_qtc'), number)}
        self.assertEqual(set(cases), FIELDS[DESIGN])
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.denied(DESIGN, **{**PORTED, name: value}).message)
        for value in (None, {}, 'a', 5, [5, 5], [None, None], PAIR[:1], PAIR * 4):
            self.assertIn('candidates', self.denied(COMPARE, candidates=value).message)
        for value in (None, '', 'loudest', 5, []):
            self.assertIn('goal', self.denied(COMPARE, candidates=PAIR, goal=value).message)
        for value in (None, [], [PORTED], 'plan', 5, True, NAN):
            self.assertIn('plan', self.denied(AUDIT, plan=value).message)

    def test_inner_fields(self):
        for args, field, reason in (({'driver': {**DRIVER, 'foo': 1}}, 'driver.foo', 'unknown_field'),
                                    ({**PORTED, 'port': {**TUBE, 'foo': 1}}, 'port.foo', 'unknown_field'),
                                    ({'driver': {**DRIVER, 'qts': True}}, 'driver.qts', None),
                                    ({'driver': {**DRIVER, 'fs_hz': '28'}}, 'driver.fs_hz', None),
                                    ({'driver': without(DRIVER, 'xmax_mm')}, 'xmax_mm', None),
                                    ({**PORTED, 'port': {**TUBE, 'flared': 1}}, 'port.flared', None),
                                    ({**PORTED, 'port': {**TUBE, **SLOT}}, 'port', None),
                                    ({'driver': {**DRIVER, 'qts': 0.8}}, 'target_qtc', 'infeasible'), ({}, 'driver', None)):
            with self.subTest(field=field, reason=reason):
                error = self.denied(DESIGN, **args)
                self.assertIn(field, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})
                error = self.denied(COMPARE, candidates=[PAIR[0], args])
                self.assertIn('candidates[1]', error.message)
                self.assertIn(field, error.message)

    def test_missing_and_unknown_fields(self):
        for name in NAMES:
            for field in NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **VALID[name], **{field: True}).message)

    def test_a_wrong_engine_result_is_not_returned(self):
        good = {DESIGN: ('design_enclosure', ea.design_enclosure(**PORTED)),
                COMPARE: ('compare_enclosures', ea.compare_enclosures(PAIR)),
                AUDIT: ('audit_enclosure_plan', ea.audit_enclosure_plan(PORTED))}
        for name, (function, result) in good.items():
            for mark in ('applied', 'live_sound_changed'):
                for bad in (*({**result, mark: value} for value in (True, None, 0)), without(result, mark)):
                    with self.subTest(name=name, mark=mark), mock.patch.object(ea, function, return_value=bad):
                        self.assertEqual(self.denied(name, 'unsafe_parameter', **VALID[name]).details['broken_limits'], [mark])
        bare = {**good[DESIGN][1], 'subsonic_hpf_hz': None}
        with mock.patch.object(ea, 'design_enclosure', return_value=bare):
            self.assertEqual(self.denied(DESIGN, 'unsafe_parameter', **PORTED).details['broken_limits'], ['subsonic_filter'])

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for error in (RuntimeError('private text'), RecursionError()):
            with mock.patch.object(ea, 'audit_enclosure_plan', side_effect=error):
                result = self.call(AUDIT, plan=PORTED)
            self.assertIs(result['safe'], False)
            self.assertNotIn('private text', json.dumps(result))
            self.assertEqual(set(result['audit']), set(ea.audit_enclosure_plan({})))
            self.consistent(result['audit'])

    def test_registration_and_schemas(self):
        listed, order = {item['name']: item for item in tools.registry()}, list(tools.TOOL_NAMES)
        self.assertEqual((len(tools.TOOLS), len(set(order))), (188, 188))
        first = order.index('amp_match_audit') + 1
        self.assertEqual(tuple(order[first:first + 3]), NAMES)
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema = tools.BY_NAME[name].schema
                check_schema(schema)
                validate(schema, VALID[name])
                self.assertIs(tools.BY_NAME[name].access, tools.READ)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                self.assertEqual((set(schema['properties']), schema.get('required', [])), (fields, NEEDED[name]))
                self.assertIs(schema['additionalProperties'], False)
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertTrue(tools.BY_NAME[name].description.endswith(tools.PLAN_NOTE))
        properties = tools.BY_NAME[DESIGN].schema['properties']
        for name, fields in (('driver', ea.DRIVER_FIELDS), ('port', ea.PORT_FIELDS)):
            for field in fields:
                self.assertRegex(properties[name]['description'], rf'\b{field}\b')
        self.assertEqual(properties['preset']['enum'], list(PRESETS))

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('speaker enclosures and port tuning', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_modules_open_nothing(self):
        for module, allowed in ((ea, {'math'}), (enclosure_ops, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})):
            nodes = list(ast.walk(ast.parse(Path(module.__file__).read_text(encoding='utf-8'))))
            found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
            found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
            self.assertEqual(found, allowed)
            self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})


class Repository(ToolCase):
    def test_the_examples_in_the_documentation(self):
        """Every JSON example that is followed by a result gives that result, as far as it is shown."""
        page = (ROOT / 'docs/enclosure-advisor.md').read_text(encoding='utf-8')
        examples = re.findall(r'<!-- example: (\w+) -->\n+```json\n(.*?)```.*?```json\n(.*?)```', page, re.S)
        self.assertEqual({name for name, *_ in examples}, set(NAMES))
        for name, args, shown in examples:
            with self.subTest(name=name):
                self.contains(self.call(name, **json.loads(args)), json.loads(shown))

    def contains(self, result, shown):
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.contains(result[key], value)
        elif isinstance(shown, list) and shown and isinstance(shown[0], dict):
            self.assertEqual(len(result), len(shown))
            for item, part in zip(result, shown):
                self.contains(item, part)
        else:
            self.assertEqual(result, shown)

    def test_the_presets_in_the_documentation(self):
        page = (ROOT / 'docs/enclosure-advisor.md').read_text(encoding='utf-8')
        fields = ('fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm', 'pe_watts')
        for name, preset in ea.DRIVER_PRESETS.items():
            cells = ' | '.join(f'{preset[field]:g}' for field in fields)
            self.assertIn(f"| `{name}` | {preset['alignment']} | {cells} |", page)

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'), re.M)
        self.assertEqual(names.count(Path(__file__).name), 1)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    LOUD = without(OVERDRIVEN, 'name')
    CALLS = {'design': (lambda value: ea.design_enclosure(**value), PORTED),
             'compare': (lambda value: ea.compare_enclosures(**value), {'candidates': PAIR, 'goal': 'compact'}),
             'audit': (ea.audit_enclosure_plan, PORTED)}
    AUDITED = ('design',)
    UNSAFE = (('design', LOUD), ('compare', {'candidates': [LOUD, LOUD]}), ('audit', without(PORTED, 'subsonic_hpf_hz')),
              ('audit', {'plan': without(SEALED, 'vb_liters')}), ('audit', ea.design_enclosure(**LOUD)))
    REFUSED = (*((action, value, 'invalid_argument') for action in ('design', 'compare') for value in ([], None, '"x"', 1)),
               ('design', {}, 'invalid_argument'), ('compare', {}, 'missing_field'),
               ('compare', {'candidates': None}, 'missing_field'), ('design', {**SEALED, 'gain_db': 1}, 'unknown_field'),
               ('compare', {'candidates': PAIR, 'x': 1}, 'unknown_field'),
               ('compare', {'candidates': [{'x': 1}, *PAIR]}, 'unknown_field'),
               ('compare', {'candidates': PAIR[:1]}, 'invalid_argument'),
               ('compare', {'candidates': PAIR, 'goal': 'x'}, 'invalid_argument'),
               ('design', {**SEALED, 'vb_liters': NAN}, 'invalid_argument'),
               ('design', {**SEALED, 'vb_liters': True}, 'invalid_argument'),
               ('design', {**SEALED, 'fb_hz': 30}, 'invalid_argument'),
               ('design', {'driver': {**DRIVER, 'qts': 1}, 'target_qtc': 0.7}, 'infeasible'))
    TEXTS = (('design', PORTED, 0, ('Driver: ported_sub_15in', 'Cabinet: ported, 150.0 liters, tuned to 24 Hz',
                                    'Subsonic high-pass filter: 19.2 Hz', 'Port: 1 x circular, 125 mm wide')),
             ('design', SEALED, 0, ('Cabinet: sealed, 41.0 liters', 'Highest safe power:', 'Cone excursion:')),
             ('design', LOUD, 1, ('Violation:', 'Verdict: FAIL')),
             ('compare', {'candidates': [OVERDRIVEN, *PAIR]}, 0, ('Ranking for balanced:', '3. overdriven: FAIL')),
             ('compare', {'candidates': [LOUD, LOUD]}, 1, ('Best safe candidate: none',)),
             ('audit', PORTED, 0, ('subsonic_filter', 'Cabinet: ported')), ('audit', {}, 1, ('Violation:', 'Verdict: FAIL')))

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
        with mock.patch.object(sys, 'argv', ['garage-audio', 'enclosure', *map(str, argv)]), \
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
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'enclosure',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'] if expected == 2 else report['safe'], expected == 0)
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
            self.assertIn(' '.join(('usage: garage-audio enclosure', *argv)), out)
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
                self.assertIs(report['safe'], False)
                self.assertNotIn('error', report)
        for value in ([], {}, None, '"x"', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['safe'], False)

    def test_what_is_printed_can_be_audited(self):
        for action in self.AUDITED:
            printed = self.run_one(action, self.file(self.CALLS[action][1]), '--json')[0]
            self.assertIs(self.json_one('audit', '-', stdin=printed.encode())['safe'], True)
            report = json.loads(printed)
            for change in ({'applied': True}, {'live_sound_changed': True}, {'verdict': 'fine'}):
                with self.subTest(action=action, change=change):
                    self.json_one('audit', self.file({**report, **change}), status=1)

    def test_a_plan_may_be_wrapped_and_null_is_not_given(self):
        self.assertEqual(self.json_one('audit', self.file({'plan': PORTED})), self.json_one('audit', self.file(PORTED)))
        self.assertEqual(self.json_one('design', self.file({**SEALED, 'port': None})), ea.design_enclosure(**SEALED))

    def test_one_safe_candidate_is_enough(self):
        report = self.json_one('compare', self.file({'candidates': [OVERDRIVEN, *PAIR]}))
        self.assertEqual((report['safe'], report['ranking'][-1]), (True, 'overdriven'))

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
                for part in (*parts, ea.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, OBJECTS, FLAG = {'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}, {'type': 'boolean'}
RULES = {   # operation: (required, optional), each with its schema
    'enclosure.design': ({}, {
        'preset': choice(*PRESETS), 'driver': OBJECT, 'alignment': choice('sealed', 'ported'),
        'vb_liters': bounded(0.5, 3000), 'fb_hz': bounded(10, 200), 'port': OBJECT, 'input_power_watts': bounded(0.1, 10000),
        'subsonic_hpf_hz': bounded(5, 200), 'subsonic_hpf_type': choice('butterworth_24', 'linkwitz_riley_24'),
        'target_qtc': bounded(0.5, 1.2)}),
    'enclosure.compare': ({'candidates': OBJECTS}, {'goal': choice('deepest_bass', 'compact', 'max_spl', 'balanced')}),
    'enclosure.audit_plan': ({'plan': OBJECT}, {})}


def not_valid(rule):
    """Values that a schema like ``rule`` refuses."""
    if 'enum' in rule:
        return None, True, {}, [], '', 'x', 0, 1.5
    if 'minimum' in rule:
        return (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, rule['minimum'] - 1, rule['maximum'] + 1,
                *((1.5,) if rule['type'] == 'integer' else ()))
    return {'object': (None, 'x', 1, True, [], [{}]), 'array': (None, 'x', 1, True, {}, [1], [None]),
            'boolean': (None, 'x', 0, 1, {}, [])}.get(str(rule['type']), (None, 'x', 1, True, [None], ['x'], [NAN], [141]))


class Harness(unittest.TestCase):
    ARGUMENTS = {'enclosure.design': PORTED, 'enclosure.compare': {'candidates': PAIR}, 'enclosure.audit_plan': {'plan': PORTED}}
    FUNCTIONS = {'enclosure.design': 'design_enclosure', 'enclosure.compare': 'compare_enclosures',
                 'enclosure.audit_plan': 'audit_enclosure_plan'}
    LOUD = without(OVERDRIVEN, 'name')
    CASES = (('enclosure.design', {'driver': DRIVER, 'target_qtc': 0.8}, True),
             ('enclosure.design', {**PORTED, 'subsonic_hpf_type': 'linkwitz_riley_24'}, True),
             ('enclosure.design', LOUD, False),
             ('enclosure.compare', {'candidates': [OVERDRIVEN, *PAIR], 'goal': 'deepest_bass'}, True),
             ('enclosure.compare', {'candidates': [LOUD, LOUD]}, False),
             ('enclosure.audit_plan', {'plan': ea.design_enclosure(**PORTED)}, True),
             ('enclosure.audit_plan', {'plan': SEALED}, True), ('enclosure.audit_plan', {'plan': {}}, False))
    REFUSED = (*(('enclosure.design', args) for args in (
        {}, {'driver': {}}, {'driver': without(DRIVER, 'qts')}, {'driver': {**DRIVER, 'x': 1}},
        {'driver': {**DRIVER, 'fs_hz': NAN}}, {'driver': {**DRIVER, 'fs_hz': True}}, {**SEALED, 'port': TUBE},
        {**SEALED, 'fb_hz': 30}, {**SEALED, 'target_qtc': 0.7}, {**PORTED, 'port': {}}, {**PORTED, 'port': {**TUBE, **SLOT}},
        {**PORTED, 'target_qtc': 0.7}, {'driver': {**DRIVER, 'qts': 1}, 'target_qtc': 0.7})),
               *(('enclosure.compare', {'candidates': candidates}) for candidates in (
                   [], PAIR[:1], [SEALED] * 7, [{}, {}], [PAIR[0], PAIR[0]], [{**SEALED, 'x': 1}, PORTED])))
    AUDITED = 'enclosure.design'
    BAD_PLANS = (without(PORTED, 'subsonic_hpf_hz'), without(SEALED, 'vb_liters'), LOUD, {'design': None}, nested(3000),
                 {**ea.design_enclosure(**PORTED), 'max_safe_power_watts': 9999})
    NAMED = (*PRESETS, *ea.DRIVER_FIELDS, *ea.PORT_FIELDS, 'pass', 'warn', 'fail')

    @staticmethod
    def direct(operation, args):
        return getattr(ea, Harness.FUNCTIONS[operation])(**args)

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
                mock.patch.object(ea, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('enclosure.')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(enclosure\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
        for name, (required, optional) in RULES.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), set(required))
                self.assertEqual(schema['properties'], {**required, **optional})
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, others, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (optional, others)):
                    for argument, rule in arguments.items():
                        self.assertIn(f'`{argument}`', cell)
                        if 'minimum' in rule:
                            self.assertRegex(cell, rf"`{argument}` \({rule['minimum']:.7g} to {rule['maximum']:.7g}[,)]")
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_names_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Enclosure operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio enclosure ', section)

    def test_results_are_those_of_the_module(self):
        for operation, args, passed in self.CASES:
            with self.subTest(operation=operation, args=str(args)[:200]):
                result = self.run_op(operation, **args)
                self.assertEqual(result, self.direct(operation, args))
                self.assertIs(result['safe'], passed)

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            required, optional = RULES[name]
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in required:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            for field, rule in {**required, **optional}.items():
                for value in not_valid(rule):
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, args in self.ARGUMENTS.items():
            honest = self.run_op(operation, **args)
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, {**honest, flag: value})
            self.unsafe(operation, {key: value for key, value in honest.items() if key != 'live_sound_changed'})
        self.unsafe('enclosure.design', {**self.run_op('enclosure.design', **PORTED), 'subsonic_hpf_hz': None})
        honest = self.run_op('enclosure.compare', candidates=PAIR)
        self.unsafe('enclosure.compare', replaced(honest, ('candidates', 1, 'subsonic_hpf_hz'), None))

    def test_refused_values(self):
        for operation, args in self.REFUSED:
            self.failure(operation, **args)

    def test_bad_plans_are_results(self):
        report = self.run_op(self.AUDITED, **self.ARGUMENTS[self.AUDITED])
        audit = 'enclosure.audit_plan'
        self.assertIs(self.run_op(audit, plan=report)['safe'], True)
        for plan in ({}, {'x': 1}, {'inputs': None}, {**report, 'applied': True}, {**report, 'live_sound_changed': True},
                     {**report, 'inputs': {}}, {**report, 'unknown': 1}, {**report, 'schema_version': NAN}, *self.BAD_PLANS):
            with self.subTest(str(plan)[:200]):
                result = self.run_op(audit, plan=plan)
                self.assertIs(result['safe'], False)
                self.assertTrue(result['violations'])


if __name__ == '__main__':
    unittest.main()
