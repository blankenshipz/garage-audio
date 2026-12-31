"""Outdoor patio propagation engine. Synthetic: no audio device, network or host is used."""
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import outdoor_patio_propagation_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.outdoor_patio_propagation_engine'
GUIDE = ROOT / 'docs/outdoor-patio-propagation-engine.md'
SAFE = ('driveway_car_wash_asphalt', 'backyard_patio_with_6ft_fence', 'evening_cookout_delay_fill_4m',
        'late_night_quiet_patio_limit')
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', '', None, [], {}, 1j, 10 ** 400)
FENCE = {'h_bar_m': 1.83, 'd_src_bar_m': 3.0}


def patio(**values):
    return {'source_dba': 75.0, 'patio_m': 3.0, 'property_line_m': 15.0, **values}


def cli(*args, stdin=''):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, input=stdin, capture_output=True,
                          text=True, timeout=60)


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(engine.PatioEngineError) as caught:
            function(*args, **kwargs)
        self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        self.assertNotIn('\n', caught.exception.message)

    def bounds(self, name, low, high, **others):
        """Both ends are accepted, and what is just outside is refused."""
        for value in (low, high):
            engine.validate_profile(patio(**{**others, name: value}))
        for value in (low - 1e-6, high + 1e-6):
            self.refused(name, engine.validate_profile, patio(**{**others, name: value}))

    def cli_refused(self, name, *args):
        for command in ('analyze', 'dsp-config'):
            done = cli(command, *args)
            self.assertEqual(done.returncode, 2, done.stdout)
            self.assertEqual(done.stdout, '')
            self.assertTrue(done.stderr.startswith(f'error: {name}'), done.stderr)
            self.assertEqual(done.stderr.count('\n'), 1)


class DivergenceTests(Case):
    def test_reference_distance_costs_nothing(self):
        self.assertEqual(engine.divergence_db(1), 0)

    def test_doubling_costs_6_02_db(self):
        for distance in (0.5, 1, 3, 10, 200):
            self.assertAlmostEqual(engine.divergence_db(2 * distance) - engine.divergence_db(distance), 6.0206, 4)

    def test_ten_times_costs_20_db(self):
        self.assertAlmostEqual(engine.divergence_db(10), 20)

    def test_distance_must_be_positive(self):
        for value in (0, -1, *NOT_NUMBERS):
            self.refused('d_m', engine.divergence_db, value)


class AirTests(Case):
    def test_iso_9613_2_table_2(self):
        """The table uses the exact midband frequencies, so the nominal ones are up to 2 % off at 8 kHz."""
        for temp, humidity, row in ((10, 70, (0.4, 1.0, 1.9, 3.7, 9.7, 32.8, 117)),
                                    (20, 70, (0.3, 1.1, 2.8, 5.0, 9.0, 22.9, 76.6)),
                                    (30, 70, (0.3, 1.0, 3.1, 7.4, 12.7, 23.1, 59.3)),
                                    (15, 20, (0.6, 1.2, 2.7, 8.2, 28.2, 88.8, 202)),
                                    (15, 80, (0.3, 1.1, 2.4, 4.1, 8.3, 23.7, 82.8))):
            for band, expected in zip(engine.BANDS_HZ, row):
                found = engine.air_absorption_db_per_km(band, temp, humidity)
                self.assertLess(abs(found - expected), 0.06 + 0.02 * expected, (temp, humidity, band))

    def test_grows_with_frequency(self):
        for temp, humidity in ((-20, 50), (0, 30), (20, 50), (40, 10), (60, 100)):
            row = [engine.air_absorption_db_per_km(band, temp, humidity) for band in engine.BANDS_HZ]
            self.assertEqual(row, sorted(row))
            self.assertGreater(row[0], 0)

    def test_hot_dry_afternoon_eats_more_treble_than_humid_evening(self):
        for band in (2000, 4000, 8000):
            self.assertGreater(engine.air_absorption_db_per_km(band, 38, 10),
                               2 * engine.air_absorption_db_per_km(band, 18, 80))

    def test_depends_on_temperature(self):
        self.assertNotAlmostEqual(engine.air_absorption_db_per_km(4000, 0, 50),
                                  engine.air_absorption_db_per_km(4000, 30, 50), 1)

    def test_depends_on_humidity(self):
        self.assertGreater(engine.air_absorption_db_per_km(8000, 20, 20),
                           engine.air_absorption_db_per_km(8000, 20, 80))

    def test_proportional_to_distance(self):
        self.assertAlmostEqual(engine.air_absorption_db(4000, 20, 50, 1000),
                               engine.air_absorption_db_per_km(4000, 20, 50))
        self.assertAlmostEqual(engine.air_absorption_db(4000, 20, 50, 20) * 2,
                               engine.air_absorption_db(4000, 20, 50, 40))

    def test_small_across_a_yard(self):
        self.assertLess(engine.air_absorption_db(1000, 20, 50, 20), 0.2)


