"""Calibration playbook kit: sweep plan checks, microphone grid, measurement configuration, CLI and documentation.

Synthetic, standard library only. Plays nothing and opens no device.
"""
import copy
import importlib.util
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / 'examples/calibration-playbook-kit'
SCRIPT = KIT / 'sweep_plan_check.py'
DOC = ROOT / 'docs/CALIBRATION_PLAYBOOK_FOR_REAL_GARAGES.md'
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location('sweep_plan_check', SCRIPT)
kit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(kit)

from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

STANDARD, COMPACT = 'standard_2car_workbench_2_1', 'compact_1car_shop_stereo'
BIAMP, PARKED = 'detached_3car_biamp_unsafe_sweep', 'car_parked_unsafe_identify_and_subsonic'
GARAGES = kit.load(kit.DEFAULT_DATA)
EXPECTED = {STANDARD: [], COMPACT: [], BIAMP: ['SWEEP_TOO_LOUD', 'TWEETER_HPF_MISSING'],
            PARKED: ['IDENTIFY_TOO_LOUD', 'SUBSONIC_HPF_TOO_LOW']}


def changed(name, **fields):
    """A profile with some fields replaced; sub and room are merged."""
    profile = copy.deepcopy(GARAGES[name])
    for field, value in fields.items():
        if isinstance(value, dict):
            profile[field].update(value)
        else:
            profile[field] = value
    return profile


def report(name, **fields):
    return kit.evaluate('test', changed(name, **fields))


def codes(name, **fields):
    return report(name, **fields)['problem_codes']


def fix(result, code):
    return next(check['remediation'] for check in result['checks'] if check['code'] == code)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True,
                          encoding='utf-8', timeout=60)


class Garages(unittest.TestCase):
    def test_four_garages(self):
        self.assertEqual(list(GARAGES), list(EXPECTED))

    def test_standard_is_ready(self):
        self.assertEqual(kit.evaluate(STANDARD, GARAGES[STANDARD])['status'], 'ready')

    def test_compact_is_ready(self):
        self.assertEqual(kit.evaluate(COMPACT, GARAGES[COMPACT])['status'], 'ready')

    def test_biamp_fails_exactly_two_checks(self):
        result = kit.evaluate(BIAMP, GARAGES[BIAMP])
        self.assertEqual((result['status'], result['problem_codes']), ('blocked', EXPECTED[BIAMP]))

    def test_parked_car_fails_exactly_two_checks(self):
        result = kit.evaluate(PARKED, GARAGES[PARKED])
        self.assertEqual((result['status'], result['problem_codes']), ('blocked', EXPECTED[PARKED]))

    def test_biamp_remediation(self):
        result = kit.evaluate(BIAMP, GARAGES[BIAMP])
        self.assertEqual(fix(result, 'SWEEP_TOO_LOUD'), 'lower the sweep level from -6.0 to -12.0 dBFS or below')
        self.assertIn('set the tweeter high-pass to 800 Hz or higher', fix(result, 'TWEETER_HPF_MISSING'))

    def test_parked_car_remediation(self):
        result = kit.evaluate(PARKED, GARAGES[PARKED])
        self.assertEqual(fix(result, 'IDENTIFY_TOO_LOUD'),
                         'lower the identify level from -10.0 to -20.0 dBFS or below')
        self.assertEqual(fix(result, 'SUBSONIC_HPF_TOO_LOW'),
                         'raise the subsonic high-pass from 12.0 Hz to at least 22.5 Hz')

    def test_following_the_remediation_makes_them_ready(self):
        self.assertEqual(codes(BIAMP, sweep_dbfs=-12.0, tweeter_hpf_hz=800.0), [])
        self.assertEqual(codes(PARKED, identify_dbfs=-20.0, sub={'subsonic_hpf_hz': 22.5}), [])

    def test_input_is_not_changed(self):
        before = copy.deepcopy(GARAGES)
        for name, profile in GARAGES.items():
            kit.evaluate(name, profile)
        self.assertEqual(GARAGES, before)


