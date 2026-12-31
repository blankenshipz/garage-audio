"""The multi-zone sync and spillover engine: acoustics, delays, trims, warnings, refusals, DSP, command, page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up.
Run it from the root of the checkout with python3 -m unittest tests/multizone_sync_spillover_engine.py.
"""
import copy
import json
import math
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import multizone_sync_spillover_engine as ms
from garage_audio.dsp_linter import lint_dsp_config

PAGE = ROOT / 'docs' / 'multizone-sync-spillover-engine.md'
MODULE = 'garage_audio.multizone_sync_spillover_engine'
CHILD = {'PATH': os.defpath, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
BAY, DRIVEWAY = 'bay_and_patio_5m_haas_aligned', 'far_driveway_10m_clamped_20ms_cap'
DAC, DOOR = 'mismatched_dac_latency_8ms_fixed', 'closed_door_workshop_isolated_clean'
SAFE = (BAY, DRIVEWAY, DAC, DOOR)
UNSAFE = {'unsafe_delay_above_20ms_override': 'DELAY_ABOVE_20MS_REFUSED',
          'unsafe_single_zone_rejected': 'ZONE_COUNT_OUT_OF_RANGE'}
C20 = 331.3 + 0.606 * 20


def zone(name='a', x=0.0, spl=80.0, dac=0.0, **more):
    return {'name': name, 'x_m': x, 'y_m': 0.0, 'target_spl_dba': spl, 'dac_latency_ms': dac, **more}


def two(distance=5.0, a=None, b=None, **plan):
    return {'zones': [zone('a', **(a or {})), zone('b', distance, **(b or {}))], **plan}


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, env=CHILD, capture_output=True,
                          text=True, timeout=60)


def by_name(report):
    return {item['name']: item for item in report['zones']}


def pair(report, source, listener):
    return next(item for item in report['pairs'] if (item['source'], item['listener']) == (source, listener))


def codes(report):
    return [warning['code'] for warning in report['warnings']]


class Base(unittest.TestCase):
    def refused(self, code, spec):
        with self.assertRaises(ms.SpilloverError) as caught:
            ms.analyze(spec)
        self.assertEqual(caught.exception.code, code)
        with self.assertRaises(ms.SpilloverError):
            ms.dsp_config(spec)


class Acoustics(Base):
    def test_speed_of_sound_at_20_c(self):
        self.assertAlmostEqual(ms.speed_of_sound(20.0), 343.42)

    def test_speed_of_sound_at_0_c(self):
        self.assertAlmostEqual(ms.speed_of_sound(0.0), 331.3)

    def test_travel_time_of_5_m(self):
        self.assertAlmostEqual(ms.travel_ms(5.0), 14.5594, places=3)

    def test_travel_time_of_10_m(self):
        self.assertAlmostEqual(ms.travel_ms(10.0), 29.1189, places=3)

    def test_cold_air_is_slower(self):
        self.assertAlmostEqual(ms.travel_ms(5.0, -40.0), 5000 / 307.06)

    def test_distance_is_euclidean(self):
        report = ms.analyze({'zones': [zone('a'), {**zone('b', 3.0), 'y_m': 4.0}]})
        self.assertEqual(pair(report, 'a', 'b')['distance_m'], 5.0)

    def test_default_temperature(self):
        self.assertEqual(ms.analyze(two())['temp_c'], 20.0)

    def test_temperature_reaches_the_plan(self):
        self.assertAlmostEqual(pair(ms.analyze(two(temp_c=0.0)), 'a', 'b')['travel_ms'], 5000 / 331.3, places=3)

    def test_bleed_at_10_m_is_20_db_down(self):
        self.assertAlmostEqual(ms.bleed_spl(80.0, 10.0), 60.0)

    def test_bleed_doubling_distance_is_6_db(self):
        self.assertAlmostEqual(ms.bleed_spl(80.0, 2.0) - ms.bleed_spl(80.0, 4.0), 6.0206, places=4)

    def test_bleed_below_1_m_is_not_above_the_source(self):
        self.assertEqual(ms.bleed_spl(80.0, 0.0), 80.0)
        self.assertEqual(ms.bleed_spl(80.0, 0.5), 80.0)

    def test_barrier_is_subtracted(self):
        self.assertAlmostEqual(ms.bleed_spl(80.0, 10.0, 25.0), 35.0)

    def test_barrier_defaults_to_open(self):
        self.assertEqual(pair(ms.analyze(two()), 'a', 'b')['barrier_tl_db'], 0.0)

    def test_barrier_works_in_both_directions(self):
        report = ms.analyze(two(10.0, barriers=[{'zones': ['b', 'a'], 'barrier_tl_db': 15}]))
        self.assertEqual([item['bleed_spl_db'] for item in report['pairs']], [45.0, 45.0])

    def test_barrier_only_affects_its_pair(self):
        report = ms.analyze({'zones': [zone('a'), zone('b', 10.0), zone('c', -10.0)],
                             'barriers': [{'zones': ['a', 'b'], 'barrier_tl_db': 20.0}]})
        self.assertEqual(pair(report, 'a', 'b')['bleed_spl_db'], 40.0)
        self.assertEqual(pair(report, 'a', 'c')['bleed_spl_db'], 60.0)

    def test_bleed_is_directional(self):
        report = ms.analyze(two(10.0, a={'spl': 90.0}, b={'spl': 75.0}))
        self.assertEqual(pair(report, 'a', 'b')['relative_db'], -5.0)
        self.assertEqual(pair(report, 'b', 'a')['relative_db'], -35.0)


