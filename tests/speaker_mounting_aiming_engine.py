"""Speaker mounting, aiming and rigging engine. Offline, standard library only."""
import ast
import copy
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import speaker_mounting_aiming_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = ROOT / 'garage_audio' / 'speaker_mounting_aiming_engine.py'
DOC = ROOT / 'docs' / 'speaker-mounting-aiming-engine.md'
OVERSHOOT = 'high_wall_zero_tilt_overshoot'
OPTIMAL = 'optimal_constant_coverage_2car_garage'
CEILING = 'ceiling_corner_glare_and_no_safety_cable'
BENCH = 'workbench_nearfield_clean'
SAFE = (OVERSHOOT, OPTIMAL, CEILING, BENCH)
UNSAFE = {'unsafe_rigging_2x_factor_rejected': 'UNSAFE_RIGGING_LOAD_FACTOR',
          'unsafe_speaker_outside_room': 'SPEAKER_OUTSIDE_ROOM'}


def zone(name='seat', x=4.0, y=3.0, ear=1.0, **more):
    return {'name': name, 'x_m': x, 'y_m': y, 'ear_z_m': ear, **more}


def setup(**changes):
    """A plain safe position: 3 m from the listener horizontally and 1 m above the ears."""
    return {'length_m': 8.0, 'width_m': 6.0, 'height_m': 3.0, 'x_m': 1.0, 'y_m': 3.0, 'z_m': 2.0,
            'current_tilt_down_deg': 15.0, 'current_pan_deg': 0.0, 'h_beam_deg': 90.0, 'v_beam_deg': 60.0,
            'speaker_weight_kg': 5.0, 'bracket_rated_kg': 30.0, 'secondary_safety_cable': True,
            'zones': [zone()], **changes}


def analyze(**changes):
    return engine.analyze_mounting(**setup(**changes))


def codes(report):
    return [flag['code'] for flag in report['flags']]