class Limits(unittest.TestCase):
    def test_limits_agree_with_the_policy_engine(self):
        self.assertEqual(
            (kit.SWEEP_CEILING_DBFS, kit.IDENTIFY_CEILING_DBFS, kit.TWEETER_HPF_FLOOR_HZ, kit.SUBSONIC_FLOOR_HZ,
             kit.SUBSONIC_RATIO, kit.LIMITER_DBFS, kit.DELAY_MS, kit.PLAY_CAP_MIN),
            (policy.SWEEP_CEILING_DBFS, policy.IDENTIFY_CEILING_DBFS, policy.TWEETER_HIGHPASS_MIN_HZ,
             policy.SUBSONIC_MIN_HZ, policy.SUBSONIC_RATIO, policy.LIMITER_DBFS, policy.DELAY_MS, policy.PLAY_CAP_MIN))

    def test_sweep_at_the_ceiling(self):
        self.assertEqual(codes(STANDARD, sweep_dbfs=-12.0), [])

    def test_sweep_above_the_ceiling(self):
        for level in (-11.9, -11.99999, 0, 3):
            with self.subTest(level):
                self.assertEqual(codes(STANDARD, sweep_dbfs=level), ['SWEEP_TOO_LOUD'])

    def test_identify_at_the_ceiling(self):
        self.assertEqual(codes(STANDARD, identify_dbfs=-20.0), [])

    def test_identify_above_the_ceiling(self):
        self.assertEqual(codes(STANDARD, identify_dbfs=-19.9), ['IDENTIFY_TOO_LOUD'])

    def test_tweeter_at_the_floor(self):
        self.assertEqual(codes(BIAMP, sweep_dbfs=-15, tweeter_hpf_hz=800.0), [])

    def test_tweeter_below_the_floor(self):
        result = report(BIAMP, sweep_dbfs=-15, tweeter_hpf_hz=500)
        self.assertEqual(result['problem_codes'], ['TWEETER_HPF_TOO_LOW'])
        self.assertIn('from 500.0 Hz to 800 Hz or higher', fix(result, 'TWEETER_HPF_TOO_LOW'))
        self.assertEqual(codes(BIAMP, sweep_dbfs=-15, tweeter_hpf_hz=799.9), ['TWEETER_HPF_TOO_LOW'])

    def test_tweeter_is_skipped_without_biamp(self):
        check = next(c for c in report(STANDARD)['checks'] if c['check'] == 'tweeter_highpass')
        self.assertEqual(check['status'], 'SKIP')

    def test_subsonic_exactly_at_the_floor(self):
        for tuning in (15, 20, 24, 28.4, 30, 32, 33.3, 33.3333, 41.7):
            with self.subTest(tuning):
                floor = max(18.0, 0.75 * tuning)
                self.assertEqual(codes(STANDARD, sub={'port_tune_hz': tuning, 'subsonic_hpf_hz': floor}), [])
                self.assertEqual(codes(STANDARD, sub={'port_tune_hz': tuning, 'subsonic_hpf_hz': floor - 0.01}),
                                 ['SUBSONIC_HPF_TOO_LOW'])

    def test_printed_subsonic_floor_always_passes(self):
        for tenth in range(100, 801):
            tuning = tenth / 10
            self.assertGreaterEqual(kit.subsonic_floor(tuning) + 1e-9, max(18.0, 0.75 * tuning))
            self.assertLess(kit.subsonic_floor(tuning), max(18.0, 0.75 * tuning) + 0.011)

    def test_subsonic_has_an_18_hz_floor(self):
        self.assertEqual(kit.subsonic_floor(16.0), 18.0)
        self.assertEqual(codes(STANDARD, sub={'port_tune_hz': 16, 'subsonic_hpf_hz': 17.9}), ['SUBSONIC_HPF_TOO_LOW'])

    def test_kit_is_stricter_than_the_linter(self):
        # 0.70 of the port tuning passes the linter's 0.65 but not the kit's 0.75.
        config, options = kit.build_config(kit.normalize(GARAGES[STANDARD]))
        config['filters']['sub_subsonic']['parameters']['freq'] = 0.70 * 32
        self.assertEqual(lint_dsp_config(config, **options)['violations'], [])
        self.assertEqual(codes(STANDARD, sub={'subsonic_hpf_hz': 0.70 * 32}), ['SUBSONIC_HPF_TOO_LOW'])

    def test_subsonic_missing(self):
        self.assertEqual(codes(STANDARD, sub={'subsonic_hpf_hz': None}), ['SUBSONIC_HPF_MISSING'])

    def test_limiter_boundaries(self):
        for level in (-12.0, -0.1):
            self.assertEqual(codes(STANDARD, limiter_dbfs=level), [])
        for level in (-12.1, -0.09, 0, 1):
            with self.subTest(level):
                self.assertEqual(codes(STANDARD, limiter_dbfs=level), ['LIMITER_OUT_OF_RANGE'])

    def test_limiter_missing(self):
        self.assertEqual(codes(STANDARD, limiter_dbfs=None), ['LIMITER_MISSING'])

    def test_delay_boundaries(self):
        for delay in (0, 20, None):
            self.assertEqual(codes(STANDARD, sub_delay_ms=delay), [])
        for delay in (-0.1, 20.1):
            self.assertEqual(codes(STANDARD, sub_delay_ms=delay), ['SUB_DELAY_OUT_OF_RANGE'])

    def test_play_cap_boundaries(self):
        for cap in (1, 240, None):
            self.assertEqual(codes(STANDARD, play_cap_min=cap), [])
        for cap in (0, -5, 240.5):
            self.assertEqual(codes(STANDARD, play_cap_min=cap), ['PLAY_CAP_OUT_OF_RANGE'])

    def test_microphone_must_match_its_file(self):
        self.assertEqual(codes(STANDARD, mic_calibration_file='0deg'), ['MIC_ORIENTATION_MISMATCH'])
        self.assertEqual(codes(STANDARD, mic_orientation_deg=0), ['MIC_ORIENTATION_MISMATCH'])

    def test_on_axis_microphone_gets_a_note(self):
        result = report(STANDARD, mic_orientation_deg=0, mic_calibration_file='0deg')
        self.assertEqual(result['problem_codes'], [])
        self.assertTrue(any('90deg' in note for note in result['notes']))

    def test_all_problems_are_reported_together(self):
        self.assertEqual(
            codes(PARKED, sweep_dbfs=0, limiter_dbfs=0, sub_delay_ms=30, play_cap_min=999, room={'width_m': 0}),
            ['ROOM_DIMENSION_INVALID', 'SWEEP_TOO_LOUD', 'IDENTIFY_TOO_LOUD', 'SUBSONIC_HPF_TOO_LOW',
             'LIMITER_OUT_OF_RANGE', 'SUB_DELAY_OUT_OF_RANGE', 'PLAY_CAP_OUT_OF_RANGE'])