class Alignment(Base):
    def test_primary_waits_for_the_far_zone(self):
        zones = by_name(ms.analyze(two()))
        self.assertAlmostEqual(zones['a']['delay_ms'], 14.559, places=3)
        self.assertEqual(zones['b']['delay_ms'], 0.0)

    def test_dac_mismatch_is_part_of_the_arrival(self):
        report = ms.analyze(two(3.0, a={'dac': 2.0}, b={'dac': 10.0}))
        self.assertAlmostEqual(pair(report, 'b', 'a')['delta_arrival_ms'], 3000 / C20 + 8, places=3)
        self.assertAlmostEqual(pair(report, 'a', 'b')['delta_arrival_ms'], 3000 / C20 - 8, places=3)
        self.assertAlmostEqual(by_name(report)['a']['delay_ms'], 3000 / C20 + 8, places=3)

    def test_slow_primary_dac_delays_the_other_zone(self):
        zones = by_name(ms.analyze(two(3.0, a={'dac': 20.0})))
        self.assertEqual(zones['a']['delay_ms'], 0.0)
        self.assertAlmostEqual(zones['b']['delay_ms'], 20 - 3000 / C20, places=3)

    def test_all_zones_arrive_together_at_the_reference(self):
        report = ms.analyze({'zones': [zone('a', dac=3.0), zone('b', 4.0, dac=1.0), zone('c', -2.0, dac=6.0)]})
        for source in 'bc':
            self.assertAlmostEqual(pair(report, source, 'a')['aligned_delta_ms'], 0.0, delta=0.0015)

    def test_equal_dacs_double_the_mismatch_at_the_neighbour(self):
        item = pair(ms.analyze(two()), 'a', 'b')
        self.assertAlmostEqual(item['aligned_delta_ms'], 2 * 5000 / C20, delta=0.002)

    def test_first_zone_is_the_reference_by_default(self):
        report = ms.analyze(two())
        self.assertEqual(report['reference_zone'], 'a')
        self.assertTrue(by_name(report)['a']['is_primary'])

    def test_marked_zone_is_the_reference(self):
        report = ms.analyze(two(b={'is_primary': True}))
        self.assertEqual(report['reference_zone'], 'b')
        self.assertEqual(by_name(report)['a']['delay_ms'], 0.0)
        self.assertGreater(by_name(report)['b']['delay_ms'], 14.0)

    def test_delay_is_clamped_to_exactly_20_ms(self):
        item = by_name(ms.analyze(two(10.0)))['a']
        self.assertEqual(item['delay_ms'], 20.0)
        self.assertTrue(item['delay_clamped'])
        self.assertAlmostEqual(item['ideal_delay_ms'], 29.119, places=3)

    def test_exactly_20_ms_is_not_clamped(self):
        report = ms.analyze(two(0.0, b={'dac': 20.0}))
        self.assertEqual(by_name(report)['a']['delay_ms'], 20.0)
        self.assertNotIn('DELAY_CLAMPED_TO_20MS_CAP', codes(report))

    def test_just_above_20_ms_is_clamped(self):
        report = ms.analyze(two(0.0, b={'dac': 20.001}))
        self.assertEqual(by_name(report)['a']['delay_ms'], 20.0)
        self.assertIn('DELAY_CLAMPED_TO_20MS_CAP', codes(report))

    def test_delays_stay_in_bounds_over_a_grid(self):
        for distance in (0.0, 0.3, 1.0, 6.868, 6.9, 40.0, 900.0):
            for dac in (0.0, 1.9, 19.999, 20.0, 700.0):
                for primary in (False, True):
                    report = ms.analyze(two(distance, b={'dac': dac, 'is_primary': primary}))
                    delays = [item['delay_ms'] for item in report['zones']]
                    self.assertEqual(min(delays), 0.0)
                    self.assertLessEqual(max(delays), 20.0)

    def test_trims_are_relative_to_the_loudest_zone(self):
        zones = by_name(ms.analyze(two(a={'spl': 74.0}, b={'spl': 80.0})))
        self.assertEqual((zones['a']['trim_db'], zones['b']['trim_db']), (-6.0, 0.0))

    def test_extra_cut_lowers_trim_and_bleed(self):
        report = ms.analyze(two(10.0, b={'gain_db': -4.0}))
        self.assertEqual(by_name(report)['b']['trim_db'], -4.0)
        self.assertEqual(pair(report, 'b', 'a')['bleed_spl_db'], 56.0)

    def test_six_zones_give_thirty_directed_pairs(self):
        report = ms.analyze({'zones': [zone(f'z{i}', float(i)) for i in range(6)]})
        self.assertEqual(len(report['pairs']), 30)

    def test_deterministic_and_input_unchanged(self):
        spec = two(10.0, b={'spl': 88.0})
        before = copy.deepcopy(spec)
        self.assertEqual(ms.analyze(spec), ms.analyze(spec))
        self.assertEqual(spec, before)

    def test_preset_spec_is_a_copy(self):
        ms.preset_spec(BAY)['zones'].clear()
        self.assertEqual(len(ms.preset_spec(BAY)['zones']), 2)


