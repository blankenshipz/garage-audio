"""Zone bleed and Haas delay engine. Synthetic, standard library only."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import zone_bleed_delay_engine as zone
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.zone_bleed_delay_engine'
SAFE = [name for name in zone.PRESETS if not name.startswith('unsafe_')]
UNSAFE = [name for name in zone.PRESETS if name.startswith('unsafe_')]
TWO_BAY, DRIVEWAY = 'two_bay_workshop_fill_4m_aligned', 'open_driveway_fill_5_5m_trimmed'
PATIO, PORTED = 'far_patio_10m_20ms_cap_warn', 'closed_door_ported_shop_isolated'
DOC = ROOT / 'docs/zone-bleed-delay-engine.md'
CAP_FLAG = 'DISTANCE_EXCEEDS_20MS_DELAY_CAP_WARN'


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = zone.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def read_yaml(text):
    """The block YAML that render_yaml writes, read by indentation and not with its code."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()]

    def scalar(item):
        if item.startswith('['):
            return [scalar(part) for part in item[1:-1].split(', ')]
        if item in ('true', 'false'):
            return item == 'true'
        return ast.literal_eval(item) if re.fullmatch(r'-?\d+(\.\d+)?', item) else item

    def block(at, indent):
        result = [] if lines[at][1].startswith('- ') else {}
        while at < len(lines) and lines[at][0] == indent:
            content = lines[at][1]
            if type(result) is list:
                lines[at] = (indent + 2, content[2:])
                value, at = block(at, indent + 2)
                result.append(value)
                continue
            key, _, rest = content.partition(':')
            if rest:
                result[key], at = scalar(rest.strip()), at + 1
            else:
                result[key], at = block(at + 1, lines[at + 1][0])
        return result, at
    result, end = block(0, 0)
    assert end == len(lines), lines[end]
    return result


def preset(name):
    return zone.analyze(zone.preset_values(name))


class Case(unittest.TestCase):
    def refused(self, pattern, code=None, **values):
        with self.assertRaisesRegex(zone.ZoneBleedError, pattern) as caught:
            zone.analyze(values)
        if code:
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(zone.ZoneBleedError):
            zone.dsp_config(values)


class FlightTests(Case):
    def test_speed_of_sound(self):
        for temperature, speed in ((-10, 325.1788), (0, 331.3), (20, 343.2146), (35, 351.8864), (45, 357.5500)):
            with self.subTest(temperature):
                self.assertAlmostEqual(zone.analyze({'temperature_c': temperature})['speed_of_sound_mps'], speed, 3)

    def test_speed_of_sound_formula(self):
        for temperature in range(-10, 46, 5):
            self.assertAlmostEqual(zone.analyze({'temperature_c': temperature})['speed_of_sound_mps'],
                                   331.3 * math.sqrt(1 + temperature / 273.15), 6)

    def test_time_of_flight_at_20_c(self):
        for distance, tof in ((0.5, 1.4568), (4, 11.6545), (5.5, 16.0250), (10, 29.1363), (25, 72.8407)):
            with self.subTest(distance):
                self.assertAlmostEqual(zone.analyze({'distance_between_zones_m': distance})['tof_ms'], tof, 3)

    def test_time_of_flight_at_0_c(self):
        self.assertAlmostEqual(zone.analyze({'temperature_c': 0})['tof_ms'], 4 / 331.3 * 1000, 6)

    def test_time_of_flight_formula(self):
        for temperature in (-10, 0, 20, 45):
            self.assertAlmostEqual(zone.time_of_flight_ms(7, temperature),
                                   7000 / (331.3 * math.sqrt(1 + temperature / 273.15)), 9)

    def test_cold_air_needs_a_longer_delay(self):
        cold, warm = (zone.analyze({'temperature_c': value})['applied_secondary_delay_ms'] for value in (-10, 45))
        self.assertGreater(cold, warm)

    def test_default_temperature_is_20_c(self):
        self.assertEqual(zone.analyze({})['inputs']['temperature_c'], 20.0)

    def test_first_comb_notch(self):
        report = zone.analyze({'distance_between_zones_m': 5})
        self.assertAlmostEqual(report['unaligned_comb_first_notch_hz'], 1000 / (2 * report['tof_ms']), 4)
        self.assertAlmostEqual(report['unaligned_comb_first_notch_hz'], 34.32, 2)

    def test_first_comb_notch_is_limited_for_a_tiny_distance(self):
        self.assertEqual(zone.first_comb_notch_hz(0.0), 5000.0)
        self.assertEqual(zone.analyze({'distance_between_zones_m': 0.001})['unaligned_comb_first_notch_hz'], 5000.0)


