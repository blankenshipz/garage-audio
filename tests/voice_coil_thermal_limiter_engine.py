"""The voice-coil thermal limiter engine: heating, compression, protection, refusals, YAML and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/voice_coil_thermal_limiter_engine.py.
"""
import ast
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import voice_coil_thermal_limiter_engine as vc
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = ROOT / 'garage_audio/voice_coil_thermal_limiter_engine.py'
EDM, ROCK = 'compressed_edm_hot_summer_overload', 'acoustic_rock_2hr_safe_headroom'
PA, SHELF = 'pa_woofer_4hr_cap_moderate_compression', 'oversized_amp_bookshelf_thermal_guard'
LONG, ALLOW = 'unsafe_session_300min_exceeds_4hr_cap', 'unsafe_allow_thermal_overload'
FLAGS = {EDM: [vc.OVERLOAD, vc.HIGH_COMPRESSION, vc.HOT_AMBIENT, vc.LOW_CREST], ROCK: [vc.SAFE], PA: [vc.SAFE],
         SHELF: [vc.OVERLOAD]}
# 1000 W peak at 10 dB is 100 W average; 1 K/W, so 100 K of rise: 70 K fast and 30 K slow.
BASE = {'rms_power_rating_w': 200.0, 'peak_power_rating_w': 1000.0, 'nominal_impedance_ohm': 8.0,
        'amp_max_watts': 1000.0, 'program_crest_factor_db': 10.0, 'session_duration_min': 60.0,
        'ambient_temp_c': 20.0, 'coil_thermal_resistance_k_per_w': 1.0}


def setup(**changes):
    return vc.ThermalSetup(**{**BASE, **changes})


def report(**changes):
    return vc.analyze({**BASE, **changes})


def config_of(result):
    return parse_emitted_yaml(result['camilladsp_yaml'])


def run(*arguments):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.voice_coil_thermal_limiter_engine', *arguments],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)


class Trajectory(unittest.TestCase):
    def test_starts_at_ambient(self):
        self.assertEqual(vc.coil_temperature(setup(ambient_temp_c=31.0), 0), 31.0)

    def test_one_coil_time_constant(self):
        # 20 + 70 * (1 - e^-1) + 30 * (1 - e^(-1/30))
        self.assertAlmostEqual(vc.coil_temperature(setup(), 20), 65.2319561, places=6)

    def test_one_magnet_time_constant(self):
        # 20 + 70 * (1 - e^-30) + 30 * (1 - e^-1)
        self.assertAlmostEqual(vc.coil_temperature(setup(), 600), 108.9636168, places=6)

    def test_monotonic(self):
        temperatures = [vc.coil_temperature(setup(), time) for time in range(0, 7200, 30)]
        self.assertTrue(all(a < b for a, b in zip(temperatures, temperatures[1:])))

    def test_steady_state(self):
        self.assertAlmostEqual(vc.steady_state_temperature(setup()), 120.0)

    def test_approaches_steady_state_from_below(self):
        self.assertLess(vc.coil_temperature(setup(), 3600), 120.0)
        self.assertAlmostEqual(vc.coil_temperature(setup(), 60000), 120.0, places=6)

    def test_split_adds_up(self):
        network = report()['network']
        self.assertAlmostEqual(network['r_coil_k_per_w'], 0.7)
        self.assertAlmostEqual(network['r_magnet_k_per_w'], 0.3)

    def test_rise_is_linear_in_power(self):
        rise = vc.coil_temperature(setup(), 100) - 20
        halved = vc.coil_temperature(setup(), 100, 10 * math.log10(0.5)) - 20
        self.assertAlmostEqual(halved, rise / 2)

    def test_faster_coil_heats_sooner(self):
        self.assertGreater(vc.coil_temperature(setup(tau_coil_sec=5), 10), vc.coil_temperature(setup(), 10))

    def test_ambient_shifts_the_curve(self):
        self.assertAlmostEqual(vc.coil_temperature(setup(ambient_temp_c=40), 50) - vc.coil_temperature(setup(), 50), 20)

    def test_negative_time_is_refused(self):
        with self.assertRaises(vc.VoiceCoilThermalLimiterError):
            vc.rise_per_watt(setup(), -1)

    def test_derived_resistance(self):
        self.assertAlmostEqual(setup(coil_thermal_resistance_k_per_w=None).coil_thermal_resistance_k_per_w, 155 / 200)

    def test_checkpoints(self):
        points = report()['checkpoints']
        self.assertEqual([point['time_min'] for point in points], [1.0, 10.0])
        self.assertAlmostEqual(points[1]['coil_temp_c'], 108.963617, places=5)

    def test_short_session_has_no_checkpoint(self):
        self.assertEqual(report(session_duration_min=0.5)['checkpoints'], [])

    def test_end_of_session(self):
        self.assertAlmostEqual(report()['coil_temp_c'], 120 - 30 * math.exp(-6), places=5)


