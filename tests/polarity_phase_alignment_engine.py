"""Polarity, time-of-flight and crossover phase alignment. Synthetic, standard library only, no audio."""
import cmath
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import polarity_phase_alignment_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.polarity_phase_alignment_engine'
IN_PHASE = 20 * math.log10(2)


def channel(name, arrival=10.0, sign=1, corner=80.0, **more):
    return {'name': name, 'peak_sign': sign, 'crossover_hz': corner,
            **({} if 'distance_m' in more else {'arrival_ms': arrival}), **more}


def setup(*channels, **more):
    return {'sample_rate_hz': 48000, 'channels': list(channels), **more}


def pair(one=None, two=None, **more):
    return setup({**channel('L'), **(one or {})}, {**channel('Sub1'), **(two or {})}, **more)


def rows(report):
    return {row['name']: row for row in report['channels']}


def cli(*args, stdin=None):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, input=stdin, capture_output=True, text=True,
                          timeout=60)


def read_yaml(text):
    """The subset of YAML that the engine writes. Every scalar in it is a JSON value."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and line != '---' and not line.startswith('#')]

    def block(at, indent):
        is_list = lines[at][1].startswith('- ')
        result = [] if is_list else {}
        while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- ') == is_list:
            if is_list:
                lines[at] = indent + 2, lines[at][1][2:]
                item, at = block(at, indent + 2)
                result.append(item)
                continue
            key, _, value = lines[at][1].partition(':')
            if key in result:
                raise ValueError(f'{key} is there twice')
            at += 1
            result[key], at = (json.loads(value), at) if value else block(at, lines[at][0])
        return result, at

    result, end = block(0, 0)
    if end != len(lines):
        raise ValueError(f'line not read: {lines[end]}')
    return result


class Refusals(unittest.TestCase):
    def refused(self, value, code, field=None):
        with self.assertRaises(engine.AlignmentRefused) as caught:
            engine.analyze(value)
        self.assertEqual(caught.exception.code, code)
        if field:
            self.assertIn(field, caught.exception.message)

    def test_negative_requested_delay(self):
        self.refused(pair(two={'requested_delay_ms': -0.001}), 'negative_delay', 'Sub1')

    def test_excessive_requested_delay(self):
        self.refused(pair(two={'requested_delay_ms': 20.001}), 'excessive_delay')

    def test_excessive_computed_delay(self):
        self.refused(pair({'arrival_ms': 30.001}), 'excessive_delay', 'Sub1')

    def test_requested_delay_does_not_hide_an_excessive_solution(self):
        self.refused(pair({'arrival_ms': 35.0}, {'requested_delay_ms': 5.0}), 'excessive_delay')

    def test_reference_that_needs_a_negative_delay(self):
        self.refused(pair({'arrival_ms': 12.0}, reference_channel='Sub1'), 'negative_delay', 'L')

    def test_unknown_reference(self):
        self.refused(pair(reference_channel='R'), 'invalid_reference')
        self.refused(pair(reference_channel=['L']), 'invalid_reference')

    def test_positive_channel_gain(self):
        self.refused(pair({'gain_db': 0.01}), 'unsafe_gain')

    def test_positive_master_gain(self):
        self.refused(pair(master_gain_db=0.01), 'unsafe_gain')

    def test_positive_channel_gain_is_not_offset_by_a_master_cut(self):
        self.refused(pair({'gain_db': 3.0}, master_gain_db=-10.0), 'unsafe_gain')

    def test_limiter_above_range(self):
        for value in (-0.09, 0.0, 3.0):
            with self.subTest(value=value):
                self.refused(pair(limiter_dbfs=value), 'unsafe_limiter')

    def test_limiter_below_range(self):
        self.refused(pair(limiter_dbfs=-12.01), 'unsafe_limiter')

    def test_sample_rate(self):
        for value in (0, -48000, 44100.5):
            with self.subTest(value=value):
                self.refused({**pair(), 'sample_rate_hz': value}, 'invalid_sample_rate')

    def test_missing_sample_rate(self):
        value = pair()
        del value['sample_rate_hz']
        self.refused(value, 'missing_field')

    def test_crossover_zero_and_negative(self):
        for value in (0, -80):
            with self.subTest(value=value):
                self.refused(pair({'crossover_hz': value}), 'invalid_crossover')

    def test_crossover_from_half_the_sample_rate(self):
        self.refused(pair({'crossover_hz': 24000}), 'invalid_crossover')
        engine.analyze(pair({'crossover_hz': 23999}))

    def test_missing_crossover(self):
        value = pair()
        del value['channels'][0]['crossover_hz']
        self.refused(value, 'missing_field')

    def test_distance(self):
        for value in (0, -1.0, 100.1):
            with self.subTest(value=value):
                self.refused(setup(channel('L', distance_m=value), channel('R')), 'invalid_distance')

    def test_temperature(self):
        for value in (-600, -40.1, 60.1):
            with self.subTest(value=value):
                self.refused(pair(temperature_c=value), 'invalid_temperature')

    def test_peak_sign(self):
        for value in (0, 2, 0.5, True, '1', None, math.nan):
            with self.subTest(value=value):
                self.refused(pair({'peak_sign': value}), 'invalid_peak_sign')

    def test_non_finite_numbers(self):
        for value in (math.nan, math.inf, -math.inf):
            for field in ('arrival_ms', 'crossover_hz', 'gain_db', 'requested_delay_ms', 'crossover_phase_offset_deg'):
                with self.subTest(field=field, value=value):
                    self.refused(pair({field: value}), 'invalid_value')

    def test_bools_and_texts_are_no_numbers(self):
        for value in (True, False, '3', None, [1]):
            for field in ('arrival_ms', 'crossover_hz', 'gain_db', 'requested_delay_ms'):
                with self.subTest(field=field, value=value):
                    self.refused(pair({field: value}), 'invalid_value')
            self.refused({**pair(), 'sample_rate_hz': value}, 'invalid_value')

    def test_huge_whole_number(self):
        for field in ('crossover_hz', 'requested_delay_ms', 'arrival_ms', 'gain_db'):
            self.refused(pair({field: 10 ** 400}), 'invalid_value')

    def test_duplicate_names_whatever_the_case(self):
        self.refused(setup(channel('L'), channel('l')), 'duplicate_name')

    def test_bad_names(self):
        for value in ('', ' ', None, 3, 'a: b', '1', 'x' * 33, 'L\n'):
            with self.subTest(value=value):
                self.refused(setup(channel(value), channel('R')), 'invalid_name')

    def test_channel_count(self):
        self.refused(setup(channel('L')), 'invalid_channels')
        self.refused(setup(*(channel(f'C{index}') for index in range(9))), 'invalid_channels')
        self.refused({'sample_rate_hz': 48000}, 'invalid_channels')

    def test_arrival_and_distance_are_exclusive(self):
        self.refused(setup({**channel('L'), 'distance_m': 3.0}, channel('R')), 'invalid_arrival')
        self.refused(setup({'name': 'L', 'peak_sign': 1, 'crossover_hz': 80}, channel('R')), 'invalid_arrival')

    def test_negative_arrival(self):
        self.refused(pair({'arrival_ms': -1}), 'invalid_arrival')

    def test_unknown_fields(self):
        self.refused(pair(eq_boost_db=6), 'unknown_field')
        self.refused(pair({'boost_db': 6}), 'unknown_field')

    def test_wrong_shapes(self):
        for value in (None, [], 'text', 3):
            self.refused(value, 'invalid_value')
        self.refused(setup('L', 'R'), 'invalid_value')

    def test_role_and_source(self):
        self.refused(pair({'role': 'tweeter'}), 'invalid_value')
        self.refused(pair({'source': 'centre'}), 'invalid_value')

    def test_unknown_preset(self):
        for value in ('nothing', None, ['a']):
            with self.assertRaises(engine.AlignmentRefused) as caught:
                engine.get_preset(value)
            self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_yaml_is_refused_too(self):
        for name in engine.UNSAFE_PRESETS:
            with self.assertRaises(engine.AlignmentRefused):
                engine.dsp_config(engine.get_preset(name))


class TimeOfFlight(unittest.TestCase):
    def test_speed_at_0(self):
        self.assertAlmostEqual(engine.speed_of_sound(0), 331.3)

    def test_speed_at_20(self):
        self.assertAlmostEqual(engine.speed_of_sound(20), 343.42)

    def test_speed_at_35(self):
        self.assertAlmostEqual(engine.speed_of_sound(35), 352.51)

    def test_distance_to_time(self):
        self.assertAlmostEqual(engine.time_of_flight_ms(3.4342, 20), 10.0)
        self.assertAlmostEqual(engine.time_of_flight_ms(3.313, 0), 10.0)
        self.assertAlmostEqual(engine.time_of_flight_ms(3.5251, 35), 10.0)

    def test_distance_in_a_report(self):
        report = engine.analyze(setup(channel('L', distance_m=3.313), channel('R', distance_m=6.626), temperature_c=0))
        self.assertEqual([row['arrival_ms'] for row in report['channels']], [10.0, 20.0])
        self.assertEqual(rows(report)['L']['delay_ms'], 10.0)

    def test_default_temperature_is_20(self):
        self.assertEqual(engine.analyze(pair())['speed_of_sound_mps'], 343.42)

    def test_warm_air_needs_less_delay(self):
        def delay(temperature):
            value = setup(channel('L', distance_m=2), channel('R', distance_m=4), temperature_c=temperature)
            return rows(engine.analyze(value))['L']['delay_ms']
        self.assertGreater(delay(0), delay(35))


class Model(unittest.TestCase):
    def test_summation_against_the_complex_sum(self):
        for phase in (0, 30, 90, 120, 150, -75, 400):
            expected = 20 * math.log10(abs(1 + cmath.exp(1j * math.radians(phase))))
            self.assertAlmostEqual(engine.summation_db(phase), expected)

    def test_summation_floor(self):
        self.assertEqual(engine.summation_db(180), engine.FLOOR_DB)

    def test_wrap(self):
        for angle, expected in ((0, 0), (180, 180), (-180, 180), (190, -170), (720, 0), (-190, 170)):
            self.assertAlmostEqual(engine.wrap_deg(angle), expected)

    def test_a_late_channel_lags(self):
        state = engine.analyze(pair(two={'arrival_ms': 13.125}))['pairs'][0]['before']
        self.assertAlmostEqual(state['delay_phase_deg'], 90)
        self.assertAlmostEqual(state['phase_at_crossover_deg'], -90)
        self.assertAlmostEqual(state['summation']['at_crossover_db'], 3.0103, places=3)

    def test_order_of_a_pair_does_not_change_its_levels(self):
        one, two = channel('L', 11, crossover_phase_offset_deg=30), channel('Sub1', 14, -1)
        first, second = (engine.analyze(value)['pairs'][0] for value in (setup(one, two), setup(two, one)))
        self.assertEqual(first['before']['summation'], second['before']['summation'])

    def test_crossover_of_a_pair_is_the_geometric_mean(self):
        self.assertEqual(engine.analyze(pair({'crossover_hz': 50}, {'crossover_hz': 200}))['pairs'][0]['crossover_hz'], 100)

    def test_worst_is_not_above_average(self):
        for name in engine.SAFE_PRESETS:
            for item in engine.analyze(engine.get_preset(name))['pairs']:
                for state in ('before', 'after'):
                    self.assertLessEqual(item[state]['summation']['worst_db'],
                                         item[state]['summation']['average_db'] + 1e-6)
                    self.assertLessEqual(item[state]['summation']['average_db'], 6.0207)


class Detection(unittest.TestCase):
    def test_negative_peak(self):
        found = rows(engine.analyze(pair(two={'peak_sign': -1})))
        self.assertEqual(found['Sub1']['flags'], ['POLARITY_INVERTED'])
        self.assertEqual(found['Sub1']['polarity'], 'inverted')
        self.assertEqual((found['L']['flags'], found['L']['polarity']), ([], 'normal'))

    def test_float_sign_is_accepted(self):
        self.assertEqual(rows(engine.analyze(pair({'peak_sign': -1.0})))['L']['peak_sign'], -1)

    def test_opposition_from_135_degrees(self):
        for offset, expected in ((134.9, False), (135, True), (-135, True), (180, True), (225, True), (226, False)):
            with self.subTest(offset=offset):
                state = engine.analyze(pair(two={'crossover_phase_offset_deg': offset}))['pairs'][0]
                self.assertEqual('POLARITY_INVERTED' in state['flags'], expected)

    def test_opposition_names_its_cause(self):
        by_time = engine.analyze(pair(two={'arrival_ms': 16.25}))
        self.assertEqual(by_time['pairs'][0]['before']['opposition_cause'], 'arrival_time')
        self.assertFalse(any(row['invert_polarity'] for row in by_time['channels']))
        by_wiring = engine.analyze(pair(two={'peak_sign': -1}))
        self.assertEqual(by_wiring['pairs'][0]['before']['opposition_cause'], 'polarity_or_crossover')
        self.assertIsNone(engine.analyze(pair())['pairs'][0]['before']['opposition_cause'])

    def test_both_inverted_are_flagged_and_not_a_null(self):
        report = engine.analyze(pair({'peak_sign': -1}, {'peak_sign': -1}))
        self.assertEqual(report['flags'], ['POLARITY_INVERTED'])
        self.assertEqual(report['pairs'][0]['flags'], [])

    def test_misaligned_by_time(self):
        for late, expected in ((0.1, False), (0.11, True)):
            report = engine.analyze(pair(two={'arrival_ms': 10 + late}))
            self.assertEqual('DELAY_MISALIGNED' in report['pairs'][0]['flags'], expected)
            self.assertEqual('DELAY_MISALIGNED' in rows(report)['L']['flags'], expected)

    def test_misaligned_by_phase(self):
        high = {'crossover_hz': 2000}
        report = engine.analyze(pair(high, {**high, 'arrival_ms': 10.05}))
        self.assertIn('DELAY_MISALIGNED', report['pairs'][0]['flags'])

    def test_null_risk_threshold(self):
        # 2 cos(phi / 2) = -6 dB at 151.0 degrees.
        for offset, expected in ((150, False), (152, True)):
            report = engine.analyze(pair(two={'crossover_phase_offset_deg': offset}))
            self.assertEqual('PHASE_NULL_RISK' in report['flags'], expected)

    def test_null_away_from_the_crossover_is_found(self):
        report = engine.analyze(pair(two={'arrival_ms': 14.0}))       # 180 degrees at 125 Hz
        self.assertGreater(report['pairs'][0]['before']['summation']['at_crossover_db'], 0)
        self.assertIn('PHASE_NULL_RISK', report['flags'])


class Solver(unittest.TestCase):
    def test_latest_arrival_is_the_reference(self):
        report = engine.analyze(setup(channel('L', 9), channel('R', 12), channel('Sub1', 10)))
        self.assertEqual(report['reference_channel'], 'R')
        self.assertEqual([row['delay_ms'] for row in report['channels']], [3.0, 0.0, 2.0])
        self.assertEqual([row['is_reference'] for row in report['channels']], [False, True, False])

    def test_named_reference_with_the_same_arrival(self):
        self.assertEqual(engine.analyze(pair(reference_channel='Sub1'))['reference_channel'], 'Sub1')

    def test_delay_of_exactly_20(self):
        self.assertEqual(rows(engine.analyze(pair({'arrival_ms': 30})))['Sub1']['delay_ms'], 20.0)

    def test_delays_stay_in_bounds(self):
        for late in (0, 0.03, 1.7, 9.99, 19.9999):
            for row in engine.analyze(pair({'arrival_ms': 10 + late}))['channels']:
                self.assertTrue(0 <= row['delay_ms'] <= 20)
                self.assertEqual(math.copysign(1, row['delay_ms']), 1)

    def test_requested_delay_is_applied_and_judged(self):
        report = engine.analyze(pair({'arrival_ms': 14}, {'requested_delay_ms': 1.0}))
        self.assertEqual((rows(report)['Sub1']['delay_ms'], rows(report)['Sub1']['solved_delay_ms']), (1.0, 4.0))
        self.assertAlmostEqual(report['pairs'][0]['after']['arrival_difference_ms'], -3)
        self.assertIn('DELAY_MISALIGNED', report['pairs'][0]['after']['flags'])

    def test_flips_the_inverted_side(self):
        for sign in ((1, -1), (-1, 1)):
            report = engine.analyze(pair({'peak_sign': sign[0]}, {'peak_sign': sign[1]}))
            self.assertEqual([row['invert_polarity'] for row in report['channels']], [item < 0 for item in sign])

    def test_tie_prefers_no_flip(self):
        for value in (pair(two={'crossover_phase_offset_deg': 90}), pair({'peak_sign': -1}, {'peak_sign': -1})):
            self.assertFalse(any(row['invert_polarity'] for row in engine.analyze(value)['channels']))

    def test_opposed_crossover_flips_the_sub_and_not_both_mains(self):
        report = engine.analyze(setup(channel('L'), channel('R'), channel('Sub1', crossover_phase_offset_deg=180)))
        self.assertEqual([row['invert_polarity'] for row in report['channels']], [False, False, True])

    def test_inverted_wiring_and_opposed_crossover_cancel(self):
        report = engine.analyze(pair(two={'peak_sign': -1, 'crossover_phase_offset_deg': 180}))
        self.assertFalse(any(row['invert_polarity'] for row in report['channels']))
        self.assertIn('measure again', ' '.join(report['recommendations']))

    def test_no_single_flip_is_better(self):
        value = setup(channel('L', 9, -1), channel('R', 11), channel('Sub1', 14, crossover_phase_offset_deg=140),
                      channel('Sub2', 6, -1, crossover_phase_offset_deg=-60))
        best = engine.analyze(value)['overall']['after_db']
        for item in value['channels']:
            # A flip of the wiring gives the solver the mirrored problem, with the same best result.
            item['peak_sign'] *= -1
            self.assertAlmostEqual(engine.analyze(value)['overall']['after_db'], best, places=3)

    def test_recovery_is_after_minus_before(self):
        for name in engine.SAFE_PRESETS:
            report = engine.analyze(engine.get_preset(name))
            for item in report['pairs']:
                self.assertAlmostEqual(item['bass_recovery_db'], item['after']['summation']['average_db']
                                       - item['before']['summation']['average_db'], places=3)
            overall = report['overall']
            self.assertAlmostEqual(overall['bass_recovery_db'], overall['after_db'] - overall['before_db'], places=3)

    def test_full_recovery_of_an_inverted_pair(self):
        item = engine.analyze(pair(two={'peak_sign': -1}))['pairs'][0]
        self.assertEqual(item['before']['summation']['average_db'], -30)
        self.assertAlmostEqual(item['after']['summation']['average_db'], IN_PHASE, places=3)
        self.assertAlmostEqual(item['bass_recovery_db'], 30 + IN_PHASE, places=3)

    def test_a_loss_is_reported(self):
        # The later arrival made up for the crossover phase at Fc.
        report = engine.analyze(pair(two={'arrival_ms': 13.125, 'crossover_phase_offset_deg': 90}))
        self.assertLess(report['overall']['bass_recovery_db'], 0)
        self.assertIn('Do not apply it.', ' '.join(report['recommendations']))

    def test_input_is_not_changed_and_result_is_deterministic(self):
        value = engine.get_preset('ported_sub_180_phase_null')
        before = json.dumps(value)
        self.assertEqual(json.dumps(engine.dsp_config(value)), json.dumps(engine.dsp_config(value)))
        self.assertEqual(json.dumps(value), before)


class Presets(unittest.TestCase):
    def test_names(self):
        self.assertEqual(engine.SAFE_PRESETS, ('inverted_right_main_wiring', 'ported_sub_180_phase_null',
                                               'dual_sub_asymmetric_garage_alignment', 'aligned_2_1_baseline'))

    def test_a_preset_is_a_copy(self):
        engine.get_preset('aligned_2_1_baseline')['channels'].clear()
        self.assertEqual(len(engine.get_preset('aligned_2_1_baseline')['channels']), 3)

    def test_inverted_right(self):
        report = engine.analyze(engine.get_preset('inverted_right_main_wiring'))
        self.assertIn('POLARITY_INVERTED', rows(report)['R']['flags'])
        self.assertEqual([row['invert_polarity'] for row in report['channels']], [False, True])
        self.assertGreater(report['overall']['bass_recovery_db'], 10)

    def test_ported_sub(self):
        report = engine.analyze(engine.get_preset('ported_sub_180_phase_null'))
        self.assertIn('PHASE_NULL_RISK', report['flags'])
        self.assertGreater(abs(report['pairs'][1]['before']['phase_at_crossover_deg']), 170)
        self.assertEqual([row['invert_polarity'] for row in report['channels']], [False, False, True])
        self.assertGreater(report['pairs'][1]['after']['summation']['worst_db'], 5.9)

    def test_dual_sub(self):
        report = engine.analyze(engine.get_preset('dual_sub_asymmetric_garage_alignment'))
        self.assertEqual(report['reference_channel'], 'Sub2')
        self.assertFalse(any(row['invert_polarity'] for row in report['channels']))
        self.assertAlmostEqual(rows(report)['Sub1']['delay_ms'], 3.5 / 343.42 * 1000, places=3)
        self.assertAlmostEqual(report['overall']['after_worst_db'], IN_PHASE, places=3)

    def test_baseline(self):
        report = engine.analyze(engine.get_preset('aligned_2_1_baseline'))
        self.assertEqual((report['flags'], report['overall']['bass_recovery_db']), ([], 0))
        self.assertAlmostEqual(report['overall']['before_db'], IN_PHASE, places=3)
        self.assertEqual(report['recommendations'], ['Already aligned: change nothing.'])

    def test_no_flag_is_left_after_a_safe_preset(self):
        for name in engine.SAFE_PRESETS:
            for item in engine.analyze(engine.get_preset(name))['pairs']:
                self.assertEqual(item['after']['flags'], [])


class CamillaDsp(unittest.TestCase):
    def test_every_safe_preset_lints_clean(self):
        for name in engine.SAFE_PRESETS:
            result = engine.dsp_config(engine.get_preset(name))
            for config in (result['config'], read_yaml(result['yaml'])):
                with self.subTest(name=name):
                    lint = lint_dsp_config(config)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_yaml_is_the_configuration(self):
        for name in engine.SAFE_PRESETS:
            result = engine.dsp_config(engine.get_preset(name))
            self.assertEqual(read_yaml(result['yaml']), result['config'])

    def test_filters_are_in_bounds_and_follow_the_report(self):
        for name in engine.SAFE_PRESETS:
            result = engine.dsp_config(engine.get_preset(name))
            filters = result['config']['filters']
            for row in result['report']['channels']:
                gain, delay = (filters[f"{row['name']}_{kind}"]['parameters'] for kind in ('level', 'delay'))
                self.assertLessEqual(gain['gain'], 0)
                self.assertIs(gain['inverted'], row['invert_polarity'])
                self.assertEqual((delay['delay'], delay['unit']), (row['delay_ms'], 'ms'))
                self.assertTrue(0 <= delay['delay'] <= 20)
            self.assertEqual({item['type'] for item in filters.values()}, {'Gain', 'Delay', 'Limiter'})

    def test_limiter_is_last_on_every_output(self):
        for name in engine.SAFE_PRESETS:
            config = engine.dsp_config(engine.get_preset(name))['config']
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps],
                             [[index] for index in range(config['devices']['playback']['channels'])])
            self.assertTrue(all(step['names'][-1] == 'output_limiter' for step in steps))

    def test_gains_add_up_and_the_limiter_is_used(self):
        config = engine.dsp_config(pair({'gain_db': -2.5}, master_gain_db=-3, limiter_dbfs=-12))['config']
        self.assertEqual(config['filters']['L_level']['parameters']['gain'], -5.5)
        self.assertEqual(config['filters']['Sub1_level']['parameters']['gain'], -3)
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -12)

    def test_extreme_accepted_values_lint_clean(self):
        for value in (pair({'gain_db': -60}, master_gain_db=-60), pair({'arrival_ms': 30}), pair(limiter_dbfs=-0.1),
                      pair({'arrival_ms': 10.0001}), {**pair(), 'sample_rate_hz': 192000},
                      setup(*(channel(f'Sub{index}', index) for index in range(8)))):
            engine.dsp_config(value)

    def test_sources(self):
        found = engine.analyze(setup(channel('Left'), channel('front_r'), channel('Centre'), channel('Sub1'),
                                     channel('X', source='left')))['channels']
        self.assertEqual([row['source'] for row in found], ['left', 'right', 'mono', 'mono', 'left'])
        self.assertEqual([row['role'] for row in found], ['main', 'main', 'main', 'sub', 'main'])

    def test_placeholders(self):
        text = engine.dsp_config(engine.get_preset('aligned_2_1_baseline'))['yaml']
        self.assertIn('hw:CAPTURE_PLACEHOLDER', text)
        self.assertIn('hw:PLAYBACK_PLACEHOLDER', text)


class CommandLine(unittest.TestCase):
    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in engine.PRESETS:
            self.assertIn(name, done.stdout)

    def test_list_presets_json(self):
        found = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([item['name'] for item in found if not item['safe']], list(engine.UNSAFE_PRESETS))

    def test_text_report(self):
        done = cli('--preset', 'inverted_right_main_wiring')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('R: invert the polarity.', done.stdout)

    def test_json_report(self):
        done = cli('--preset', 'ported_sub_180_phase_null', '--json')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout), engine.analyze(engine.get_preset('ported_sub_180_phase_null')))

    def test_emit_yaml(self):
        done = cli('--preset', 'dual_sub_asymmetric_garage_alignment', '--emit-yaml')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(lint_dsp_config(read_yaml(done.stdout))['verdict'], 'pass')

    def test_unsafe_presets_exit_2(self):
        for name, code in zip(engine.UNSAFE_PRESETS, ('negative_delay', 'excessive_delay')):
            done = cli('--preset', name, '--json')
            self.assertEqual((done.returncode, json.loads(done.stdout)['error']['code']), (2, code))

    def test_refusal_as_text(self):
        done = cli('--preset', 'unsafe_negative_delay', '--emit-yaml')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('refused: Sub1.requested_delay_ms'))

    def test_stdin(self):
        done = cli('--input', '-', '--json', stdin=json.dumps(pair()))
        self.assertEqual((done.returncode, json.loads(done.stdout)['flags']), (0, []))

    def test_unsafe_input_exits_2(self):
        done = cli('--input', '-', '--json', stdin=json.dumps(pair(master_gain_db=6)))
        self.assertEqual((done.returncode, json.loads(done.stdout)['error']['code']), (2, 'unsafe_gain'))

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'setup.json')
            path.write_text(json.dumps(pair()))
            self.assertEqual(engine.read_input(str(path)), pair())
            with self.assertRaises(engine.AlignmentRefused) as caught:
                engine.read_input(str(Path(folder, 'missing.json')))
            self.assertEqual(caught.exception.code, 'input_unreadable')

    def test_bad_json(self):
        for data in (b'', b'{', b'\xff', b'{"a": NaN}', b'{"a": 1, "a": 2}', b'[' * 100_000, b' ' * 300_000):
            with self.subTest(data=data[:20]), self.assertRaises(engine.AlignmentRefused) as caught:
                engine.parse_json(data)
            self.assertEqual(caught.exception.code, 'invalid_input')

    def test_usage_errors_exit_2(self):
        for args in ((), ('--nothing',), ('--list-presets', '--emit-yaml'),
                     ('--preset', 'aligned_2_1_baseline', '--json', '--emit-yaml')):
            self.assertEqual(cli(*args).returncode, 2)

    def test_unknown_preset_exits_2(self):
        self.assertEqual(cli('--preset', 'nothing').returncode, 2)


if __name__ == '__main__':
    unittest.main()