class Diagnostics(Base):
    def test_echo_time_threshold(self):
        self.assertEqual(ms.classify(25.0, 0.0), 'ECHO_SLAPBACK_RISK')
        self.assertEqual(ms.classify(24.99, 0.0), 'COMB_FILTER_OVERLAP_ZONE')

    def test_echo_level_threshold(self):
        self.assertEqual(ms.classify(30.0, -10.0), 'ECHO_SLAPBACK_RISK')
        self.assertIsNone(ms.classify(30.0, -10.01))

    def test_comb_time_threshold(self):
        self.assertEqual(ms.classify(1.0, 0.0), 'COMB_FILTER_OVERLAP_ZONE')
        self.assertIsNone(ms.classify(0.99, 0.0))

    def test_comb_level_threshold(self):
        self.assertEqual(ms.classify(5.0, -6.0), 'COMB_FILTER_OVERLAP_ZONE')
        self.assertIsNone(ms.classify(5.0, -6.01))

    def test_early_bleed_counts_like_late_bleed(self):
        self.assertEqual(ms.classify(-30.0, 0.0), ms.classify(30.0, 0.0))
        self.assertEqual(ms.classify(-5.0, 0.0), ms.classify(5.0, 0.0))

    def test_louder_bleed_is_a_risk_too(self):
        self.assertEqual(ms.classify(30.0, 15.0), 'ECHO_SLAPBACK_RISK')

    def test_unaligned_echo_is_marked_as_such(self):
        report = ms.analyze(ms.preset_spec(DRIVEWAY))
        echo = next(item for item in report['warnings'] if item['code'] == 'ECHO_SLAPBACK_RISK')
        self.assertEqual(echo['stages'], ['unaligned'])
        self.assertEqual(echo['zones'], ['driveway', 'garage_bay'])

    def test_echo_that_survives_the_clamp(self):
        report = ms.analyze(two(0.0, b={'dac': 60.0}))
        echo = next(item for item in report['warnings'] if item['code'] == 'ECHO_SLAPBACK_RISK')
        self.assertEqual(echo['stages'], ['unaligned', 'aligned'])

    def test_comb_filter_of_close_zones(self):
        self.assertIn('COMB_FILTER_OVERLAP_ZONE', codes(ms.analyze(two(1.5))))

    def test_barrier_removes_the_comb_filter(self):
        report = ms.analyze(two(1.5, barriers=[{'zones': ['a', 'b'], 'barrier_tl_db': 20.0}]))
        self.assertEqual(codes(report), [])

    def test_dac_mismatch_threshold(self):
        self.assertIn('DAC_LATENCY_MISMATCH_WARN', codes(ms.analyze(two(b={'dac': 2.0}))))
        self.assertNotIn('DAC_LATENCY_MISMATCH_WARN', codes(ms.analyze(two(b={'dac': 1.99}))))

    def test_dac_mismatch_threshold_survives_float_noise(self):
        self.assertIn('DAC_LATENCY_MISMATCH_WARN', codes(ms.analyze(two(a={'dac': 0.1}, b={'dac': 2.1}))))

    def test_clamp_recommends_a_cut_that_works(self):
        spec = ms.preset_spec(DRIVEWAY)
        cut = by_name(ms.analyze(spec))['driveway']['recommended_spillover_trim_db']
        self.assertEqual(cut, -3.1)
        spec['zones'][1]['gain_db'] = cut
        report = ms.analyze(spec)
        self.assertEqual(codes(report), ['DELAY_CLAMPED_TO_20MS_CAP'])
        self.assertEqual(by_name(report)['driveway']['recommended_spillover_trim_db'], 0.0)

    def test_clamp_with_quiet_bleed_says_no_cut_is_needed(self):
        report = ms.analyze(two(10.0))
        self.assertIn('No extra spillover trim is needed', report['warnings'][0]['message'])