class Copper(unittest.TestCase):
    def test_no_compression_at_20_c(self):
        self.assertEqual(vc.power_compression_db(20.0), 0.0)
        self.assertEqual(vc.hot_resistance(8.0, 20.0), 8.0)

    def test_resistance_at_120_c(self):
        self.assertAlmostEqual(vc.hot_resistance(8.0, 120.0), 8 * 1.393)

    def test_compression_at_180_c(self):
        self.assertAlmostEqual(vc.power_compression_db(180.0), 10 * math.log10(1.6288))

    def test_compression_rises(self):
        values = [vc.power_compression_db(temperature) for temperature in range(-40, 260, 10)]
        self.assertEqual(values, sorted(values))

    def test_cold_coil_is_below_zero(self):
        self.assertLess(vc.power_compression_db(0.0), 0.0)

    def test_impossible_resistance_is_refused(self):
        for cold, temperature in ((8.0, -300.0), (0.0, 20.0), (-8.0, 20.0), (1.7e308, 200.0)):
            with self.subTest(cold=cold), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                vc.hot_resistance(cold, temperature)

    def test_report_agrees(self):
        result = report()
        self.assertAlmostEqual(result['hot_resistance_ohm'], vc.hot_resistance(8.0, result['coil_temp_c']), places=5)
        self.assertAlmostEqual(result['compression_db'], vc.power_compression_db(result['coil_temp_c']), places=5)


class Power(unittest.TestCase):
    def test_crest_10_db_is_a_tenth(self):
        self.assertEqual(vc.delivered_power(setup()), (1000.0, 100.0))

    def test_3_db_more_crest_halves_the_average(self):
        ratio = vc.delivered_power(setup(program_crest_factor_db=13))[1] / vc.delivered_power(setup())[1]
        self.assertAlmostEqual(ratio, 0.5, delta=0.002)

    def test_amplifier_limits_the_peak(self):
        self.assertEqual(vc.delivered_power(setup(amp_max_watts=400))[0], 400.0)

    def test_driver_rating_limits_the_peak(self):
        self.assertEqual(vc.delivered_power(setup(amp_max_watts=9000))[0], 1000.0)

    def test_trim(self):
        peak, rms = vc.delivered_power(setup(), -10.0)
        self.assertAlmostEqual(peak, 100.0)
        self.assertAlmostEqual(rms, 10.0)

    def test_boost_is_refused(self):
        with self.assertRaises(vc.VoiceCoilThermalLimiterError):
            vc.delivered_power(setup(), 0.1)