def cli(*args):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    return subprocess.run([sys.executable, '-m', 'garage_audio.speaker_mounting_aiming_engine', *args], cwd=ROOT,
                          env=environment, capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def refused(self, code, **changes):
        with self.assertRaises(engine.SpeakerMountingError) as caught:
            analyze(**changes)
        self.assertEqual(caught.exception.code, code)
        with self.assertRaises(engine.SpeakerMountingError):
            engine.build_camilladsp_config(**setup(**changes))


class Geometry(Case):
    def test_distance_3_4_5(self):
        self.assertAlmostEqual(engine.aim_at((0, 0, 3), (4, 0, 0))[0], 5.0)

    def test_distance_uses_all_three_axes(self):
        self.assertAlmostEqual(engine.aim_at((0, 0, 3), (1, 2, 1))[0], 3.0)

    def test_tilt_45_degrees(self):
        self.assertAlmostEqual(engine.aim_at((0, 0, 3), (2, 0, 1))[1], 45.0)

    def test_tilt_uses_horizontal_distance(self):
        self.assertAlmostEqual(engine.aim_at((0, 0, 7), (3, 4, 2))[1], 45.0)

    def test_tilt_is_negative_for_a_target_above(self):
        self.assertAlmostEqual(engine.aim_at((0, 0, 1), (1, 0, 2))[1], -45.0)

    def test_tilt_30_degrees(self):
        self.assertAlmostEqual(engine.aim_at((0, 0, 2), (math.sqrt(3), 0, 1))[1], 30.0)

    def test_pan_convention(self):
        for target, pan in (((1, 0), 0), ((0, 1), 90), ((-1, 0), 180), ((0, -1), -90), ((1, 1), 45), ((1, -1), -45)):
            with self.subTest(target=target):
                self.assertAlmostEqual(engine.aim_at((0, 0, 1), (*target, 1))[2], pan)

    def test_straight_down_has_no_pan(self):
        distance, tilt, pan = engine.aim_at((1, 1, 3), (1, 1, 1))
        self.assertEqual((distance, tilt, pan), (2.0, 90.0, None))

    def test_wrap(self):
        for angle, wrapped in ((0, 0), (180, 180), (-180, 180), (190, -170), (-190, 170), (360, 0), (540, 180)):
            with self.subTest(angle=angle):
                self.assertAlmostEqual(engine.wrap_degrees(angle), wrapped)

    def test_report_of_a_hand_computed_zone(self):
        row = analyze()['zones'][0]
        self.assertEqual(row['distance_m'], 3.162)
        self.assertEqual(row['required_tilt_down_deg'], 18.435)
        self.assertEqual(row['required_pan_deg'], 0.0)
        self.assertEqual(row['inverse_square_db'], -10.0)
        self.assertEqual(row['current']['off_axis_v_deg'], -3.435)

    def test_horizontal_off_axis_wraps_at_180(self):
        report = analyze(x_m=5.0, current_pan_deg=-170.0, zones=[zone(x=1.0, y=3.0)])
        self.assertEqual(report['zones'][0]['required_pan_deg'], 180.0)
        self.assertEqual(report['zones'][0]['current']['off_axis_h_deg'], 10.0)

    def test_zone_straight_below_ignores_pan(self):
        report = analyze(current_tilt_down_deg=90.0, current_pan_deg=77.0, zones=[zone(x=1.0)])
        self.assertIsNone(report['zones'][0]['required_pan_deg'])
        self.assertEqual(report['zones'][0]['current']['off_axis_db'], 0.0)


class Levels(Case):
    def test_inverse_square(self):
        for distance, level in ((1, 0), (2, -6.0206), (10, -20), (0.5, 6.0206)):
            with self.subTest(distance=distance):
                self.assertAlmostEqual(engine.inverse_square_db(distance), level, places=4)

    def test_on_axis_is_zero(self):
        self.assertEqual(engine.off_axis_db(0, 0, 90, 60), 0.0)

    def test_half_horizontal_beam_is_minus_6(self):
        for beam in (20, 60, 90, 360):
            self.assertEqual(engine.off_axis_db(beam / 2, 0, beam, 40), -6.0)

    def test_half_vertical_beam_is_minus_6(self):
        for beam in (20, 60, 90, 360):
            self.assertEqual(engine.off_axis_db(0, -beam / 2, 90, beam), -6.0)

    def test_both_axes_add_up(self):
        self.assertEqual(engine.off_axis_db(45, 30, 90, 60), -12.0)

    def test_quarter_beam(self):
        self.assertEqual(engine.off_axis_db(22.5, 0, 90, 60), -1.5)

    def test_symmetric_and_monotonic(self):
        levels = [engine.off_axis_db(angle, 0, 90, 60) for angle in range(0, 181, 5)]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(engine.off_axis_db(-20, 0, 90, 60), engine.off_axis_db(20, 0, 90, 60))

    def test_total_is_the_sum(self):
        for name in SAFE:
            for row in engine.analyze_mounting(name)['zones']:
                for aim in ('current', 'optimal'):
                    self.assertAlmostEqual(row[aim]['total_spl_db'], row['inverse_square_db'] + row[aim]['off_axis_db'],
                                           delta=0.0021)

    def test_spread_is_max_minus_min(self):
        for name in SAFE:
            report = engine.analyze_mounting(name)
            for aim, key in (('current', 'spread_before_db'), ('optimal', 'spread_after_db')):
                totals = [row[aim]['total_spl_db'] for row in report['zones']]
                self.assertAlmostEqual(report[key], max(totals) - min(totals), delta=0.0021)


class OptimalAim(Case):
    def test_overshoot_preset_improves(self):
        report = engine.analyze_mounting(OVERSHOOT)
        self.assertLess(report['spread_after_db'], report['spread_before_db'])
        self.assertGreater(report['spread_improvement_db'], 3.0)

    def test_improvement_is_before_minus_after(self):
        for name in SAFE:
            report = engine.analyze_mounting(name)
            self.assertAlmostEqual(report['spread_improvement_db'],
                                   report['spread_before_db'] - report['spread_after_db'], places=3)

    def test_no_preset_gets_worse(self):
        for name in SAFE:
            self.assertGreaterEqual(engine.analyze_mounting(name)['spread_improvement_db'], 0.0, name)

    def test_never_worse_than_aiming_at_any_zone(self):
        for name in SAFE:
            report = engine.analyze_mounting(name)
            for row in report['zones']:
                aimed = engine.analyze_mounting(name, current_tilt_down_deg=row['required_tilt_down_deg'],
                                                current_pan_deg=row['required_pan_deg'])
                self.assertLessEqual(report['spread_after_db'], aimed['spread_before_db'] + 0.002)

    def test_single_zone_is_aimed_at(self):
        report = analyze(current_tilt_down_deg=0.0)
        self.assertEqual(report['optimal_aiming']['tilt_down_deg'], 18.435)
        self.assertEqual(report['zones'][0]['optimal']['off_axis_db'], 0.0)

    def test_two_car_aim_is_the_farthest_zone(self):
        self.assertEqual(engine.analyze_mounting(OPTIMAL)['optimal_aiming']['rule'], 'zone:garage_door')

    def test_priority_moves_the_weighted_mean(self):
        def tilt(priority):
            values = setup(zones=[zone('a', 2.0, priority=priority), zone('b', 7.0)])
            checked = engine._setup(None, values)
            points = [engine._geometry(checked, item) for item in checked['zones']]
            return next(row[1] for row in engine._candidates(checked, points) if row[0] == 'priority_weighted_mean')
        self.assertGreater(tilt(5.0), tilt(1.0))

    def test_pan_mean_across_180_degrees(self):
        report = analyze(x_m=7.0, zones=[zone('a', 2.0, 2.0), zone('b', 2.0, 4.0)], current_pan_deg=180.0)
        self.assertAlmostEqual(abs(report['optimal_aiming']['pan_deg']), 180.0, places=2)
        self.assertEqual(report['spread_after_db'], 0.0)

    def test_an_aim_away_from_everybody_is_not_optimal(self):
        # Both zones are equally far off axis, so the spread is 0, but nobody is covered.
        report = analyze(current_pan_deg=180.0, zones=[zone('a', 4.0, 2.0), zone('b', 4.0, 4.0)])
        self.assertEqual(report['spread_before_db'], 0.0)
        self.assertNotEqual(report['optimal_aiming']['rule'], 'current_aim')
        self.assertTrue(report['optimal_aiming']['all_zones_in_beam'])

    def test_deterministic_and_input_untouched(self):
        values = setup(zones=[zone('a', 2.0), zone('b', 6.0, 1.0)])
        before = copy.deepcopy(values)
        self.assertEqual(engine.analyze_mounting(**values), engine.analyze_mounting(**values))
        self.assertEqual(values, before)


class Flags(Case):
    def test_overshoot_preset(self):
        self.assertIn('TWEETER_BEAM_OVERSHOOT', codes(engine.analyze_mounting(OVERSHOOT)))

    def test_clean_presets(self):
        for name in (OPTIMAL, BENCH):
            report = engine.analyze_mounting(name)
            self.assertEqual((report['flags'], report['status']), ([], 'PASS'))

    def test_ceiling_preset(self):
        report = engine.analyze_mounting(CEILING)
        self.assertEqual(codes(report), ['CEILING_GLARE_BOUNDARY_RISK', 'SECONDARY_SAFETY_CABLE_RECOMMENDED'])
        self.assertEqual(report['status'], 'WARN')

    def test_vertical_overshoot_threshold(self):
        level = {'z_m': 1.0}
        self.assertNotIn('TWEETER_BEAM_OVERSHOOT', codes(analyze(current_tilt_down_deg=30.0, **level)))
        self.assertIn('TWEETER_BEAM_OVERSHOOT', codes(analyze(current_tilt_down_deg=30.1, **level)))

    def test_horizontal_overshoot_threshold(self):
        self.assertNotIn('TWEETER_BEAM_OVERSHOOT', codes(analyze(current_pan_deg=45.0)))
        self.assertIn('TWEETER_BEAM_OVERSHOOT', codes(analyze(current_pan_deg=-45.1)))

    def test_spread_threshold(self):
        # On axis for both zones, so the spread is 20 log10 of the ratio of the distances: 5.98 and 6.02 dB.
        def report(x):
            return analyze(z_m=1.0, current_tilt_down_deg=0.0, zones=[zone('near', 3.0), zone('far', x)])
        self.assertNotIn('EXCESSIVE_COVERAGE_SPREAD', codes(report(4.98)))
        self.assertIn('EXCESSIVE_COVERAGE_SPREAD', codes(report(5.0)))

    def test_ceiling_distance_threshold(self):
        # 2.7 - 2.55 is slightly more than 0.15 in binary, but it is exactly at the limit.
        near = {'height_m': 2.7, 'current_tilt_down_deg': 5.0}
        self.assertIn('CEILING_GLARE_BOUNDARY_RISK', codes(analyze(z_m=2.55, **near)))
        self.assertNotIn('CEILING_GLARE_BOUNDARY_RISK', codes(analyze(z_m=2.549, **near)))

    def test_ceiling_tilt_threshold(self):
        self.assertIn('CEILING_GLARE_BOUNDARY_RISK', codes(analyze(z_m=2.9, current_tilt_down_deg=9.99)))
        self.assertNotIn('CEILING_GLARE_BOUNDARY_RISK', codes(analyze(z_m=2.9, current_tilt_down_deg=10.0)))

    def test_cable_height_threshold(self):
        code = 'SECONDARY_SAFETY_CABLE_RECOMMENDED'
        self.assertIn(code, codes(analyze(z_m=2.0, secondary_safety_cable=False)))
        self.assertNotIn(code, codes(analyze(z_m=1.99, secondary_safety_cable=False)))
        self.assertNotIn(code, codes(analyze(z_m=2.0, secondary_safety_cable=True)))

    def test_cable_is_assumed_missing_by_default(self):
        values = setup()
        del values['secondary_safety_cable']
        self.assertIn('SECONDARY_SAFETY_CABLE_RECOMMENDED', codes(engine.analyze_mounting(**values)))


class Rigging(Case):
    def test_load_factor(self):
        self.assertEqual(analyze()['rigging']['load_factor'], 6.0)

    def test_exactly_five_is_allowed(self):
        for weight, rated in ((5, 25), (0.7, 3.5), (1.1, 5.5), (2.3, 11.5), (7.3, 36.5), (8.2, 41.0)):
            with self.subTest(weight=weight):
                self.assertEqual(analyze(speaker_weight_kg=weight, bracket_rated_kg=rated)['rigging']['load_factor'], 5.0)

    def test_just_under_five_is_refused(self):
        for rated in (24.999, 24.9999999, math.nextafter(25.0, 0) if hasattr(math, 'nextafter') else 24.99999):
            self.refused('UNSAFE_RIGGING_LOAD_FACTOR', bracket_rated_kg=rated)

    def test_two_times_is_refused(self):
        self.refused('UNSAFE_RIGGING_LOAD_FACTOR', bracket_rated_kg=10.0)

    def test_a_cable_does_not_replace_the_factor(self):
        self.refused('UNSAFE_RIGGING_LOAD_FACTOR', bracket_rated_kg=24.0, secondary_safety_cable=True)

    def test_weight_must_be_positive(self):
        for value in (0, -1):
            self.refused('INVALID_WEIGHT', speaker_weight_kg=value)

    def test_rating_must_be_positive(self):
        for value in (0, -30):
            self.refused('INVALID_WEIGHT', bracket_rated_kg=value)

    def test_override_is_refused(self):
        self.refused('UNSAFE_OVERRIDE_REFUSED', allow_unsafe_rigging=True)
        self.refused('UNSAFE_OVERRIDE_REFUSED', allow_unsafe_rigging=True, bracket_rated_kg=5.0)

    def test_override_must_be_a_boolean(self):
        self.refused('INVALID_BOOLEAN', allow_unsafe_rigging=1)
        self.assertTrue(analyze(allow_unsafe_rigging=False)['ok'])


class Refusals(Case):
    def test_room_dimensions(self):
        for name in ('length_m', 'width_m', 'height_m'):
            for value in (0, -1):
                self.refused('INVALID_ROOM', **{name: value})

    def test_speaker_outside_each_wall(self):
        for change in ({'x_m': -0.01}, {'x_m': 8.01}, {'y_m': -0.01}, {'y_m': 6.01}, {'z_m': 3.01}):
            self.refused('SPEAKER_OUTSIDE_ROOM', **change)

    def test_speaker_on_the_floor(self):
        for value in (0, -1):
            self.refused('SPEAKER_OUTSIDE_ROOM', z_m=value)

    def test_speaker_on_the_boundary_is_allowed(self):
        self.assertTrue(analyze(x_m=0, y_m=0, z_m=3.0)['ok'])

    def test_no_zones(self):
        self.refused('INVALID_ZONE_COUNT', zones=[])

    def test_nine_zones(self):
        self.refused('INVALID_ZONE_COUNT', zones=[zone(str(index)) for index in range(9)])

    def test_eight_zones_are_allowed(self):
        self.assertEqual(len(analyze(zones=[zone(str(index)) for index in range(8)])['zones']), 8)

    def test_zones_must_be_a_list(self):
        self.refused('INVALID_ZONE_COUNT', zones={'seat': 1})

    def test_zone_outside_room(self):
        for change in ({'x': -0.1}, {'x': 8.1}, {'y': -0.1}, {'y': 6.1}, {'ear': -0.1}, {'ear': 3.1}):
            self.refused('ZONE_OUTSIDE_ROOM', zones=[zone(**change)])

    def test_zone_fields(self):
        self.refused('UNKNOWN_FIELD', zones=[zone(z_m=1.0)])
        self.refused('MISSING_FIELD', zones=[{'name': 'seat', 'x_m': 1.0}])
        self.refused('INVALID_ZONE', zones=['seat'])
        self.refused('INVALID_ZONE', zones=[zone(' ')])
        self.refused('INVALID_ZONE', zones=[zone(), zone()])

    def test_zone_priority(self):
        for value in (0, -1):
            self.refused('INVALID_PRIORITY', zones=[zone(priority=value)])

    def test_zone_at_the_speaker(self):
        self.refused('INVALID_ZONE', zones=[zone(x=1.0, ear=2.0)])

    def test_beamwidths(self):
        for name in ('h_beam_deg', 'v_beam_deg'):
            for value in (0, -10, 360.1):
                self.refused('INVALID_BEAMWIDTH', **{name: value})
            self.assertTrue(analyze(**{name: 360})['ok'])

    def test_aim_range(self):
        for change in ({'current_tilt_down_deg': 90.1}, {'current_tilt_down_deg': -90.1}, {'current_pan_deg': 361}):
            self.refused('INVALID_AIM', **change)

    def test_boost(self):
        for value in (0.001, 3.0):
            self.refused('UNSAFE_DSP_BOOST', gain_db=value)

    def test_shelf_q(self):
        for value in (0.7072, 1 / math.sqrt(2), 1.0, 0):
            self.refused('INVALID_SHELF_Q', shelf_q=value)
        self.assertEqual(analyze(shelf_q=0.7071)['dsp']['shelf_q'], 0.7071)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0.0, 1.0):
            self.refused('UNSAFE_LIMITER', limiter_dbfs=value)
        for value in (-12.0, -0.1):
            self.assertEqual(analyze(limiter_dbfs=value)['dsp']['limiter_dbfs'], value)

    def test_not_finite_and_not_numbers(self):
        numbers = [name for name in setup() if name.endswith(('_m', '_deg', '_kg'))]
        for name in [*numbers, 'gain_db', 'shelf_q', 'shelf_freq_hz', 'limiter_dbfs']:
            for value in (math.nan, math.inf, -math.inf, True, '1', 10 ** 400):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused('INVALID_NUMBER', **{name: value})

    def test_not_finite_in_a_zone(self):
        for change in ({'x': math.nan}, {'y': math.inf}, {'ear': math.nan}, {'priority': math.inf}):
            self.refused('INVALID_NUMBER', zones=[zone(**change)])

    def test_unknown_field(self):
        self.refused('UNKNOWN_FIELD', force=True)

    def test_missing_field(self):
        with self.assertRaises(engine.SpeakerMountingError) as caught:
            engine.analyze_mounting(x_m=1.0)
        self.assertEqual(caught.exception.code, 'MISSING_FIELD')

    def test_unknown_preset(self):
        with self.assertRaises(engine.SpeakerMountingError) as caught:
            engine.analyze_mounting('nope')
        self.assertEqual(caught.exception.code, 'UNKNOWN_PRESET')