class GroundTests(Case):
    def ground(self, factor, distance=20, band=500, source=1.2, receiver=1.5):
        return engine.ground_attenuation_db(band, factor, source, receiver, distance)

    def test_hard_ground_adds_3_db_close_by(self):
        for band in engine.BANDS_HZ:
            self.assertAlmostEqual(self.ground(0, band=band), -3)

    def test_hard_ground_with_a_middle_region(self):
        self.assertAlmostEqual(self.ground(0, 810, 1000), -3 - 3 * (1 - 81 / 810))

    def test_no_middle_region_up_to_30_heights(self):
        self.assertAlmostEqual(self.ground(0, 81), -3)
        self.assertLess(self.ground(0, 82), -3)

    def test_grass_attenuates_more_than_asphalt_in_every_band(self):
        for band in engine.BANDS_HZ:
            self.assertGreaterEqual(self.ground(1, band=band), self.ground(0, band=band) + 2.99)

    def test_grass_works_most_in_the_lower_mids(self):
        row = [self.ground(1, 50, band) for band in engine.BANDS_HZ]
        self.assertIn(row.index(max(row)), (1, 2))

    def test_grass_has_no_effect_at_high_frequencies(self):
        for band in (2000, 4000, 8000):
            self.assertAlmostEqual(self.ground(1, band=band), 0)

    def test_gravel_is_halfway(self):
        for band in engine.BANDS_HZ:
            self.assertAlmostEqual(self.ground(0.5, band=band), (self.ground(0, band=band)
                                                                 + self.ground(1, band=band)) / 2)

    def test_table_3_by_hand(self):
        near = 1 - math.exp(-1)             # 50 m, both at 2 m
        for band, shape in ((125, 1.5 + 3 * math.exp(-1.08) * near
                             + 5.7 * math.exp(-0.36) * (1 - math.exp(-0.007))),
                            (250, 1.5 + 8.6 * math.exp(-0.36) * near), (500, 1.5 + 14 * math.exp(-1.84) * near),
                            (1000, 1.5 + 5 * math.exp(-3.6) * near)):
            self.assertAlmostEqual(self.ground(1, 50, band, 2, 2), 2 * (shape - 1.5), 9)

    def test_height_lowers_the_effect_of_grass(self):
        self.assertGreater(self.ground(1, 50, 500, 0.5, 1.5), self.ground(1, 50, 500, 4, 1.5))

    def test_factor_is_bounded(self):
        for value in (-0.01, 1.01, *NOT_NUMBERS):
            self.refused('ground_factor', self.ground, value)

    def test_other_bands_are_refused(self):
        self.refused('band_hz', self.ground, 0, band=63)