class Refusals(Base):
    def test_no_zones(self):
        self.refused('ZONE_COUNT_OUT_OF_RANGE', {'zones': []})

    def test_one_zone(self):
        self.refused('ZONE_COUNT_OUT_OF_RANGE', {'zones': [zone()]})

    def test_seven_zones(self):
        self.refused('ZONE_COUNT_OUT_OF_RANGE', {'zones': [zone(f'z{i}', float(i)) for i in range(7)]})

    def test_duplicate_names(self):
        self.refused('DUPLICATE_ZONE_NAME', {'zones': [zone('bay'), zone('bay', 3.0)]})
        self.refused('DUPLICATE_ZONE_NAME', {'zones': [zone('bay'), zone('Bay', 3.0)]})

    def test_two_primary_zones(self):
        self.refused('MULTIPLE_PRIMARY_ZONES', two(a={'is_primary': True}, b={'is_primary': True}))

    def test_negative_dac_latency(self):
        self.refused('NEGATIVE_DAC_LATENCY', two(a={'dac': -0.1}))

    def test_negative_barrier(self):
        self.refused('NEGATIVE_BARRIER_TL', two(barriers=[{'zones': ['a', 'b'], 'barrier_tl_db': -1.0}]))

    def test_temperature(self):
        for value in (-40.1, 70.1):
            self.refused('TEMPERATURE_OUT_OF_RANGE', two(temp_c=value))
        for value in (-40.0, 70.0):
            self.assertEqual(ms.analyze(two(temp_c=value))['temp_c'], value)

    def test_allow_negative_delay(self):
        self.refused('NEGATIVE_DELAY_REFUSED', two(allow_negative_delay=True))

    def test_allow_delay_above_20ms(self):
        self.refused('DELAY_ABOVE_20MS_REFUSED', two(allow_delay_above_20ms=True))

    def test_flags_may_be_false(self):
        ms.analyze(two(allow_negative_delay=False, allow_delay_above_20ms=False))

    def test_flags_must_be_booleans(self):
        self.refused('INVALID_FIELD', two(allow_negative_delay=1))
        self.refused('INVALID_FIELD', two(a={'is_primary': 'yes'}))

    def test_positive_gain(self):
        self.refused('POSITIVE_GAIN_REFUSED', two(a={'gain_db': 0.1}))

    def test_positive_shelf_gain(self):
        self.refused('POSITIVE_GAIN_REFUSED',
                     two(shelves=[{'type': 'Lowshelf', 'freq_hz': 100, 'gain_db': 1, 'q': 0.7}]))

    def test_shelf_q(self):
        shelf = {'type': 'Lowshelf', 'freq_hz': 100, 'gain_db': -3, 'q': 0.7072}
        self.refused('SHELF_Q_TOO_HIGH', two(shelves=[shelf]))
        ms.analyze(two(shelves=[{**shelf, 'q': 0.7071}]))

    def test_limiter(self):
        for value in (-12.1, -0.05, 0.0, 1.0):
            self.refused('LIMITER_OUT_OF_RANGE', two(limiter_dbfs=value))

    def test_not_finite_or_not_a_number(self):
        for value in (math.nan, math.inf, -math.inf, True, '5', None, 10 ** 400):
            for field in ('x_m', 'y_m', 'target_spl_dba', 'dac_latency_ms', 'gain_db'):
                with self.subTest(value=str(value)[:9], field=field):
                    spec = two()
                    spec['zones'][0][field] = value
                    self.refused('INVALID_NUMBER', spec)
            self.refused('INVALID_NUMBER', two(temp_c=value))
            self.refused('INVALID_NUMBER', two(limiter_dbfs=value))
            self.refused('INVALID_NUMBER', two(barriers=[{'zones': ['a', 'b'], 'barrier_tl_db': value}]))

    def test_unknown_fields(self):
        self.refused('UNKNOWN_FIELD', two(volume=3))
        self.refused('UNKNOWN_FIELD', two(a={'colour': 'red'}))
        self.refused('UNKNOWN_FIELD', two(barriers=[{'zones': ['a', 'b'], 'barrier_tl_db': 1, 'x': 1}]))

    def test_missing_fields(self):
        self.refused('MISSING_FIELD', {})
        self.refused('MISSING_FIELD', {'zones': [zone(), {'name': 'b'}]})

    def test_wrong_shapes(self):
        for spec in (None, [], {'zones': 'ab'}, {'zones': [1, 2]}, two(barriers=5), two(shelves={})):
            self.refused('INVALID_FIELD', spec)

    def test_zone_names(self):
        for name in ('', '1a', 'a b', 'a: b', 'x' * 33, 'a\n', None):
            self.refused('INVALID_ZONE_NAME', {'zones': [zone(name), zone('b', 3.0)]})

    def test_barrier_pairs(self):
        for names in (['a'], ['a', 'a'], ['a', 'nobody'], ['a', []]):
            self.refused('INVALID_BARRIER', two(barriers=[{'zones': names, 'barrier_tl_db': 1.0}]))
        self.refused('INVALID_BARRIER', two(barriers=[{'zones': ['a', 'b'], 'barrier_tl_db': 1.0},
                                                      {'zones': ['b', 'a'], 'barrier_tl_db': 2.0}]))

    def test_unknown_preset(self):
        with self.assertRaises(ms.SpilloverError) as caught:
            ms.preset_spec('nope')
        self.assertEqual(caught.exception.code, 'UNKNOWN_PRESET')


