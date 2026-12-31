"""The THD and clean SPL ceiling engine: crossings, seat level, bottlenecks, limiter, refusals, YAML and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Expected values are worked
out by hand. Run it with python3 -m unittest tests/thd_spl_ceiling_engine.py from the root of the checkout.
"""
import ast
import copy
import json
import math
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import thd_spl_ceiling_engine as engine
from garage_audio.dsp_linter import lint_dsp_config

DOC = ROOT / 'docs/thd-spl-ceiling-engine.md'
COMMAND = 'garage_audio.thd_spl_ceiling_engine'
BOOKSHELF, PA = 'bookshelf_6in_bass_thd_limited', 'pa_12in_high_output_clean'
TWEETER, PORTED = 'tweeter_harsh_compression_knee', 'ported_15in_sub_30hz_thd_limit'
SAFE = (BOOKSHELF, PA, TWEETER, PORTED)
CLEAN = {'sub_bass': 1.0, 'midbass': 0.5, 'midrange': 0.2, 'treble': 0.1}


def steps(levels=(80.0, 90.0, 100.0), compression=(0.0, 0.5, 1.0), **bands):
    """Clean steps, with the THD of the given bands replaced."""
    return [{'spl_1m_db': level, 'compression_db': compression[index],
             'thd_pct': {**CLEAN, **{band: values[index] for band, values in bands.items()}}}
            for index, level in enumerate(levels)]


def analyze(measured=None, full=110.0, **values):
    return engine.analyze_ceiling(steps=steps() if measured is None else measured, spl_at_0dbfs_1m_db=full, **values)


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', COMMAND, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Base(unittest.TestCase):
    def refused(self, start, call=analyze, *args, code=None, **values):
        with self.assertRaises(engine.ThdSplCeilingError) as caught:
            call(*args, **values)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)


class Crossings(Base):
    def test_midpoint(self):
        self.assertEqual(engine.limit_crossing([80, 90], [2, 4], 3), ('crossed', 85.0))

    def test_uneven_share(self):
        status, level = engine.limit_crossing([92, 96], [8.5, 16.0], 10.0)
        self.assertEqual(status, 'crossed')
        self.assertAlmostEqual(level, 92.8)

    def test_value_on_the_limit_is_still_clean(self):
        self.assertEqual(engine.limit_crossing([80, 90], [1, 3], 3), ('clean', 90))

    def test_crossing_right_on_a_step(self):
        self.assertEqual(engine.limit_crossing([80, 90, 100], [1, 3, 5], 3), ('crossed', 90))

    def test_never_crossed(self):
        self.assertEqual(engine.limit_crossing([80, 90], [1, 2], 3), ('clean', 90))

    def test_exceeded_at_the_lowest_step(self):
        self.assertEqual(engine.limit_crossing([80, 90], [4, 5], 3), ('exceeded_at_lowest_step', 80))

    def test_first_crossing_counts_if_thd_falls_again(self):
        self.assertEqual(engine.limit_crossing([80, 90, 100], [2, 4, 1], 3), ('crossed', 85.0))

    def test_compression_knee(self):
        report = analyze(steps(compression=(0.0, 1.0, 5.0)))
        self.assertAlmostEqual(report['clean_spl_1m_db'], 92.5)
        self.assertAlmostEqual(report['compression_at_ceiling_db'], 2.0)

    def test_compression_at_the_ceiling_is_interpolated(self):
        report = analyze(steps(sub_bass=(1.0, 5.0, 15.0)))
        self.assertAlmostEqual(report['clean_spl_1m_db'], 95.0)
        self.assertAlmostEqual(report['compression_at_ceiling_db'], 0.75)


class SeatLevel(Base):
    def test_one_meter(self):
        self.assertEqual(engine.seat_spl_db(100.0, 1.0), 100.0)

    def test_two_meters(self):
        self.assertAlmostEqual(engine.seat_spl_db(100.0, 2.0), 93.9794, places=4)

    def test_ten_meters_with_room_gain(self):
        self.assertAlmostEqual(engine.seat_spl_db(100.0, 10.0, 3.0), 83.0)

    def test_closer_than_one_meter_is_louder(self):
        self.assertAlmostEqual(engine.seat_spl_db(80.0, 0.1), 100.0)

    def test_report_uses_distance_and_room_gain(self):
        report = analyze(listening_distance_m=10.0, room_gain_db=-2.0)
        self.assertAlmostEqual(report['clean_spl_seat_db'], 78.0)

    def test_defaults(self):
        report = analyze()
        self.assertEqual(report['clean_spl_seat_db'], report['clean_spl_1m_db'])