class BarrierTests(Case):
    def fence(self, band, height=1.83, distance=20.0, near=3.0):
        return engine.barrier_attenuation_db(band, height, near, distance, 1.2, 1.2)

    def test_path_difference_by_hand(self):
        delta = engine.path_difference_m(4.0, 4.0, 8.0, 1.0, 1.0)
        self.assertAlmostEqual(delta, 5 + 5 - 8)

    def test_path_difference_uses_both_heights(self):
        delta = engine.path_difference_m(3.0, 2.0, 10.0, 1.0, 2.0)
        self.assertAlmostEqual(delta, math.hypot(2, 2) + math.hypot(8, 1) - math.hypot(10, 1))

    def test_grazing_line_of_sight(self):
        self.assertEqual(engine.path_difference_m(1.2, 3, 20, 1.2, 1.2), 0)
        self.assertAlmostEqual(engine.maekawa_db(0), 10 * math.log10(3))

    def test_low_barrier_has_a_negative_difference(self):
        self.assertLess(engine.path_difference_m(0.3, 3, 20, 1.2, 1.2), 0)

    def test_fresnel_number(self):
        self.assertAlmostEqual(engine.fresnel_number(1000, 0.1, 20), 2 * 0.1 * 1000 / 343.42)

    def test_maekawa_formula(self):
        self.assertAlmostEqual(engine.maekawa_db(1), 10 * math.log10(23))

    def test_no_effect_with_a_clear_line_of_sight(self):
        for value in (-0.1, -0.5, -100):
            self.assertEqual(engine.maekawa_db(value), 0)
        self.assertEqual(self.fence(8000, 0.3), 0)

    def test_continuous_at_minus_a_tenth(self):
        self.assertAlmostEqual(engine.maekawa_db(-0.1 + 1e-9), 0, 6)

    def test_capped_at_20_db(self):
        self.assertEqual(engine.maekawa_db(4.85), 20)
        self.assertEqual(self.fence(8000, 10), 20)

    def test_grows_with_frequency(self):
        row = [self.fence(band) for band in engine.BANDS_HZ]
        self.assertEqual(row, sorted(set(row)))

    def test_grows_with_height(self):
        for band in engine.BANDS_HZ:
            row = [self.fence(band, height) for height in (0.3, 0.8, 1.2, 1.5, 1.83, 2.4, 3, 6)]
            self.assertEqual(row, sorted(row))
            self.assertLess(row[0], row[-1])

    def test_six_foot_fence_stops_treble_but_not_bass(self):
        for band in (2000, 4000):
            self.assertTrue(10 <= self.fence(band) <= 16, self.fence(band))
        self.assertLess(self.fence(125), 6.5)
        self.assertGreater(self.fence(4000) - self.fence(125), 8)

    def test_barrier_beyond_the_receiver_is_refused(self):
        self.refused('d_src_bar_m', self.fence, 1000, near=20.0)

    def test_fence_does_not_screen_the_patio_in_front_of_it(self):
        report = engine.analyze(patio(h_bar_m=1.83, d_src_bar_m=8.0))
        self.assertFalse(report['patio']['behind_barrier'])
        self.assertTrue(report['property_line']['behind_barrier'])
        self.assertTrue(all(row['a_bar_db'] == 0 for row in report['patio']['bands']))

    def test_without_a_barrier_nothing_is_subtracted(self):
        for row in engine.analyze(patio())['property_line']['bands']:
            self.assertEqual((row['a_bar_db'], row['fresnel_number']), (0, None))

    def test_incomplete_barrier(self):
        self.refused('h_bar_m', engine.analyze, patio(h_bar_m=1.8))
        self.refused('h_bar_m', engine.analyze, patio(d_src_bar_m=5))
        self.refused('d_src_bar_m', engine.analyze, patio(h_bar_m=1.8, d_src_bar_m=15))