class TimeToLimit(unittest.TestCase):
    def test_never(self):
        self.assertIsNone(vc.time_to_limit_min(setup()))

    def test_never_at_exactly_the_limit(self):
        self.assertIsNone(vc.time_to_limit_min(setup(max_coil_temp_c=120.0)))

    def test_crossing_is_on_the_curve(self):
        for limit in (30.0, 90.0, 110.0, 119.9):
            with self.subTest(limit=limit):
                item = setup(max_coil_temp_c=limit)
                minutes = vc.time_to_limit_min(item)
                self.assertAlmostEqual(vc.coil_temperature(item, minutes * 60), limit, places=6)
                self.assertLess(vc.coil_temperature(item, minutes * 59.9), limit)

    def test_crossing_after_the_session_is_no_overload(self):
        result = report(max_coil_temp_c=115.0, session_duration_min=10.0)
        self.assertGreater(result['time_to_limit_min'], 10.0)
        self.assertEqual(result['flags'], [vc.SAFE])
        self.assertEqual(result['recommended_trim_db'], 0.0)

    def test_more_power_is_sooner(self):
        slow = vc.time_to_limit_min(setup(max_coil_temp_c=100.0))
        self.assertLess(vc.time_to_limit_min(setup(max_coil_temp_c=100.0, program_crest_factor_db=8)), slow)


class Protection(unittest.TestCase):
    def test_no_trim_when_safe(self):
        self.assertEqual(vc.required_trim_db(setup()), 0.0)

    def test_analytic_trim(self):
        # 40 K allowed of 100 K at the end of a long session
        trim = vc.required_trim_db(setup(max_coil_temp_c=60.0, session_duration_min=240.0))
        self.assertAlmostEqual(trim, 10 * math.log10(0.4), delta=1.1e-4)

    def test_trim_keeps_the_limit_and_is_the_smallest(self):
        for ambient in (-40.0, 0.0, 25.0, 45.0, 70.0):
            for crest in (3.0, 6.0, 12.0):
                for minutes in (0.2, 5.0, 240.0):
                    with self.subTest(ambient=ambient, crest=crest, minutes=minutes):
                        item = setup(ambient_temp_c=ambient, program_crest_factor_db=crest,
                                     session_duration_min=minutes, max_coil_temp_c=90.0)
                        trim = vc.required_trim_db(item)
                        self.assertLessEqual(trim, 0.0)
                        self.assertLessEqual(vc.coil_temperature(item, item.session_sec, trim), 90.0 + 1e-6)
                        if trim < 0:
                            self.assertGreater(vc.coil_temperature(item, item.session_sec, trim + 2e-4), 90.0)

    def test_requested_trim_counts_if_it_is_lower(self):
        result = report(requested_trim_db=-3.0)
        self.assertEqual((result['recommended_trim_db'], result['applied_trim_db']), (0.0, -3.0))

    def test_requested_trim_cannot_weaken_the_protection(self):
        result = report(max_coil_temp_c=60.0, requested_trim_db=-1.0)
        self.assertEqual(result['applied_trim_db'], result['recommended_trim_db'])

    def test_limiter_takes_the_trim(self):
        self.assertEqual(vc.split_trim(-1.0, -4.0), (-5.0, -4.0))

    def test_gain_takes_the_rest(self):
        self.assertEqual(vc.split_trim(-1.0, -15.0), (-12.0, -15.0))
        self.assertEqual(vc.split_trim(-12.0, -2.0), (-12.0, -2.0))

    def test_no_trim_keeps_the_limiter(self):
        for limiter in (-12.0, -6.5, -1.0, -0.1):
            self.assertEqual(vc.split_trim(limiter, 0.0), (limiter, 0.0))

    def test_split_adds_up_and_never_boosts(self):
        for limiter in (-0.1, -0.123456, -3.3, -11.99999, -12.0):
            for trim in (0.0, -0.00001, -0.7, -5.55555, -11.9, -40.0):
                with self.subTest(limiter=limiter, trim=trim):
                    ceiling, gain = vc.split_trim(limiter, trim)
                    self.assertLessEqual(ceiling, limiter)
                    self.assertGreaterEqual(ceiling, -12.0)
                    self.assertLessEqual(gain, 0.0)
                    self.assertEqual(gain, trim)
                    self.assertLessEqual(ceiling, max(-12.0, limiter + trim) + 1e-9)
                    self.assertGreaterEqual(ceiling, max(-12.0, limiter + trim) - 1.1e-4)

    def test_split_refuses_bad_values(self):
        for values in ((-1.0, 0.5), (0.0, -1.0), (-12.1, 0.0)):
            with self.subTest(values=values), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                vc.split_trim(*values)

    def test_source_reduction_is_the_share_of_the_limiter(self):
        result = report(requested_trim_db=-15.0)
        self.assertEqual((result['gain_db'], result['source_reduction_db']), (-15.0, 0.0))
        self.assertNotIn('Turn the source down', result['camilladsp_yaml'])
        self.assertIn('The gain filter carries the whole trim', result['camilladsp_yaml'])


