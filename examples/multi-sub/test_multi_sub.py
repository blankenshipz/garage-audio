#!/usr/bin/env python3
"""Tests of plan_multi_sub.py. Standard library only.

  python3 -m unittest discover -s examples/multi-sub -p 'test_*.py' -v
"""
import ast
import contextlib
import copy
import getpass
import hashlib
import importlib.util
import io
import itertools
import json
import math
import os
from pathlib import Path
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'multi-sub' / 'plan_multi_sub.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_config, audio_tuning, dsp_linter, multisub_optimizer, room_acoustics  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('plan_multi_sub', SCRIPT)

SIDE, FOUR, ENDS = 'two-bay-side-midpoints-pass', 'two-bay-four-corners-ported-pass', 'three-bay-end-midpoints-pass'
SINGLE, FRONT, BARN = 'single-corner-bench-null-warn', 'front-corners-lift-null-warn', 'long-pole-barn-delay-warn'
BARE, LOW = 'ported-missing-subsonic-fail', 'ported-low-subsonic-fail'
HOT, LONG = 'limiter-at-zero-fail', 'all-day-play-cap-fail'
# Preset: (status, exit status, codes of the findings)
EXPECTED = {
    SIDE: ('PASS', 0, set()), FOUR: ('PASS', 0, set()), ENDS: ('PASS', 0, set()),
    SINGLE: ('WARN', 0, {'UNEVEN_ZONES', 'ZONE_NULL'}), FRONT: ('WARN', 0, {'UNEVEN_ZONES', 'ZONE_NULL'}),
    BARN: ('WARN', 0, {'UNEVEN_ZONES', 'DELAY_LIMIT', 'DELAY_UNDOES_CANCEL'}),
    BARE: ('FAIL', 1, {'SUBSONIC_MISSING'}), LOW: ('FAIL', 1, {'SUBSONIC_LOW'}),
    HOT: ('FAIL', 1, {'LIMITER_HIGH'}), LONG: ('FAIL', 1, {'PLAY_CAP'})}
COUNTS = {'single-corner': 1, 'front-corners': 2, 'opposing-midpoints': 2, 'diagonal-corners': 2, 'four-corners': 4,
          'front-back-midpoints': 2}
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = script.main([str(arg) for arg in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*args, **options):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          **{'cwd': ROOT, **options})


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def data(*args):
    code, out, err = call(*args, '--json')
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    result = strict_json(out)
    if result['exit_status'] != code:
        raise AssertionError(f"exit {code}, but the JSON says {result['exit_status']}")
    return result


def plan_with(preset=SIDE, **values):
    return {**script.preset_plan(preset), **values}


def codes(report, severity=None):
    return {item['code'] for item in report['findings'] if severity in (None, item['severity'])}


def drives(topology, key='drive', **values):
    report = script.judge_plan(plan_with(topology=topology, **values))
    return {(mode['axis'], mode['order']): mode[key] for mode in report['modes']}


def parse_yaml(text):
    """The filters and pipeline of a snippet. It reads only the block layout that the script writes."""
    def scalar(token):
        if token.startswith('['):
            return [scalar(item) for item in token[1:-1].split(', ')]
        try:
            return json.loads(token)
        except ValueError:
            return token

    result = {'filters': {}, 'pipeline': []}
    section = target = None
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        indent, key, value = re.fullmatch(r'( *(?:- )?)(\w+):(?: (.+))?', line).groups()
        if indent == '':
            section = key
        elif section == 'filters' and len(indent) == 2:
            if key in result['filters']:
                raise AssertionError(f'{key} is there twice')
            item = result['filters'][key] = {}
        elif section == 'filters':
            if value is None:
                target = item[key] = {}
            else:
                (item if len(indent) == 4 else target)[key] = scalar(value)
        else:
            if indent.endswith('- '):
                result['pipeline'].append({})
            result['pipeline'][-1][key] = scalar(value)
    return result


class Case(unittest.TestCase):
    maxDiff = None

    def judged(self, plan, status, *expected):
        """The report of a plan that has this status and these findings, and no other."""
        report = script.judge_plan(plan)
        self.assertEqual((report['status'], codes(report)), (status, set(expected)))
        self.assertEqual((report['ok'], report['exit_status']), (status != 'FAIL', int(status == 'FAIL')))
        return report

    def refused(self, *args, says=''):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertRegex(err, ONE_ERROR)
        self.assertIn(says, err)

    def invalid(self, plan, says):
        with self.assertRaises(script.PlanError) as caught:
            script.judge_plan(plan)
        self.assertIn(says, str(caught.exception))


class PresetChecks:
    """The checks that every preset gets. The classes below name the preset."""

    PRESET = None

    def test_library(self):
        status, code, found = EXPECTED[self.PRESET]
        report = script.judge_preset(self.PRESET)
        self.assertEqual((report['status'], report['exit_status'], codes(report)), (status, code, found))
        self.assertEqual(script.PRESETS[self.PRESET][0], status)
        self.assertTrue(self.PRESET.endswith(f'-{status.lower()}'))

    def test_process_text(self):
        status, code, _ = EXPECTED[self.PRESET]
        done = run('--preset', self.PRESET)
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        self.assertTrue(done.stdout.endswith(f'\nStatus: {status}\n'))
        self.assertIn(f'Preset: {self.PRESET}\n', done.stdout)
        self.assertIn('ILLUSTRATIVE examples, not measurements', done.stdout)
        self.assertLessEqual(max(map(len, done.stdout.splitlines())), 110)

    def test_process_json(self):
        status, code, _ = EXPECTED[self.PRESET]
        done = run('--preset', self.PRESET, '--json')
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        result = strict_json(done.stdout)
        self.assertEqual((result['preset'], result['status'], result['exit_status']), (self.PRESET, status, code))
        self.assertEqual(result, strict_json(json.dumps(script.judge_preset(self.PRESET))))

    def test_yaml_is_the_configuration(self):
        code, out, err = call('--preset', self.PRESET, '--emit-yaml')
        self.assertEqual((code, err), (EXPECTED[self.PRESET][1], ''))
        self.assertEqual(parse_yaml(out), script.camilladsp_config(script.judge_preset(self.PRESET)))
        self.assertEqual('# DO NOT LOAD' in out, code == 1)

    def test_yaml_is_cut_only_with_delays_from_zero(self):
        parsed = parse_yaml(call('--preset', self.PRESET, '--emit-yaml')[1])
        parameters = [item['parameters'] for item in parsed['filters'].values()]
        count = COUNTS[script.PRESETS[self.PRESET][2]['topology']]
        gains = [item['gain'] for item in parameters if 'gain' in item]
        delays = [item['delay'] for item in parameters if 'delay' in item]
        self.assertGreaterEqual(len(gains), count)
        self.assertLessEqual(max(gains), 0)
        self.assertEqual((len(delays), min(delays)), (count, 0))