class DelayTests(Case):
    def test_speed_of_sound(self):
        for temp in (-40, 0, 20, 60):
            self.assertAlmostEqual(engine.speed_of_sound_mps(temp), 331.3 + 0.606 * temp)

    def test_four_meters_at_20_degrees(self):
        self.assertAlmostEqual(engine.align_delay(4, 20)['delay_ms'], 11.6475, 3)

    def test_haas_offset_is_added(self):
        self.assertAlmostEqual(engine.align_delay(4, 20, 5)['delay_ms'], 16.6475, 3)

    def test_cold_air_needs_more_delay(self):
        self.assertGreater(engine.align_delay(4, 0)['delay_ms'], engine.align_delay(4, 30)['delay_ms'])

    def test_the_largest_distance(self):
        edge = engine.align_delay(1, 20)['max_distance_m']
        self.assertAlmostEqual(edge, 6.8684)
        self.assertEqual(engine.align_delay(edge - 1e-3, 20)['mode'], 'delay_fill')
        self.assertEqual(engine.align_delay(edge + 1e-3, 20)['mode'], 'independent_zone')

    def test_too_far_recommends_an_independent_zone(self):
        report = engine.analyze(patio(source_dba=50.0, d_main_to_patio_m=10.0))
        self.assertEqual((report['verdict'], report['alignment']['mode']), ('WARN', 'independent_zone'))
        self.assertEqual(report['alignment']['delay_ms'], 0)
        self.assertIn('independent zone', ' '.join(report['recommendations']))

    def test_too_far_is_said_with_an_explicit_delay_too(self):
        report = engine.analyze(patio(source_dba=50.0, d_main_to_patio_m=10.0, delay_ms=15.0))
        self.assertEqual(report['alignment']['delay_ms'], 15)
        self.assertIn('independent zone', ' '.join(report['recommendations']))

    def test_offset_that_does_not_fit_is_refused(self):
        self.refused('haas_offset_ms', engine.align_delay, 4, 20, 10)

    def test_negative_offset_is_refused(self):
        self.refused('haas_offset_ms', engine.align_delay, 4, 20, -1)

    def test_offset_needs_a_distance(self):
        self.refused('haas_offset_ms', engine.analyze, patio(haas_offset_ms=5.0))

    def test_explicit_delay(self):
        self.assertEqual(engine.dsp_config(patio(delay_ms=20.0))['delay_ms'], 20)


class LevelTests(Case):
    def test_weighting_of_a_single_band(self):
        for band, a, c in ((125.0, -16.1, -0.2), (1000.0, 0, 0), (2000.0, 1.2, -0.2), (8000.0, -1.1, -3.0)):
            tone = {**dict.fromkeys(engine.BANDS_HZ, -300.0), band: 80.0}
            self.assertAlmostEqual(engine.overall_db(tone), 80 + a)
            self.assertAlmostEqual(engine.overall_db(tone, 'dBC'), 80 + c)

    def test_bass_counts_more_in_dbc(self):
        source = engine.analyze(patio(shape='bass_heavy_music'))['source']
        self.assertGreater(source['dbc'], source['dba'] + 5)

    def test_source_level_is_kept_for_every_shape(self):
        for shape in engine.SHAPES:
            self.assertAlmostEqual(engine.analyze(patio(shape=shape))['source']['dba'], 75)

    def test_band_balance(self):
        report = engine.analyze(patio(**FENCE, ground_factor=0.7, shelf_gain_db=-6.0, gain_db=-2.0))
        for place in ('patio', 'property_line'):
            for row in report[place]['bands']:
                losses = row['a_div_db'] + row['a_atm_db'] + row['a_gr_db'] + row['a_bar_db']
                self.assertAlmostEqual(row['level_db'], row['source_db'] + row['dsp_db'] - losses, 5)

    def test_slant_distance(self):
        row = engine.analyze(patio(h_src_m=4.0, h_patio_m=0.0))['patio']['bands'][0]
        self.assertAlmostEqual(row['a_div_db'], 20 * math.log10(5), 6)

    def test_fence_and_grass_make_it_quieter(self):
        bare = engine.analyze(patio())['property_line']
        for change in (FENCE, {'ground_factor': 1.0}):
            self.assertLess(engine.analyze(patio(**change))['property_line']['dba'], bare['dba'] - 2)

    def test_fence_and_soft_ground_are_flagged(self):
        advice = engine.analyze(patio(**FENCE, ground_factor=1.0))['recommendations']
        self.assertIn('both counted', ' '.join(advice))

    def test_spectrum_input(self):
        profile = {'spectrum': dict.fromkeys(engine.BAND_NAMES, 70.0), 'patio_m': 3.0, 'property_line_m': 15.0}
        self.assertEqual(engine.analyze(profile)['patio']['bands'][0]['source_db'], 70)
        self.refused('spectrum', engine.analyze, {**profile, 'source_dba': 70.0})
        self.refused('spectrum', engine.analyze, {**profile, 'spectrum': {'125': 70.0}})