class Flags(unittest.TestCase):
    def test_hot_ambient_boundary(self):
        self.assertIn(vc.HOT_AMBIENT, report(ambient_temp_c=35.0)['flags'])
        self.assertNotIn(vc.HOT_AMBIENT, report(ambient_temp_c=34.9)['flags'])

    def test_low_crest_boundary(self):
        self.assertIn(vc.LOW_CREST, report(program_crest_factor_db=7.0)['flags'])
        self.assertNotIn(vc.LOW_CREST, report(program_crest_factor_db=7.1)['flags'])

    def test_compression_boundary(self):
        self.assertEqual(vc.diagnostics(setup(), 100.0, 2.5), [vc.HIGH_COMPRESSION])
        self.assertEqual(vc.diagnostics(setup(), 100.0, 2.4999), [vc.SAFE])

    def test_overload_boundary(self):
        self.assertEqual(vc.diagnostics(setup(), 180.0, 1.0), [vc.SAFE])
        self.assertEqual(vc.diagnostics(setup(), 180.01, 1.0), [vc.OVERLOAD])


class Refusals(unittest.TestCase):
    def refused(self, name, *values):
        for value in values:
            with self.subTest(name=name, value=value), self.assertRaises(vc.VoiceCoilThermalLimiterError) as caught:
                setup(**{name: value})
            self.assertIsInstance(caught.exception, ValueError)
            self.assertIn(name, caught.exception.message)

    def test_session(self):
        self.refused('session_duration_min', 240.001, 300, 0, -1)
        self.assertEqual(setup(session_duration_min=240).session_duration_min, 240.0)

    def test_rms_rating(self):
        self.refused('rms_power_rating_w', 0, -1)

    def test_peak_below_rms(self):
        self.refused('peak_power_rating_w', 199.9)
        setup(peak_power_rating_w=200)

    def test_amplifier(self):
        self.refused('amp_max_watts', 0, -5)

    def test_impedance(self):
        self.refused('nominal_impedance_ohm', 0, -8)

    def test_crest(self):
        self.refused('program_crest_factor_db', 2.99, 30.01)
        setup(program_crest_factor_db=3)
        setup(program_crest_factor_db=30)

    def test_ambient(self):
        self.refused('ambient_temp_c', -40.1, 70.1)
        setup(ambient_temp_c=-40)
        setup(ambient_temp_c=70)

    def test_coil_limit(self):
        self.refused('max_coil_temp_c', 20, 10, 260.1)
        setup(max_coil_temp_c=260)

    def test_overload_is_never_allowed(self):
        self.refused('allow_thermal_overload', True, 1, 'yes', None)

    def test_boost(self):
        self.refused('requested_trim_db', 0.01, 6)

    def test_trim_too_low(self):
        self.refused('requested_trim_db', -150.1, -1e308)

    def test_limiter(self):
        self.refused('limiter_dbfs', -12.01, -0.09, 0, 3)

    def test_time_constants(self):
        self.refused('tau_coil_sec', 0, -1)
        self.refused('tau_magnet_sec', 0, -1)

    def test_thermal_resistance(self):
        self.refused('coil_thermal_resistance_k_per_w', 0, -1)

    def test_derived_resistance_below_zero(self):
        with self.assertRaises(vc.VoiceCoilThermalLimiterError):
            setup(ambient_temp_c=0, max_coil_temp_c=20, coil_thermal_resistance_k_per_w=None)

    def test_not_a_finite_number(self):
        for name in vc._OVERRIDES:
            self.refused(name, math.nan, math.inf, -math.inf, True, False, '5', [5], 10 ** 400)

    def test_none_only_for_the_resistance(self):
        for name in set(vc._OVERRIDES) - {'coil_thermal_resistance_k_per_w'}:
            self.refused(name, None)

    def test_unknown_and_missing_names(self):
        for values in ({**BASE, 'gain': 1}, {'rms_power_rating_w': 5}, [], None):
            with self.subTest(values=values), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                vc.analyze(values)

    def test_values_too_large(self):
        with self.assertRaises(vc.VoiceCoilThermalLimiterError):
            report(peak_power_rating_w=1e308, amp_max_watts=1e308, coil_thermal_resistance_k_per_w=1e9)