class Presets(Base):
    def test_names(self):
        self.assertEqual(tuple(ms.PRESETS), (*SAFE, *UNSAFE))
        self.assertEqual(ms.UNSAFE_PRESETS, tuple(UNSAFE))

    def test_bay_and_patio_is_aligned_and_clean(self):
        report = ms.analyze(ms.preset_spec(BAY))
        self.assertEqual(codes(report), [])
        self.assertAlmostEqual(pair(report, 'patio', 'garage_bay')['aligned_delta_ms'], 0.0, delta=0.001)

    def test_driveway_is_clamped(self):
        report = ms.analyze(ms.preset_spec(DRIVEWAY))
        self.assertIn('DELAY_CLAMPED_TO_20MS_CAP', codes(report))
        self.assertEqual(by_name(report)['garage_bay']['delay_ms'], 20.0)

    def test_dac_preset_warns_and_compensates(self):
        report = ms.analyze(ms.preset_spec(DAC))
        self.assertEqual(codes(report), ['DAC_LATENCY_MISMATCH_WARN'])
        self.assertAlmostEqual(by_name(report)['garage_bay']['delay_ms'], 16.736, places=3)

    def test_closed_door_is_clean(self):
        report = ms.analyze(ms.preset_spec(DOOR))
        self.assertEqual((codes(report), report['status']), ([], 'ok'))

    def test_unsafe_presets_are_refused(self):
        for name, code in UNSAFE.items():
            self.refused(code, ms.preset_spec(name))


