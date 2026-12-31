"""Tests of garage_audio.doppler_imd_excursion_engine."""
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

from garage_audio import doppler_imd_excursion_engine as engine  # noqa: E402
from garage_audio.driver_excursion_advisor import excursion_for_spl  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml  # noqa: E402

MODULE = 'garage_audio.doppler_imd_excursion_engine'
DOC = ROOT / 'docs' / 'doppler-imd-excursion-engine.md'
OVER = 'bookshelf_5_25_full_range_95db_overexcursion'
CLEAN = 'bookshelf_5_25_with_90hz_lr4_sub_relief_clean'
STUDIO = 'studio_6_5_moderate_doppler_imd_warn'
PA = 'pa_10in_high_eff_80hz_lr4_headroom'
SAFE = (OVER, CLEAN, STUDIO, PA)
UNSAFE = ('unsafe_allow_overexcursion', 'unsafe_vocal_below_bass')
BASE = {'cone_diameter_in': 6.5, 'xmax_mm': 6.0, 'target_spl_db_1m': 85.0}


def run(**changes):
    return engine.analyze({**BASE, **changes})


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class ExcursionTests(unittest.TestCase):
    def test_piston_area(self):
        self.assertAlmostEqual(engine.piston_area_m2(6.5), math.pi / 4 * (0.82 * 6.5 * 0.0254) ** 2, places=15)

    def test_area_grows_with_the_square_of_the_diameter(self):
        self.assertAlmostEqual(engine.piston_area_m2(10) / engine.piston_area_m2(5), 4)

    def test_hand_calculated_value(self):
        # 94 dB is 1.00237 Pa; sqrt(2) * p / (1.204 * 2 pi * 50^2 * 0.02)
        self.assertAlmostEqual(engine.peak_excursion_m(94, 50, 0.02) * 1000, 3.7478, places=3)

    def test_general_and_half_space_formulas_agree(self):
        p_rms = 20e-6 * 10 ** (90 / 20)
        expected = math.sqrt(2) * p_rms / (1.204 * 2 * math.pi * 45 ** 2 * 0.0144)
        self.assertAlmostEqual(engine.peak_excursion_m(90, 45, 0.0144), expected, places=12)

    def test_half_the_frequency_needs_four_times_the_excursion(self):
        for freq in (40, 80, 200):
            ratio = engine.peak_excursion_m(90, freq / 2, 0.02) / engine.peak_excursion_m(90, freq, 0.02)
            self.assertAlmostEqual(ratio, 4)

    def test_quadruple_in_the_report(self):
        ratio = (run(bass_freq_hz=40)['before_hpf']['x_peak_mm'] / run(bass_freq_hz=80)['before_hpf']['x_peak_mm'])
        self.assertAlmostEqual(ratio, 4, places=4)

    def test_free_field_needs_twice(self):
        ratio = run(radiation='free_field')['x_peak_after_hpf_mm'] / run()['x_peak_after_hpf_mm']
        self.assertAlmostEqual(ratio, 2, places=5)

    def test_half_space_is_the_default(self):
        self.assertEqual(run(), run(radiation='half_space'))

    def test_twenty_db_need_ten_times(self):
        self.assertAlmostEqual(engine.peak_excursion_m(100, 45, 0.02) / engine.peak_excursion_m(80, 45, 0.02), 10)

    def test_larger_cone_moves_less(self):
        self.assertAlmostEqual(engine.peak_excursion_m(90, 45, 0.01) / engine.peak_excursion_m(90, 45, 0.02), 2)

    def test_denser_air_needs_less(self):
        self.assertLess(run(air_density_kg_m3=1.3)['x_peak_after_hpf_mm'], run()['x_peak_after_hpf_mm'])

    def test_agrees_with_the_driver_excursion_advisor(self):
        for radiation in engine.SOLID_ANGLE:
            self.assertAlmostEqual(engine.peak_excursion_m(95, 45, 0.02, radiation) * 1000,
                                   excursion_for_spl(95, 45, 200, radiation), places=9)

    def test_utilization(self):
        report = run()
        self.assertAlmostEqual(report['utilization_pct'], report['x_peak_after_hpf_mm'] / 6 * 100, places=3)