class Yaml(unittest.TestCase):
    def test_every_safe_preset_passes_the_linter(self):
        for name in vc.PRESETS:
            with self.subTest(preset=name):
                lint = lint_dsp_config(config_of(vc.analyze(vc.preset_values(name))))
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_limiter_is_last(self):
        config = config_of(report(requested_trim_db=-15.0))
        self.assertEqual(config['pipeline'][-1]['names'], ['thermal_trim', 'thermal_limiter'])
        self.assertEqual(config['filters']['thermal_trim']['parameters']['gain'], -15.0)
        self.assertEqual(config['filters']['thermal_limiter']['parameters']['clip_limit'], -12.0)

    def test_no_gain_filter_without_a_gain(self):
        self.assertEqual(list(config_of(report())['filters']), ['thermal_limiter'])

    def test_emit_is_the_text_of_the_report(self):
        self.assertEqual(vc.emit_camilladsp_yaml(BASE), report()['camilladsp_yaml'])

    def test_builder_refuses_boost_and_limiter(self):
        for values in ((-1.0, 0.1), (0.0, 0.0), (-12.5, 0.0), (math.nan, 0.0)):
            with self.subTest(values=values), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                vc.build_camilladsp_config(*values)

    def test_check_refuses_a_changed_text(self):
        text = report(requested_trim_db=-15.0)['camilladsp_yaml']
        for old, new in (('"gain": -15.0', '"gain": 1.0'), ('"clip_limit": -12.0', '"clip_limit": 0.0'),
                         ('"clip_limit": -12.0', '"clip_limit": -13.0'), ('"thermal_trim", "thermal_limiter"',
                         '"thermal_limiter", "thermal_trim"'), ('pipeline:', 'pipeline: {')):
            with self.subTest(new=new), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                self.assertIn(old, text)
                vc.check_yaml(text.replace(old, new))

    def test_linter_warning_is_an_error(self):
        answer = {'verdict': 'warn', 'violations': [], 'warnings': ['made up']}
        with mock.patch.object(vc, 'lint_dsp_config', return_value=answer):
            with self.assertRaisesRegex(vc.VoiceCoilThermalLimiterError, 'made up'):
                report()


class Presets(unittest.TestCase):
    def test_flags(self):
        self.assertEqual({name: vc.analyze(vc.preset_values(name))['flags'] for name in vc.PRESETS}, FLAGS)

    def test_overloads_are_protected(self):
        for name in (EDM, SHELF):
            with self.subTest(preset=name):
                result = vc.analyze(vc.preset_values(name))
                self.assertLess(result['recommended_trim_db'], 0.0)
                self.assertGreater(result['coil_temp_c'], 180.0)
                self.assertLessEqual(result['protected']['coil_temp_c'], 180.0 + 1e-6)

    def test_pa_session_and_compression(self):
        result = vc.analyze(vc.preset_values(PA))
        self.assertEqual(result['inputs']['session_duration_min'], 240.0)
        self.assertTrue(1.0 < result['compression_db'] < 2.5)

    def test_unsafe_presets_are_refused(self):
        for name in (LONG, ALLOW):
            with self.subTest(preset=name), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                vc.analyze(vc.preset_values(name))

    def test_values_are_a_copy(self):
        vc.preset_values(ROCK)['limiter_dbfs'] = 5
        self.assertNotIn('limiter_dbfs', vc.preset_values(ROCK))

    def test_unknown_names(self):
        for name in ('nope', None, [], 1):
            with self.subTest(name=name), self.assertRaises(vc.VoiceCoilThermalLimiterError):
                vc.preset_values(name)