class DelayTests(Case):
    def test_default_offset_is_2_ms(self):
        report = zone.analyze()
        self.assertEqual(report['inputs']['haas_precedence_offset_ms'], 2.0)
        self.assertAlmostEqual(report['ideal_delay_ms'] - report['tof_ms'], 2.0, 5)

    def test_offset_is_added_to_the_flight_time(self):
        for offset in (0, 0.5, 3, 8):
            report = zone.analyze({'haas_precedence_offset_ms': offset})
            self.assertAlmostEqual(report['ideal_delay_ms'], report['tof_ms'] + offset, 5)
            self.assertEqual(report['applied_secondary_delay_ms'], report['ideal_delay_ms'])

    def test_fill_is_heard_after_the_mains_by_the_offset(self):
        for offset in (0, 2, 8):
            self.assertAlmostEqual(zone.analyze({'haas_precedence_offset_ms': offset})['secondary_lag_ms'], offset, 5)

    def test_two_bay_delay(self):
        report = preset(TWO_BAY)
        self.assertAlmostEqual(report['applied_secondary_delay_ms'], 13.6545, 3)
        self.assertEqual(report['residual_delay_gap_ms'], 0.0)
        self.assertIn('ZONE_HAAS_ALIGNED_OPTIMAL', report['flags'])

    def test_cap_at_10_m(self):
        report = zone.analyze({'distance_between_zones_m': 10})
        self.assertEqual(report['applied_secondary_delay_ms'], 20.0)
        self.assertAlmostEqual(report['ideal_delay_ms'], 31.1363, 3)
        self.assertAlmostEqual(report['residual_delay_gap_ms'], 11.1363, 3)
        self.assertIn(CAP_FLAG, report['flags'])
        self.assertNotIn('ZONE_HAAS_ALIGNED_OPTIMAL', report['flags'])
        self.assertEqual(report['verdict'], 'warn')

    def test_cap_gives_advice(self):
        advice = ' '.join(preset(PATIO)['advice'])
        self.assertIn('separate the zones', advice)
        self.assertIn('lower the fill', advice)
        self.assertIn('before the mains', advice)

    def test_cap_boundary(self):
        self.assertEqual(zone.secondary_delay_ms(20.0), (20.0, 0.0))
        applied, gap = zone.secondary_delay_ms(20.5)
        self.assertEqual((applied, gap), (20.0, 0.5))

    def test_delay_helper_is_never_negative(self):
        self.assertEqual(zone.secondary_delay_ms(-5.0), (0.0, 0.0))

    def test_cap_warning_starts_above_20_ms(self):
        distance = 18 * zone.speed_of_sound(20) / 1000
        for factor, warned in ((0.9999, False), (1.0001, True)):
            flags = zone.analyze({'distance_between_zones_m': distance * factor})['flags']
            self.assertEqual(CAP_FLAG in flags, warned)
            self.assertEqual('ZONE_HAAS_ALIGNED_OPTIMAL' in flags, not warned)

    def test_offset_alone_can_pass_the_cap(self):
        report = zone.analyze({'distance_between_zones_m': 5.5, 'haas_precedence_offset_ms': 6})
        self.assertIn(CAP_FLAG, report['flags'])
        self.assertAlmostEqual(report['secondary_lag_ms'], 20 - report['tof_ms'], 5)
        self.assertFalse(any('before the mains' in text for text in report['advice']))

    def test_primary_is_never_delayed(self):
        for distance in (0.5, 4, 10, 100):
            self.assertEqual(zone.analyze({'distance_between_zones_m': distance})['primary_delay_ms'], 0.0)
        for name in SAFE:
            self.assertEqual(preset(name)['primary_delay_ms'], 0.0)

    def test_delay_stays_in_range_for_every_input(self):
        for distance in (0.01, 0.5, 3, 6, 7, 25, 100):
            for temperature in (-10, 45):
                for offset in (0, 2, 15):
                    report = zone.analyze({'distance_between_zones_m': distance, 'temperature_c': temperature,
                                           'haas_precedence_offset_ms': offset})
                    self.assertTrue(0 <= report['applied_secondary_delay_ms'] <= 20)
                    self.assertIn('NON_NEGATIVE_DELAY_BOUND_VERIFIED', report['flags'])
                    self.assertAlmostEqual(report['applied_secondary_delay_ms'] + report['residual_delay_gap_ms'],
                                           report['ideal_delay_ms'], 5)