class Bottlenecks(Base):
    def limited(self, code, level, **bands):
        report = analyze(steps(**bands))
        self.assertEqual(report['bottleneck'], code)
        self.assertAlmostEqual(report['clean_spl_1m_db'], level)
        self.assertFalse(report['measurement_limited'])

    def test_sub(self):
        self.limited('LIMITING_BAND_SUB_THD', 95.0, sub_bass=(1.0, 5.0, 15.0))

    def test_midbass(self):
        self.limited('LIMITING_BAND_MIDBASS_THD', 92.5, midbass=(1.0, 2.0, 6.0))

    def test_midrange(self):
        self.limited('LIMITING_BAND_MIDRANGE_THD', 95.0, midrange=(0.2, 1.0, 2.0))

    def test_tweeter(self):
        self.limited('LIMITING_BAND_TWEETER_THD', 95.0, treble=(0.1, 0.5, 1.5))

    def test_compression(self):
        self.limited('POWER_COMPRESSION_KNEE', 95.0, compression=(0.0, 1.0, 3.0))

    def test_clean(self):
        report = analyze()
        self.assertEqual((report['bottleneck'], report['clean_spl_1m_db']), ('HEADROOM_CLEAN', 100.0))
        self.assertTrue(report['measurement_limited'])
        self.assertIn('highest step', ' '.join(report['notes']))

    def test_lowest_ceiling_wins(self):
        self.limited('LIMITING_BAND_TWEETER_THD', 92.0, treble=(0.1, 0.9, 1.4), sub_bass=(1.0, 5.0, 15.0))

    def test_a_tie_goes_to_the_lower_band(self):
        self.limited('LIMITING_BAND_SUB_THD', 95.0, sub_bass=(1.0, 5.0, 15.0), treble=(0.1, 0.5, 1.5))

    def test_every_limit_is_listed(self):
        self.assertEqual([item['code'] for item in analyze()['limits']],
                         [*(row[3] for row in engine.BANDS.values()), 'POWER_COMPRESSION_KNEE'])

    def test_exceeded_at_the_lowest_step_gives_no_limiter(self):
        report = analyze(steps(midrange=(2.0, 3.0, 4.0)))
        self.assertTrue(report['limit_exceeded_at_lowest_step'])
        self.assertEqual(report['clean_spl_1m_db'], 80.0)
        for name in ('limiter_threshold_dbfs', 'protection', 'camilladsp'):
            self.assertIsNone(report[name])

    def test_exceeded_beats_a_crossing_at_the_same_level(self):
        report = analyze(steps(sub_bass=(10.0, 12.0, 14.0), treble=(1.2, 2.0, 3.0)))
        self.assertEqual(report['bottleneck'], 'LIMITING_BAND_TWEETER_THD')
        self.assertTrue(report['limit_exceeded_at_lowest_step'])

    def test_bands_that_were_not_measured_are_named(self):
        measured = [{**step, 'thd_pct': {'sub_bass': 1.0}} for step in steps()]
        self.assertIn('midbass, midrange, treble', ' '.join(analyze(measured)['notes']))

    def test_drive_in_dbfs_gives_the_same_ceiling(self):
        measured = steps(sub_bass=(1.0, 5.0, 15.0))
        for step in measured:
            step['drive_dbfs'] = step.pop('spl_1m_db') - 110.0
        self.assertAlmostEqual(analyze(measured)['clean_spl_1m_db'], 95.0)

    def test_a_stricter_limit_lowers_the_ceiling(self):
        report = analyze(steps(sub_bass=(1.0, 5.0, 15.0)), thd_limits_pct={'sub_bass': 3.0})
        self.assertAlmostEqual(report['clean_spl_1m_db'], 85.0)

    def test_a_stricter_compression_limit(self):
        self.assertAlmostEqual(analyze(compression_limit_db=0.75)['clean_spl_1m_db'], 95.0)