class Dsp(Base):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(preset=name):
                report = lint_dsp_config(ms.dsp_config(ms.preset_spec(name)))
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_emitted_yaml_passes_the_linter(self):
        """The text itself, read back with a small reader of the subset that the emitter uses."""
        for name in SAFE:
            with self.subTest(preset=name):
                config = read_yaml(cli('--preset', name, '--emit-yaml').stdout)
                self.assertEqual(config, ms.dsp_config(ms.preset_spec(name)))
                report = lint_dsp_config(config)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_filters_repeat_the_plan(self):
        spec = ms.preset_spec(DRIVEWAY)
        filters = ms.dsp_config(spec)['filters']
        for item in ms.analyze(spec)['zones']:
            self.assertEqual(filters[f"delay_{item['name']}"]['parameters'],
                             {'delay': item['delay_ms'], 'unit': 'ms'})
            self.assertEqual(filters[f"trim_{item['name']}"]['parameters']['gain'], item['trim_db'])

    def test_limiter_is_last_on_every_output(self):
        config = ms.dsp_config({'zones': [zone(f'z{i}', float(i)) for i in range(6)], 'limiter_dbfs': -3.0})
        steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
        self.assertEqual([step['channels'] for step in steps], [[i] for i in range(6)])
        self.assertEqual({step['names'][-1] for step in steps}, {'output_limiter'})
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -3.0)

    def test_limiter_limits_pass(self):
        for value in (-12.0, -0.1):
            ms.dsp_config(two(limiter_dbfs=value))

    def test_shelves_reach_every_zone(self):
        config = ms.dsp_config(two(shelves=[{'type': 'Highshelf', 'freq_hz': 4000, 'gain_db': -3, 'q': 0.7}]))
        for step in config['pipeline'][1:]:
            self.assertEqual(step['names'][0], 'shelf_1')

    def test_check_bounds_refuses_a_changed_configuration(self):
        for name, field, value in (('delay_a', 'delay', 20.01), ('delay_a', 'delay', -0.01), ('trim_a', 'gain', 0.1),
                                   ('output_limiter', 'clip_limit', 0.0)):
            config = ms.dsp_config(two())
            config['filters'][name]['parameters'][field] = value
            with self.assertRaises(ms.SpilloverError) as caught:
                ms.check_bounds(config)
            self.assertEqual(caught.exception.code, 'UNSAFE_CONFIG')

    def test_check_bounds_runs_the_linter(self):
        config = ms.dsp_config(two())
        config['pipeline'][1]['names'].remove('output_limiter')
        with self.assertRaises(ms.SpilloverError) as caught:
            ms.check_bounds(config)
        self.assertEqual(caught.exception.code, 'LINT_FAILED')

    def test_devices_are_placeholders(self):
        devices = ms.dsp_config(two())['devices']
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')


def read_yaml(text):
    """The block mappings, block lists and JSON scalars that to_yaml writes."""
    lines = [line for line in text.splitlines() if line and line != '---' and not line.startswith('#')]

    def block(at, indent):
        is_list = lines[at].lstrip().startswith('- ')
        out = [] if is_list else {}
        while at < len(lines):
            line = lines[at]
            depth = len(line) - len(line.lstrip())
            if depth < indent:
                break
            assert depth == indent, line
            body = line.lstrip()
            if is_list:
                if re.match(r'- \w+:', body):
                    lines[at] = ' ' * (indent + 2) + body[2:]
                    item, at = block(at, indent + 2)
                else:
                    item, at = json.loads(body[2:]), at + 1
                out.append(item)
                continue
            key, _, value = body.partition(':')
            assert key not in out, key
            if value.strip():
                out[key], at = json.loads(value), at + 1
            else:
                out[key], at = block(at + 1, indent + 2)
        return out, at
    return block(0, 0)[0]