class TrimTests(Case):
    def trim(self, primary, secondary, door='open'):
        return zone.analyze({'primary_zone_spl_at_boundary_db': primary, 'doorway_state': door,
                             'secondary_zone_spl_at_boundary_db': secondary})

    def test_driveway_trim(self):
        report = preset(DRIVEWAY)
        self.assertEqual(report['secondary_trim_db'], -5.0)
        self.assertEqual((report['untrimmed_bleed_margin_db'], report['bleed_margin_db']), (-2.0, 3.0))
        self.assertIn('SECONDARY_FILL_CUT_TRIM_APPLIED', report['flags'])

    def test_exactly_3_db_needs_no_trim(self):
        report = self.trim(85, 82)
        self.assertEqual(report['secondary_trim_db'], 0.0)
        self.assertNotIn('SECONDARY_FILL_CUT_TRIM_APPLIED', report['flags'])

    def test_just_inside_the_margin_is_trimmed(self):
        report = self.trim(85, 82.1)
        self.assertAlmostEqual(report['secondary_trim_db'], -0.1, 6)
        self.assertIn('SECONDARY_FILL_CUT_TRIM_APPLIED', report['flags'])

    def test_rounding_makes_no_trim(self):
        for tenths in range(600, 1000):
            report = zone.fill_trim_db(tenths / 10, (tenths - 30) / 10, 'open')
            self.assertEqual(report, 0.0)

    def test_quiet_fill_is_never_boosted(self):
        report = self.trim(100, 60)
        self.assertEqual(report['secondary_trim_db'], 0.0)
        self.assertEqual(math.copysign(1, report['secondary_trim_db']), 1)

    def test_partially_open_is_trimmed_like_open(self):
        self.assertEqual(self.trim(80, 80, 'partially_open')['secondary_trim_db'], -3.0)
        self.assertEqual(self.trim(80, 80, 'open')['secondary_trim_db'], -3.0)

    def test_trim_restores_the_margin(self):
        for secondary in range(78, 95):
            self.assertAlmostEqual(self.trim(80, secondary)['bleed_margin_db'], 3.0)

    def test_trim_is_clamped_at_18_db(self):
        self.assertEqual(self.trim(80, 95)['secondary_trim_db'], -18.0)
        report = self.trim(50, 110)
        self.assertEqual(report['secondary_trim_db'], -18.0)
        self.assertEqual(report['bleed_margin_db'], -42.0)

    def test_missed_margin_warns(self):
        self.assertEqual(self.trim(80, 95)['verdict'], 'pass')
        report = self.trim(80, 96)
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('turn the fill down', ' '.join(report['advice']))

    def test_trim_is_cut_only_for_every_level(self):
        for primary in range(50, 111, 10):
            for secondary in range(50, 111, 10):
                for door in zone.DOORWAY_STATES:
                    report = self.trim(primary, secondary, door)
                    self.assertTrue(-18 <= report['secondary_trim_db'] <= 0)
                    self.assertIn('CUT_ONLY_NO_BOOST_VERIFIED', report['flags'])

    def test_closed_door_needs_no_trim(self):
        report = self.trim(70, 110, 'closed')
        self.assertEqual((report['secondary_trim_db'], report['verdict']), (0.0, 'pass'))
        self.assertIn('CLOSED_DOOR_ISOLATED_ZONES', report['flags'])
        self.assertNotIn('SECONDARY_FILL_CUT_TRIM_APPLIED', report['flags'])

    def test_closed_flag_only_for_a_closed_door(self):
        for door in ('open', 'partially_open'):
            self.assertNotIn('CLOSED_DOOR_ISOLATED_ZONES', self.trim(80, 70, door)['flags'])