class Limiter(Base):
    def limiter(self, clean, full, **values):
        result = engine.recommend_limiter(clean, full, **values)
        self.assertLess(result['max_output_spl_1m_db'], clean)
        self.assertTrue(-12.0 <= result['limiter_threshold_dbfs'] <= -0.1)
        self.assertLessEqual(result['protective_trim_db'], 0.0)
        return result['limiter_threshold_dbfs'], result['protective_trim_db']

    def test_strictly_below_the_exact_threshold(self):
        self.assertEqual(self.limiter(92.0, 100.0), (-8.01, 0.0))
        self.assertEqual(engine.recommend_limiter(92.0, 100.0)['exact_threshold_dbfs'], -8.0)

    def test_between_two_hundredths(self):
        self.assertEqual(self.limiter(92.005, 100.0), (-8.0, 0.0))

    def test_upper_clamp(self):
        self.assertEqual(self.limiter(105.0, 100.0), (-0.1, 0.0))

    def test_lower_clamp_with_a_trim_for_the_rest(self):
        self.assertEqual(self.limiter(80.0, 100.0), (-12.0, -8.01))

    def test_right_on_the_lower_bound(self):
        self.assertEqual(self.limiter(88.0, 100.0), (-12.0, -0.01))

    def test_a_lower_limiter_of_the_user_counts(self):
        self.assertEqual(self.limiter(92.0, 100.0, limiter_dbfs=-10.0), (-10.0, 0.0))

    def test_a_higher_limiter_of_the_user_does_not(self):
        self.assertEqual(self.limiter(92.0, 100.0, limiter_dbfs=-1.0), (-8.01, 0.0))

    def test_sweep_stays_below(self):
        for tenth in range(600, 1200, 7):
            with self.subTest(clean=tenth / 10):
                self.limiter(tenth / 10, 100.0)

    def test_a_full_scale_input_stays_below_the_knee_in_the_pipeline(self):
        config = engine.build_camilladsp_config(TWEETER)
        level = 0.0
        for name in config['pipeline'][0]['names']:
            item = config['filters'][name]
            level = (min(level, item['parameters']['clip_limit']) if item['type'] == 'Limiter'
                     else level + item['parameters']['gain'])
        self.assertLess(106.0 + level, 91.875)
        self.assertGreater(106.0 + level, 91.85)


class Offload(Base):
    MEASURED = steps(sub_bass=(1.0, 5.0, 15.0), midbass=(0.5, 1.0, 3.5))

    def test_recovered_level(self):
        report = analyze(self.MEASURED, offload_highpass_hz=80)
        self.assertAlmostEqual(report['clean_spl_1m_db'], 95.0)
        self.assertAlmostEqual(report['offload']['clean_spl_1m_db'], 98.0)
        self.assertAlmostEqual(report['recovered_clean_spl_db'], 3.0)
        self.assertEqual(report['offload']['bottleneck'], 'LIMITING_BAND_MIDBASS_THD')

    def test_measured_with_the_high_pass(self):
        report = analyze(self.MEASURED, offload_highpass_hz=90, offload_sub_bass_thd_pct=[1.0, 7.0, 12.0])
        self.assertAlmostEqual(report['offload']['clean_spl_1m_db'], 96.0)
        self.assertEqual(report['offload']['method'], 'measured_with_highpass')

    def test_never_negative(self):
        report = analyze(self.MEASURED, offload_highpass_hz=80, offload_sub_bass_thd_pct=[1.0, 15.0, 20.0])
        self.assertEqual(report['recovered_clean_spl_db'], 0.0)
        self.assertLess(report['offload']['clean_spl_1m_db'], 95.0)

    def test_nothing_to_recover_if_the_tweeter_limits(self):
        report = analyze(steps(treble=(0.1, 0.5, 1.5)), offload_highpass_hz=80)
        self.assertEqual(report['recovered_clean_spl_db'], 0.0)

    def test_without_a_high_pass(self):
        report = analyze(self.MEASURED)
        self.assertIsNone(report['offload'])
        self.assertEqual(report['recovered_clean_spl_db'], 0.0)

    def test_the_higher_limiter_comes_only_with_the_high_pass(self):
        plain = engine.build_camilladsp_config(BOOKSHELF)
        offload = engine.build_camilladsp_config(BOOKSHELF, use_offload=True)
        self.assertNotIn('offload_highpass', plain['filters'])
        self.assertEqual(plain['filters']['output_limiter']['parameters']['clip_limit'], -11.21)
        self.assertEqual(offload['filters']['offload_highpass']['parameters']['freq'], 80.0)
        self.assertEqual(offload['filters']['output_limiter']['parameters']['clip_limit'], -6.41)

    def test_high_pass_range(self):
        for value in (79.9, 100.1, 0, -80):
            with self.subTest(value=value):
                self.refused('offload_highpass_hz', offload_highpass_hz=value)

    def test_needs_a_high_pass_and_another_band(self):
        self.refused('offload_highpass_hz', use_offload=True)
        self.refused('offload_highpass_hz', offload_sub_bass_thd_pct=[1, 2, 3])
        measured = [{**step, 'thd_pct': {'sub_bass': 1.0}} for step in steps()]
        self.refused('offload_highpass_hz', measured=measured, offload_highpass_hz=80)

    def test_measured_values_need_one_per_step(self):
        self.refused('offload_sub_bass_thd_pct', offload_highpass_hz=80, offload_sub_bass_thd_pct=[1, 2])