class CamillaDsp(Case):
    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            with self.subTest(name=name):
                config = engine.build_camilladsp_config(name)
                report = lint_dsp_config(config)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
                shelf = config['filters']['boundary_shelf']['parameters']
                self.assertLessEqual(shelf['gain'], 0)
                self.assertLessEqual(shelf['q'], 0.7071)
                limit = config['filters']['output_limiter']['parameters']['clip_limit']
                self.assertTrue(-12.0 <= limit <= -0.1)

    def test_extreme_allowed_values_lint_clean(self):
        for gain in (0, -12.0):
            for limit in (-12.0, -0.1):
                for freq in (20, 500):
                    report = lint_dsp_config(engine.build_camilladsp_config(
                        BENCH, gain_db=gain, limiter_dbfs=limit, shelf_freq_hz=freq, shelf_q=0.7071))
                    self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_automatic_shelf_follows_the_boundaries(self):
        def gain(**changes):
            return analyze(**changes)['dsp']['shelf_gain_db']
        self.assertEqual(gain(x_m=2.0, z_m=1.5), 0.0)
        self.assertEqual(gain(x_m=1.0, z_m=1.5), -1.0)
        self.assertEqual(gain(x_m=0.3, z_m=1.5), -2.0)
        self.assertEqual(gain(x_m=0.1, y_m=0.1, z_m=2.9), -6.0)
        self.assertEqual(gain(x_m=7.9, y_m=5.9, z_m=2.9), -6.0)

    def test_requested_gain_wins(self):
        self.assertEqual(analyze(gain_db=-3.5)['dsp']['shelf_gain_db'], -3.5)

    def test_limiter_is_last(self):
        self.assertEqual(engine.build_camilladsp_config(BENCH)['pipeline'][-1]['names'][-1], 'output_limiter')

    def test_render_refuses_a_changed_config(self):
        for name, key, value in (('boundary_shelf', 'gain', 1.0), ('boundary_shelf', 'q', 0.9),
                                 ('output_limiter', 'clip_limit', 0.0)):
            config = engine.build_camilladsp_config(BENCH)
            config['filters'][name]['parameters'][key] = value
            with self.assertRaises(engine.SpeakerMountingError):
                engine.render_yaml(config)

    def test_render_refuses_something_else(self):
        with self.assertRaises(engine.SpeakerMountingError):
            engine.render_yaml({})

    def test_yaml_text(self):
        text = engine.render_yaml(engine.build_camilladsp_config(BENCH))
        for line in ('      type: Lowshelf', '      gain: -1.0', '      q: 0.7', '      clip_limit: -1.0',
                     '    device: "hw:PLAYBACK_PLACEHOLDER"', '  - type: Filter',
                     '    names: [boundary_shelf, output_limiter]'):
            self.assertIn(line, text.splitlines())