class RefusalTests(Case):
    def test_every_unsafe_flag_is_refused(self):
        for name in ('allow_negative_delay', 'allow_delay_above_20ms', 'allow_positive_zone_boost'):
            with self.subTest(name):
                self.refused(name, 'unsafe_override', **{name: True})

    def test_unsafe_flags_must_be_bools(self):
        for name in zone.UNSAFE_FLAGS:
            for value in (1, 0, 'false', None):
                self.refused(name, **{name: value})

    def test_false_flags_are_accepted(self):
        self.assertEqual(zone.analyze(dict.fromkeys(zone.UNSAFE_FLAGS, False))['verdict'], 'pass')

    def test_distance_bounds(self):
        for value in (0, 0.0, -0.0, -1, 100.1, 1e9):
            self.refused('distance_between_zones_m', 'out_of_bounds', distance_between_zones_m=value)

    def test_unusual_distance_is_accepted_with_advice(self):
        for value in (0.2, 25.1, 100):
            self.assertIn('distance_between_zones_m', ' '.join(
                zone.analyze({'distance_between_zones_m': value})['advice']))

    def test_offset_bounds(self):
        for value in (-0.1, 15.1):
            self.refused('haas_precedence_offset_ms', 'out_of_bounds', haas_precedence_offset_ms=value)

    def test_unusual_offset_is_accepted_with_advice(self):
        report = zone.analyze({'distance_between_zones_m': 1, 'haas_precedence_offset_ms': 15})
        self.assertIn('haas_precedence_offset_ms', ' '.join(report['advice']))
        self.assertEqual(zone.analyze({'distance_between_zones_m': 1, 'haas_precedence_offset_ms': 8})['advice'], [])

    def test_limiter_bounds(self):
        for value in (-12.0, -0.1):
            self.assertEqual(zone.analyze({'limiter_db': value})['limiter_db'], value)
        for value in (-12.1, -0.05, 0.0, 3.0):
            self.refused('limiter_db', 'out_of_bounds', limiter_db=value)

    def test_temperature_and_level_bounds(self):
        for name, low, high in (('temperature_c', -10, 45), ('primary_zone_spl_at_boundary_db', 50, 110),
                                ('secondary_zone_spl_at_boundary_db', 50, 110)):
            for value in (low, high):
                zone.analyze({name: value})
            for value in (low - 0.1, high + 0.1):
                with self.subTest(name, value=value):
                    self.refused(name, 'out_of_bounds', **{name: value})

    def test_non_numbers_are_refused(self):
        for name in zone.LIMITS:
            for value in (math.nan, math.inf, -math.inf, True, False, '10', [1]):
                with self.subTest(name, value=value):
                    self.refused(name, **{name: value})

    def test_missing_required_value_is_refused(self):
        for name in zone.LIMITS:
            if name not in zone.OPTIONAL:
                self.refused(name, **{name: None})

    def test_unknown_doorway_state_is_refused(self):
        for value in ('ajar', 'OPEN', '', None, True, ['open']):
            self.refused('doorway_state', doorway_state=value)

    def test_unknown_enclosure_is_refused(self):
        for value in ('horn', None, 1):
            self.refused('enclosure_type', enclosure_type=value)

    def test_unknown_field_is_refused(self):
        self.refused('unknown input', distance=4)

    def test_values_must_be_a_dict(self):
        with self.assertRaises(zone.ZoneBleedError):
            zone.analyze([1])

    def test_input_is_not_changed(self):
        values = {'enclosure_type': 'ported', 'fb_hz': 40}
        zone.analyze(values)
        self.assertEqual(values, {'enclosure_type': 'ported', 'fb_hz': 40})