class HighpassTests(unittest.TestCase):
    def test_none_is_unity(self):
        self.assertEqual(engine.highpass_magnitude(45, None), 1.0)

    def test_formulas(self):
        self.assertAlmostEqual(engine.highpass_magnitude(45, 90, 'LR2'), 0.25 / 1.25)
        self.assertAlmostEqual(engine.highpass_magnitude(45, 90, 'LR4'), 0.0625 / 1.0625)
        self.assertAlmostEqual(engine.highpass_magnitude(45, 90, 'BW4'), 0.0625 / math.sqrt(1 + 0.5 ** 8))

    def test_level_at_the_corner(self):
        for slope, expected in (('LR2', 0.5), ('LR4', 0.5), ('BW4', math.sqrt(0.5))):
            self.assertAlmostEqual(engine.highpass_magnitude(80, 80, slope), expected)

    def test_passes_the_midrange(self):
        for slope in engine.SLOPES:
            self.assertGreater(engine.highpass_magnitude(1500, 90, slope), 0.99)

    def test_unknown_slope(self):
        with self.assertRaises(engine.DopplerImdError):
            engine.highpass_magnitude(45, 90, 'LR8')

    def test_emitted_filter_has_the_calculated_magnitude(self):
        for slope in engine.SLOPES:
            config = engine.build_camilladsp_config(highpass_hz=90.0, highpass_slope=slope)
            answer = analyze_chain_response(config, frequencies_hz=[45.0, 90.0])
            levels = answer['channels'][0]['magnitude_db']
            for freq, level in zip((45.0, 90.0), levels):
                self.assertAlmostEqual(level, 20 * math.log10(engine.highpass_magnitude(freq, 90, slope)), delta=0.05)

    def test_90hz_lr4_relieves_a_45hz_tone(self):
        report = run(highpass_hz=90)
        self.assertAlmostEqual(report['before_hpf']['x_peak_mm'] / report['after_hpf']['x_peak_mm'], 17, places=3)
        self.assertAlmostEqual(report['before_hpf']['doppler_imd_pct'] / report['after_hpf']['doppler_imd_pct'], 17,
                               places=3)
        self.assertAlmostEqual(report['imd_reduction_db'], 20 * math.log10(17), places=5)

    def test_before_is_the_full_range_result(self):
        self.assertEqual(run(highpass_hz=90)['before_hpf'], run()['after_hpf'])

    def test_steeper_relieves_more(self):
        found = {slope: run(highpass_hz=90, highpass_slope=slope)['imd_reduction_db'] for slope in engine.SLOPES}
        self.assertGreater(found['LR4'], found['BW4'])
        self.assertGreater(found['BW4'], found['LR2'])

    def test_lr4_excursion_is_highest_at_the_corner(self):
        # As documented: below the corner an LR4 falls faster than the excursion rises.
        found = {freq: run(highpass_hz=90, bass_freq_hz=freq)['x_peak_after_hpf_mm']
                 for freq in (30, 45, 80, 90, 100, 150)}
        self.assertEqual(max(found, key=found.get), 90)


class DopplerTests(unittest.TestCase):
    def test_formula(self):
        self.assertAlmostEqual(engine.modulation_index(1500, 0.002), 2 * math.pi * 1500 * 0.002 / 343)

    def test_percent_and_db(self):
        percent, level = engine.doppler_imd(0.1)
        self.assertAlmostEqual(percent, 10 / math.sqrt(2))
        self.assertAlmostEqual(level, 20 * math.log10(0.1 / math.sqrt(2)))

    def test_no_modulation(self):
        self.assertEqual(engine.doppler_imd(0.0), (0.0, None))

    def test_proportional_to_the_vocal_frequency(self):
        ratio = run(vocal_freq_hz=3000)['doppler_imd_pct'] / run(vocal_freq_hz=1000)['doppler_imd_pct']
        self.assertAlmostEqual(ratio, 3, places=5)

    def test_proportional_to_the_excursion(self):
        one, two = run(), run(target_spl_db_1m=95)
        self.assertAlmostEqual(two['doppler_imd_pct'] / one['doppler_imd_pct'],
                               two['x_peak_after_hpf_mm'] / one['x_peak_after_hpf_mm'], places=4)

    def test_faster_sound_modulates_less(self):
        ratio = run(speed_of_sound_m_s=330)['doppler_imd_pct'] / run(speed_of_sound_m_s=363)['doppler_imd_pct']
        self.assertAlmostEqual(ratio, 1.1, places=5)

    def test_reduction_is_the_difference_of_the_levels(self):
        report = run(highpass_hz=100, highpass_slope='BW4')
        self.assertAlmostEqual(report['imd_reduction_db'],
                               report['before_hpf']['doppler_imd_db'] - report['after_hpf']['doppler_imd_db'], places=5)
        self.assertEqual(report['imd_reduction_basis']['kind'], 'configured_highpass')

    def test_full_range_uses_a_labelled_reference(self):
        report = run()
        basis = report['imd_reduction_basis']
        self.assertEqual((basis['kind'], basis['highpass_hz'], basis['highpass_slope']),
                         ('reference_highpass_not_applied', 90.0, 'LR4'))
        relieved = run(highpass_hz=90)
        self.assertEqual(report['imd_reduction_db'], relieved['imd_reduction_db'])
        self.assertEqual(basis['doppler_imd_pct'], relieved['doppler_imd_pct'])
        self.assertIn('reference, not applied', engine.format_report(report))