def parse_yaml(text):
    """Reads back the small YAML subset of the emitter, so that the printed text itself is linted."""
    lines = [line for line in text.splitlines() if line and not line.startswith('#')]

    def scalar(value):
        if value.startswith('['):
            return [scalar(item.strip()) for item in value[1:-1].split(',')]
        try:
            return json.loads(value)
        except ValueError:
            return value

    def block(index, indent):
        result = {}
        while index < len(lines):
            line = lines[index]
            depth = len(line) - len(line.lstrip())
            if depth < indent or line.lstrip().startswith('- '):
                break
            key, _, value = line.strip().partition(':')
            index += 1
            if value.strip():
                result[key] = scalar(value.strip())
            elif lines[index].lstrip().startswith('- '):
                result[key] = []
                while index < len(lines) and lines[index].lstrip().startswith('- '):
                    start = lines[index].index('- ')
                    lines[index] = lines[index].replace('- ', '  ', 1)
                    item, index = block(index, start + 2)
                    result[key].append(item)
            else:
                result[key], index = block(index, depth + 2)
        return result, index
    return block(0, 0)[0]


class CommandLine(Case):
    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual((result.returncode, result.stdout.split()), (0, [*SAFE, *UNSAFE]))

    def test_json_of_safe_presets(self):
        for name in SAFE:
            result = cli('--preset', name, '--json')
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertEqual(json.loads(result.stdout), engine.analyze_mounting(name))

    def test_json_keys(self):
        report = json.loads(cli('--json').stdout)
        self.assertEqual(set(report), {
            'schema_version', 'preset', 'ok', 'status', 'speaker', 'room', 'current_aiming', 'optimal_aiming',
            'spread_before_db', 'spread_after_db', 'spread_improvement_db', 'zones', 'rigging', 'dsp', 'flags', 'note'})
        self.assertEqual(set(report['zones'][0]), {
            'name', 'x_m', 'y_m', 'ear_z_m', 'priority', 'distance_m', 'required_tilt_down_deg', 'required_pan_deg',
            'inverse_square_db', 'current', 'optimal'})

    def test_unsafe_presets_exit_2_in_every_mode(self):
        for name, code in UNSAFE.items():
            for mode in ([], ['--json'], ['--emit-yaml']):
                with self.subTest(name=name, mode=mode):
                    result = cli('--preset', name, *mode)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(code, result.stderr)
                    if mode == ['--json']:
                        self.assertEqual(json.loads(result.stdout)['error']['code'], code)
                    else:
                        self.assertEqual(result.stdout, '')

    def test_printed_yaml_lints_clean(self):
        for name in SAFE:
            result = cli('--preset', name, '--emit-yaml')
            self.assertEqual(result.returncode, 0)
            config = parse_yaml(result.stdout)
            self.assertEqual(config, engine.build_camilladsp_config(name))
            report = lint_dsp_config(config)
            self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_text_report(self):
        result = cli('--preset', OVERSHOOT)
        self.assertEqual(result.returncode, 0)
        self.assertIn('Warning TWEETER_BEAM_OVERSHOOT', result.stdout)
        self.assertIn('Still outside the -6 dB beam with the optimal aim: workbench', result.stdout)

    def test_default_preset(self):
        self.assertEqual(json.loads(cli('--json').stdout)['preset'], OPTIMAL)

    def test_invalid_arguments_exit_2(self):
        for args in (['--nope'], ['--preset'], ['--preset', 'nope'], ['--json', '--emit-yaml'], ['extra']):
            with self.subTest(args=args):
                result = cli(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertTrue(result.stderr)


class Repository(Case):
    def test_runner_lists_the_test_once(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'speaker_mounting_aiming_engine.py'"), 1)

    def test_doc_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)[^)]*\)', DOC.read_text(encoding='utf-8'))
        self.assertTrue(links)
        for link in links:
            self.assertTrue((DOC.parent / link).is_file(), link)

    def test_doc_names_every_preset_and_flag(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*engine.PRESETS, 'TWEETER_BEAM_OVERSHOOT', 'EXCESSIVE_COVERAGE_SPREAD',
                     'CEILING_GLARE_BOUNDARY_RISK', 'SECONDARY_SAFETY_CABLE_RECOMMENDED'):
            self.assertIn(f'`{name}`', text)

    def test_doc_output_is_verbatim(self):
        self.assertIn(cli('--preset', OVERSHOOT).stdout, DOC.read_text(encoding='utf-8'))

    def test_imports_only_the_standard_library_and_the_linter(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'), feature_version=(3, 9))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(names, {'argparse', 'fractions', 'json', 'math', 'sys', 'garage_audio.dsp_linter'})


if __name__ == '__main__':
    unittest.main()