for _name in EXPECTED:
    _class = 'Preset' + ''.join(part.capitalize() for part in _name.split('-')) + 'Test'
    globals()[_class] = type(_class, (PresetChecks, Case), {'PRESET': _name, '__module__': __name__})
del _name, _class


class PresetTableTest(Case):
    def test_ten_presets_with_every_status(self):
        self.assertEqual(set(script.PRESETS), set(EXPECTED))
        self.assertEqual(len(EXPECTED), 10)
        self.assertEqual({status for status, _, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_every_topology_is_in_a_preset(self):
        self.assertEqual({plan['topology'] for _, _, plan in script.PRESETS.values()}, set(COUNTS))

    def test_preset_plan_is_a_copy(self):
        before = copy.deepcopy(script.PRESETS)
        for name in EXPECTED:
            plan = script.preset_plan(name)
            plan['zones'][0]['x'] = 99
            plan['zones'].clear()
        self.assertEqual(script.PRESETS, before)

    def test_default(self):
        self.assertEqual(data()['preset'], SIDE)

    def test_list(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name, (status, _, _) in EXPECTED.items():
            self.assertIn(f'{name} [{status}]', out)
        self.assertIn('not measurements', out)

    def test_list_as_json(self):
        listed = strict_json(call('--list-presets', '--json')[1])
        self.assertEqual({item['preset']: item['expected_status'] for item in listed['presets']},
                         {name: status for name, (status, _, _) in EXPECTED.items()})
        self.assertEqual(listed['default'], SIDE)

    def test_all(self):
        result = data('--all')
        self.assertEqual({item['preset']: item['status'] for item in result['reports']},
                         {name: status for name, (status, _, _) in EXPECTED.items()})
        self.assertEqual((result['status'], result['exit_status'], result['preset_count']), ('FAIL', 1, 10))
        self.assertEqual(result['status_counts'], {'PASS': 3, 'WARN': 3, 'FAIL': 4})

    def test_all_as_text(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        for name in EXPECTED:
            self.assertIn(name, out)
        self.assertIn('3 PASS, 3 WARN, 4 FAIL', out)


class ModeFrequencyTest(Case):
    def test_speed_of_sound(self):
        self.assertAlmostEqual(script.SPEED_FTPS, 1125.33, 2)
        self.assertAlmostEqual(script.SPEED_FTPS * 0.3048, 343.0)

    def test_known_values(self):
        for order, size, freq in ((1, 24, 23.44), (2, 24, 46.89), (3, 24, 70.33), (1, 9, 62.52)):
            self.assertAlmostEqual(script.axial_frequency_hz(order, size), freq, 2)

    def test_harmonics(self):
        first = script.axial_frequency_hz(1, 20)
        self.assertAlmostEqual(script.axial_frequency_hz(2, 20), 2 * first)
        self.assertAlmostEqual(script.axial_frequency_hz(3, 20), 3 * first)

    def test_nine_modes_with_the_right_axis(self):
        modes = script.judge_plan(plan_with())['modes']
        self.assertEqual([(mode['axis'], mode['order']) for mode in modes],
                         list(itertools.product(('length', 'width', 'height'), (1, 2, 3))))
        for mode, size in zip(modes, [24] * 3 + [22] * 3 + [9] * 3):
            self.assertAlmostEqual(mode['frequency_hz'], mode['order'] * 1125.328 / 2 / size, 2)

    def test_the_same_as_room_acoustics(self):
        room = [size * 0.3048 for size in (24, 22, 9)]
        known = [mode for mode in room_acoustics.analyze_room_modes(*room, max_freq_hz=200)['modes']
                 if mode['kind'] == 'axial' and sum(mode['indices']) <= 3]
        own = {(mode['axis'], mode['order']): mode['frequency_hz'] for mode in script.judge_plan(plan_with())['modes']}
        self.assertEqual(len(known), 9)
        for mode in known:
            self.assertAlmostEqual(own[mode['axis'], sum(mode['indices'])], mode['frequency_hz'], 1)

    def test_band(self):
        modes = {(mode['axis'], mode['order']): mode['in_band'] for mode in script.judge_plan(plan_with())['modes']}
        self.assertTrue(modes['height', 1])
        self.assertFalse(modes['height', 2])                # 125 Hz


class CancellationTest(Case):
    def check(self, topology, **expected):
        """The length and width modes that the topology drives; it has to cancel all others."""
        found = drives(topology)
        for axis in ('length', 'width'):
            for order in (1, 2, 3):
                self.assertAlmostEqual(found[axis, order], float(order in expected[axis]), 3, (axis, order))

    def test_single_corner_drives_all(self):
        self.check('single-corner', length=(1, 2, 3), width=(1, 2, 3))
        self.assertEqual({mode['label'] for mode in script.judge_preset(SINGLE)['modes']}, {'driven'})

    def test_front_corners_cancel_odd_width_only(self):
        self.check('front-corners', length=(1, 2, 3), width=(2,))

    def test_opposing_midpoints_cancel_odd(self):
        self.check('opposing-midpoints', length=(2,), width=(2,))

    def test_front_back_midpoints_cancel_odd(self):
        self.check('front-back-midpoints', length=(2,), width=(2,))

    def test_diagonal_corners_cancel_odd_axial(self):
        self.check('diagonal-corners', length=(2,), width=(2,))

    def test_four_corners_cancel_odd_in_length_and_width(self):
        self.check('four-corners', length=(2,), width=(2,))

    def test_signs_at_opposite_walls(self):
        self.assertAlmostEqual(script.mode_shape(1, 0), 1)
        self.assertAlmostEqual(script.mode_shape(1, 1), -1)
        self.assertAlmostEqual(script.mode_shape(2, 1), 1)
        self.assertAlmostEqual(script.mode_shape(1, 0.5), 0)

    def test_height_is_never_cancelled_from_the_floor(self):
        for topology in COUNTS:
            self.assertEqual({drives(topology)['height', order] for order in (1, 2, 3)}, {1.0})

    def test_tangential_mode(self):
        found = {name: round(script.tangential_drive(name), 6) for name in COUNTS}
        self.assertEqual({name for name, drive in found.items() if drive == 1}, {'single-corner', 'diagonal-corners'})
        self.assertEqual(set(found.values()), {0, 1})

    def test_drive_is_an_average(self):
        self.assertAlmostEqual(script.modal_drive(1, [0.0, 0.5]), 0.5)
        self.assertAlmostEqual(script.modal_drive(1, [0.0, 1 / 3]), 0.75)

    def test_drive_stays_from_zero_to_one(self):
        for topology in COUNTS:
            for key in ('drive', 'drive_with_delays'):
                for drive in drives(topology, key, length_ft=60.0).values():
                    self.assertTrue(0 <= drive <= 1)

    def test_labels(self):
        for drive, label in ((0, 'cancelled'), (0.1, 'cancelled'), (0.11, 'reduced'), (0.69, 'reduced'),
                             (0.7, 'driven'), (1, 'driven')):
            self.assertEqual(script.drive_label(drive), label)

    def test_half_a_period_of_delay_turns_cancellation_into_drive(self):
        self.assertAlmostEqual(script.modal_drive(1, [0, 1], 25.0, [0, 0]), 0)
        self.assertAlmostEqual(script.modal_drive(1, [0, 1], 25.0, [0, 20.0]), 1)
        self.assertAlmostEqual(script.modal_drive(2, [0, 1], 25.0, [0, 20.0]), 0)

    def test_equal_distances_keep_the_cancellation(self):
        self.assertEqual(drives('opposing-midpoints'), drives('opposing-midpoints', 'drive_with_delays'))

    def test_delays_that_undo_a_cancellation_warn(self):
        report = script.judge_preset(BARN)
        message = next(item['message'] for item in report['findings'] if item['code'] == 'DELAY_UNDOES_CANCEL')
        self.assertIn('length 1', message)


class UniformityTest(Case):
    def test_zone_level_is_the_documented_sum(self):
        report = script.judge_preset(SINGLE)
        for zone in report['uniformity']['zones']:
            total = 1 + sum(abs(math.cos(order * math.pi * zone[key])) / order for key in 'xy' for order in (1, 2, 3))
            total += abs(math.cos(math.pi * 5 / 9))         # height mode 1; the others are above the band
            self.assertAlmostEqual(zone['level_index_db'], 20 * math.log10(total), 1)

    def test_variance_is_the_documented_mean(self):
        report = script.judge_preset(SINGLE)
        modes = [mode for mode in report['modes'] if mode['in_band']]
        total = sum(statistics.pvariance([20 * math.log10(1 + value) for value in mode['zone_pressure'].values()])
                    / mode['order'] for mode in modes)
        variance = total / sum(1 / mode['order'] for mode in modes)
        self.assertAlmostEqual(report['uniformity']['modal_variance_db2'], variance, 3)
        self.assertAlmostEqual(report['uniformity']['std_db'], math.sqrt(variance), 3)

    def test_zones_at_the_same_place_do_not_differ(self):
        zones = [{'name': name, 'x': 0.3, 'y': 0.4} for name in 'ab']
        for topology in COUNTS:
            even = script.judge_plan(plan_with(topology=topology, zones=zones))['uniformity']
            self.assertEqual((even['std_db'], even['std_with_delays_db'], even['rating']), (0, 0, 'good'))

    def test_arrays_are_never_less_even_than_one_corner(self):
        places = [(0.1, 0.2), (0.45, 0.5), (0.5, 0.35), (0.7, 0.8), (0.9, 0.1)]
        for chosen in itertools.combinations(places, 3):
            zones = [{'name': f'z{index}', 'x': x, 'y': y} for index, (x, y) in enumerate(chosen)]
            found = {name: script.judge_plan(plan_with(topology=name, zones=zones))['uniformity']['std_db']
                     for name in COUNTS}
            self.assertEqual(max(found.values()), found['single-corner'])
            self.assertLessEqual(found['four-corners'], found['front-corners'])

    def test_rating_limits(self):
        for deviation, rating in ((0, 'good'), (0.75, 'good'), (0.751, 'fair'), (1.25, 'fair'), (1.251, 'poor')):
            self.assertEqual(script.rate_uniformity(deviation), rating)

    def test_the_synthetic_room_agrees_on_the_direction(self):
        """The full model of the optimizer also finds side midpoints more even than front corners."""
        room, found = [24 * .3048, 22 * .3048, 9 * .3048], {}
        seats = [[x * room[0], y * room[1], 5 * .3048] for x, y in script.DEFAULT_ZONES.values()]
        for name in ('front-corners', 'opposing-midpoints'):
            subs = [[x * room[0], y * room[1], 0.0] for x, y in script.TOPOLOGIES[name]]
            result = multisub_optimizer.generate_synthetic_room_responses(room, subs, seats)
            totals = []
            for index in range(len(result['freqs_hz'])):
                levels = [20 * math.log10(abs(sum(complex(curves[seat]['re'][index], curves[seat]['im'][index])
                                                  for curves in result['responses']))) for seat in range(3)]
                totals.append(statistics.pstdev(levels))
            found[name] = statistics.fmean(totals)
        self.assertLess(found['opposing-midpoints'], found['front-corners'])

    def test_null_of_a_driven_mode_warns(self):
        report = script.judge_preset(SINGLE)
        messages = ' '.join(item['message'] for item in report['findings'] if item['code'] == 'ZONE_NULL')
        self.assertIn('workbench', messages)
        self.assertIn('first width mode', messages)

    def test_null_of_a_cancelled_mode_does_not_warn(self):
        zones = [{'name': name, 'x': 0.5, 'y': y} for name, y in (('a', 0.5), ('b', 0.4))]
        for topology in ('opposing-midpoints', 'four-corners', 'front-back-midpoints'):
            self.assertNotIn('ZONE_NULL', codes(script.judge_plan(plan_with(topology=topology, zones=zones))))


class CouplingAndSendTest(Case):
    def test_distributed_and_co_located(self):
        for name, together, apart in (('single-corner', 0, 0), ('front-corners', 6, 3), ('four-corners', 12, 6)):
            gain = script.judge_plan(plan_with(topology=name))['coupling']
            self.assertEqual((gain['co_located_db'], gain['distributed_db'], gain['estimate_db']),
                             (together, apart, apart))

    def test_kind(self):
        self.assertEqual(script.coupling('single-corner', (24, 22, 9))['kind'], 'single')
        self.assertEqual(script.coupling('front-corners', (24, 22, 9))['kind'], 'distributed')
        near = script.coupling('front-corners', (24, 3, 9))
        self.assertEqual((near['kind'], near['estimate_db']), ('co-located', 6.0))

    def test_walls(self):
        for name in COUNTS:
            surfaces = script.coupling(name, (24, 22, 9))['boundary_surfaces']
            self.assertEqual(surfaces, 2 if 'midpoints' in name else 3)

    def test_symmetric_places_share_a_mono_send(self):
        for name in ('single-corner', 'front-corners', 'opposing-midpoints'):
            send = script.judge_plan(plan_with(topology=name))['dsp_send']
            self.assertEqual((send['mode'], send['per_sub_channels_needed']), ('shared-mono', False))

    def test_diagonal_corners_need_channels(self):
        zones = [{'name': name, 'x': 0.5, 'y': 0.5} for name in 'ab']       # even where the distances are equal
        report = script.judge_plan(plan_with(topology='diagonal-corners', zones=zones))
        self.assertEqual((report['dsp_send']['mode'], report['subs'][0]['delay_ms']), ('per-sub', 0))

    def test_a_main_zone_off_the_centre_needs_channels(self):
        zones = [{'name': 'bench', 'x': 0.5, 'y': 0.2}, {'name': 'lift', 'x': 0.5, 'y': 0.7}]
        self.assertEqual(script.judge_plan(plan_with(zones=zones))['dsp_send']['mode'], 'per-sub')

    def test_polarity_is_normal(self):
        for name, count in COUNTS.items():
            report = script.judge_plan(plan_with(topology=name))
            self.assertEqual({sub['polarity'] for sub in report['subs']}, {'normal'})
            check = report['polarity_check']
            self.assertEqual((check['result'], check['inversion_needed']), ('ok', False))
            self.assertAlmostEqual(check['pressure_drive_one_inverted'], {1: 1, 2: 0, 4: 0.5}[count])


class DelayTest(Case):
    def test_known_delay(self):
        self.assertEqual(script.alignment_delays_ms([10.0, 10.0 + script.SPEED_FTPS / 100]), [10.0, 0.0])

    def test_never_negative_over_many_rooms(self):
        spots = (0.0, 0.13, 0.5, 0.87, 1.0)
        for topology, length, width, x, y in itertools.product(COUNTS, (8, 24, 60, 160), (8, 22, 160), spots, spots):
            plan = plan_with(topology=topology, length_ft=length, width_ft=width,
                             zones=[{'name': 'a', 'x': x, 'y': y}, {'name': 'b', 'x': 0.5, 'y': 0.5}])
            subs = script.judge_plan(plan)['subs']
            delays = [sub['delay_ms'] for sub in subs]
            self.assertEqual(min(delays), 0)
            self.assertEqual({math.copysign(1, delay) for delay in delays}, {1})
            farthest = max(subs, key=lambda sub: sub['distance_ft'])
            self.assertLess(farthest['delay_ms'], 0.01)

    def test_arrivals_are_equal(self):
        for name in EXPECTED:
            arrivals = [sub['distance_ft'] / script.SPEED_FTPS * 1000 + sub['delay_ms']
                        for sub in script.judge_preset(name)['subs']]
            self.assertLess(max(arrivals) - min(arrivals), 0.02)

    def test_the_first_zone_is_the_reference(self):
        report = script.judge_plan(plan_with(topology='diagonal-corners'))
        self.assertEqual(report['mains_alignment']['reference_zone'], 'workbench')
        turned = script.judge_plan(plan_with(topology='diagonal-corners', zones=report['plan']['zones'][::-1]))
        self.assertEqual(turned['mains_alignment']['reference_zone'], 'tool chest')
        self.assertNotEqual(report['subs'], turned['subs'])

    def test_stored_limit(self):
        self.assertEqual(script.STORED_DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'][1])
        self.assertEqual(script.STORED_DELAY_MS, multisub_optimizer.STORED_DELAY_MS)
        modes = script.judge_plan(plan_with())['modes']
        even = script.judge_plan(plan_with())['uniformity']
        for delay, warns in ((20.0, False), (20.01, True)):
            found = script.acoustic_findings(plan_with(), modes, even, [0.0, delay])
            self.assertEqual([item['severity'] for item in found], ['WARN'] * warns)

    def test_long_delay_is_marked_in_the_yaml(self):
        self.assertIn('# WARNING: a delay is above 20 ms', call('--preset', BARN, '--emit-yaml')[1])
        self.assertNotIn('# WARNING', call('--emit-yaml')[1])


class CutOnlyTest(Case):
    def test_every_suggestion_is_a_cut(self):
        for topology, size, height in itertools.product(COUNTS, (8, 14, 24, 40), (7, 9, 16)):
            report = script.judge_plan(plan_with(topology=topology, length_ft=size, height_ft=height))
            self.assertLessEqual(len(report['eq_cuts']), script.MAX_CUTS)
            for cut in report['eq_cuts']:
                self.assertLess(cut['gain_db'], 0)
                self.assertTrue(20 <= cut['freq_hz'] <= 120)

    def test_only_driven_modes_without_nulls_are_cut(self):
        report = script.judge_plan(plan_with())
        self.assertTrue(report['eq_cuts'])
        modes = {f"{mode['axis']} mode {mode['order']}": mode for mode in report['modes']}
        for cut in report['eq_cuts']:
            mode = modes[cut['reason']]
            self.assertEqual(mode['label'], 'driven')
            self.assertGreaterEqual(min(mode['zone_pressure'].values()), 0.3)

    def test_boost_is_a_fail(self):
        for gain, expected in ((-3.0, []), (0.0, []), (0.1, ['EQ_BOOST']), (math.nan, ['EQ_BOOST'])):
            found = script.safety_findings(plan_with(), [{'freq_hz': 40.0, 'gain_db': gain}])
            self.assertEqual([item['code'] for item in found], expected)
            self.assertTrue(all(item['severity'] == 'FAIL' for item in found))

    def test_boost_is_never_printed(self):
        report = script.judge_preset(SIDE)
        report['eq_cuts'][0]['gain_db'] = 0.5
        with self.assertRaises(script.PlanError):
            script.camilladsp_yaml(report)


class SubsonicTest(Case):
    def ported(self, tune, corner):
        return plan_with(enclosure='ported', port_tune_hz=tune, subsonic_hz=corner)

    def test_floor(self):
        for tune, floor in ((10, 18), (24, 18), (28, 21), (32, 24), (40, 30)):
            self.assertAlmostEqual(script.subsonic_floor_hz(tune), floor)

    def test_missing(self):
        for tune in (10.0, 28.0, 80.0):
            self.judged(self.ported(tune, None), 'FAIL', 'SUBSONIC_MISSING')

    def test_share_of_the_tuning(self):
        self.judged(self.ported(28.0, 21.0), 'PASS')
        self.judged(self.ported(28.0, 20.99), 'FAIL', 'SUBSONIC_LOW')
        self.judged(self.ported(40.0, 30.0), 'PASS')
        self.judged(self.ported(40.0, 29.9), 'FAIL', 'SUBSONIC_LOW')

    def test_18_hz(self):
        self.judged(self.ported(20.0, 18.0), 'PASS')
        self.judged(self.ported(20.0, 17.99), 'FAIL', 'SUBSONIC_LOW')

    def test_exactly_on_the_floor_for_any_tuning(self):
        for tenth in range(240, 801):
            tune = tenth / 10
            self.assertEqual(script.safety_findings(self.ported(tune, round(0.75 * tune, 4)), []), [], tune)

    def test_above_the_tuning_warns(self):
        self.judged(self.ported(28.0, 28.0), 'PASS')
        self.judged(self.ported(28.0, 28.1), 'WARN', 'SUBSONIC_HIGH')
        self.judged(self.ported(12.0, 18.0), 'PASS')        # the floor of 18 Hz comes first

    def test_sealed_is_optional(self):
        for corner in (None, 5.0, 20.0):
            self.judged(plan_with(subsonic_hz=corner), 'PASS')

    def test_the_advice_passes(self):
        for tune in (17.0, 28.0, 33.3, 47.1):
            advice = self.judged(self.ported(tune, None), 'FAIL', 'SUBSONIC_MISSING')['findings'][0]['advice']
            corner = float(re.search(r'to ([\d.]+) Hz', advice).group(1))
            self.judged(self.ported(tune, corner), 'PASS')

    def test_stricter_than_the_linter(self):
        self.assertGreater(script.SUBSONIC_SHARE, dsp_linter.SUBSONIC_SHARE)


class LimiterAndPlayCapTest(Case):
    def test_limits_come_from_the_repository(self):
        self.assertEqual(script.LIMITER_DBFS, audio_tuning.LIMITER_DB)
        self.assertEqual(script.LIMITER_DBFS, (-12.0, -0.1))

    def test_inside(self):
        for limiter in (-12.0, -6.0, -1.0, -0.1):
            self.judged(plan_with(limiter_dbfs=limiter), 'PASS')

    def test_too_high_fails(self):
        for limiter in (-0.09, 0.0, 3.0):
            self.judged(plan_with(limiter_dbfs=limiter), 'FAIL', 'LIMITER_HIGH')

    def test_too_low_warns(self):
        for limiter in (-12.01, -40.0):
            self.judged(plan_with(limiter_dbfs=limiter), 'WARN', 'LIMITER_LOW')

    def test_play_cap(self):
        for minutes in (1.0, 239.9, 240.0):
            self.judged(plan_with(play_cap_min=minutes), 'PASS')
        for minutes in (240.01, 241.0, 1440.0):
            self.judged(plan_with(play_cap_min=minutes), 'FAIL', 'PLAY_CAP')

    def test_failures_come_first_and_decide(self):
        report = self.judged(plan_with(SINGLE, limiter_dbfs=0.0, play_cap_min=300.0), 'FAIL', 'LIMITER_HIGH',
                             'PLAY_CAP', 'UNEVEN_ZONES', 'ZONE_NULL')
        severities = [item['severity'] for item in report['findings']]
        self.assertEqual(severities, sorted(severities))    # FAIL before WARN


class CompareTest(Case):
    def test_all_topologies(self):
        result = data('--compare')
        self.assertEqual([item['topology'] for item in result['reports']], list(COUNTS))
        self.assertEqual((result['status'], result['exit_status']), ('WARN', 0))
        self.assertEqual(len({json.dumps(item['plan']['zones']) for item in result['reports']}), 1)

    def test_named_topologies_in_their_order(self):
        result = data('--compare', 'four-corners', 'single-corner')
        self.assertEqual([item['topology'] for item in result['reports']], ['four-corners', 'single-corner'])
        self.assertEqual(result['ranking'], ['four-corners', 'single-corner'])
        self.assertEqual(result['most_even'], ['four-corners'])

    def test_ranking(self):
        result = data('--compare')
        self.assertEqual(result['most_even'], ['opposing-midpoints', 'front-back-midpoints'])
        self.assertEqual(result['ranking'][-1], 'single-corner')
        self.assertEqual(set(result['ranking']), set(COUNTS))

    def test_the_same_as_a_single_run(self):
        for report in data('--compare', '--length-ft', 30)['reports']:
            alone = data('--topology', report['topology'], '--length-ft', 30)
            self.assertEqual({**alone, 'overrides': None}, {**report, 'overrides': None})

    def test_preset_and_overrides_apply(self):
        result = data('--preset', ENDS, '--compare', 'front-corners', 'diagonal-corners', '--height-ft', 12)
        for report in result['reports']:
            self.assertEqual((report['plan']['width_ft'], report['plan']['height_ft']), (34, 12))
        self.assertEqual(result['preset'], ENDS)

    def test_a_failing_protection_fails(self):
        self.assertEqual(data('--preset', BARE, '--compare')['exit_status'], 1)
        self.assertEqual(data('--compare', '--limiter-dbfs', '0')['status_counts'], {'PASS': 0, 'WARN': 0, 'FAIL': 6})

    def test_text(self):
        code, out, err = call('--compare')
        self.assertEqual((code, err), (0, ''))
        for topology in COUNTS:
            self.assertRegex(out, rf'(?m)^  {topology} +{COUNTS[topology]} ')
        self.assertIn('Most even in this model: opposing-midpoints, front-back-midpoints (equal)', out)
        self.assertLessEqual(max(map(len, out.splitlines())), 110)

    def test_refusals(self):
        self.refused('--compare', 'four-corners', says='at least two')
        self.refused('--compare', 'four-corners', 'four-corners', says='at least two')
        self.refused('--compare', 'four-corners', 'nope', says='--compare')
        self.refused('--compare', '--topology', 'four-corners', says='--topology')
        self.refused('--compare', '--subs', 2, says='--subs')
        self.refused('--compare', '--emit-yaml', says='--emit-yaml')
        self.refused('--compare', '--all', says='--all')
        self.refused('--compare', '--list-presets', says='--list-presets')


class YamlTest(Case):
    def test_one_chain_for_each_sub(self):
        for topology, count in COUNTS.items():
            parsed = parse_yaml(call('--topology', topology, '--emit-yaml')[1])
            self.assertEqual([step['channels'] for step in parsed['pipeline']], [[index] for index in range(count)])
            used = [name for step in parsed['pipeline'] for name in step['names']]
            self.assertEqual(sorted(used), sorted(parsed['filters']))
            for step in parsed['pipeline']:
                self.assertTrue(step['names'][-1].endswith('_limiter'))

    def test_values(self):
        filters = parse_yaml(call('--preset', FOUR, '--emit-yaml')[1])['filters']
        self.assertEqual(filters['sub1_subsonic'], {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': 22.5, 'order': 4}})
        self.assertEqual(filters['sub4_limiter']['parameters'], {'clip_limit': -1.0, 'soft_clip': True})
        self.assertEqual(filters['sub1_trim']['parameters'], {'gain': 0.0, 'inverted': False, 'scale': 'dB'})
        self.assertEqual(filters['sub1_delay']['parameters']['unit'], 'ms')
        delays = [filters[f'sub{index}_delay']['parameters']['delay'] for index in range(1, 5)]
        self.assertEqual(delays, [sub['delay_ms'] for sub in script.judge_preset(FOUR)['subs']])

    def test_no_subsonic_filter_without_a_corner(self):
        self.assertNotIn('subsonic', call('--preset', SIDE, '--emit-yaml')[1])

    def test_the_linter_accepts_every_plan_that_does_not_fail(self):
        for name, (status, _, _) in EXPECTED.items():
            report = script.judge_preset(name)
            count = report['sub_count']
            config = {'devices': {'samplerate': 48000, 'capture': {'channels': count}, 'playback': {'channels': count}},
                      **parse_yaml(script.camilladsp_yaml(report))}
            ported = report['plan']['enclosure'] == 'ported'
            result = dsp_linter.lint_dsp_config(
                config, ported_sub_channels=list(range(count)) if ported else None,
                port_tuning_hz=report['plan']['port_tune_hz'])
            if status != 'FAIL':
                self.assertNotEqual(result['verdict'], 'fail', (name, result['violations']))
            elif name == BARE:
                self.assertEqual(result['verdict'], 'fail')


class OverrideTest(Case):
    def test_each_value(self):
        for name, value in (('length-ft', 30), ('width-ft', 25), ('height-ft', 11), ('subsonic-hz', 20),
                            ('limiter-dbfs', -3), ('play-cap-min', 60)):
            result = data(f'--{name}', value)
            key = name.replace('-', '_')
            self.assertEqual((result['plan'][key], result['overrides']), (value, {key: value}))
            self.assertEqual({**result['plan'], key: None}, {**script.preset_plan(SIDE), key: None})

    def test_topology_and_subs(self):
        for topology, count in COUNTS.items():
            result = data('--topology', topology, '--subs', count)
            self.assertEqual((result['topology'], result['sub_count'], len(result['subs'])), (topology, count, count))

    def test_wrong_number_of_subs(self):
        for topology, count in COUNTS.items():
            for other in {1, 2, 3, 4} - {count}:
                self.refused('--topology', topology, '--subs', other, says=f'{topology} has {count}, not {other}')

    def test_ported(self):
        self.assertEqual(codes(data('--enclosure', 'ported', '--port-tune-hz', 28)), {'SUBSONIC_MISSING'})
        self.assertEqual(data('--enclosure', 'ported', '--port-tune-hz', 28, '--subsonic-hz', 22)['status'], 'PASS')

    def test_repairing_a_preset(self):
        self.assertEqual(data('--preset', LOW, '--subsonic-hz', 24)['status'], 'PASS')
        self.assertEqual(data('--preset', HOT, '--limiter-dbfs', '-0.1')['status'], 'PASS')
        self.assertEqual(data('--preset', LONG, '--play-cap-min', 240)['status'], 'PASS')

    def test_subsonic_none(self):
        self.assertEqual(codes(data('--preset', FOUR, '--subsonic-hz', 'none')), {'SUBSONIC_MISSING'})
        self.assertIn('--subsonic-hz none', call('--preset', FOUR, '--subsonic-hz', 'none')[1])

    def test_sealed_drops_the_port(self):
        result = data('--preset', BARE, '--enclosure', 'sealed')
        self.assertEqual((result['status'], result['plan']['port_tune_hz']), ('PASS', None))

    def test_enclosure_conflicts(self):
        self.refused('--port-tune-hz', 28, says='--port-tune-hz: a sealed sub has no port')
        self.refused('--enclosure', 'ported', says='needs --port-tune-hz')

    def test_zones(self):
        result = data('--zones', 'bench=0.5,0.5', 'lift bay=0.25,.75')
        self.assertEqual(result['plan']['zones'], [{'name': 'bench', 'x': 0.5, 'y': 0.5},
                                                   {'name': 'lift bay', 'x': 0.25, 'y': 0.75}])
        self.assertIn('--zones bench=0.5,0.5 lift bay=0.25,0.75',
                      call('--zones', 'bench=0.5,0.5', 'lift bay=0.25,.75')[1])

    def test_invalid_zones(self):
        for zones, says in ((['a=0.5,0.5'], '2 to 8 zones'),
                            ([f'z{index}=0.5,0.5' for index in range(9)], '2 to 8 zones'),
                            (['a=0.5,0.5', 'a=0.1,0.1'], 'twice'), (['a=0.5,1.1', 'b=0,0'], 'y of a'),
                            (['a=nan,0', 'b=0,0'], 'x of a'), (['a=0.5', 'b=0,0'], 'NAME=X,Y'),
                            (['0.5,0.5', 'b=0,0'], 'NAME=X,Y'), (['=0,0', 'b=0,0'], 'a name has'),
                            (['a\x1b=0,0', 'b=0,0'], 'a name has')):
            self.refused('--zones', *zones, says=says)


class InvalidInputTest(Case):
    def test_numbers_that_are_not_finite(self):
        for name in script.LIMITS:
            for value in ('nan', 'inf', '-inf', '1e999', 'x', '', '0x10', '1_0'):
                self.refused(f'{script.option(name)}={value}', says=f'argument {script.option(name)}: must be a ')

    def test_dimensions(self):
        for name in ('--length-ft', '--width-ft', '--height-ft'):
            for value in ('0', '-20', '5', '161'):
                self.refused(f'{name}={value}', says=name)

    def test_dimension_limits_are_valid(self):
        for name in script.ROOM:
            for value in script.LIMITS[name][:2]:
                self.assertIn(call(f'{script.option(name)}={value}')[0], (0, 1))

    def test_other_values_out_of_range(self):
        for args in (('--play-cap-min', '0'), ('--subsonic-hz', '0'), ('--port-tune-hz', '9'), ('--limiter-dbfs', '21'),
                     ('--subs', '0'), ('--subs', '5'), ('--subs', '2.0'), ('--subs', 'two')):
            self.refused(*args, says=args[0])

    def test_unknown_names(self):
        self.refused('--preset', 'nope', says='--preset')
        self.refused('--topology', 'triangle', says='--topology')
        self.refused('--enclosure', 'bandpass', says='--enclosure')
        self.refused('--format', 'xml', says='--format')
        self.refused('--nope', says='--nope')
        self.refused('--pres', SIDE, says='--pres')
        self.refused('extra', says='extra')

    def test_errors_with_json(self):
        self.refused('--length-ft', 'nan', '--json')
        self.refused('--subs', 4, '--json', says='--subs')

    def test_process(self):
        for args in (('--preset', 'nope'), ('--length-ft', '-4', '--json'), ('--subs', '3')):
            done = run(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, ONE_ERROR)

    def test_error_stays_on_one_line(self):
        self.refused('--preset', 'a\nb\x1b[31m')

    def test_library_plans(self):
        self.invalid({}, 'exactly the keys')
        self.invalid(plan_with(extra=1), 'exactly the keys')
        self.invalid(plan_with(topology=['four-corners']), '--topology')
        self.invalid(plan_with(enclosure='ported'), '--port-tune-hz')
        self.invalid(plan_with(zones=[{'name': 'a'}] * 2), 'a zone has exactly')
        for value in (True, '24', None, math.nan, math.inf, -24.0, 0):
            self.invalid(plan_with(length_ft=value), '--length-ft')

    def test_judging_does_not_change_the_plan(self):
        plan = plan_with(FOUR)
        before = copy.deepcopy(plan)
        script.judge_plan(plan)
        self.assertEqual(plan, before)


class ConflictTest(Case):
    def test_json_and_format_text(self):
        self.refused('--json', '--format', 'text', says='--format text')

    def test_json_is_format_json(self):
        self.assertEqual(call('--json'), call('--format', 'json'))
        self.assertEqual(call('--json', '--format', 'json'), call('--json'))
        self.assertEqual(call(), call('--format', 'text'))

    def test_emit_yaml(self):
        for args in (('--all',), ('--json',), ('--format', 'json'), ('--format', 'text'), ('--list-presets',)):
            self.refused('--emit-yaml', *args, says=f'--emit-yaml: cannot be combined with {args[0]}')

    def test_all_and_list_presets_refuse_values(self):
        for several in ('--all', '--list-presets'):
            for args in (('--length-ft', 20), ('--topology', 'four-corners'), ('--subs', 2), ('--enclosure', 'sealed'),
                         ('--zones', 'a=0,0', 'b=1,1')):
                self.refused(several, *args, says=f'{several}: cannot be combined with {args[0]}')
            self.refused(several, '--preset', SIDE, says='not allowed with')
        self.refused('--all', '--list-presets', says='not allowed with')


class BrokenPipeTest(Case):
    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, str(SCRIPT), *args], stdout=writer, stderr=subprocess.PIPE,
                                  text=True, cwd=ROOT, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_text_and_json_keep_the_verdict(self):
        self.assertEqual(self.closed(), (0, ''))
        self.assertEqual(self.closed('--preset', HOT), (1, ''))
        self.assertEqual(self.closed('--preset', HOT, '--json'), (1, ''))

    def test_all_compare_and_yaml_keep_the_verdict(self):
        self.assertEqual(self.closed('--all'), (1, ''))
        self.assertEqual(self.closed('--compare'), (0, ''))
        self.assertEqual(self.closed('--preset', BARE, '--emit-yaml'), (1, ''))

    def test_list_presets_and_help(self):
        self.assertEqual(self.closed('--list-presets'), (0, ''))
        self.assertEqual(self.closed('--help'), (0, ''))

    def test_reader_that_stops_early(self):
        with subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=ROOT) as process:
            process.stdout.read(1)
            process.stdout.close()
            err = process.stderr.read()
            self.assertEqual((process.wait(timeout=60), err), (1, b''))


class ReadOnlyTest(Case):
    RUNS = ((), ('--json',), ('--all',), ('--all', '--json'), ('--compare',), ('--list-presets',), ('--emit-yaml',),
            ('--help',), ('--preset', 'x'))

    @staticmethod
    def snapshot(folder):
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
                for path in sorted(folder.rglob('*')) if '__pycache__' not in path.parts}

    def test_writes_no_file(self):
        folders = (SCRIPT.parent, ROOT / 'garage_audio')
        before = [self.snapshot(path) for path in folders]
        with tempfile.TemporaryDirectory() as folder:
            for args in self.RUNS:
                run(*args, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual([self.snapshot(path) for path in folders], before)

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch.object(os, 'open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in (((), 0), (('--all', '--json'), 1), (('--compare',), 0), (('--emit-yaml',), 0)):
                self.assertEqual(call(*args)[0], code)

    def test_output_is_deterministic(self):
        for args in self.RUNS:
            self.assertEqual(call(*args), call(*args))

    def test_reports_say_that_nothing_was_applied(self):
        for result in (data(), data('--all'), data('--compare')):
            self.assertEqual((result['read_only'], result['applied'], result['live_sound_changed']),
                             (True, False, False))


class SourceTest(Case):
    def test_imports_only_the_standard_library_and_garage_audio(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))

    def test_every_code_is_documented(self):
        used = set(re.findall(r"'(?:FAIL|WARN)',\s+'([A-Z]+_[A-Z_]+)'", SCRIPT.read_text(encoding='utf-8')))
        self.assertEqual(len(used), 11)
        for code in used:
            self.assertRegex(script.__doc__, rf'\b{code}\b')

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for text in (*EXPECTED, *COUNTS, *map(script.option, script.OVERRIDES), '--compare', '--emit-yaml'):
            self.assertIn(text, out)


class HostValuesTest(Case):
    """Nothing of the machine that the script was written or runs on."""

    # Names of accounts and machines that are also plain words in a text.
    PLAIN_WORDS = {'root', 'user', 'runner', 'build', 'test', 'audio', 'garage', 'workshop', 'speaker', 'localhost',
                   'box'}

    def check(self, content):
        for folder in ('home', 'Users'):
            self.assertNotIn(f'/{folder}/', content)
        self.assertNotRegex(content, r'\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b')
        self.assertNotIn(str(ROOT), content)
        try:
            user = getpass.getuser()
        except (KeyError, OSError):                 # an account without a name
            user = ''
        for name in {user, socket.gethostname()} - {''} - self.PLAIN_WORDS:
            self.assertIsNone(re.search(rf'(?<!\w){re.escape(name)}(?!\w)', content, re.IGNORECASE))

    def test_sources(self):
        pattern = load('check_no_host_values', ROOT / 'scripts' / 'check-no-host-values.py').PATTERN
        for path in (SCRIPT, Path(__file__).resolve()):
            content = path.read_text(encoding='utf-8')
            self.check(content)
            self.assertIsNone(pattern.search(content))

    def test_outputs(self):
        for args in ReadOnlyTest.RUNS:
            self.check(''.join(call(*args)[1:]))


if __name__ == '__main__':
    unittest.main()