class TrimAndFlagTests(unittest.TestCase):
    def test_trim_formula(self):
        self.assertAlmostEqual(engine.cut_trim_db(12, 6), -6.0206, places=4)

    def test_no_trim_within_xmax(self):
        self.assertEqual(engine.cut_trim_db(3, 6), 0.0)
        self.assertEqual(engine.cut_trim_db(6, 6), 0.0)

    def test_trim_is_never_positive_and_reaches_xmax(self):
        for level in range(40, 126, 5):
            for highpass in (None, 40, 90):
                report = run(target_spl_db_1m=level, highpass_hz=highpass)
                self.assertLessEqual(report['recommended_trim_db'], 0)
                self.assertLessEqual(report['applied_trim_db'], report['recommended_trim_db'])
                self.assertLess(report['recommended_trim_db'] - report['applied_trim_db'], 0.0101)
                self.assertLessEqual(report['after_trim']['x_peak_mm'], 6.0)

    def test_trim_is_in_the_configuration(self):
        report = engine.analyze(OVER)
        gain = parse_emitted_yaml(report['yaml'])['filters']['excursion_trim']['parameters']['gain']
        self.assertEqual(gain, report['applied_trim_db'])
        self.assertLess(gain, 0)

    def test_flags_and_trim_agree(self):
        for level in range(40, 126, 5):
            for highpass in (None, 90):
                report = run(target_spl_db_1m=level, highpass_hz=highpass)
                flags = report['flags']
                over, audible = report['utilization_pct'] > 100, report['doppler_imd_pct'] >= 1
                self.assertEqual(engine.WOOFER_XMAX_OVEREXCURSION in flags, over)
                self.assertEqual(engine.EXCURSION_CUT_TRIM_APPLIED in flags, report['recommended_trim_db'] < 0)
                self.assertEqual(engine.AUDIBLE_DOPPLER_IMD_WARN in flags, audible)
                self.assertEqual(engine.SUB_RELIEF_HPF_ACTIVE in flags, highpass is not None)
                self.assertEqual(engine.WOOFER_MIDRANGE_CLEAN in flags, not over and not audible)
                self.assertEqual(report['verdict'], 'warn' if over or audible else 'pass')


