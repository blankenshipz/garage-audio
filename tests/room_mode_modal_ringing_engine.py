"""Room mode engine: hand-calculated physics, safety bounds, the YAML through the linter and CamillaDSP, the CLI.

Standard library only; no network, no audio device. CamillaDSP is unpacked from vendor/dsp into a temporary directory.
"""
import cmath
import contextlib
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import room_mode_modal_ringing_engine as engine  # noqa: E402
from garage_audio.dsp_linter import _rbj, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.room_mode_modal_ringing_engine'
DOC = ROOT / 'docs/room-mode-modal-ringing-engine.md'
SOUND_20C = 331.3 * math.sqrt(1 + 20 / 273.15)
ROOM = {'length': 6.0, 'width': 5.0, 'height': 2.5}
SEATS = {'speaker': (0.4, 1.0, 1.1), 'listener': (4.1, 1.7, 1.0)}
PRESET_VERDICTS = {
    'two-car-standard-concrete': 'warn', 'one-car-narrow-tunnel': 'warn', 'cube-worst-case-clustering': 'warn',
    'three-car-shop-treated': 'pass', 'open-bay-door-garage': 'warn', 'corner-loaded-sub-boom': 'warn',
    'center-room-null-warn': 'warn', 'unsafe-null-boost-fail': 'fail'}


def setup(preset=None, units='m', **values):
    return engine.normalize(values, preset=preset, units=units)


def mode(report, label):
    return next(item for item in report['modes'] if item['label'] == label)


def seat(report, label):
    return next(item for item in report['positions'] if item['label'] == label)


def codes(report):
    return [item['code'] for item in report['findings']]


def parse_yaml(text):
    """The block subset that the engine writes: maps, lists and JSON scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.split('\n')
             if line.strip() and not line.startswith('#') and line != '---']
    key_line = re.compile(r'([A-Za-z0-9_]+):(?: (.*))?$')

    def block(at, indent):
        if lines[at][1].startswith('- '):
            result = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                rest = lines[at][1][2:]
                if key_line.match(rest):
                    lines[at] = (indent + 2, rest)
                    item, at = block(at, indent + 2)
                else:
                    item, at = json.loads(rest), at + 1
                result.append(item)
            return result, at
        result = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, value = key_line.match(lines[at][1]).groups()
            assert key not in result, key
            if value is None:
                result[key], at = block(at + 1, lines[at + 1][0])
            else:
                result[key], at = json.loads(value), at + 1
        return result, at

    result, end = block(0, 0)
    assert end == len(lines), lines[end]
    return result


def run(*argv, **options):
    options.setdefault('capture_output', True)
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, text=True, timeout=60, **options)


def call(*argv):
    """main() in this process: (status, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(argv))
        except SystemExit as error:
            status = error.code
    return status, out.getvalue(), err.getvalue()