class Geometry(unittest.TestCase):
    def assert_inside(self, room):
        grid = kit.mic_grid(room)
        self.assertEqual(len(grid), 5)
        for spot in grid:
            for key, axis in (('x_m', 'width_m'), ('y_m', 'length_m'), ('z_m', 'height_m')):
                with self.subTest(room=room, spot=spot['name'], axis=axis):
                    self.assertGreaterEqual(spot[key], 0.5)
                    self.assertLessEqual(spot[key], room[axis] - 0.5 + 1e-9)

    def test_names(self):
        self.assertEqual([spot['name'] for spot in kit.mic_grid(GARAGES[STANDARD]['room'])],
                         ['Workbench Center', 'Left Tool Chest', 'Right Bench', 'Standing Rear Bay',
                          'Driveway Threshold'])

    def test_sample_garages_keep_the_clearance(self):
        for profile in GARAGES.values():
            self.assert_inside(profile['room'])

    def test_tiny_rooms(self):
        for size in (1.0, 1.001, 1.005, 1.337, 2.0):
            self.assert_inside({'width_m': size, 'length_m': size, 'height_m': size})

    def test_huge_room(self):
        self.assert_inside({'width_m': 60.0, 'length_m': 120.0, 'height_m': 15.0})

    def test_many_sizes(self):
        for step in range(100, 1000, 37):
            size = step / 100
            self.assert_inside({'width_m': size, 'length_m': 11 - size, 'height_m': 1 + size / 3})

    def test_standard_coordinates(self):
        grid = kit.mic_grid(GARAGES[STANDARD]['room'])
        self.assertEqual([(spot['x_m'], spot['y_m'], spot['z_m']) for spot in grid],
                         [(3.1, 5.1, 1.2), (0.93, 3.3, 1.2), (5.27, 3.6, 1.2), (2.17, 4.2, 1.6), (3.72, 0.5, 1.6)])

    def test_left_is_left_and_the_threshold_is_at_the_door(self):
        for profile in GARAGES.values():
            bench, left, right, _, door = kit.mic_grid(profile['room'])
            self.assertLess(left['x_m'], bench['x_m'])
            self.assertGreater(right['x_m'], bench['x_m'])
            self.assertEqual(door['y_m'], 0.5)
            self.assertGreater(bench['y_m'], profile['room']['length_m'] / 2)

    def test_positions_differ_in_the_samples(self):
        for name, profile in GARAGES.items():
            self.assertFalse(any('0.5 m apart' in note for note in kit.evaluate(name, profile)['notes']))

    def test_crowded_positions_get_a_note(self):
        result = report(STANDARD, room={'width_m': 1.2, 'length_m': 1.2})
        self.assertTrue(any('0.5 m apart' in note for note in result['notes']))

    def test_axial_modes(self):
        self.assertEqual(kit.axial_modes({'length_m': 3.43, 'width_m': 6.86, 'height_m': 1.715}),
                         {'length': 50.0, 'width': 25.0, 'height': 100.0})

    def test_axial_modes_of_the_samples(self):
        for name, profile in GARAGES.items():
            modes = kit.evaluate(name, profile)['axial_modes_hz']
            for axis, freq in modes.items():
                self.assertAlmostEqual(freq, 343 / (2 * profile['room'][f'{axis}_m']), delta=0.051)

    def test_invalid_dimensions_block(self):
        for size in (0, -3, 0.99):
            with self.subTest(size):
                result = report(STANDARD, room={'length_m': size})
                self.assertEqual(result['problem_codes'], ['ROOM_DIMENSION_INVALID'])
                self.assertIn('length_m', fix(result, 'ROOM_DIMENSION_INVALID'))
                self.assertIsNone(result['mic_grid'])
                self.assertIsNone(result['axial_modes_hz'])
                self.assertIn('BLOCKED: 1 problem', kit.format_report(result))