class Refusals(Base):
    def test_distortion_override(self):
        for value in (True, 1, 'yes', None):
            with self.subTest(value=value):
                self.refused('allow_distortion_override', allow_distortion_override=value, code='unsafe_request')

    def test_too_few_steps(self):
        self.refused('steps', measured=steps()[:1])
        self.refused('steps', measured=[])

    def test_equal_levels(self):
        self.refused('steps[1]', measured=steps(levels=(80, 80, 90)))

    def test_falling_levels(self):
        self.refused('steps[2]', measured=steps(levels=(80, 90, 85)))

    def test_thd_range(self):
        for value in (-0.1, 100.1):
            with self.subTest(value=value):
                self.refused('steps[1].thd_pct.treble', measured=steps(treble=(0.1, value, 0.2)))

    def test_negative_compression(self):
        self.refused('steps[0].compression_db', measured=steps(compression=(-0.1, 0, 0)))

    def test_distance(self):
        for value in (0, -1, 101):
            with self.subTest(value=value):
                self.refused('listening_distance_m', listening_distance_m=value)

    def test_positive_trim(self):
        self.refused('trim_db', trim_db=0.1, code='unsafe_request')

    def test_positive_eq_gain(self):
        for kind in ('Peaking', 'Lowshelf', 'Highshelf'):
            with self.subTest(kind=kind):
                self.refused('eq_filters[0].gain_db', eq_filters=[{'type': kind, 'freq_hz': 100, 'gain_db': 0.1,
                                                                   'q': 0.7}], code='unsafe_request')

    def test_shelf_q(self):
        for kind in engine.SHELVES:
            with self.subTest(kind=kind):
                self.refused('eq_filters[0].q', eq_filters=[{'type': kind, 'freq_hz': 100, 'gain_db': -3, 'q': 0.7072}],
                             code='unsafe_request')

    def test_filter_type_and_missing_field(self):
        self.refused('eq_filters[0].type', eq_filters=[{'type': 'Allpass', 'freq_hz': 100, 'gain_db': -3, 'q': 0.7}])
        self.refused('eq_filters[0].q', eq_filters=[{'type': 'Peaking', 'freq_hz': 100, 'gain_db': -3}])

    def test_user_limiter_range(self):
        for value in (-12.1, -0.05, 0, 1):
            with self.subTest(value=value):
                self.refused('limiter_dbfs', limiter_dbfs=value, code='unsafe_request')

    def test_not_a_finite_number(self):
        for value in (math.nan, math.inf, -math.inf, True, '3', [], {}, 10 ** 400):
            with self.subTest(value=str(value)[:9]):
                for name in ('listening_distance_m', 'room_gain_db', 'trim_db', 'limiter_dbfs'):
                    self.refused(name, **{name: value})
                self.refused('spl_at_0dbfs_1m_db', full=value)
                self.refused('steps[1].thd_pct.midbass', measured=steps(midbass=(0, value, 0)))
                self.refused('steps[1].compression_db', measured=steps(compression=(0, value, 0)))
                self.refused('steps[1].spl_1m_db', measured=steps(levels=(80, value, 100)))

    def test_unknown_band(self):
        self.refused('steps[0].thd_pct', measured=steps(ultrasonic=(1, 1, 1)))
        self.refused('thd_limits_pct', thd_limits_pct={'ultrasonic': 1})

    def test_bands_have_to_match(self):
        measured = steps()
        del measured[1]['thd_pct']['treble']
        self.refused('steps[1].thd_pct', measured=measured)

    def test_missing_measurement(self):
        for name in ('thd_pct', 'compression_db', 'spl_1m_db'):
            measured = steps()
            del measured[1][name]
            with self.subTest(name=name):
                self.refused('steps[1]', measured=measured)

    def test_mixed_scales(self):
        measured = steps()
        measured[1]['drive_dbfs'] = -10
        self.refused('steps[1]', measured=measured)

    def test_drive_above_full_scale(self):
        measured = [{'drive_dbfs': value, 'thd_pct': CLEAN, 'compression_db': 0} for value in (-10, 1)]
        self.refused('steps[1].drive_dbfs', measured=measured)

    def test_limits_can_not_be_loosened(self):
        self.refused('thd_limits_pct.treble', thd_limits_pct={'treble': 1.1}, code='unsafe_request')
        self.refused('compression_limit_db', compression_limit_db=2.1, code='unsafe_request')

    def test_unknown_preset_and_argument(self):
        for value in ('nope', '', 1, []):
            self.refused('preset', engine.analyze_ceiling, value)
        self.refused('boost_db', boost_db=1)

    def test_required_values(self):
        self.refused('steps', engine.analyze_ceiling)
        self.refused('spl_at_0dbfs_1m_db', engine.analyze_ceiling, steps=steps())

    def test_unsafe_presets(self):
        self.refused('allow_distortion_override', engine.analyze_ceiling, 'unsafe_distortion_override')
        self.refused('steps[0].thd_pct.sub_bass', engine.analyze_ceiling, 'unsafe_negative_thd')

    def test_output_channels(self):
        for value in (0, 9, 1.0, True):
            self.refused('output_channels', output_channels=value)

    def test_no_yaml_without_a_known_ceiling(self):
        self.refused('steps', engine.render_camilladsp_yaml, steps=steps(midrange=(2, 3, 4)), spl_at_0dbfs_1m_db=110,
                     code='unsafe_request')