class Command(Base):
    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual((result.returncode, result.stdout.split(), result.stderr), (0, list(ms.PRESETS), ''))

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), {'presets': list(ms.PRESETS)})

    def test_safe_presets_exit_0_with_json(self):
        for name in SAFE:
            with self.subTest(preset=name):
                result = cli('--preset', name, '--json')
                self.assertEqual((result.returncode, result.stderr), (0, ''))
                self.assertEqual(json.loads(result.stdout), ms.analyze(ms.preset_spec(name), name))

    def test_json_keys_are_stable(self):
        report = json.loads(cli('--preset', BAY, '--json').stdout)
        self.assertEqual(list(report), ['preset', 'status', 'temp_c', 'speed_of_sound', 'reference_zone',
                                        'max_delay_ms', 'limiter_dbfs', 'shelves', 'zones', 'pairs', 'warnings'])
        self.assertLessEqual({'name', 'delay_ms', 'trim_db'}, set(report['zones'][0]))
        self.assertLessEqual({'distance_m', 'travel_ms', 'delta_arrival_ms', 'bleed_spl_db'}, set(report['pairs'][0]))

    def test_text_report(self):
        result = cli('--preset', DRIVEWAY)
        self.assertEqual(result.returncode, 0)
        self.assertIn('DELAY_CLAMPED_TO_20MS_CAP', result.stdout)

    def test_unsafe_presets_exit_2(self):
        for name, code in UNSAFE.items():
            for option in ([], ['--json'], ['--emit-yaml']):
                with self.subTest(preset=name, option=option):
                    result = cli('--preset', name, *option)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(code, result.stderr)
                    if option == ['--json']:
                        self.assertEqual(json.loads(result.stdout)['error']['code'], code)
                    else:
                        self.assertEqual(result.stdout, '')

    def test_unknown_preset_exits_2(self):
        result = cli('--preset', 'nope')
        self.assertEqual(result.returncode, 2)
        self.assertIn('UNKNOWN_PRESET', result.stderr)

    def test_invalid_arguments_exit_2(self):
        for args in ([], ['--nope'], ['--preset'], ['--json'], ['--preset', BAY, '--json', '--emit-yaml'],
                     ['--preset', BAY, '--list-presets'], ['--list-presets', '--emit-yaml'], ['--pre', BAY]):
            with self.subTest(args=args):
                result = cli(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('INVALID_ARGUMENT', result.stderr)


class Repository(Base):
    def test_runner_lists_this_file_once(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'multizone_sync_spillover_engine.py'"), 1)

    def test_page_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)[^)]*\)', PAGE.read_text(encoding='utf-8'))
        self.assertTrue(links)
        for link in links:
            self.assertTrue((PAGE.parent / link).exists(), link)

    def test_page_examples_are_real_output(self):
        """Every console block is one command and its complete output."""
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ([^\n]*)\n(.*?)```',
                            PAGE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for module, args, shown in blocks:
            with self.subTest(args=args):
                self.assertEqual(module, MODULE)
                result = cli(*args.split())
                self.assertEqual(shown, result.stdout + result.stderr)

    def test_page_python_example_runs(self):
        code = re.search(r'```python\n(.*?)```', PAGE.read_text(encoding='utf-8'), re.S)[1]
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, env=CHILD, capture_output=True,
                                text=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('delay_patio', result.stdout)

    def test_page_names_every_code_and_preset(self):
        source = Path(ms.__file__).read_text(encoding='utf-8')
        text = PAGE.read_text(encoding='utf-8')
        found = set(re.findall(r"'([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)'", source)) - {'S32_LE'}     # a sample format
        self.assertGreater(len(found), 15)
        for word in (*found, *ms.PRESETS):
            self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
