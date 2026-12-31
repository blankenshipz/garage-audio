"""Garage room gain: physics, cut-only trim, refusals, YAML and command line. Synthetic, standard library only."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import room_gain_transfer_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.room_gain_transfer_engine'
SEALED = 'closed_cmu_sealed_12in_deep_coupling'
PORTED = 'closed_cmu_ported_28hz_cabin_boom_trimmed'
OPEN = 'open_door_driveway_vented_no_boost'
CRACKED = 'insulated_stud_cracked_door_mild_gain'
UNSAFE = ('unsafe_open_door_bass_boost', 'unsafe_positive_cabin_eq', 'unsafe_ported_subsonic_below_floor')
CLOSED = {'concrete_cmu_stiff': 9.0, 'insulated_stud_drywall': 6.0, 'thin_metal_barn': 3.0}


def preset(name, **changes):
    return {**engine.preset_values(name), **changes}


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:          # argparse
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def process(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def refused(self, text, code=None, **values):
        with self.assertRaises(engine.RoomGainError) as caught:
            engine.analyze(values)
        self.assertIn(text, str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)

    def at(self, report, freq):
        return next(point for point in report['curves'] if point['freq_hz'] == freq)


class PressureFrequencyTests(Case):
    def test_speed_of_sound_at_zero(self):
        self.assertAlmostEqual(engine.speed_of_sound(0.0), 331.3, places=9)

    def test_speed_of_sound_at_twenty(self):
        self.assertAlmostEqual(engine.speed_of_sound(20.0), 331.3 * math.sqrt(293.15 / 273.15), places=9)

    def test_exact_frequency_at_several_temperatures(self):
        for temperature in (-10.0, 0.0, 20.0, 45.0):
            with self.subTest(temperature=temperature):
                expected = 331.3 * math.sqrt(1 + temperature / 273.15) / (2 * 6.4)
                report = engine.analyze({'length_m': 6.4, 'temperature_c': temperature})
                self.assertAlmostEqual(report['f_pressure_hz'], expected, places=5)

    def test_warmer_air_raises_it(self):
        cold, warm = (engine.pressure_frequency_hz(6, 3, 2.4, t) for t in (-10.0, 45.0))
        self.assertAlmostEqual(warm / cold, math.sqrt(318.15 / 263.15), places=9)

    def test_width_can_be_the_longest(self):
        self.assertEqual(engine.pressure_frequency_hz(3, 7, 2.4), engine.pressure_frequency_hz(7, 3, 2.4))

    def test_height_can_be_the_longest(self):
        self.assertEqual(engine.pressure_frequency_hz(3, 3, 8), engine.pressure_frequency_hz(8, 3, 3))

    def test_default_temperature_is_twenty(self):
        self.assertEqual(engine.analyze()['inputs']['temperature_c'], 20.0)


class SlopeTests(Case):
    def test_closed(self):
        for wall, slope in CLOSED.items():
            self.assertEqual(engine.room_gain_slope(wall, 'closed'), slope)

    def test_cracked_is_thirty_percent(self):
        for wall, slope in CLOSED.items():
            self.assertAlmostEqual(engine.room_gain_slope(wall, 'cracked'), 0.3 * slope, places=12)

    def test_open_is_zero(self):
        for wall in CLOSED:
            self.assertEqual(engine.room_gain_slope(wall, 'open'), 0.0)

    def test_report_slope(self):
        self.assertEqual(engine.analyze({'garage_door_state': 'cracked'})['room_gain_db_per_oct'], 2.7)

    def test_one_octave_below(self):
        self.assertAlmostEqual(engine.room_gain_db(20.0, 40.0, 9.0), 9.0)

    def test_cap_is_twelve(self):
        self.assertEqual(engine.room_gain_db(1.0, 60.0, 9.0), 12.0)
        self.assertEqual(engine.room_gain_db(10.0, 40.0, 6.0), 12.0)
        self.assertLess(engine.room_gain_db(10.1, 40.0, 6.0), 12.0)

    def test_cap_in_the_curve(self):
        report = engine.analyze({'length_m': 2.5, 'width_m': 2.5})
        self.assertEqual(self.at(report, 15)['room_gain_db'], 12.0)
        self.assertEqual(max(point['room_gain_db'] for point in report['curves']), 12.0)

    def test_no_gain_at_or_above_the_pressure_frequency(self):
        self.assertEqual(engine.room_gain_db(40.0, 40.0, 9.0), 0.0)
        self.assertEqual(engine.room_gain_db(90.0, 40.0, 9.0), 0.0)

    def test_long_garage_has_no_gain_on_the_grid(self):
        report = engine.analyze({'length_m': 25.0})
        self.assertLess(report['f_pressure_hz'], 15)
        self.assertEqual({point['room_gain_db'] for point in report['curves']}, {0.0})


class CurveTests(Case):
    def test_grid(self):
        self.assertEqual([point['freq_hz'] for point in engine.analyze()['curves']], list(range(15, 121)))

    def test_point_fields_and_sum(self):
        for point in engine.analyze(preset(PORTED))['curves']:
            self.assertEqual(set(point), {'freq_hz', 'anechoic_db', 'room_gain_db', 'in_room_db'})
            self.assertAlmostEqual(point['in_room_db'], point['anechoic_db'] + point['room_gain_db'], places=5)

    def test_sealed_formula(self):
        report = engine.analyze({'sub_f3_hz': 40.0})
        for freq in (15, 40, 100):
            x = freq / 40
            self.assertAlmostEqual(self.at(report, freq)['anechoic_db'], 10 * math.log10(x**4 / (1 + x**4)), places=5)

    def test_ported_formula(self):
        report = engine.analyze(preset(PORTED))
        for freq in (15, 28, 100):
            x, y = freq / 28, freq / 21
            expected = 10 * math.log10(x**8 / (1 + x**8)) + 10 * math.log10(y**4 / (1 + y**4))
            self.assertAlmostEqual(self.at(report, freq)['anechoic_db'], expected, places=5)

    def test_sealed_falls_12_db_per_octave(self):
        self.assertAlmostEqual(engine.anechoic_db(2, 'sealed', 80) - engine.anechoic_db(1, 'sealed', 80), 12.04, places=2)

    def test_ported_falls_24_db_per_octave(self):
        self.assertAlmostEqual(engine.anechoic_db(2, 'ported', 80) - engine.anechoic_db(1, 'ported', 80), 24.08, places=2)

    def test_both_are_3_db_down_at_f3(self):
        for box in engine.ENCLOSURES:
            self.assertAlmostEqual(engine.anechoic_db(35, box, 35), -10 * math.log10(2), places=9)

    def test_subsonic_highpass_lowers_the_curve(self):
        self.assertLess(engine.anechoic_db(20, 'ported', 28, 21), engine.anechoic_db(20, 'ported', 28))

    def test_optional_sealed_highpass_is_modelled(self):
        plain, filtered = engine.analyze(), engine.analyze({'subsonic_hpf_hz': 18.0})
        self.assertLess(self.at(filtered, 15)['anechoic_db'], self.at(plain, 15)['anechoic_db'])


class MetricTests(Case):
    def test_in_room_f3_is_the_first_point_above_minus_3(self):
        for name in engine.SAFE_PRESETS:
            report = engine.analyze(preset(name))
            for key, metric in (('anechoic_db', 'anechoic_f3_hz'), ('in_room_db', 'in_room_f3_hz')):
                expected = next(p['freq_hz'] for p in report['curves'] if p[key] >= -3.0)
                self.assertEqual(report['metrics'][metric], expected)

    def test_f3_none(self):
        self.assertIsNone(engine._f3([{'freq_hz': 15, 'in_room_db': -3.01}], 'in_room_db'))

    def test_sealed_extends_in_a_closed_room(self):
        metrics = engine.analyze(preset(SEALED))['metrics']
        self.assertLessEqual(metrics['in_room_f3_hz'], metrics['anechoic_f3_hz'] - 10)

    def test_open_door_loses_the_extension(self):
        closed, opened = (engine.analyze(preset(name))['metrics'] for name in (SEALED, OPEN))
        self.assertEqual(opened['in_room_f3_hz'], opened['anechoic_f3_hz'])
        self.assertGreater(opened['in_room_f3_hz'], closed['in_room_f3_hz'])

    def test_door_delta_formula(self):
        report = engine.analyze(preset(SEALED))
        self.assertAlmostEqual(report['metrics']['closed_vs_open_delta_30hz_db'],
                               9 * math.log2(report['f_pressure_hz'] / 30), places=5)

    def test_door_delta_does_not_depend_on_the_door(self):
        deltas = {engine.analyze({'garage_door_state': door})['metrics']['closed_vs_open_delta_30hz_db']
                  for door in ('open', 'cracked', 'closed')}
        self.assertEqual(len(deltas), 1)

    def test_door_delta_is_zero_in_a_long_room(self):
        self.assertEqual(engine.analyze({'length_m': 8.0})['metrics']['closed_vs_open_delta_30hz_db'], 0.0)

    def test_boom_is_the_peak_from_20_to_80(self):
        report = engine.analyze(preset(PORTED))
        peak = max(p['in_room_db'] for p in report['curves'] if 20 <= p['freq_hz'] <= 80)
        self.assertAlmostEqual(report['metrics']['excess_cabin_boom_db'], peak, places=5)

    def test_cracked_preset_gains_a_little(self):
        metrics = engine.analyze(preset(CRACKED))['metrics']
        self.assertLess(metrics['in_room_f3_hz'], metrics['anechoic_f3_hz'])
        self.assertLess(metrics['excess_cabin_boom_db'], 2.0)


class ShelfTests(Case):
    def test_concrete_boom_is_cut(self):
        report = engine.analyze(preset(PORTED))
        self.assertGreaterEqual(report['metrics']['excess_cabin_boom_db'], 2.0)
        self.assertEqual(report['shelf'], {'type': 'Lowshelf', 'freq_hz': report['f_pressure_hz'],
                                           'gain_db': -report['metrics']['excess_cabin_boom_db'], 'q': 0.7071})

    def test_threshold(self):
        self.assertIsNone(engine.boom_shelf(1.999, 40.0))
        self.assertEqual(engine.boom_shelf(2.0, 40.0)['gain_db'], -2.0)

    def test_cut_is_limited(self):
        self.assertEqual(engine.boom_shelf(15.0, 40.0)['gain_db'], -12.0)

    def test_open_door_never_has_a_shelf(self):
        for wall in CLOSED:
            for name in (SEALED, PORTED):
                report = engine.analyze(preset(name, wall_rigidity=wall, garage_door_state='open'))
                self.assertIsNone(report['shelf'])
                self.assertEqual(report['metrics']['excess_cabin_boom_db'], 0.0)

    def test_sealed_can_be_trimmed_too(self):
        report = engine.analyze({'length_m': 2.5, 'width_m': 2.5, 'sub_f3_hz': 20.0})
        self.assertLess(report['shelf']['gain_db'], -2.0)
        self.assertNotIn('SEALED_CABIN_COUPLING_OPTIMAL', report['flags'])


class FlagTests(Case):
    def test_sealed(self):
        self.assertEqual(engine.analyze(preset(SEALED))['flags'],
                         ['SEALED_CABIN_COUPLING_OPTIMAL', 'CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED'])

    def test_ported(self):
        self.assertEqual(engine.analyze(preset(PORTED))['flags'], [
            'CLOSED_DOOR_CABIN_BOOM_TRIMMED', 'SHELF_Q_BOUND_VERIFIED', 'PORTED_SUBSONIC_HPF_VERIFIED',
            'CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED'])

    def test_open_door_has_advice(self):
        report = engine.analyze(preset(OPEN))
        self.assertEqual(report['flags'], ['OPEN_DOOR_PRESSURE_VENTED_INFO', 'CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED'])
        self.assertIn('accept the reduced 30 Hz extension', report['advice'][0])

    def test_closed_door_has_no_advice(self):
        self.assertEqual(engine.analyze()['advice'], [])

    def test_cracked(self):
        self.assertEqual(engine.analyze(preset(CRACKED))['flags'], ['CUT_ONLY_NO_OPEN_DOOR_BOOST_VERIFIED'])


class SubsonicTests(Case):
    def test_default_is_the_floor(self):
        self.assertEqual(engine.analyze(preset(PORTED, fb_hz=40.0))['subsonic_hpf_hz'], 30.0)

    def test_default_is_never_below_18(self):
        self.assertEqual(engine.analyze(preset(PORTED, fb_hz=20.0))['subsonic_hpf_hz'], 18.0)

    def test_boundaries_are_accepted(self):
        for fb, corner in ((40.0, 30.0), (24.0, 18.0), (18.0, 18.0)):
            report = engine.analyze(preset(PORTED, fb_hz=fb, subsonic_hpf_hz=corner))
            self.assertIn('PORTED_SUBSONIC_HPF_VERIFIED', report['flags'])

    def test_just_below_is_refused(self):
        self.refused('below the floor', 'unsafe_subsonic_hpf', **preset(PORTED, fb_hz=40.0, subsonic_hpf_hz=29.99))
        self.refused('below the floor', 'unsafe_subsonic_hpf', **preset(PORTED, fb_hz=18.0, subsonic_hpf_hz=17.9))

    def test_rounding_never_goes_below_the_floor(self):
        values = preset(PORTED, fb_hz=28.12345678)
        emitted = engine.dsp_config(values)['filters']['subsonic_highpass']['parameters']['freq']
        self.assertGreaterEqual(emitted, 0.75 * 28.12345678)

    def test_ported_needs_a_tuning(self):
        self.refused('fb_hz: required', 'missing_port_tuning', enclosure_type='ported')

    def test_sealed_takes_no_tuning(self):
        self.refused('no port tuning', fb_hz=30.0)

    def test_sealed_has_no_highpass_by_default(self):
        self.assertIsNone(engine.analyze()['subsonic_hpf_hz'])
        self.assertEqual(list(engine.dsp_config()['filters']), ['limiter'])


class ValidationTests(Case):
    def test_limits_are_accepted(self):
        for name, (low, high, _) in engine.LIMITS.items():
            for value in (low, high):
                if name not in engine.OPTIONAL:
                    with self.subTest(name=name, value=value):
                        self.assertEqual(engine.analyze({name: value})['inputs'][name], value)

    def test_outside_the_limits_is_refused(self):
        for name, (low, high, _) in engine.LIMITS.items():
            for value in (low - 0.01, high + 0.01):
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', **preset(PORTED, **{name: value}))

    def test_not_a_number_is_refused(self):
        for name in engine.LIMITS:
            for value in (True, False, math.nan, math.inf, -math.inf, '5', [5], 10 ** 400):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(name + ':', **preset(PORTED, **{name: value}))

    def test_none_is_refused_where_required(self):
        for name in engine.LIMITS:
            if name not in engine.OPTIONAL:
                self.refused(name + ':', **{name: None})

    def test_required_dimension_ranges(self):
        self.assertEqual([engine.LIMITS[name][:2] for name in ('length_m', 'width_m', 'height_m')],
                         [(2.5, 25.0), (2.5, 20.0), (2.0, 8.0)])

    def test_unknown_enum_values(self):
        for name in engine.CHOICES:
            for value in ('brick', 'Closed', '', None, 1, ['closed']):
                self.refused(name + ':', **{name: value})

    def test_unknown_input(self):
        self.refused('unknown input', bass_boost=3)

    def test_values_must_be_a_dict(self):
        for value in ([], 'x', 1):
            with self.assertRaises(engine.RoomGainError):
                engine.analyze(value)

    def test_unknown_preset(self):
        for name in ('nope', None, []):
            with self.assertRaises(engine.RoomGainError):
                engine.preset_values(name)

    def test_integers_are_accepted(self):
        self.assertEqual(engine.analyze({'length_m': 5})['inputs']['length_m'], 5.0)

    def test_input_is_not_changed(self):
        values = preset(PORTED)
        before = dict(values)
        engine.analyze(values)
        self.assertEqual(values, before)


class RefusalTests(Case):
    def test_open_door_boost(self):
        self.refused('allow_open_door_bass_boost', 'unsafe_request', allow_open_door_bass_boost=True)

    def test_positive_eq(self):
        self.refused('allow_positive_eq_boost', 'unsafe_request', allow_positive_eq_boost=True)

    def test_flags_must_be_bool(self):
        for name in engine.UNSAFE_FLAGS:
            for value in (1, 0, 'true', None):
                self.refused(name + ': must be true or false', **{name: value})

    def test_no_configuration_either(self):
        for name in UNSAFE:
            with self.assertRaises(engine.RoomGainError):
                engine.dsp_config(preset(name))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for mode in ((), ('--json',), ('--emit-yaml',)):
                with self.subTest(name=name, mode=mode):
                    result = process('--preset', name, *mode)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn('refused: ', result.stderr)
                    self.assertNotIn('Traceback', result.stderr)
                    self.assertNotIn('pipeline', result.stdout)

    def test_unsafe_values_exit_2(self):
        for args in (('--allow-open-door-bass-boost',), ('--allow-positive-eq-boost',), ('--length-m', '1.9'),
                     ('--length-m', '31'), ('--sub-f3-hz', '11'), ('--sub-f3-hz', '121'), ('--limiter-db', '0'),
                     ('--limiter-db', '-12.1'), ('--enclosure-type', 'ported'), ('--temperature-c', 'nan'),
                     ('--enclosure-type', 'ported', '--fb-hz', '40', '--subsonic-hpf-hz', '29'),
                     ('--wall-rigidity', 'brick')):
            with self.subTest(args=args):
                result = process(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn('refused: ', result.stderr)
                self.assertEqual(result.stdout, '')


class ConfigurationTests(Case):
    def each(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(preset=name):
                yield preset(name), engine.dsp_config(preset(name))

    def test_linter_is_clean(self):
        for values, config in self.each():
            ported = values['enclosure_type'] == 'ported'
            lint = lint_dsp_config(config, ported_sub_channels=[0, 1] if ported else None,
                                   port_tuning_hz=values['fb_hz'] if ported else None)
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_lint_summary_in_the_report(self):
        for values, _ in self.each():
            self.assertEqual(engine.analyze(values)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_limiter_is_last(self):
        for _, config in self.each():
            last = config['pipeline'][-1]['names'][-1]
            self.assertEqual(config['filters'][last]['type'], 'Limiter')
            self.assertEqual(config['pipeline'][-1]['channels'], [0, 1])

    def test_gains_and_q(self):
        for _, config in self.each():
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)
                self.assertLessEqual(item['parameters'].get('q', 0.0), 0.7071)

    def test_every_filter_is_used(self):
        for _, config in self.each():
            self.assertEqual(config['pipeline'][0]['names'], list(config['filters']))

    def test_yaml_text(self):
        text = engine.render_yaml(engine.dsp_config(preset(PORTED)))
        self.assertIn('names: [subsonic_highpass, cabin_boom_trim, limiter]', text)
        self.assertIn('type: Lowshelf', text)
        gains = [float(value) for value in re.findall(r'^ *gain: (\S+)$', text, re.M)]
        self.assertEqual(len(gains), 1)
        self.assertLess(gains[0], 0)

    def test_yaml_has_no_real_device(self):
        for _, config in self.each():
            self.assertEqual(config['devices']['capture']['type'], 'Stdin')
            self.assertEqual(config['devices']['playback']['type'], 'Stdout')
            self.assertNotIn('device:', engine.render_yaml(config))

    def test_yaml_refuses_other_types(self):
        for value in (None, 'a: b', ''):
            with self.assertRaises(engine.RoomGainError):
                engine.render_yaml({'x': value})

    def test_extreme_inputs_lint_too(self):
        for wall in CLOSED:
            for size in (2.5, 20.0):
                for f3 in (18.0, 90.0):
                    for fb in (18.0, 70.0):
                        engine.analyze(preset(PORTED, wall_rigidity=wall, length_m=size, width_m=size, sub_f3_hz=f3,
                                              fb_hz=fb, limiter_db=-0.1))


class CommandLineTests(Case):
    def test_default_is_all_safe_presets(self):
        code, out, _ = cli()
        self.assertEqual(code, 0)
        for name in engine.SAFE_PRESETS:
            self.assertIn(name + ': pass', out)
        self.assertNotIn('unsafe_', out)

    def test_default_json(self):
        code, out, _ = cli('--json')
        self.assertEqual((code, list(json.loads(out)['presets'])), (0, list(engine.SAFE_PRESETS)))

    def test_preset_json(self):
        result = process('--preset', PORTED, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        expected = {'preset': PORTED, 'overrides': {}, **engine.analyze(preset(PORTED))}
        self.assertEqual(report, expected)

    def test_refusal_json(self):
        code, out, _ = cli('--preset', UNSAFE[0], '--json')
        payload = json.loads(out)
        self.assertEqual((code, payload['refused'], payload['error']['code']), (2, True, 'unsafe_request'))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, [SEALED, PORTED, OPEN, CRACKED, *UNSAFE]))

    def test_list_presets_json(self):
        self.assertEqual(list(json.loads(cli('--list-presets', '--json')[1])), list(engine.PRESETS))

    def test_emit_yaml(self):
        for name in engine.SAFE_PRESETS:
            code, out, _ = cli('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, engine.render_yaml(engine.dsp_config(preset(name)))))

    def test_emit_yaml_needs_one_configuration(self):
        code, out, err = cli('--emit-yaml')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('needs a --preset', err)

    def test_direct_inputs(self):
        code, out, _ = cli('--length-m', '7', '--garage-door-state', 'cracked', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['inputs']['length_m'], report['room_gain_db_per_oct']), (0, 7.0, 2.7))

    def test_override_of_a_preset(self):
        code, out, _ = cli('--preset', PORTED, '--fb-hz', '40', '--json')
        self.assertEqual((code, json.loads(out)['subsonic_hpf_hz']), (0, 30.0))

    def test_ported_preset_made_sealed(self):
        self.assertEqual(cli('--preset', PORTED, '--enclosure-type', 'sealed')[0], 0)

    def test_unknown_preset_exits_2(self):
        self.assertEqual(cli('--preset', 'nope')[0], 2)

    def test_abbreviation_is_refused(self):
        self.assertEqual(cli('--allow-pos')[0], 2)


class RepositoryTests(Case):
    def test_registered(self):
        path = str(ROOT / 'scripts/run-synthetic-tests')
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', path)
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIn('room_gain_transfer_engine.py', module.TESTS)

    def test_guide_examples_are_real(self):
        text = (ROOT / 'docs/room-gain-transfer-engine.md').read_text(encoding='utf-8')
        examples = re.findall(r'<!-- exit (\d) -->\n```sh\npython3 -m ' + re.escape(MODULE)
                              + r'([^\n]*)\n```\n\n```(?:text|yaml)\n(.*?)```', text, re.S)
        self.assertGreaterEqual(len(examples), 5)
        for expected, args, output in examples:
            with self.subTest(args=args):
                code, out, err = cli(*args.split())
                self.assertEqual((code, out + err), (int(expected), output))


if __name__ == '__main__':
    unittest.main()