class Presets(Base):
    def check(self, name, clean, seat, code, limiter, trim, recovered):
        report = engine.analyze_ceiling(name)
        self.assertAlmostEqual(report['clean_spl_1m_db'], clean)
        self.assertAlmostEqual(report['clean_spl_seat_db'], seat, places=2)
        self.assertEqual(report['bottleneck'], code)
        self.assertEqual((report['limiter_threshold_dbfs'], report['protective_trim_db']), (limiter, trim))
        self.assertAlmostEqual(report['recovered_clean_spl_db'], recovered)

    def test_bookshelf(self):
        self.check(BOOKSHELF, 92.8, 83.26, 'LIMITING_BAND_SUB_THD', -11.21, 0.0, 4.8)

    def test_pa(self):
        self.check(PA, 112.0, 98.02, 'HEADROOM_CLEAN', -6.01, 0.0, 0.0)

    def test_tweeter(self):
        self.check(TWEETER, 91.875, 83.92, 'LIMITING_BAND_TWEETER_THD', -12.0, -2.13, 0.0)

    def test_ported(self):
        self.check(PORTED, 99.5, 90.46, 'LIMITING_BAND_SUB_THD', -8.51, 0.0, 0.0)

    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), (*SAFE, *engine.UNSAFE_PRESETS))

    def test_list_is_a_copy(self):
        engine.list_presets()[PA]['steps'].clear()
        self.assertEqual(len(engine.PRESETS[PA]['steps']), 5)

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(engine.analyze_ceiling(name), engine.analyze_ceiling(name))

    def test_values_replace_those_of_the_preset(self):
        self.assertEqual(engine.analyze_ceiling(PA, listening_distance_m=1.0)['clean_spl_seat_db'], 112.0)

    def test_inputs_give_the_same_report_again(self):
        report = engine.analyze_ceiling(BOOKSHELF)
        self.assertEqual({**engine.analyze_ceiling(**report['inputs']), 'preset': BOOKSHELF}, report)

    def test_input_is_not_changed(self):
        measured = steps()
        before = copy.deepcopy(measured)
        analyze(measured)
        self.assertEqual(measured, before)