class TrimTests(Case):
    def test_compliant_is_zero(self):
        for level in (20, 54.9, 55):
            self.assertEqual(engine.neighbor_trim_db(level, 55), 0)

    def test_excess_is_cut_exactly(self):
        self.assertAlmostEqual(engine.neighbor_trim_db(61.25, 55), -6.25, 5)

    def test_never_positive_and_always_enough(self):
        for step in range(300):
            level = 40 + step * 0.1234567
            trim = engine.neighbor_trim_db(level, 55)
            self.assertLessEqual(trim, 0)
            self.assertLessEqual(level + trim, max(level if trim == 0 else 0, 55) + 1e-12)

    def test_default_limits(self):
        for period, limit in (('daytime', 55), ('nighttime', 45)):
            self.assertEqual(engine.analyze(patio(period=period))['compliance']['neighbor_limit_dba'], limit)

    def test_explicit_limit(self):
        report = engine.analyze(patio(neighbor_limit_dba=40.0))
        self.assertAlmostEqual(report['compliance']['after_trim']['property_line']['dba'], 40, 5)

    def test_applying_the_trim_makes_it_compliant(self):
        for profile in (patio(source_dba=100.0), patio(source_dba=90.0, period='nighttime', gain_db=-3.0,
                                                       shelf_gain_db=-9.0, **FENCE)):
            gain = engine.dsp_config(profile)['zone_gain_db']
            again = engine.analyze({**profile, 'gain_db': gain})
            self.assertLess(gain, 0)
            self.assertLessEqual(again['property_line']['dba'], again['compliance']['neighbor_limit_dba'])
            self.assertAlmostEqual(again['property_line']['dba'], again['compliance']['neighbor_limit_dba'], 4)
            self.assertAlmostEqual(again['compliance']['trim_db'], 0, 5)

    def test_no_permitted_trim(self):
        profile = patio(source_dba=140.0, property_line_m=0.1, gain_db=-1.0, neighbor_limit_dba=20.0)
        report = engine.analyze(profile)
        self.assertEqual((report['verdict'], report['compliance']['after_trim']), ('FAIL', None))
        self.refused('neighbor_limit_dba', engine.dsp_config, profile)


class SafetyTests(Case):
    def test_distances(self):
        for name in ('patio_m', 'property_line_m', 'd_main_to_patio_m'):
            for value in (0, -3.0):
                self.refused(name, engine.analyze, patio(**{name: value}))

    def test_barrier_numbers(self):
        for name in FENCE:
            for value in (0, -1.0):
                self.refused(name, engine.analyze, patio(**{**FENCE, name: value}))

    def test_temperature(self):
        self.bounds('temp_c', -40, 60)

    def test_humidity(self):
        self.bounds('rh_pct', 1, 100)

    def test_ground_factor(self):
        self.bounds('ground_factor', 0, 1)

    def test_delay(self):
        self.bounds('delay_ms', 0, 20)

    def test_gain(self):
        self.bounds('gain_db', -100, 0)

    def test_shelf_gain(self):
        self.bounds('shelf_gain_db', -24, 0)

    def test_shelf_q(self):
        self.bounds('shelf_q', 0.1, 0.7071)

    def test_limiter(self):
        self.bounds('limiter_dbfs', -12, -0.1)

    def test_play_duration(self):
        self.bounds('play_duration_min', 0.1, 240)

    def test_nothing_but_finite_numbers(self):
        for name in engine.NUMBERS:
            for value in NOT_NUMBERS:
                self.refused(name, engine.check_number, name, value)
                self.refused(name, engine.validate_profile, patio(**{**FENCE, name: value}))

    def test_unknown_and_missing_fields(self):
        self.refused('profile', engine.analyze, patio(boost=1))
        self.refused('profile', engine.analyze, [])
        for name in patio():
            self.refused(name, engine.analyze, {key: value for key, value in patio().items() if key != name})

    def test_unknown_names(self):
        self.refused('period', engine.analyze, patio(period='noon'))
        self.refused('shape', engine.analyze, patio(shape=[]))
        self.refused('preset', engine.get_preset, 'nope')