class PresetTests(unittest.TestCase):
    def test_overexcursion(self):
        report = engine.analyze(OVER)
        self.assertEqual(report['flags'], [engine.WOOFER_XMAX_OVEREXCURSION, engine.AUDIBLE_DOPPLER_IMD_WARN,
                                           engine.EXCURSION_CUT_TRIM_APPLIED])
        self.assertAlmostEqual(report['x_peak_after_hpf_mm'], 11.06, delta=0.01)

    def test_clean(self):
        report = engine.analyze(CLEAN)
        self.assertEqual(report['flags'], [engine.SUB_RELIEF_HPF_ACTIVE, engine.WOOFER_MIDRANGE_CLEAN])
        self.assertGreater(report['before_hpf']['utilization_pct'], 100)

    def test_studio(self):
        report = engine.analyze(STUDIO)
        self.assertEqual(report['flags'], [engine.AUDIBLE_DOPPLER_IMD_WARN])
        self.assertLess(report['utilization_pct'], 100)

    def test_pa(self):
        report = engine.analyze(PA)
        self.assertEqual(report['flags'], [engine.SUB_RELIEF_HPF_ACTIVE, engine.WOOFER_MIDRANGE_CLEAN])
        self.assertLess(report['utilization_pct'], 50)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(engine.UnsafeRequestError):
                engine.analyze(name)

    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)
        self.assertEqual([item['name'] for item in engine.list_presets() if item['refused']], list(UNSAFE))

    def test_request_is_a_copy(self):
        engine.preset_request(CLEAN)['xmax_mm'] = 1
        self.assertEqual(engine.preset_request(CLEAN)['xmax_mm'], 5.0)

    def test_unknown(self):
        with self.assertRaises(engine.DopplerImdError) as caught:
            engine.analyze('nothing')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class RefusalTests(unittest.TestCase):
    def refused(self, field, *values, unsafe=True):
        for value in values:
            with self.subTest(field=field, value=value):
                with self.assertRaises(engine.DopplerImdError) as caught:
                    run(**{field: value})
                self.assertTrue(caught.exception.message.startswith(field + ':'))
                self.assertEqual(isinstance(caught.exception, engine.UnsafeRequestError), unsafe)

    def accepted(self, field, *values, **other):
        for value in values:
            with self.subTest(field=field, value=value):
                self.assertTrue(run(**{field: value}, **other)['ok'])

    def test_overexcursion(self):
        self.refused('allow_woofer_overexcursion', True)
        self.refused('allow_woofer_overexcursion', 1, 'no', None, unsafe=False)
        self.accepted('allow_woofer_overexcursion', False)

    def test_cone(self):
        self.refused('cone_diameter_in', 0, -1, 24.01)
        self.accepted('cone_diameter_in', 1, 24.0)

    def test_xmax(self):
        self.refused('xmax_mm', 0, -1, 50.01)
        self.accepted('xmax_mm', 0.1, 50.0)

    def test_spl(self):
        self.refused('target_spl_db_1m', 39.99, 125.01)
        self.accepted('target_spl_db_1m', 40.0, 125.0)

    def test_bass(self):
        self.refused('bass_freq_hz', 14.99, 300.01, 0, -45)
        self.accepted('bass_freq_hz', 15.0, 300.0)

    def test_vocal(self):
        self.refused('vocal_freq_hz', 45.0, 44.0, 20000.1)
        self.accepted('vocal_freq_hz', 45.1, 20000.0)

    def test_highpass(self):
        self.refused('highpass_hz', 17.99, 500.01, 0, -90)
        self.accepted('highpass_hz', None, 18.0, 500.0)

    def test_limiter(self):
        self.refused('limiter_db', -12.01, -0.09, 0, 3)
        self.accepted('limiter_db', -12.0, -0.1)

    def test_air(self):
        self.refused('speed_of_sound_m_s', 0, 299, 401)
        self.refused('air_density_kg_m3', 0, 0.79, 1.61)

    def test_choices(self):
        self.refused('highpass_slope', 'LR8', 'lr4', '', None, 4, [], unsafe=False)
        self.refused('radiation', 'corner', None, 2, {}, unsafe=False)

    def test_slope_is_checked_without_a_highpass(self):
        self.refused('highpass_slope', 'LR3', unsafe=False)

    def test_no_numbers(self):
        for field in engine.NUMBERS:
            self.refused(field, math.nan, math.inf, -math.inf, True, False, '45', [], 10 ** 400, unsafe=False)

    def test_none_is_only_for_the_highpass(self):
        for field in set(engine.NUMBERS) - {'highpass_hz'}:
            self.refused(field, None, unsafe=False)

    def test_every_numeric_field_is_checked(self):
        self.assertEqual(set(engine.FIELDS) - set(engine.NUMBERS),
                         {'radiation', 'highpass_slope', 'allow_woofer_overexcursion'})

    def test_unknown_missing_and_no_object(self):
        for value in ({**BASE, 'boost_db': 3}, {'xmax_mm': 5}, {}, None, [], 5):
            with self.assertRaises(engine.DopplerImdError):
                engine.analyze(value)

    def test_absurdly_small_cones(self):
        for size in (1e-200, 1e-160, 1e-9):
            with self.assertRaises(engine.UnsafeRequestError):
                run(cone_diameter_in=size)