class SubsonicTests(Case):
    def test_default_without_a_port(self):
        self.assertEqual(zone.analyze()['subsonic_hpf_hz'], 18.0)

    def test_ported_default_is_the_floor(self):
        for tuning, corner in ((40, 30.0), (20, 18.0), (24, 18.0), (60, 45.0)):
            report = zone.analyze({'enclosure_type': 'ported', 'fb_hz': tuning})
            self.assertEqual((report['subsonic_hpf_hz'], report['subsonic_floor_hz']), (corner, corner))

    def test_high_pass_on_the_floor_is_accepted(self):
        report = zone.analyze({'enclosure_type': 'ported', 'fb_hz': 40, 'subsonic_hpf_hz': 30})
        self.assertEqual(report['subsonic_hpf_hz'], 30.0)

    def test_high_pass_below_the_ported_floor_is_refused(self):
        self.refused('0.75 x Fb', 'unsafe_subsonic_hpf', enclosure_type='ported', fb_hz=40, subsonic_hpf_hz=29.9)

    def test_high_pass_below_18_hz_is_refused(self):
        self.refused('subsonic_hpf_hz', enclosure_type='ported', fb_hz=20, subsonic_hpf_hz=17.9)

    def test_ported_needs_its_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')

    def test_sealed_has_no_tuning(self):
        self.refused('fb_hz', enclosure_type='sealed', fb_hz=40)

    def test_sealed_high_pass_is_used(self):
        config = zone.dsp_config({'subsonic_hpf_hz': 40})
        self.assertEqual(config['filters']['subsonic_highpass']['parameters']['freq'], 40.0)


class PresetTests(Case):
    def test_required_presets_exist(self):
        self.assertEqual(SAFE, [TWO_BAY, DRIVEWAY, PATIO, PORTED])
        self.assertEqual(UNSAFE, ['unsafe_negative_zone_delay', 'unsafe_exceed_20ms_delay_cap',
                                  'unsafe_positive_zone_boost'])

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(zone.ZoneBleedError) as caught:
                preset(name)
            self.assertEqual(caught.exception.code, 'unsafe_override')

    def test_unknown_preset_is_refused(self):
        for name in ('nope', None, []):
            with self.assertRaises(zone.ZoneBleedError):
                zone.preset_values(name)

    def test_flags_of_every_safe_preset(self):
        bounds = ['NON_NEGATIVE_DELAY_BOUND_VERIFIED', 'CUT_ONLY_NO_BOOST_VERIFIED']
        for name, flags in ((TWO_BAY, ['ZONE_HAAS_ALIGNED_OPTIMAL']),
                            (DRIVEWAY, ['ZONE_HAAS_ALIGNED_OPTIMAL', 'SECONDARY_FILL_CUT_TRIM_APPLIED']),
                            (PATIO, [CAP_FLAG]),
                            (PORTED, ['ZONE_HAAS_ALIGNED_OPTIMAL', 'CLOSED_DOOR_ISOLATED_ZONES'])):
            with self.subTest(name):
                self.assertEqual(preset(name)['flags'], flags + bounds)

    def test_preset_names_tell_the_distance(self):
        self.assertEqual([preset(name)['inputs']['distance_between_zones_m'] for name in (TWO_BAY, DRIVEWAY, PATIO)],
                         [4.0, 5.5, 10.0])

    def test_reports_say_that_nothing_was_applied(self):
        for name in SAFE:
            report = preset(name)
            self.assertEqual((report['applied'], report['live_sound_changed'], report['refused']), (False,) * 3)