class PhysicsTests(unittest.TestCase):
    def test_frequencies_by_hand_in_metres_and_feet(self):
        report = engine.analyze(setup(**ROOM))
        c = SOUND_20C
        self.assertAlmostEqual(c, 343.215, places=2)
        for label, expected in (('(1,0,0)', c / 12), ('(0,1,0)', c / 10), ('(0,0,1)', c / 5),
                                ('(1,1,0)', c / 2 * math.hypot(1 / 6, 1 / 5)),
                                ('(1,1,1)', c / 2 * math.sqrt(1 / 36 + 1 / 25 + 1 / 6.25))):
            self.assertAlmostEqual(mode(report, label)['frequency_hz'], expected, delta=0.006, msg=label)
        feet = engine.analyze(setup(units='ft', length=20.0, width=16.0, height=8.0))
        self.assertAlmostEqual(mode(feet, '(1,0,0)')['frequency_hz'], c / (2 * 20 * 0.3048), delta=0.006)
        self.assertAlmostEqual(feet['inputs']['length'], 6.096)

    def test_temperature(self):
        for temp, speed in ((0.0, 331.3), (35.0, 331.3 * math.sqrt(1 + 35 / 273.15))):
            report = engine.analyze(setup(temp_c=temp, **ROOM))
            self.assertAlmostEqual(report['room']['speed_of_sound_mps'], speed, delta=0.006)
            self.assertAlmostEqual(mode(report, '(1,0,0)')['frequency_hz'], speed / 12, delta=0.006)
        status, out, _ = call('modes', '--preset', 'center-room-null-warn', '--temp-f', '32', '--json')
        self.assertEqual(status, 0 if json.loads(out)['verdict'] == 'pass' else 1)
        self.assertAlmostEqual(json.loads(out)['room']['speed_of_sound_mps'], 331.3, delta=0.006)

    def test_kinds_and_order_limit(self):
        for order in (1, 2, 3, 4):
            modes = engine.room_modes(setup(order=order, **ROOM))
            self.assertEqual(len(modes), (order + 1) ** 3 - 1)
            self.assertEqual(max(item['order'] for item in modes), order)
            self.assertEqual([item['frequency_hz'] for item in modes], sorted(item['frequency_hz'] for item in modes))
        kinds = {item['label']: item['kind'] for item in modes}
        self.assertEqual((kinds['(4,0,0)'], kinds['(1,0,2)'], kinds['(1,1,1)']), ('axial', 'tangential', 'oblique'))
        for bad in (0, 5, 2.0, True):
            with self.assertRaises(engine.RoomModeError):
                setup(order=bad, **ROOM)

    def test_decay_q_and_overlap(self):
        values = setup(**ROOM)
        item = mode(engine.analyze(values), '(1,0,0)')
        # Front drywall, back steel door (normal to x); side walls, floor and ceiling count half.
        area = 12.5 * 0.15 + 12.5 * 0.20 + 0.5 * (2 * 15 * 0.15 + 30 * 0.02 + 30 * 0.15)
        t60 = 4 * math.log(1000) * 75 / (SOUND_20C * area)
        freq = SOUND_20C / 12
        self.assertAlmostEqual(item['t60_s'], t60, delta=0.001)
        self.assertEqual(item['rt_m_s'], item['t60_s'])
        self.assertAlmostEqual(item['t30db_s'], t60 / 2, delta=0.001)
        q = math.pi * freq * t60 / math.log(1000)
        self.assertAlmostEqual(item['q'], q, delta=0.01)
        self.assertAlmostEqual(item['q'], freq * t60 / 2.2, delta=0.05)
        self.assertAlmostEqual(item['bandwidth_hz'], freq / q, delta=0.001)
        density = (4 * math.pi * 75 * freq ** 2 / SOUND_20C ** 3 + math.pi * 115 * freq / (2 * SOUND_20C ** 2)
                   + 4 * 13.5 / (8 * SOUND_20C))
        self.assertAlmostEqual(item['modal_overlap'], density * freq / q, delta=0.001)

    def test_schroeder_bonello_and_bolt(self):
        room = engine.analyze(setup(**ROOM))['room']
        area = 12.5 * 0.35 + 2 * 15 * 0.15 + 30 * 0.02 + 30 * 0.15
        t60 = 8 * math.log(1000) * 75 / (SOUND_20C * area)
        self.assertAlmostEqual(room['diffuse_t60_s'], t60, delta=0.001)
        self.assertAlmostEqual(room['schroeder_hz'], 2000 * math.sqrt(t60 / 75), delta=0.01)
        cube = engine.analyze(setup('cube-worst-case-clustering'))['room']
        self.assertFalse(cube['bonello']['passes'])
        self.assertTrue(cube['bonello']['failing_hz'])
        self.assertFalse(cube['ratios']['in_bolt_area'])
        self.assertTrue(engine.analyze(setup(length=3.9, width=3.25, height=2.5))['room']['ratios']['in_bolt_area'])
        # Bonello counts every mode, whatever the order limit of the table.
        self.assertEqual(engine.analyze(setup('cube-worst-case-clustering', order=1))['room']['bonello'],
                         cube['bonello'])

    def test_clustering(self):
        report = engine.analyze(setup('cube-worst-case-clustering'))
        pairs = [item[:2] for item in report['room']['axial_clusters']]
        self.assertIn(['(0,0,1)', '(0,1,0)'], pairs)
        self.assertIn('AXIAL_CLUSTER', codes(report))
        self.assertTrue(report['room']['close_modes'])
        self.assertTrue(all(item['difference_pct'] <= 5 for item in report['room']['close_modes']))
        for width, clustered in ((5.72, True), (5.6, False)):      # 4.9% and 7.1% apart from 6 m
            found = engine.analyze(setup(length=6.0, width=width, height=2.3))['room']['axial_clusters']
            self.assertEqual(['(1,0,0)', '(0,1,0)'] in [item[:2] for item in found], clustered, width)