class CommandLine(unittest.TestCase):
    def refused(self, *arguments):
        result = run(*arguments)
        self.assertEqual((result.returncode, result.stdout), (2, ''), result.stderr)
        self.assertIn('error:', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_safe_presets_as_json(self):
        for name in vc.PRESETS:
            with self.subTest(preset=name):
                result = run('--preset', name, '--json')
                self.assertEqual((result.returncode, result.stderr), (0, ''))
                self.assertEqual(json.loads(result.stdout), vc.analyze(vc.preset_values(name), preset=name))

    def test_unsafe_presets(self):
        for name in (LONG, ALLOW):
            with self.subTest(preset=name):
                self.refused('--preset', name)
                result = run('--preset', name, '--json')
                self.assertEqual(result.returncode, 2)
                answer = json.loads(result.stdout)
                self.assertEqual((answer['ok'], answer['error']['code']), (False, 'unsafe_request'))

    def test_unsafe_values(self):
        for option, value in (('session-duration-min', '240.5'), ('session-duration-min', '0'),
                              ('rms-power-rating-w', '0'), ('peak-power-rating-w', '1'), ('amp-max-watts', '0'),
                              ('nominal-impedance-ohm', '0'), ('program-crest-factor-db', '2'),
                              ('program-crest-factor-db', '31'), ('ambient-temp-c', '-41'), ('ambient-temp-c', '71'),
                              ('max-coil-temp-c', '20'), ('max-coil-temp-c', '261'), ('requested-trim-db', '1'),
                              ('limiter-dbfs', '0'), ('limiter-dbfs', '-13'), ('tau-coil-sec', '0'),
                              ('tau-magnet-sec', '-1'), ('coil-thermal-resistance-k-per-w', '0'),
                              ('amp-max-watts', 'nan'), ('amp-max-watts', 'inf')):
            with self.subTest(option=option, value=value):
                self.refused(f'--{option}={value}')

    def test_allow_overload_option(self):
        self.refused('--allow-thermal-overload')

    def test_usage_errors(self):
        for arguments in (('--preset', 'nope'), ('--preset',), ('--nope',), ('--amp-max-watts', 'loud'), ('extra',)):
            with self.subTest(arguments=arguments):
                self.refused(*arguments)

    def test_default_is_the_text_report(self):
        result = run()
        self.assertEqual(result.returncode, 0)
        self.assertIn(vc.DEFAULT_PRESET, result.stdout)
        self.assertIn(vc.SAFE, result.stdout)

    def test_override(self):
        result = json.loads(run('--preset', ROCK, '--ambient-temp-c', '36', '--json').stdout)
        self.assertEqual((result['inputs']['ambient_temp_c'], result['flags']), (36.0, [vc.HOT_AMBIENT]))
        self.assertEqual(result['preset'], f'{ROCK} (changed)')

    def test_list_presets(self):
        result = run('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], [*FLAGS, LONG, ALLOW])

    def test_list_presets_as_json(self):
        found = json.loads(run('--list-presets', '--json').stdout)['presets']
        self.assertEqual({item['name']: item['flags'] for item in found if item['safe']}, FLAGS)

    def test_emit_yaml(self):
        for name in vc.PRESETS:
            with self.subTest(preset=name):
                result = run('--preset', name, '--emit-yaml')
                self.assertEqual(result.returncode, 0)
                self.assertEqual(vc.check_yaml(result.stdout)['verdict'], 'pass')

    def test_emit_yaml_refuses_an_unsafe_preset(self):
        self.refused('--preset', LONG, '--emit-yaml')


class Repository(unittest.TestCase):
    def test_registered_last(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertEqual(tests[-1], Path(__file__).name)
        self.assertEqual(tests.count(Path(__file__).name), 1)

    def test_only_the_standard_library(self):
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            names = [item.name for item in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
            for name in names:
                self.assertIn(name.split('.')[0], sys.stdlib_module_names)


if __name__ == '__main__':
    unittest.main()