class ConfigurationTests(unittest.TestCase):
    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            for mode in (None, 'stereo'):
                lint = lint_dsp_config(parse_emitted_yaml(engine.emit_camilladsp_yaml(name)), speaker_mode=mode)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)

    def test_every_slope_lints_clean(self):
        for slope, (kind, order) in engine.SLOPES.items():
            for corner in (18, 90, 500):
                report = run(highpass_hz=corner, highpass_slope=slope)
                self.assertEqual((report['lint']['violations'], report['lint']['warnings']), ([], []))
                item = parse_emitted_yaml(report['yaml'])['filters']['sub_relief_highpass']
                self.assertEqual(item, {'type': 'BiquadCombo',
                                        'parameters': {'type': kind, 'freq': corner, 'order': order}})

    def test_order_of_the_pipeline(self):
        config = parse_emitted_yaml(engine.emit_camilladsp_yaml(CLEAN))
        self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
        for step in config['pipeline']:
            self.assertEqual(step['names'], ['sub_relief_highpass', 'excursion_trim', 'limiter'])

    def test_full_range_has_no_highpass(self):
        text = engine.emit_camilladsp_yaml(OVER)
        self.assertEqual(list(parse_emitted_yaml(text)['filters']), ['excursion_trim', 'limiter'])
        self.assertNotIn('subwoofer', text)

    def test_limiter_level(self):
        config = parse_emitted_yaml(run(limiter_db=-3)['yaml'])
        self.assertEqual(config['filters']['limiter']['parameters'], {'clip_limit': -3.0, 'soft_clip': False})

    def test_volume_limit(self):
        self.assertEqual(engine.build_camilladsp_config()['devices']['volume_limit'], 0.0)

    def test_builder_refuses_unsafe_values(self):
        for values in ({'trim_db': 0.1}, {'trim_db': math.nan}, {'trim_db': -151}, {'limiter_db': 0.0},
                       {'limiter_db': -12.1}, {'highpass_hz': 10}, {'highpass_hz': 90, 'highpass_slope': 'X'}):
            with self.assertRaises(engine.DopplerImdError, msg=values):
                engine.build_camilladsp_config(**values)

    def test_audit_refuses_a_boost(self):
        text = engine.emit_camilladsp_yaml(CLEAN).replace('"gain": 0.0', '"gain": 6.0')
        with self.assertRaises(engine.DopplerImdError) as caught:
            engine.audit_yaml(text)
        self.assertEqual(caught.exception.code, 'lint_failed')


class CommandLineTests(unittest.TestCase):
    def test_json(self):
        code, out, err = cli('--preset', CLEAN, '--json')
        self.assertEqual((code, err), (0, ''))
        report = json.loads(out)
        self.assertEqual(report, engine.analyze(CLEAN))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(engine.PRESETS)))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], engine.list_presets())

    def test_emit_yaml(self):
        code, out, _ = cli('--preset', CLEAN, '--emit-yaml')
        self.assertEqual((code, out), (0, engine.emit_camilladsp_yaml(CLEAN)))

    def test_deterministic(self):
        self.assertEqual(cli('--preset', PA, '--json'), cli('--preset', PA, '--json'))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('error: '))
            code, out, err = run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (2, ''))

    def test_refusal_as_json(self):
        code, out, err = run_main('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, json.loads(out)['error']['code']), (2, 'unsafe_request'))
        self.assertIn('allow_woofer_overexcursion', err)

    def test_unknown_preset(self):
        code, _, err = cli('--preset', 'nothing')
        self.assertEqual(code, 2)
        self.assertIn('preset', err)

    def test_direct_input(self):
        code, out, _ = run_main('--cone-diameter-in', '6.5', '--xmax-mm', '6', '--target-spl-db-1m', '85', '--json')
        self.assertEqual((code, json.loads(out)), (0, run()))

    def test_changed_preset(self):
        code, out, _ = run_main('--preset', CLEAN, '--highpass-hz', '100', '--highpass-slope', 'BW4', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['name']), (0, 'custom'))
        self.assertEqual((report['inputs']['highpass_hz'], report['inputs']['highpass_slope']), (100.0, 'BW4'))

    def test_unsafe_flags(self):
        for args in (('--allow-woofer-overexcursion',), ('--limiter-db', '0'), ('--highpass-hz', '10'),
                     ('--cone-diameter-in', 'nan'), ('--xmax-mm', 'inf'), ('--target-spl-db-1m', '126'),
                     ('--bass-freq-hz', '10'), ('--vocal-freq-hz', '40'), ('--highpass-slope', 'LR8'),
                     ('--radiation', 'corner')):
            code, out, err = run_main('--preset', CLEAN, *args)
            self.assertEqual((code, out), (2, ''), args)
            self.assertTrue(err)

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--xmax-mm', '5'), ('--boost',), ('--xmax-mm', 'many'),
                     ('--list-presets', '--emit-yaml'), ('--list-presets', '--xmax-mm', '5'),
                     ('--preset', CLEAN, '--json', '--emit-yaml')):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('doppler_imd_excursion_engine.py', tests)
        self.assertEqual(tests.count('doppler_imd_excursion_engine.py'), 1)

    def test_imports(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_guide(self):
        text = DOC.read_text(encoding='utf-8')
        self.assertNotIn('discussions', text.lower())
        for name in engine.PRESETS:
            self.assertIn(name, text)

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