class ConfigTests(Case):
    def test_every_safe_preset_lints_clean(self):
        for name in SAFE:
            with self.subTest(name):
                report = engine.dsp_config(engine.get_preset(name))
                lint = lint_dsp_config(report['config'], speaker_mode='stereo')
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_every_filter_is_inside_the_bounds(self):
        for name in SAFE:
            filters = engine.dsp_config(engine.get_preset(name))['config']['filters']
            self.assertLessEqual(filters['patio_trim']['parameters']['gain'], 0)
            self.assertTrue(0 <= filters['patio_delay']['parameters']['delay'] <= 20)
            self.assertTrue(-12 <= filters['patio_limiter']['parameters']['clip_limit'] <= -0.1)
            shelf = filters.get('patio_bass_shelf', {'parameters': {'gain': 0, 'q': 0.7}})['parameters']
            self.assertTrue(shelf['gain'] <= 0 and shelf['q'] <= 0.7071)

    def test_the_limiter_is_last(self):
        config = engine.dsp_config(patio(shelf_gain_db=-6.0))['config']
        self.assertEqual(config['pipeline'][-1]['names'][-1], 'patio_limiter')

    def test_yaml_has_the_same_values_and_only_placeholders(self):
        report = engine.dsp_config(engine.get_preset('late_night_quiet_patio_limit'))
        for kind in report['config']['filters']:
            self.assertIn(f'  {kind}:\n', report['yaml'])
        self.assertIn(f"gain: {report['zone_gain_db']}\n", report['yaml'])
        self.assertEqual(re.findall('hw:[^"]*', report['yaml']), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_the_shelf_of_the_prediction_is_that_of_the_linter(self):
        profile = patio(source_dba=50.0, shelf_gain_db=-9.0)
        config = engine.dsp_config(profile)['config']
        found = analyze_chain_response(config, frequencies_hz=list(engine.BANDS_HZ))['channels'][0]['magnitude_db']
        for row, magnitude in zip(engine.analyze(profile)['patio']['bands'], found, strict=True):
            self.assertAlmostEqual(row['dsp_db'], magnitude, 3)

    def test_nothing_is_changed_in_the_input(self):
        profile = patio(**FENCE)
        before = json.dumps(profile)
        engine.dsp_config(profile)
        self.assertEqual(json.dumps(profile), before)


class CommandTests(Case):
    def test_safe_presets(self):
        for name in SAFE:
            for command in ('analyze', 'dsp-config'):
                with self.subTest(name=name, command=command):
                    done = cli(command, '--preset', name, '--json')
                    self.assertEqual((done.returncode, done.stderr), (0, ''))
                    self.assertEqual(json.loads(done.stdout)['action'], command)

    def test_unsafe_presets(self):
        for name in engine.UNSAFE_PRESETS:
            with self.subTest(name):
                self.cli_refused('', '--preset', name)

    def test_required_preset_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE)
        self.assertLessEqual({'unsafe_delay_above_20ms', 'unsafe_positive_patio_boost'}, set(engine.UNSAFE_PRESETS))

    def test_refused_distances(self):
        self.cli_refused('patio_m', '--preset', SAFE[0], '--patio-m', '0')
        self.cli_refused('property_line_m', '--preset', SAFE[0], '--property-line-m', '-5')

    def test_refused_weather(self):
        self.cli_refused('temp_c', '--preset', SAFE[0], '--temp-c', '61')
        self.cli_refused('rh_pct', '--preset', SAFE[0], '--rh-pct', '0')

    def test_refused_ground(self):
        self.cli_refused('ground_factor', '--preset', SAFE[0], '--ground-factor', '1.1')

    def test_refused_delays(self):
        self.cli_refused('delay_ms', '--preset', SAFE[0], '--delay-ms', '20.01')
        self.cli_refused('delay_ms', '--preset', SAFE[0], '--delay-ms', '-1')

    def test_refused_boosts(self):
        self.cli_refused('gain_db', '--preset', SAFE[0], '--gain-db', '0.1')
        self.cli_refused('shelf_gain_db', '--preset', SAFE[0], '--shelf-gain-db', '3')

    def test_refused_shelf_q(self):
        self.cli_refused('shelf_q', '--preset', SAFE[3], '--shelf-q', '0.71')

    def test_refused_limiter(self):
        for value in ('0', '-12.1'):
            self.cli_refused('limiter_dbfs', '--preset', SAFE[0], '--limiter-dbfs', value)

    def test_refused_duration(self):
        self.cli_refused('play_duration_min', '--preset', SAFE[0], '--play-duration-min', '241')

    def test_refused_texts(self):
        for value in ('nan', 'inf', 'loud', ''):
            self.cli_refused('source_dba', '--preset', SAFE[0], '--source-dba', value)

    def test_json_error(self):
        done = cli('analyze', '--preset', 'unsafe_delay_above_20ms', '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'invalid_parameter')
        self.assertTrue(done.stderr.startswith('error: delay_ms'))

    def test_options_alone_and_stdin_agree(self):
        flags = cli('analyze', '--source-dba', '75', '--patio-m', '3', '--property-line-m', '15', '--json')
        given = cli('analyze', '--input', '-', '--json', stdin=json.dumps(patio()))
        self.assertEqual((flags.returncode, given.returncode), (0, 0))
        self.assertEqual(flags.stdout, given.stdout)

    def test_bad_input(self):
        for text in ('', '[]', '{"patio_m": NaN}', '{"patio_m": 1, "patio_m": 2}'):
            done = cli('analyze', '--input', '-', stdin=text)
            self.assertEqual((done.returncode, done.stderr[:12]), (2, 'error: input'))

    def test_fail_exits_1(self):
        done = cli('analyze', '--source-dba', '140', '--patio-m', '1', '--property-line-m', '0.1', '--gain-db', '-1',
                   '--neighbor-limit-dba', '20')
        self.assertEqual((done.returncode, done.stdout[:5]), (1, 'FAIL:'))

    def test_unknown_command_and_preset(self):
        self.assertEqual(cli('play').returncode, 2)
        self.assertEqual(cli().returncode, 2)
        self.cli_refused('preset', '--preset', 'nope')

    def test_help(self):
        for command in ('analyze', 'dsp-config', 'presets', 'thresholds'):
            self.assertEqual(cli(command, '--help').returncode, 0)

    def test_presets_and_thresholds(self):
        rows = json.loads(cli('presets', '--json').stdout)['presets']
        self.assertEqual([row['name'] for row in rows if row['safe']], list(SAFE))
        limits = json.loads(cli('thresholds', '--json').stdout)['limits']
        self.assertEqual((limits['delay_ms']['max'], limits['shelf_q']['max'], limits['gain_db']['max'],
                          limits['play_duration_min']['max']), (20, 0.7071, 0, 240))


class GuideTests(Case):
    def test_every_example_prints_what_the_guide_says(self):
        """Every sh block is one command of the engine, and the text block after it is its complete output."""
        blocks = re.findall(r'^```(\w*)\n(.*?)^```$', GUIDE.read_text(encoding='utf-8'), re.M | re.S)
        examples = [(command, blocks[index + 1]) for index, (language, command) in enumerate(blocks)
                    if language == 'sh']
        self.assertGreaterEqual(len(examples), 5)
        for command, (_, expected) in examples:
            with self.subTest(command):
                words = command.replace('\\\n', ' ').split()
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                done = cli(*words[3:])
                self.assertEqual(done.stderr + done.stdout, expected)


if __name__ == '__main__':
    unittest.main()