class CamillaDsp(Base):
    EQ = [{'type': 'Lowshelf', 'freq_hz': 100, 'gain_db': -3, 'q': 0.7071},
          {'type': 'Highshelf', 'freq_hz': 8000, 'gain_db': -2, 'q': 0.5},
          {'type': 'Peaking', 'freq_hz': 60, 'gain_db': -4, 'q': 4}]

    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            for values in ({}, {'use_offload': True} if name != PORTED else {'trim_db': -3}):
                with self.subTest(name=name, values=values):
                    config = engine.build_camilladsp_config(name, **values)
                    lint = lint_dsp_config(config)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                    self.assertEqual(engine.analyze_ceiling(name, **values)['camilladsp']['lint'],
                                     {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = engine.build_camilladsp_config(name)
            step, = config['pipeline']
            self.assertEqual(step['names'][-1], 'output_limiter')
            self.assertEqual(step['channels'], list(range(config['devices']['playback']['channels'])))

    def test_yaml_has_no_boost_and_safe_limits(self):
        for name in SAFE:
            text = engine.render_camilladsp_yaml(name, trim_db=-1.5, eq_filters=self.EQ)
            self.assertTrue(all(float(value) <= 0 for value in re.findall(r'\bgain: (\S+)', text)))
            limits = [float(value) for value in re.findall(r'clip_limit: (\S+)', text)]
            self.assertTrue(limits and all(-12.0 <= value <= -0.1 for value in limits))

    def test_yaml_states_every_filter_of_the_config(self):
        config = engine.build_camilladsp_config(PORTED, eq_filters=self.EQ)
        text = engine.render_camilladsp_yaml(PORTED, eq_filters=self.EQ)
        self.assertIn(f"names: [{', '.join(config['filters'])}]", text)
        for name in config['filters']:
            self.assertIn(f'\n  {name}:\n', text)

    def test_cut_only_eq_passes(self):
        self.assertEqual(analyze(eq_filters=self.EQ, trim_db=-2)['camilladsp']['lint']['verdict'], 'pass')

    def test_ported_sub_has_its_high_pass(self):
        self.assertEqual(engine.build_camilladsp_config(PORTED)['filters']['protective_highpass']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 22.0, 'order': 4})

    def test_devices_are_placeholders(self):
        text = engine.render_camilladsp_yaml(PA)
        self.assertEqual(set(re.findall(r'hw:\w+', text)), {'hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'})

    def test_guard_refuses_a_changed_config(self):
        def boost(config):
            config['filters']['protective_trim']['parameters']['gain'] = 1.0

        def loud(config):
            config['filters']['output_limiter']['parameters']['clip_limit'] = 0.0

        def not_last(config):
            config['pipeline'][0]['names'].reverse()
            config['pipeline'][0]['names'].append('protective_trim')

        def one_output(config):
            config['pipeline'][0]['channels'] = [0]

        def empty(config):
            config.clear()

        for change in (boost, loud, not_last, one_output, empty):
            config = engine.build_camilladsp_config(TWEETER)
            engine.assert_safe_config(config)
            change(config)
            with self.subTest(change=change.__name__), self.assertRaises(engine.ThdSplCeilingError):
                engine.assert_safe_config(config)


class CommandLine(Base):
    def run_input(self, text, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'input.json')
            path.write_text(text, encoding='utf-8')
            return cli('--input', str(path), *args)

    def failed(self, result, text):
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn(text, result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_json(self):
        result = cli('--preset', BOOKSHELF, '--json')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertEqual(report, engine.analyze_ceiling(BOOKSHELF))
        self.assertLessEqual({'schema_version', 'kind', 'preset', 'inputs', 'clean_spl_1m_db', 'clean_spl_seat_db',
                              'bottleneck', 'limits', 'limiter_threshold_dbfs', 'protective_trim_db',
                              'recovered_clean_spl_db', 'offload', 'camilladsp', 'notes'}, set(report))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_text_for_every_safe_preset(self):
        for name in SAFE:
            result = cli('--preset', name)
            self.assertEqual(result.returncode, 0)
            self.assertIn(engine.analyze_ceiling(name)['bottleneck'], result.stdout)

    def test_emit_yaml(self):
        for name in SAFE:
            result = cli('--preset', name, '--emit-yaml')
            self.assertEqual((result.returncode, result.stdout), (0, engine.render_camilladsp_yaml(name)))

    def test_emit_yaml_with_offload(self):
        result = cli('--preset', BOOKSHELF, '--emit-yaml', '--with-offload')
        self.assertEqual(result.returncode, 0)
        self.assertIn('LinkwitzRileyHighpass', result.stdout)
        self.assertIn('clip_limit: -6.41', result.stdout)

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()[1:]], list(engine.PRESETS))

    def test_unsafe_presets_exit_2(self):
        self.failed(cli('--preset', 'unsafe_distortion_override'), 'allow_distortion_override')
        self.failed(cli('--preset', 'unsafe_negative_thd', '--emit-yaml'), 'thd_pct.sub_bass')

    def test_json_error(self):
        result = cli('--preset', 'unsafe_negative_thd', '--json')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_argument')

    def test_wrong_arguments_exit_2(self):
        self.failed(cli('--preset', 'nope'), 'preset: must be one of')
        self.failed(cli(), '--preset')
        self.failed(cli('--boost', '3'), 'unrecognized')
        self.failed(cli('--preset', PORTED, '--with-offload'), 'offload_highpass_hz')

    def test_input_file(self):
        result = self.run_input(json.dumps({'steps': steps(sub_bass=(1.0, 5.0, 15.0)), 'spl_at_0dbfs_1m_db': 105}),
                                '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report['clean_spl_1m_db'], report['limiter_threshold_dbfs']), (95.0, -10.01))

    def test_input_over_a_preset(self):
        result = self.run_input('{"listening_distance_m": 1}', '--preset', PA, '--json')
        self.assertEqual(json.loads(result.stdout)['clean_spl_seat_db'], 112.0)

    def test_bad_input_exits_2(self):
        good = {'steps': steps(), 'spl_at_0dbfs_1m_db': 110}
        for text, message in (
                ('{', 'not valid JSON'), ('[]', 'must be an object'), ('{"trim_db": 0, "trim_db": -1}', 'twice'),
                (json.dumps({**good, 'room_gain_db': math.nan}), 'room_gain_db'),
                (json.dumps({**good, 'trim_db': 3}), 'trim_db'), (json.dumps({**good, 'boost': 3}), 'boost'),
                (json.dumps({**good, 'limiter_dbfs': 0}), 'limiter_dbfs'),
                (json.dumps({**good, 'listening_distance_m': 0}), 'listening_distance_m'),
                (json.dumps({**good, 'allow_distortion_override': True}), 'allow_distortion_override'),
                (json.dumps({**good, 'steps': steps()[:1]}), 'steps')):
            with self.subTest(message=message):
                self.failed(self.run_input(text), message)

    def test_missing_file(self):
        self.failed(cli('--input', str(ROOT / 'tests' / 'no-such-file.json')), 'cannot be read')

    def test_no_yaml_without_a_known_ceiling(self):
        text = json.dumps({'steps': steps(midrange=(2, 3, 4)), 'spl_at_0dbfs_1m_db': 110})
        self.failed(self.run_input(text, '--emit-yaml'), 'lowest step')
        self.assertEqual(self.run_input(text).returncode, 0)


class Repository(Base):
    def test_registered_last_in_the_runner(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertEqual(tests[-2:], ('bass_trap_advisor.py', Path(__file__).name))
        self.assertEqual(tests.count(Path(__file__).name), 1)
        start = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[start + 1:start + 3], ('thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_outputs_in_the_guide_are_verbatim(self):
        found = re.findall(r'```sh\n(python3 -m [^\n]+)\n```\n\n```(?:text|yaml)\n(.*?)```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 4)
        for command, output in found:
            with self.subTest(command=command):
                args = shlex.split(command)
                self.assertEqual(args[:3], ['python3', '-m', COMMAND])
                result = cli(*args[3:])
                self.assertEqual(result.stdout + result.stderr, output)

    def test_guide_input_example_works(self):
        text = re.search(r'```json\n(.*?)```', DOC.read_text(encoding='utf-8'), re.DOTALL)[1]
        self.assertEqual(engine.analyze_ceiling(**json.loads(text))['bottleneck'], 'LIMITING_BAND_SUB_THD')

    def test_guide_does_not_link_discussions(self):
        self.assertNotIn('/discussions', DOC.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