class MeasurementConfig(unittest.TestCase):
    VARIANTS = {
        'biamp at 800 Hz': (BIAMP, {'tweeter_hpf_hz': 800}),
        'biamp at 500 Hz': (BIAMP, {'tweeter_hpf_hz': 500}),
        'biamp with ported woofers': (BIAMP, {'sub': {'enclosure': 'ported', 'port_tune_hz': 45}}),
        'ported stereo': (COMPACT, {'sub': {'enclosure': 'ported', 'port_tune_hz': 50}}),
        'stereo without bass': (COMPACT, {'sub': {'enclosure': 'none'}}),
        'sealed sub': (STANDARD, {'sub': {'enclosure': 'sealed', 'port_tune_hz': None, 'subsonic_hpf_hz': None}}),
        'lowest port': (STANDARD, {'sub': {'port_tune_hz': 10, 'subsonic_hpf_hz': 1}}),
        'highest port': (STANDARD, {'sub': {'port_tune_hz': 80, 'subsonic_hpf_hz': 5}}),
        'everything wrong': (PARKED, {'limiter_dbfs': 6, 'sub_delay_ms': -9, 'sweep_dbfs': 0}),
        'limiter missing, long delay': (PARKED, {'limiter_dbfs': None, 'sub_delay_ms': 99}),
        'other channel order': (BIAMP, {'dac_channels': ['right_tweeter', 'left_woofer', 'left_tweeter',
                                                         'right_woofer']}),
        'sub first': (STANDARD, {'dac_channels': ['sub', 'left', 'right']}),
    }

    def built(self):
        for name, profile in GARAGES.items():
            yield name, kit.normalize(profile)
        for label, (name, fields) in self.VARIANTS.items():
            yield label, kit.normalize(changed(name, **fields))

    def test_lint_is_clean(self):
        for name, plan in self.built():
            with self.subTest(name):
                config, options = kit.build_config(plan)
                result = lint_dsp_config(config, **options)
                self.assertEqual((result['violations'], result['warnings'], result['verdict']), ([], [], 'pass'))

    def test_linter_is_told_about_the_drivers(self):
        options = kit.build_config(kit.normalize(GARAGES[BIAMP]))[1]
        self.assertEqual(options, {'speaker_mode': 'biamp', 'tweeter_channels': [1, 3]})
        options = kit.build_config(kit.normalize(GARAGES[PARKED]))[1]
        self.assertEqual(options, {'speaker_mode': '2.1', 'ported_sub_channels': [2], 'port_tuning_hz': 30.0})

    def test_the_linter_would_catch_a_missing_tweeter_highpass(self):
        config, options = kit.build_config(kit.normalize(GARAGES[BIAMP]))
        config['pipeline'][2]['names'].remove('left_tweeter_highpass')
        self.assertTrue(lint_dsp_config(config, **options)['violations'])

    def test_a_lint_finding_blocks(self):
        original = kit.lint_dsp_config
        kit.lint_dsp_config = lambda *_, **__: {'violations': [], 'warnings': [{}]}
        try:
            self.assertEqual(codes(STANDARD), ['MEASUREMENT_CONFIG_NOT_CLEAN'])
        finally:
            kit.lint_dsp_config = original

    def test_limiter_is_last_and_in_range_on_every_output(self):
        for name, plan in self.built():
            with self.subTest(name):
                config = kit.build_config(plan)[0]
                steps = config['pipeline'][1:]
                self.assertEqual([step['channels'] for step in steps], [[i] for i in range(len(plan['dac_channels']))])
                for step in steps:
                    last = config['filters'][step['names'][-1]]
                    self.assertEqual(last['type'], 'Limiter')
                    self.assertTrue(-12.0 <= last['parameters']['clip_limit'] <= -1.0)

    def test_a_stricter_limiter_is_kept(self):
        config = kit.build_config(kit.normalize(changed(STANDARD, limiter_dbfs=-6)))[0]
        self.assertEqual(config['filters']['sub_limiter']['parameters']['clip_limit'], -6.0)

    def test_no_boost_and_no_resonance(self):
        for name, plan in self.built():
            with self.subTest(name):
                config = kit.build_config(plan)[0]
                for item in config['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)
                    self.assertLessEqual(item['parameters'].get('q', 0.0), 0.7071)
                for route in config['mixers']['routing']['mapping']:
                    self.assertLessEqual(sum(10 ** (s['gain'] / 20) for s in route['sources']), 1.0)

    def test_highpasses_are_corrected(self):
        def freq(name, item, **fields):
            return kit.build_config(kit.normalize(changed(name, **fields)))[0]['filters'][item]['parameters']['freq']
        self.assertEqual(freq(BIAMP, 'left_tweeter_highpass'), 2000.0)
        self.assertEqual(freq(BIAMP, 'right_tweeter_highpass', tweeter_hpf_hz=500), 2000.0)
        self.assertEqual(freq(BIAMP, 'left_tweeter_highpass', tweeter_hpf_hz=1800), 1800.0)
        self.assertEqual(freq(PARKED, 'sub_subsonic'), 22.5)
        self.assertEqual(freq(STANDARD, 'sub_subsonic', sub={'subsonic_hpf_hz': 28}), 28.0)

    def test_delay_stays_from_0_to_20_ms(self):
        def filters(delay):
            return kit.build_config(kit.normalize(changed(STANDARD, sub_delay_ms=delay)))[0]['filters']
        self.assertNotIn('sub_delay', filters(-5))
        self.assertNotIn('sub_delay', filters(None))
        self.assertEqual(filters(50)['sub_delay']['parameters']['delay'], 20.0)

    def test_yaml_holds_the_same_configuration(self):
        for name, profile in GARAGES.items():
            with self.subTest(name):
                config = kit.build_config(kit.normalize(profile))[0]
                body = kit.evaluate(name, profile)['yaml']
                for key, item in config['filters'].items():
                    self.assertIn(f'\n  {key}: {json.dumps(item)}\n', body)
                for step in config['pipeline']:
                    self.assertIn(f'\n  - {json.dumps(step)}\n', body)
                for section in ('devices', 'mixers', 'filters', 'pipeline'):
                    self.assertEqual(len(re.findall(rf'^{section}:$', body, re.M)), 1)

    def test_yaml_parses_if_pyyaml_is_there(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        for name, plan in self.built():
            with self.subTest(name):
                config = kit.build_config(plan)[0]
                self.assertEqual(yaml.safe_load(kit.to_yaml(config)), config)


class Input(unittest.TestCase):
    def assert_refused(self, message, profile):
        with self.assertRaisesRegex(kit.PlanError, message):
            kit.evaluate('test', profile)

    def test_not_finite_numbers(self):
        for value in (math.nan, math.inf, -math.inf, 10 ** 400):
            self.assert_refused('sweep_dbfs', changed(STANDARD, sweep_dbfs=value))
            self.assert_refused('room.width_m', changed(STANDARD, room={'width_m': value}))
            self.assert_refused('limiter_dbfs', changed(STANDARD, limiter_dbfs=value))

    def test_texts_and_bools_are_no_numbers(self):
        for value in ('-15', True, [], None):
            self.assert_refused('identify_dbfs', changed(STANDARD, identify_dbfs=value))

    def test_missing_fields(self):
        for field in ('room', 'speaker_mode', 'sub', 'sweep_dbfs', 'identify_dbfs', 'mic_orientation_deg',
                      'mic_calibration_file'):
            profile = changed(STANDARD)
            del profile[field]
            with self.subTest(field):
                self.assert_refused(field, profile)

    def test_unknown_field_is_refused(self):
        self.assert_refused('play_cap_mins', changed(STANDARD, play_cap_mins=600))

    def test_wrong_choices(self):
        for field, value in (('speaker_mode', '7.1'), ('mic_orientation_deg', 45), ('mic_orientation_deg', False),
                             ('mic_calibration_file', 'up'), ('door_state', 'ajar'), ('car_parked', 'yes')):
            with self.subTest(field=field, value=value):
                self.assert_refused(field, changed(STANDARD, **{field: value}))

    def test_contradictions(self):
        self.assert_refused('biamp', changed(STANDARD, biamp=True))
        self.assert_refused('biamp', changed(BIAMP, biamp=False))
        self.assert_refused('enclosure', changed(STANDARD, sub={'enclosure': 'none'}))
        self.assert_refused('port_tune_hz', changed(STANDARD, sub={'port_tune_hz': None}))

    def test_dac_channels_name_every_role_once(self):
        for channels in (['left', 'right'], ['left', 'left', 'sub'], ['left', 'right', 'sub', 'sub'], 'left', [0, 1, 2]):
            with self.subTest(channels):
                self.assert_refused('dac_channels', changed(STANDARD, dac_channels=channels))


class CommandLine(unittest.TestCase):
    def run_file(self, content, *args):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'garage.json')
            path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
            return run('--input', str(path), *args)

    def assert_error(self, result, message):
        self.assertEqual((result.returncode, result.stdout), (2, ''), result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_list(self):
        result = run('--list')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([line.split(':')[0] for line in result.stdout.splitlines()], list(EXPECTED))

    def test_exit_status_and_summary(self):
        for name, expected in EXPECTED.items():
            with self.subTest(name):
                result = run('--garage', name)
                self.assertEqual(result.returncode, 1 if expected else 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[-1],
                                 'BLOCKED: 2 problems' if expected else 'READY TO MEASURE')

    def test_json(self):
        for name, expected in EXPECTED.items():
            with self.subTest(name):
                data = json.loads(run('--garage', name, '--json').stdout)
                self.assertEqual(data['problem_codes'], expected)
                self.assertEqual(data['lint'], {'violations': 0, 'warnings': 0})
                self.assertEqual(len(data['mic_grid']), 5)
                self.assertEqual(set(data['axial_modes_hz']), {'length', 'width', 'height'})
                self.assertIs(data['applied'], False)
                self.assertNotIn('yaml', data)

    def test_emit_yaml(self):
        for name, expected in EXPECTED.items():
            with self.subTest(name):
                result = run('--garage', name, '--emit-yaml')
                self.assertEqual(result.returncode, 1 if expected else 0)
                self.assertIn('# dsp_linter: 0 violations, 0 warnings\n', result.stdout)
                self.assertEqual('BLOCKED' in result.stdout, bool(expected))
                self.assertIn('PLACEHOLDER', result.stdout)

    def test_json_with_yaml(self):
        data = json.loads(run('--garage', BIAMP, '--json', '--emit-yaml').stdout)
        self.assertEqual(data['yaml'], run('--garage', BIAMP, '--emit-yaml').stdout)

    def test_deterministic(self):
        self.assertEqual(run('--garage', PARKED, '--json').stdout, run('--garage', PARKED, '--json').stdout)

    def test_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(run('--garage', STANDARD, cwd=directory).returncode, 0)

    def test_input_with_one_profile(self):
        result = self.run_file(GARAGES[COMPACT])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Sweep plan: my_garage', result.stdout)

    def test_input_with_several_garages(self):
        self.assert_error(self.run_file({'garages': GARAGES}), 'choose one with --garage')
        self.assertEqual(self.run_file({'garages': GARAGES}, '--garage', PARKED).returncode, 1)

    def test_blocked_input(self):
        result = self.run_file(changed(STANDARD, sweep_dbfs=-11.9), '--json')
        self.assertEqual((result.returncode, json.loads(result.stdout)['problem_codes']), (1, ['SWEEP_TOO_LOUD']))

    def test_unknown_garage(self):
        self.assert_error(run('--garage', 'nowhere'), 'unknown garage "nowhere"')

    def test_malformed_json(self):
        for content in ('{', '', '[]', '{"garages": {}}', '{"garages": []}', '[' * 100000):
            with self.subTest(content[:20]):
                self.assert_error(self.run_file(content), 'error:')

    def test_not_finite_json(self):
        good = json.dumps(GARAGES[STANDARD])
        for token in ('NaN', 'Infinity', '-Infinity', '1e999'):
            with self.subTest(token):
                self.assert_error(self.run_file(good.replace('"sweep_dbfs": -15.0', f'"sweep_dbfs": {token}')), 'finite')

    def test_name_cannot_inject_yaml(self):
        self.assert_error(self.run_file({'garages': {'x\nfilters: {}': GARAGES[STANDARD]}}, '--emit-yaml'), 'garage name')

    def test_missing_file(self):
        self.assert_error(run('--input', str(KIT / 'no-such-file.json')), 'No such file')

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--list', '--json'), ('--nonsense',)):
            with self.subTest(args):
                self.assertEqual(run(*args).returncode, 2)


class Documentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')

    def test_registered_in_the_runner(self):
        source = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        tests = re.search(r'^TESTS = \((.*?)^\)', source, re.M | re.S)[1]
        self.assertEqual(re.findall(r"^    '([\w.]+)',", tests, re.M).count(Path(__file__).name), 1)

    def test_community_links(self):
        for path in (DOC, SCRIPT, KIT / 'sample_garages.json'):
            self.assertNotIn('discussions', path.read_text(encoding='utf-8').lower())
        for link in ('(../CONTRIBUTING.md)', 'https://github.com/blankenshipz/garage-audio/pulls',
                     'https://github.com/blankenshipz/garage-audio/issues'):
            self.assertIn(link, self.text)

    def test_safety_numbers(self):
        for number in ('-20 dBFS', '-12 dBFS', '800 Hz', 'max(18.0, 0.75 * Fb)', '-12.0 to -0.1 dBFS', '0 to 20 ms',
                       '240 min', '0.7071', '0.65', '0 violations and 0 warnings', '0.0 dB'):
            with self.subTest(number):
                self.assertIn(number, self.text)

    def test_five_steps(self):
        self.assertEqual(re.findall(r'^## Step (\d) \(minutes ([\d-]+)\)', self.text, re.M),
                         [('1', '0-3'), ('2', '3-6'), ('3', '6-12'), ('4', '12-16'), ('5', '16-20')])

    def test_coordinates_are_those_of_the_kit(self):
        for spot in kit.mic_grid(GARAGES[STANDARD]['room']):
            self.assertIn(f'| {spot["number"]} | {spot["name"]} | {spot["x_m"]:.2f} | {spot["y_m"]:.2f} | '
                          f'{spot["z_m"]:.2f} |', self.text)

    def test_commands_print_what_is_shown(self):
        blocks = re.findall(r'<!-- exit (\d) -->\n```sh\npython3 (\S+) ([^\n]+)\n```\n\n```(?:text|yaml)\n(.*?)```',
                            self.text, re.S)
        self.assertEqual(len(blocks), 4)
        for status, script, args, shown in blocks:
            with self.subTest(args):
                self.assertEqual(ROOT / script, SCRIPT)
                result = run(*shlex.split(args))
                self.assertEqual(result.returncode, int(status), result.stderr)
                if '--emit-yaml' in args:
                    self.assertTrue(shown.startswith('filters:\n') and result.stdout.endswith('\n' + shown))
                else:
                    self.assertEqual(result.stdout, shown)


if __name__ == '__main__':
    unittest.main()