class ConfigTests(Case):
    def test_yaml_of_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                values = zone.preset_values(name)
                config = read_yaml(zone.render_yaml(zone.dsp_config(values)))
                ported = {'ported_sub_channels': [0, 1, 2, 3], 'port_tuning_hz': values['fb_hz']} \
                    if values['fb_hz'] else {}
                for options in ({}, ported):
                    lint = lint_dsp_config(config, **options)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_linter_passes_at_the_corners_of_the_inputs(self):
        for distance in (0.001, 100):
            for secondary in (50, 110):
                for limiter in (-12, -0.1):
                    for box in ({}, {'enclosure_type': 'ported', 'fb_hz': 15},
                                {'enclosure_type': 'ported', 'fb_hz': 150}, {'subsonic_hpf_hz': 200}):
                        values = {'distance_between_zones_m': distance, 'limiter_db': limiter,
                                  'secondary_zone_spl_at_boundary_db': secondary, **box}
                        with self.subTest(values):
                            self.assertEqual(zone.analyze(values)['lint'],
                                             {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_yaml_round_trip(self):
        for name in SAFE:
            config = zone.dsp_config(zone.preset_values(name))
            self.assertEqual(read_yaml(zone.render_yaml(config)), config)

    def test_four_channels(self):
        config = zone.dsp_config()
        self.assertEqual(config['devices']['capture']['channels'], 2)
        self.assertEqual(config['devices']['playback']['channels'], 4)
        self.assertEqual([[source['channel'] for source in item['sources']]
                          for item in config['mixers']['zones']['mapping']], [[0], [1], [0], [1]])
        self.assertEqual([step.get('channels') for step in config['pipeline']], [None, [0, 1], [2, 3]])

    def test_chain_order_ends_with_the_limiter(self):
        for name in SAFE:
            steps = zone.dsp_config(zone.preset_values(name))['pipeline']
            self.assertEqual(steps[1]['names'], ['subsonic_highpass', 'limiter'])
            self.assertEqual(steps[2]['names'], ['subsonic_highpass', 'secondary_delay', 'secondary_trim', 'limiter'])

    def test_config_has_the_reported_values(self):
        for name in SAFE:
            values = zone.preset_values(name)
            report, filters = zone.analyze(values), zone.dsp_config(values)['filters']
            for item, key, field in (('secondary_delay', 'delay', 'applied_secondary_delay_ms'),
                                     ('secondary_trim', 'gain', 'secondary_trim_db'),
                                     ('limiter', 'clip_limit', 'limiter_db'),
                                     ('subsonic_highpass', 'freq', 'subsonic_hpf_hz')):
                self.assertEqual(filters[item]['parameters'][key], report[field])
            self.assertEqual(filters['secondary_delay']['parameters']['unit'], 'ms')

    def test_gains_delays_and_limiters_are_safe(self):
        for name in SAFE:
            for item in zone.dsp_config(zone.preset_values(name))['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertTrue(0 <= item['parameters'].get('delay', 0) <= 20)
                self.assertTrue(-12 <= item['parameters'].get('clip_limit', -1) <= -0.1)

    def test_response_of_the_outputs(self):
        # What the linter's model of the emitted filters really does to each output.
        for name in SAFE:
            values = zone.preset_values(name)
            report = zone.analyze(values)
            channels = analyze_chain_response(zone.dsp_config(values), frequencies_hz=[1000])['channels']
            for index, delay, trim in ((0, 0.0, 0.0), (1, 0.0, 0.0),
                                       (2, report['applied_secondary_delay_ms'], report['secondary_trim_db']),
                                       (3, report['applied_secondary_delay_ms'], report['secondary_trim_db'])):
                with self.subTest(name, output=index):
                    self.assertAlmostEqual(channels[index]['delay_ms'], delay, 3)
                    self.assertAlmostEqual(channels[index]['magnitude_db'][0], trim, 2)
                    self.assertLessEqual(channels[index]['peak_gain_db'], 0.0)


class CliTests(Case):
    def test_default_report(self):
        result = cli()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn(TWO_BAY, result.stdout)

    def test_json(self):
        result = cli('--preset', DRIVEWAY, '--json')
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual((report['preset'], report['applied']), (DRIVEWAY, False))
        for key in ('verdict', 'inputs', 'speed_of_sound_mps', 'tof_ms', 'ideal_delay_ms', 'primary_delay_ms',
                    'applied_secondary_delay_ms', 'residual_delay_gap_ms', 'secondary_trim_db',
                    'unaligned_comb_first_notch_hz', 'flags', 'advice', 'lint'):
            self.assertIn(key, report)

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], list(zone.PRESETS))

    def test_list_presets_json(self):
        self.assertEqual(list(json.loads(run('--list-presets', '--json')[1])), list(zone.PRESETS))

    def test_emit_yaml_prints_only_the_yaml(self):
        for name in SAFE:
            status, out, err = run('--preset', name, '--emit-yaml')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(read_yaml(out), zone.dsp_config(zone.preset_values(name)))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            with self.subTest(name):
                result = cli('--preset', name, '--emit-yaml')
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('refused', result.stderr)

    def test_unsafe_flags_exit_2(self):
        for name in zone.UNSAFE_FLAGS:
            with self.subTest(name):
                result = cli('--' + name.replace('_', '-'))
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn(name, result.stderr)

    def test_unsafe_values_exit_2(self):
        for args in (['--distance-between-zones-m', '0'], ['--distance-between-zones-m', '-4'],
                     ['--distance-between-zones-m', '100.5'], ['--distance-between-zones-m', 'nan'],
                     ['--haas-precedence-offset-ms', '-1'], ['--haas-precedence-offset-ms', '15.5'],
                     ['--limiter-db', '0'], ['--limiter-db', '-13'], ['--doorway-state', 'ajar'],
                     ['--enclosure-type', 'horn'], ['--enclosure-type', 'ported'], ['--temperature-c', 'text'],
                     ['--preset', 'nope'], ['--preset', PORTED, '--subsonic-hpf-hz', '30']):
            with self.subTest(args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err)

    def test_refusal_as_json(self):
        status, out, _ = run('--preset', 'unsafe_positive_zone_boost', '--json')
        self.assertEqual(status, 2)
        payload = json.loads(out)
        self.assertEqual((payload['refused'], payload['error']['code']), (True, 'unsafe_override'))

    def test_every_input_has_an_option(self):
        given = {'distance_between_zones_m': 3.0, 'temperature_c': -5.0, 'haas_precedence_offset_ms': 1.5,
                 'primary_zone_spl_at_boundary_db': 80.0, 'secondary_zone_spl_at_boundary_db': 81.0,
                 'doorway_state': 'partially_open', 'limiter_db': -3.0, 'enclosure_type': 'ported', 'fb_hz': 40.0,
                 'subsonic_hpf_hz': 32.0}
        arguments = [part for name, value in given.items() for part in ('--' + name.replace('_', '-'), str(value))]
        report = json.loads(run(*arguments, '--json')[1])
        self.assertEqual((report['overrides'], report['inputs']), (given, given))
        self.assertEqual(report['secondary_trim_db'], -4.0)

    def test_enclosure_overrides_replace_those_of_the_preset(self):
        sealed = json.loads(run('--preset', PORTED, '--enclosure-type', 'sealed', '--json')[1])
        self.assertEqual((sealed['inputs']['fb_hz'], sealed['subsonic_hpf_hz']), (None, 18.0))
        tuned = json.loads(run('--preset', PORTED, '--fb-hz', '60', '--json')[1])
        self.assertEqual(tuned['subsonic_hpf_hz'], 45.0)

    def test_json_and_yaml_exclude_each_other(self):
        self.assertEqual(run('--json', '--emit-yaml')[0], 2)

    def test_warning_exits_0(self):
        status, out, _ = run('--preset', PATIO)
        self.assertEqual(status, 0)
        self.assertIn(CAP_FLAG, out)


class RepositoryTests(Case):
    def test_registered_in_the_runner(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertIn('zone_bleed_delay_engine.py', tests)
        at = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[at:at + 3], ('group_delay_advisor.py', 'thermal_compression_advisor.py',
                                            'port_velocity_advisor.py'))

    def test_only_the_standard_library_and_this_package_are_imported(self):
        tree = ast.parse(Path(zone.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 1)
                self.assertIn(node.module, ('dsp_linter', 'biamp_crossover_alignment_engine'))

    def test_documented_commands(self):
        text = DOC.read_text(encoding='utf-8')
        commands = re.findall(rf'<!-- exit (\d) -->\n```sh\npython3 -m {MODULE}([^\n]*)\n```(?:\n\n```\w+\n(.*?)```)?',
                              text, re.DOTALL)
        self.assertEqual(len(commands), text.count('<!-- exit '))
        self.assertGreaterEqual(len(commands), 6)
        for status, arguments, output in commands:
            with self.subTest(arguments):
                found = run(*shlex.split(arguments))
                self.assertEqual(found[0], int(status))
                if output:
                    self.assertEqual(found[1] + found[2], output)

    def test_document_links_resolve(self):
        for target in re.findall(r'\]\(([^)#]+)[^)]*\)', DOC.read_text(encoding='utf-8')):
            if '://' not in target:
                self.assertTrue((DOC.parent / target).exists(), target)


if __name__ == '__main__':
    unittest.main()