class PositionTests(unittest.TestCase):
    def test_nodes_and_antinodes(self):
        report = engine.analyze(setup(**ROOM, speaker=(0, 0, 0), listener=(3.0, 0.0, 1.25)))
        self.assertEqual(seat(report, '(1,0,0)')['class'], 'cancellation_null')     # middle of the length
        self.assertEqual(seat(report, '(2,0,0)')['class'], 'booming_peak')          # antinode, source in the corner
        self.assertEqual(seat(report, '(2,0,0)')['pressure'], {'speaker': 1.0, 'listener': -1.0})
        self.assertEqual(seat(report, '(0,0,1)')['class'], 'cancellation_null')
        silent = engine.analyze(setup(**ROOM, speaker=(3.0, 0.0, 0.0), listener=(0.0, 0.0, 0.0)))
        self.assertEqual(seat(silent, '(1,0,0)')['class'], 'not_excited')
        self.assertEqual(engine.classify(0.6, 0.6), 'partial')
        self.assertFalse([item for item in silent['findings']
                          if item['code'] == 'MODE_BOOM' and '(1,0,0)' in item['message']])

    def test_a_null_gets_no_filter(self):
        for name in engine.PRESETS:
            values = setup(name)
            report = engine.analyze(values)
            nulls = [item['frequency_hz'] for item in report['positions'] if item['class'] == 'cancellation_null']
            for items in report['notches'].values():
                for freq, q, gain in items:
                    self.assertLess(gain, 0, name)
                    self.assertTrue(all(abs(null / freq - 1) > 0.01 for null in nulls), (name, freq))

    def test_a_lower_order_limit_does_not_put_a_cut_on_a_null(self):
        room = {'length': 7.3, 'width': 7.4, 'height': 2.6}
        listener = (5.71, 2.51, 0.55)
        modes = engine.room_modes(setup(**room))
        nulls = [item['frequency_hz'] for item in modes if abs(engine.pressure(
            item['indices'], listener, tuple(room.values()))) <= engine.NULL_PRESSURE]
        for order in (1, 2, 3, 4):
            report = engine.analyze(setup(**room, speaker=(1.47, 2.43, 2.57), listener=listener, order=order))
            for freq, _, _ in report['notches']['main']:
                self.assertTrue(all(abs(null / freq - 1) > 0.01 for null in nulls), (order, freq))

    def test_a_pass_still_names_the_nulls_it_did_not_warn_about(self):
        report = engine.analyze(setup('three-car-shop-treated'))
        self.assertEqual(report['verdict'], 'pass')
        quiet = [item for item in report['positions']
                 if item['class'] == 'cancellation_null' and not item['primary']]
        message = next(item['message'] for item in report['findings'] if item['code'] == 'OTHER_NULLS')
        self.assertIn(f'raise no warning: {len(quiet)}, the lowest {quiet[0]["label"]}', message)
        self.assertIn(message, call('analyze', '--preset', 'three-car-shop-treated')[1])
        self.assertIn(f'# {message}', call('dsp-config', '--preset', 'three-car-shop-treated')[1])

    def test_cuts_held_at_the_q_limit_are_disclosed(self):
        report = engine.analyze(setup('two-car-standard-concrete'))
        wide = {freq for items in report['notches'].values() for freq, q, _ in items if q == 30.0}
        self.assertTrue(wide)
        message = next(item['message'] for item in report['findings'] if item['code'] == 'CUT_Q_LIMITED')
        self.assertIn(', '.join(f'{freq:g} Hz' for freq in sorted(wide)), message)
        for command in ('analyze', 'dsp-config'):
            self.assertIn(message, call(command, '--preset', 'two-car-standard-concrete')[1])
        self.assertNotIn('CUT_Q_LIMITED', codes(engine.analyze(setup('three-car-shop-treated'))))

    def test_an_edited_sub_delay_is_still_bounded(self):
        good = setup('two-car-standard-concrete')
        report = engine.analyze(good)
        for delay in (50.0, -0.1, math.nan):
            with self.subTest(delay), self.assertRaises(engine.RoomModeError) as caught:
                engine.build_config({**good, 'sub_delay_ms': delay}, report)
            self.assertEqual(caught.exception.code, 'unsafe')

    def test_boost_on_a_null_is_refused(self):
        report = engine.analyze(setup('unsafe-null-boost-fail'))
        self.assertEqual(report['verdict'], 'fail')
        message = next(item['message'] for item in report['findings'] if item['code'] == 'BOOST_REFUSED')
        self.assertIn('null of (1,0,0)', message)
        self.assertIn('move listener x', message)
        status, out, err = call('dsp-config', '--preset', 'unsafe-null-boost-fail')
        self.assertEqual((status, out), (2, ''))
        self.assertIn('move listener x', err)
        status, out, _ = call('dsp-config', '--preset', 'center-room-null-warn', '--peq', '120:4:0.1', '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'boost_refused'))

    def test_repositioning_really_helps(self):
        checked = set()
        for name in engine.PRESETS:
            values = setup(name)
            for item in engine.analyze(values)['positions']:
                move = item['reposition']
                if not move:
                    continue
                who = move['move']
                point = tuple(move['new_position'])
                for position, size in zip(point, (values['length'], values['width'], values['height'])):
                    self.assertTrue(-0.005 <= position <= size + 0.005, (name, item['label'], move))
                point = tuple(min(max(p, 0.0), values[key]) for p, key in zip(point, engine.LENGTHS))
                after = seat(engine.analyze({**values, who: point}), item['label'])
                if item['class'] == 'cancellation_null':
                    self.assertGreater(abs(after['pressure']['listener']), engine.NULL_PRESSURE, (name, item['label']))
                    self.assertNotEqual(after['class'], 'cancellation_null')
                else:
                    self.assertLess(after['coupling'], 0.02, (name, item['label']))
                checked.add(item['class'])
        self.assertEqual(checked, {'cancellation_null', 'booming_peak'})

    def test_feet_positions_and_moves(self):
        report = engine.analyze(setup(units='ft', length=20.0, width=16.0, height=8.0, speaker=(1, 1, 3),
                                      listener=(10, 8, 3)))
        move = seat(report, '(1,0,0)')['reposition']
        self.assertEqual(move['units'], 'ft')
        self.assertAlmostEqual(abs(move['delta']['x']), 20 / 6, delta=0.01)    # from half to a third of the length

    def test_following_the_null_moves_of_a_preset_leaves_fewer_nulls(self):
        def warned(report):
            return [item for item in report['positions'] if item['class'] == 'cancellation_null' and item['primary']]

        before = engine.analyze(setup('center-room-null-warn'))
        point = list(setup('center-room-null-warn')['listener'])
        for item in warned(before):
            for axis in item['reposition']['delta']:
                number = engine.AXES.index(axis)
                point[number] = item['reposition']['new_position'][number]
        after = engine.analyze(setup('center-room-null-warn', listener=tuple(point)))
        self.assertLess(len(warned(after)), len(warned(before)))
        self.assertEqual(warned(after), [])

    def test_a_move_off_a_first_order_null_misses_the_second_order_null(self):
        for length, width in ((5.0, 3.0), (6.0, 4.6), (6.2, 4.8), (6.7, 6.1), (7.5, 5.8), (9.0, 7.0)):
            for share in (0.45, 0.5, 0.55):
                size = (length, width)
                report = engine.analyze(setup(length=length, width=width, height=2.7, speaker=(0.4, 0.6, 1.1),
                                              listener=(share * length, share * width, 1.1)))
                for axis, label in enumerate(('(1,0,0)', '(0,1,0)')):
                    with self.subTest(size=size, share=share, label=label):
                        item = seat(report, label)
                        self.assertEqual(item['class'], 'cancellation_null')
                        value = item['reposition']['new_position'][axis]
                        self.assertGreater(abs(math.cos(2 * math.pi * value / size[axis])), engine.NULL_PRESSURE)

    def test_every_new_position_is_accepted_as_input(self):
        for units, length, width, height, z in (('m', 6.096, 4.8, 2.7, 1.1), ('ft', 20.016, 16.0, 9.0, 3.6)):
            values = {'length': length, 'width': width, 'height': height, 'speaker': (length, width, height),
                      'listener': (length, width / 2, z)}
            report = engine.analyze(setup(units=units, **values))
            moves = [item['reposition'] for item in report['positions'] if item['reposition']]
            self.assertTrue(moves)
            for move in moves:
                with self.subTest(units=units, move=move):
                    setup(units=units, **{**values, move['move']: move['new_position']})

    def test_cut_it_is_said_only_when_a_cut_covers_the_mode(self):
        said = set()
        for name in engine.PRESETS:
            report = engine.analyze(setup(name))
            room = tuple(report['inputs'][length] for length in engine.LENGTHS)
            nulls = [item['frequency_hz'] for item in engine.room_modes(setup(name))
                     if abs(engine.pressure(item['indices'], report['inputs']['listener'], room))
                     <= engine.NULL_PRESSURE]
            for finding in report['findings']:
                if finding['code'] != 'MODE_BOOM':
                    continue
                item = seat(report, re.search(r'\(\d,\d,\d\)', finding['message']).group())
                cuts = report['notches']['sub' if item['source'] == 'sub' else 'main']
                # A mode withheld for a null has no cut, even if the cut of another mode happens to lie close.
                nulled = any(abs(null / item['frequency_hz'] - 1) <= engine.SAME_MODE_SHARE for null in nulls)
                covered = not nulled and any(abs(freq / item['frequency_hz'] - 1) <= engine.MERGE_SHARE
                                             for freq, _, _ in cuts)
                with self.subTest(preset=name, mode=item['label']):
                    self.assertEqual('Cut it' in finding['message'], covered)
                    if not covered:
                        output = ''
                        if report['inputs']['layout'] == '2.1':
                            output = 'subwoofer ' if item['source'] == 'sub' else 'main speaker '
                        self.assertIn(f'No {output}cut is made for it: a null at the seat is within 1% of it.',
                                      finding['message'])
                said.add(covered)
        self.assertEqual(said, {True, False})

    def test_a_missing_2_1_cut_names_the_output_without_it(self):
        report = engine.analyze(setup(layout='2.1', length=3.0, width=5.4, height=3.4, crossover_hz=120.0,
                                      speaker=(1.38, 4.97, 1.87), sub=(0.43, 1.16, 0.13),
                                      listener=(0.26, 5.27, 3.13)))
        item = seat(report, '(2,0,0)')
        self.assertEqual((item['frequency_hz'], item['source']), (114.4, 'sub'))
        # The main speakers do cut this note, so the message must not say that nothing does.
        self.assertTrue([freq for freq, _, _ in report['notches']['main']
                         if abs(freq / item['frequency_hz'] - 1) <= engine.MERGE_SHARE])
        message = next(found['message'] for found in report['findings']
                       if found['code'] == 'MODE_BOOM' and '(2,0,0)' in found['message'])
        self.assertIn('No subwoofer cut is made for it: the 8 cuts per output went to deeper ones.', message)

    def test_a_missing_cut_states_its_own_reason(self):
        def booms(**values):
            report = engine.analyze(setup('two-car-standard-concrete', **values))
            return [item['message'] for item in report['findings'] if item['code'] == 'MODE_BOOM']

        for name, value, reason in (('MAX_NOTCHES', 0, 'cuts per output went to deeper ones'),
                                    ('MIN_NOTCH_DB', 100.0, 'it would be shallower than 100 dB')):
            with mock.patch.object(engine, name, value):
                messages = booms()
            self.assertTrue(messages)
            self.assertFalse([text for text in messages if 'Cut it' in text])
            self.assertTrue([text for text in messages if reason in text], messages)
        report = engine.analyze(setup(layout='2.1', length=6.7, width=6.1, height=2.7,
                                      speaker=(0.4, 1.6, 1.1), listener=(6.2, 3.0, 1.1)))
        low = [item['message'] for item in report['findings']
               if item['code'] == 'MODE_BOOM' and '(1,0,0)' in item['message']]
        self.assertIn('no subwoofer position is given', low[0])

    def test_open_bay(self):
        report = engine.analyze(setup('open-bay-door-garage'))
        self.assertIn('OPEN_BOUNDARY', codes(report))
        self.assertEqual(seat(report, '(1,0,0)')['class'], 'uncertain')
        uncertain = {item['frequency_hz'] for item in report['modes'] if item['uncertain']}
        self.assertFalse(uncertain & {item[0] for item in report['notches']['main']})


class CutTests(unittest.TestCase):
    def test_notch_zeros_sit_on_the_mode_poles(self):
        for freq, t60, gain in ((30.0, 1.2, -9.0), (57.2, 0.6, -4.0), (150.0, 0.5, -3.0)):
            q = engine.modal_q(freq, t60)
            b0, b1, b2, _, _ = _rbj('Peaking', freq, 48000, q=10 ** (gain / 40) * q, gain=gain)
            zero = (-b1 + cmath.sqrt(b1 * b1 - 4 * b0 * b2)) / (2 * b0)
            decay, turn = math.pi * freq / q, 2 * math.pi * freq * math.sqrt(1 - 1 / (4 * q * q))
            pole = cmath.exp(complex(-decay, turn) / 48000)
            # Compared as distances from the unit circle and as angles: that is decay time and frequency.
            self.assertAlmostEqual((1 - abs(zero)) / (1 - abs(pole)), 1.0, delta=0.01)
            self.assertAlmostEqual(cmath.phase(zero) / cmath.phase(pole), 1.0, delta=0.001)

    def test_depth_is_limited(self):
        self.assertEqual(engine.notch_for({'frequency_hz': 40.0, 't60_s': 5.0}, 1.0)[2], -9.0)
        self.assertIsNone(engine.notch_for({'frequency_hz': 40.0, 't60_s': 0.1}, 0.5))
        for name in engine.PRESETS:
            for items in engine.analyze(setup(name))['notches'].values():
                self.assertLessEqual(len(items), engine.MAX_NOTCHES)
                for _, q, gain in items:
                    self.assertTrue(-9 <= gain <= -1 and 0.5 <= q <= 30)


class BoundTests(unittest.TestCase):
    BASE = {
        'limiter_dbfs': 'corner-loaded-sub-boom', 'sweep_ceiling_dbfs': 'corner-loaded-sub-boom',
        'identify_ceiling_dbfs': 'corner-loaded-sub-boom', 'play_cap_min': 'corner-loaded-sub-boom',
        'sub_delay_ms': 'corner-loaded-sub-boom', 'tweeter_hpf_hz': 'one-car-narrow-tunnel',
        'crossover_hz': 'corner-loaded-sub-boom', 'port_tuning_hz': 'corner-loaded-sub-boom'}

    def refused(self, preset='corner-loaded-sub-boom', **values):
        with self.assertRaises(engine.RoomModeError, msg=values):
            engine.build_config(setup(preset, **values), engine.analyze(setup(preset, **values)))

    def test_each_bound_inside_and_outside(self):
        for name, preset in self.BASE.items():
            low, high = engine.BOUNDS[name]
            for inside in (low, high):
                with self.subTest(name=name, value=inside):
                    extra = {'crossover_hz': 100.0} if name == 'port_tuning_hz' else {}
                    values = setup(preset, **{name: inside}, **extra)
                    engine.build_config(values, engine.analyze(values))
            for outside in (low - 0.01, high + 0.01, math.nan, math.inf, -math.inf, True, '1'):
                with self.subTest(name=name, value=outside):
                    with self.assertRaises(engine.RoomModeError):
                        setup(preset, **{name: outside})

    def test_stated_limits(self):
        self.assertEqual(engine.BOUNDS['limiter_dbfs'], (-12.0, -0.1))
        self.assertEqual(engine.BOUNDS['sweep_ceiling_dbfs'][1], -12.0)
        self.assertEqual(engine.BOUNDS['identify_ceiling_dbfs'][1], -20.0)
        self.assertEqual(engine.BOUNDS['tweeter_hpf_hz'][0], 800.0)
        self.assertEqual(engine.BOUNDS['sub_delay_ms'], (0.0, 20.0))
        self.assertEqual(engine.BOUNDS['play_cap_min'][1], 240.0)

    def test_ported_subsonic_floor(self):
        self.assertEqual(engine.subsonic_floor_hz(20.0), 18.0)
        self.assertAlmostEqual(engine.subsonic_floor_hz(40.0), 28.0)
        for tuning, floor in ((20.0, 18.0), (40.0, 28.0)):
            values = setup('corner-loaded-sub-boom', port_tuning_hz=tuning, subsonic_hz=floor)
            engine.build_config(values, engine.analyze(values))
            self.refused(port_tuning_hz=tuning, subsonic_hz=floor - 0.01)
        self.assertEqual(setup('corner-loaded-sub-boom')['subsonic_hz'], 22.4)
        self.refused(crossover_hz=40.0, port_tuning_hz=60.0)        # the subsonic corner reaches the crossover
        with self.assertRaises(engine.RoomModeError):
            setup(**ROOM, **SEATS, sub=(0, 0, 0), sub_box='ported')

    def test_shelves_and_eq_only_cut(self):
        for good in ((80.0, 0.0), (80.0, -24.0, 0.7071)):
            values = setup('corner-loaded-sub-boom', low_shelf=good)
            engine.build_config(values, engine.analyze(values))
        for bad in ((80.0, 0.1), (80.0, -3.0, 0.7072), (80.0, -3.0, 0.0), (80.0, -24.1), (80.0, math.nan)):
            for name in ('low_shelf', 'high_shelf'):
                with self.subTest(name=name, value=bad), self.assertRaises(engine.RoomModeError):
                    setup('corner-loaded-sub-boom', **{name: bad})
        self.refused(peq=((60.0, 4.0, 0.01),))
        for bad in ((60.0, 4.0, -24.1), (60.0, 31.0, -3.0), (60.0, 0.05, -3.0), (5.0, 4.0, -3.0)):
            with self.assertRaises(engine.RoomModeError):
                setup('corner-loaded-sub-boom', peq=(bad,))

    def test_the_linter_gate_fails_closed(self):
        for verdict in ('warn', 'fail'):
            answer = {'verdict': verdict, 'violations': [], 'warnings': ['not provably safe']}
            with self.subTest(verdict), mock.patch.object(engine.dsp_linter, 'lint_dsp_config', return_value=answer):
                self.refused('one-car-narrow-tunnel')

    def test_tweeter_high_pass_is_mandatory(self):
        values = setup(**ROOM, **SEATS, layout='bi-amp')
        with self.assertRaisesRegex(engine.RoomModeError, 'mandatory'):
            engine.build_config(values, engine.analyze(values))

    def test_room_positions_and_types(self):
        for bad in (0.99, 30.01, math.nan, math.inf, True, None, '6'):
            with self.subTest(length=bad), self.assertRaises(engine.RoomModeError):
                setup(length=bad, width=5.0, height=2.5)
        setup(units='ft', length=98.4, width=3.29, height=8.0)
        for bad in ((6.01, 1, 1), (-0.01, 1, 1), (1, 5.01, 1), (1, 1, 2.51), (math.nan, 1, 1), (True, 1, 1), (1, 1)):
            for name in engine.POSITIONS:
                with self.subTest(name=name, point=bad), self.assertRaises(engine.RoomModeError):
                    setup(**ROOM, **{name: bad})
        with self.assertRaisesRegex(engine.RoomModeError, 'inside the room'):
            setup('center-room-null-warn', length=2.0)      # the seat of the preset is now outside
        for bad in ({'temp_c': 56.0}, {'floor': 'sand'}, {'layout': '5.1'}, {'nonsense': 1},
                    {'sub_delay_ms': 1.0}, {'tweeter_hpf_hz': 900.0}):
            with self.subTest(bad), self.assertRaises(engine.RoomModeError):
                setup('center-room-null-warn', **bad)
        for argv in (('analyze', '--preset', 'center-room-null-warn', '--length', 'nan'),
                     ('analyze', '--preset', 'center-room-null-warn', '--listener', 'inf,1,1'),
                     ('dsp-config', '--preset', 'corner-loaded-sub-boom', '--sub-delay-ms=-0.1'),
                     ('analyze', '--preset', 'nope'), ('analyze',), ('analyze', '--bogus'), ()):
            status, out, err = call(*argv)
            self.assertEqual((status, out, err.count('\n')), (2, '', 1), argv)


class CamillaTests(unittest.TestCase):
    """The YAML text itself, through the linter and the CamillaDSP that the repository ships."""

    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.work, vendor = Path(work.name), ROOT / 'vendor/dsp'
        sums = dict(line.split()[::-1] for line in (vendor / 'SHA256SUMS').read_text().splitlines())
        archive, package = 'camilladsp-linux-amd64-v4.1.3.tar.gz', 'libasound2_1.2.8-1+b1_amd64.deb'
        for name in (archive, package):
            assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == sums[name], name
        with tarfile.open(vendor / archive) as tar:
            binary = tar.extractfile('camilladsp').read()
        data, at, members = (vendor / package).read_bytes(), 8, {}
        assert data[:8] == b'!<arch>\n'
        while at < len(data):                       # a .deb is an ar archive
            name, size = data[at:at + 16].decode().strip().rstrip('/'), int(data[at + 48:at + 58])
            members[name] = data[at + 60:at + 60 + size]
            at += 60 + size + size % 2
        with tarfile.open(fileobj=io.BytesIO(members['data.tar.xz'])) as tar:
            library = next(tar.extractfile(item).read() for item in tar
                           if item.isfile() and 'libasound.so.2' in item.name)
        assert hashlib.sha256(binary).hexdigest() == \
            'e69090287d9af87eeb5720d59cf8ebf8cab1ed3adbe24de1dd60b66a47f5385b'
        assert hashlib.sha256(library).hexdigest() == \
            '9dabddc79cc29b4f69058ac7d94ac11e82a4d6d8cc8c9148cb8377705790c7ea'
        cls.binary = cls.work / 'camilladsp'
        cls.binary.write_bytes(binary)
        cls.binary.chmod(0o700)
        (cls.work / 'libasound.so.2').write_bytes(library)

    def camilla(self, text):
        path = self.work / 'config.yml'
        path.write_text(text, encoding='utf-8')
        return subprocess.run([str(self.binary), '--check', str(path)], capture_output=True, text=True, timeout=30,
                              env={**os.environ, 'LD_LIBRARY_PATH': str(self.work)})

    def check(self, values):
        report = engine.analyze(values)
        text = engine.yaml_text(values, report)
        config = parse_yaml(text)
        self.assertEqual(config, engine.build_config(values, report))
        linted = lint_dsp_config(config, **engine.lint_options(values))
        self.assertEqual((linted['verdict'], linted['warnings'], linted['violations']), ('pass', [], []))
        done = self.camilla(text)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for item in config['filters'].values():
            if 'gain' in item['parameters']:
                self.assertLessEqual(item['parameters']['gain'], 0)
        for step in config['pipeline']:
            if step['type'] == 'Filter':
                self.assertEqual(step['names'][-1], 'limiter')
        return config

    def test_camilladsp_refuses_a_broken_file(self):
        self.assertNotEqual(self.camilla('devices: {}\n').returncode, 0)

    def test_stereo_two_one_and_bi_amp_sealed_and_ported(self):
        two_one = {**ROOM, **SEATS, 'sub': (0.0, 0.0, 0.0), 'layout': '2.1'}
        cases = {
            'stereo': setup(**ROOM, **SEATS),
            'sealed': setup(**two_one),
            'sealed with subsonic': setup(**two_one, subsonic_hz=20.0),
            'ported': setup(**two_one, sub_box='ported', port_tuning_hz=32.0),
            'ported extremes': setup(**two_one, sub_box='ported', port_tuning_hz=80.0, crossover_hz=200.0,
                                     sub_delay_ms=20.0, limiter_dbfs=-12.0),
            'lowest tuning': setup(**two_one, sub_box='ported', port_tuning_hz=15.0, crossover_hz=40.0),
            'bi-amp low': setup(**ROOM, **SEATS, layout='bi-amp', tweeter_hpf_hz=800.0),
            'bi-amp high': setup(**ROOM, **SEATS, layout='bi-amp', tweeter_hpf_hz=8000.0, limiter_dbfs=-0.1),
            'own cuts': setup(**two_one, peq=((55.0, 5.0, -6.0),), low_shelf=(30.0, -3.0),
                              high_shelf=(6000.0, -4.0, 0.5)),
        }
        for name, values in cases.items():
            with self.subTest(name):
                config = self.check(values)
                if name.startswith('ported') or name == 'lowest tuning':
                    corner = config['filters']['subsonic_highpass']['parameters']['freq']
                    self.assertGreaterEqual(corner, max(18.0, 0.7 * values['port_tuning_hz']) - 1e-9)

    def test_every_preset_that_is_not_refused(self):
        for name, verdict in PRESET_VERDICTS.items():
            if verdict != 'fail':
                with self.subTest(name):
                    self.check(setup(name))


class CommandTests(unittest.TestCase):
    def test_every_preset_verdict_and_exit_status(self):
        self.assertEqual(set(engine.PRESETS), set(PRESET_VERDICTS))
        statuses = {'pass': 0, 'warn': 1, 'fail': 2}
        for name, verdict in PRESET_VERDICTS.items():
            for command in ('analyze', 'position', 'dsp-config'):
                with self.subTest(name=name, command=command):
                    status, out, _ = call(command, '--preset', name, '--json')
                    self.assertEqual(status, statuses[verdict])
                    self.assertEqual(json.loads(out)['verdict'], verdict)
        status, out, _ = call('presets', '--json')
        self.assertEqual({name: item['verdict'] for name, item in json.loads(out).items()}, PRESET_VERDICTS)
        self.assertEqual(status, 0)
        self.assertEqual(call('thresholds')[0], 0)
        self.assertEqual(call('thresholds', '--json')[0], 0)

    def test_compare(self):
        status, out, _ = call('compare', '--preset', 'center-room-null-warn', '--alt-listener', '4.34,1.5,1.1',
                              '--json')
        result = json.loads(out)
        self.assertLess(result['second']['primary_nulls'], result['first']['primary_nulls'])
        self.assertEqual(status, 1)
        self.assertEqual(call('compare', '--preset', 'corner-loaded-sub-boom', '--against',
                              'three-car-shop-treated')[0], 0)
        self.assertEqual(call('compare', '--preset', 'three-car-shop-treated')[0], 2)

    def test_json_is_deterministic_and_finite(self):
        first = run('analyze', '--preset', 'corner-loaded-sub-boom', '--json')
        second = run('analyze', '--preset', 'corner-loaded-sub-boom', '--json')
        self.assertEqual((first.returncode, first.stdout), (second.returncode, second.stdout))
        report = json.loads(first.stdout, parse_constant=self.fail)
        self.assertFalse(report['applied'])
        self.assertFalse(report['live_sound_changed'])

    def test_closed_pipe(self):
        for argv, expected in ((('analyze', '--preset', 'corner-loaded-sub-boom', '--json'), 1), (('presets',), 0),
                               (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = run(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)

    def test_public_names_have_docstrings(self):
        for name, value in vars(engine).items():
            if not name.startswith('_') and callable(value) and getattr(value, '__module__', None) == MODULE:
                self.assertTrue(value.__doc__, name)


class DocumentTests(unittest.TestCase):
    def test_every_console_block_is_real(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(encoding='utf-8'), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 7)
        seen = set()
        for block in blocks:
            command, _, expected = block.partition('\n')
            match = re.fullmatch(r'\$ python3 -m ' + re.escape(MODULE) + r' (.+); echo "exit \$\?"', command)
            self.assertIsNotNone(match, command)
            argv = shlex.split(match[1])
            seen.add(argv[0])
            with self.subTest(command):
                done = run(*argv, capture_output=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(f'{done.stdout}exit {done.returncode}\n', expected)
        self.assertEqual(seen, {'analyze', 'modes', 'position', 'compare', 'dsp-config', 'presets', 'thresholds'})


if __name__ == '__main__':
    unittest.main()
