"""Workshop tool masking engine: physics, policy, refusals, CamillaDSP output and command line. Synthetic, stdlib."""
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

from garage_audio import workshop_tool_masking_engine as engine
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.subwoofer_excursion_protection_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'garage_audio.workshop_tool_masking_engine'
PAGE = ROOT / 'docs/workshop-tool-masking-engine.md'
QUIET, DUST = 'quiet_bench_podcast_72db', 'dust_collector_speech_clarity_cut_only'
VAC, SAW = 'shop_vac_auto_duck_no_earplugs', 'table_saw_pause_nrr28_muffs'
BOOST, LONG = 'unsafe_boost_over_table_saw', 'unsafe_session_300min_exceeds_4hr_cap'
SAFE, UNSAFE = (QUIET, DUST, VAC, SAW), (BOOST, LONG)
LEVELS = {'quiet_bench': 48, 'box_fan_dust_collector': 68, 'orbital_sander': 82, 'shop_vac': 86,
          'air_compressor': 90, 'impact_wrench': 94, 'table_saw': 99, 'angle_grinder': 102}
NO_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '70', [70], 10 ** 400)


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def refused(self, name, *values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                with self.assertRaises(engine.WorkshopToolMaskingError) as caught:
                    engine.analyze(**{name: value})
                self.assertTrue(str(caught.exception).startswith(name), caught.exception)
                self.assertNotIn('\n', str(caught.exception))


class Library(Case):
    def test_overall_levels(self):
        self.assertEqual({name: item['overall_dba'] for name, item in engine.TOOL_PROFILES.items()}, LEVELS)

    def test_bands(self):
        self.assertEqual(engine.BANDS_HZ, (125, 250, 500, 1000, 2000, 4000, 8000))

    def test_every_shape_has_seven_bands(self):
        for name, item in engine.TOOL_PROFILES.items():
            self.assertEqual(len(item['shape_db']), 7, name)

    def test_a_weighted_sum_is_the_overall_level(self):
        for name, level in LEVELS.items():
            self.assertAlmostEqual(engine.a_weighted_sum_dba(engine.tool_band_levels(name)), level, 9)

    def test_override_scales_all_bands_alike(self):
        normal, louder = engine.tool_band_levels('shop_vac'), engine.tool_band_levels('shop_vac', 91.0)
        for low, high in zip(normal, louder):
            self.assertAlmostEqual(high - low, 5.0)

    def test_override_sum(self):
        self.assertAlmostEqual(engine.a_weighted_sum_dba(engine.tool_band_levels('table_saw', 70)), 70.0)

    def test_fan_is_darker_than_grinder(self):
        fan, grinder = engine.tool_band_levels('box_fan_dust_collector'), engine.tool_band_levels('angle_grinder')
        self.assertGreater(fan[0], fan[-1])
        self.assertLess(grinder[0], grinder[-1])

    def test_speech_spectrum_sum(self):
        self.assertAlmostEqual(engine.a_weighted_sum_dba(engine.speech_band_levels(70)), 70, delta=0.3)

    def test_unknown_tool_in_library_call(self):
        with self.assertRaises(engine.WorkshopToolMaskingError):
            engine.tool_band_levels('chainsaw')

    def test_wrong_number_of_bands(self):
        with self.assertRaises(engine.WorkshopToolMaskingError):
            engine.a_weighted_sum_dba([1, 2])
        with self.assertRaises(engine.WorkshopToolMaskingError):
            engine.speech_intelligibility_index([1], [1])


class Exposure(Case):
    def test_equal_levels_add_3_db(self):
        self.assertAlmostEqual(engine.combine_spl_dba(80, 80), 83.0103, 4)

    def test_10_db_apart(self):
        self.assertAlmostEqual(engine.combine_spl_dba(90, 80), 90.4139, 4)

    def test_sum_is_symmetric_and_above_the_loudest(self):
        self.assertAlmostEqual(engine.combine_spl_dba(70, 91), engine.combine_spl_dba(91, 70))
        self.assertGreater(engine.combine_spl_dba(70, 91), 91)

    def test_report_uses_the_sum(self):
        report = engine.analyze(tool='shop_vac', music_spl_dba=86)
        self.assertAlmostEqual(report['combined_spl_dba'], 89.0103, 4)

    def test_osha_derating(self):
        for nrr, expected in ((0, 0), (5, 0), (7, 0), (8, 0.5), (28, 10.5), (33, 13), (40, 16.5)):
            self.assertAlmostEqual(engine.effective_nrr_db(nrr), expected)

    def test_ear_level_is_combined_minus_derated_nrr(self):
        report = engine.analyze_preset(SAW)
        self.assertAlmostEqual(report['ear_spl_dba'], report['combined_spl_dba'] - 10.5)

    def test_niosh_85(self):
        self.assertAlmostEqual(engine.niosh_safe_duration_min(85), 480)

    def test_niosh_88(self):
        self.assertAlmostEqual(engine.niosh_safe_duration_min(88), 240)

    def test_niosh_91(self):
        self.assertAlmostEqual(engine.niosh_safe_duration_min(91), 120)

    def test_niosh_100(self):
        self.assertAlmostEqual(engine.niosh_safe_duration_min(100), 15)

    def test_niosh_below_the_rel_is_longer(self):
        self.assertAlmostEqual(engine.niosh_safe_duration_min(82), 960)

    def test_dose(self):
        report = engine.analyze(tool='table_saw', session_duration_min=10)
        self.assertAlmostEqual(report['niosh_dose_pct'], 1000 / report['niosh_safe_duration_min'])

    def test_exceeded_just_above_the_safe_duration_only(self):
        safe = engine.analyze(tool='table_saw')['niosh_safe_duration_min']
        below = engine.analyze(tool='table_saw', session_duration_min=safe * 0.999)
        at = engine.analyze(tool='table_saw', session_duration_min=safe)
        above = engine.analyze(tool='table_saw', session_duration_min=safe * 1.001)
        self.assertNotIn('NIOSH_EXPOSURE_EXCEEDED', below['flags'] + at['flags'])
        self.assertIn('NIOSH_EXPOSURE_EXCEEDED', above['flags'])

    def test_protection_can_clear_the_exposure(self):
        values = {'tool': 'air_compressor', 'session_duration_min': 240}
        self.assertIn('NIOSH_EXPOSURE_EXCEEDED', engine.analyze(**values)['flags'])
        flags = engine.analyze(hearing_protection_nrr=33, **values)['flags']
        self.assertNotIn('NIOSH_EXPOSURE_EXCEEDED', flags)
        self.assertNotIn('HEARING_PROTECTION_REQUIRED', flags)

    def test_loud_music_at_a_quiet_bench_needs_protection_too(self):
        flags = engine.analyze(music_spl_dba=100)['flags']
        self.assertIn('HEARING_PROTECTION_REQUIRED', flags)
        self.assertIn('NIOSH_EXPOSURE_EXCEEDED', flags)

    def test_extremes_are_finite(self):
        for tool in (0, 130):
            for music in (0.001, 115):
                json.dumps(engine.analyze(tool_spl_dba=tool, music_spl_dba=music, hearing_protection_nrr=40),
                           allow_nan=False)


class Intelligibility(Case):
    def test_weights(self):
        self.assertEqual(engine.SII_WEIGHTS, (0.06, 0.10, 0.18, 0.22, 0.22, 0.15, 0.07))
        self.assertAlmostEqual(sum(engine.SII_WEIGHTS), 1.0)

    def test_audibility_map(self):
        for snr, expected in ((-40, 0), (-15, 0), (-7.5, 0.25), (0, 0.5), (7.5, 0.75), (15, 1), (40, 1)):
            self.assertAlmostEqual(engine.band_audibility(snr), expected)

    def test_known_values(self):
        for snr, expected in ((-20, 0), (0, 0.5), (3, 0.6), (20, 1)):
            self.assertAlmostEqual(engine.speech_intelligibility_index([60 + snr] * 7, [60] * 7), expected)

    def test_one_audible_band_gives_its_weight(self):
        for index, weight in enumerate(engine.SII_WEIGHTS):
            speech = [0.0] * 7
            speech[index] = 100.0
            self.assertAlmostEqual(engine.speech_intelligibility_index(speech, [50.0] * 7), weight)

    def test_monotonic_and_bounded_for_every_tool(self):
        for tool in LEVELS:
            values = [engine.analyze(tool=tool, tool_spl_dba=level)['sii'] for level in range(131)]
            self.assertTrue(all(0 <= value <= 1 for value in values), tool)
            self.assertTrue(all(b <= a for a, b in zip(values, values[1:])), tool)
            self.assertGreater(values[0], values[-1])

    def test_strictly_falling_where_not_clipped(self):
        values = [engine.analyze(tool='box_fan_dust_collector', tool_spl_dba=level)['sii'] for level in range(60, 81)]
        self.assertTrue(all(b < a for a, b in zip(values, values[1:])))

    def test_report_is_the_sum_of_its_bands(self):
        report = engine.analyze_preset(DUST)
        self.assertAlmostEqual(report['sii'], sum(b['weight'] * b['audibility'] for b in report['bands']))
        for band in report['bands']:
            self.assertAlmostEqual(band['snr_db'], band['speech_db'] - band['noise_db'])

    def test_protection_does_not_change_the_sii(self):
        self.assertEqual(engine.analyze(tool='shop_vac')['sii'],
                         engine.analyze(tool='shop_vac', hearing_protection_nrr=30)['sii'])

    def test_severe_flag_follows_the_sii(self):
        seen = set()
        for level in range(131):
            report = engine.analyze(tool='shop_vac', tool_spl_dba=level)
            severe = 'SPEECH_MASKED_SEVERE' in report['flags']
            self.assertEqual(severe, report['sii'] < 0.35)
            seen.add(severe)
        self.assertEqual(seen, {True, False})


class Policy(Case):
    def test_tiers_at_their_edges(self):
        for level, mode, flag in ((64.99, 'speech', 'WORKSHOP_QUIET_NORMAL'),
                                  (65, 'speech', 'CUT_ONLY_SPEECH_CLARITY_ACTIVE'),
                                  (84.99, 'speech', 'CUT_ONLY_SPEECH_CLARITY_ACTIVE'),
                                  (65, 'music', 'MODERATE_NOISE_MUSIC_UNCHANGED'),
                                  (85, 'speech', 'AUTO_DUCK_OR_PAUSE_RECOMMENDED'),
                                  (85, 'music', 'AUTO_DUCK_OR_PAUSE_RECOMMENDED')):
            with self.subTest(level=level, mode=mode):
                self.assertEqual(engine.analyze(tool_spl_dba=level, content_mode=mode)['flags'][0], flag)

    def test_duck_curve(self):
        for level, expected in ((0, 0), (84.9, 0), (85, -12), (90, -15), (95, -18), (130, -18)):
            self.assertAlmostEqual(engine.recommended_duck_db(level), expected)

    def test_duck_is_never_positive_and_falls(self):
        values = [engine.recommended_duck_db(level) for level in range(131)]
        self.assertLessEqual(max(values), 0)
        self.assertEqual(values, sorted(values, reverse=True))

    def test_pause_from_95(self):
        self.assertEqual(engine.analyze(tool_spl_dba=94.9)['action'], 'duck')
        report = engine.analyze(tool_spl_dba=95)
        self.assertEqual((report['action'], report['pause_recommended']), ('pause', True))

    def test_shelf_curve(self):
        for level, expected in ((65, -4), (75, -6.5), (85, -9)):
            self.assertAlmostEqual(engine.clarity_shelf_gain_db(level), expected)

    def test_speech_filter(self):
        shelf = engine.analyze_preset(DUST)['filters']['speech_clarity_lowshelf']['parameters']
        self.assertEqual((shelf['type'], shelf['freq'], shelf['q']), ('Lowshelf', 150.0, 0.7))
        self.assertAlmostEqual(shelf['gain'], -4.75)

    def test_shelf_response_never_boosts(self):
        for q in (0.01, 0.3, 0.7071):
            for freq in range(10, 20000, 50):
                self.assertLessEqual(engine.lowshelf_response_db(freq, -9.0, q), 1e-6)

    def test_shelf_response_ends(self):
        self.assertAlmostEqual(engine.lowshelf_response_db(1, -9.0, 0.7), -9.0, 2)
        self.assertAlmostEqual(engine.lowshelf_response_db(150, -9.0, 0.7), -4.5, 2)
        self.assertAlmostEqual(engine.lowshelf_response_db(8000, -9.0, 0.7), 0.0, 2)

    def test_all_filters_are_cut_only_at_every_level(self):
        for level in range(131):
            for mode in engine.CONTENT_MODES:
                report = engine.analyze(tool_spl_dba=level, content_mode=mode)
                self.assertLessEqual(report['recommended_duck_db'], 0)
                for item in report['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                    self.assertLessEqual(item['parameters'].get('q', 0), 0.7071)

    def test_action_never_raises_the_level(self):
        for tool in LEVELS:
            for mode in engine.CONTENT_MODES:
                report = engine.analyze(tool=tool, content_mode=mode, music_spl_dba=90)
                self.assertLessEqual(report['after_action']['combined_spl_dba'], report['combined_spl_dba'])

    def test_paused_leaves_the_tool_alone(self):
        after = engine.analyze_preset(SAW)['after_action']
        self.assertAlmostEqual(after['combined_spl_dba'], 99.0)
        self.assertIsNone(after['sii'])

    def test_music_in_moderate_noise_is_flat(self):
        report = engine.analyze(tool='orbital_sander', content_mode='music')
        self.assertEqual(list(report['filters']), ['output_limiter'])
        self.assertEqual(report['action'], 'normal')

    def test_filter_guard(self):
        limiter = {'type': 'Limiter', 'parameters': {'clip_limit': -1.0}}
        shelf = {'type': 'Lowshelf', 'freq': 150.0, 'q': 0.7, 'gain': -3.0}
        engine.assert_safe_filters({'l': limiter, 's': {'type': 'Biquad', 'parameters': shelf}})
        for bad in ({'type': 'Gain', 'parameters': {'gain': 0.1}},
                    {'type': 'Biquad', 'parameters': {**shelf, 'gain': 1.0}},
                    {'type': 'Biquad', 'parameters': {**shelf, 'q': 0.8}},
                    {'type': 'Biquad', 'parameters': {**shelf, 'type': 'Peaking'}}, limiter):
            with self.assertRaises(engine.WorkshopToolMaskingError):
                engine.assert_safe_filters({'l': limiter, 'bad': bad})
        with self.assertRaises(engine.WorkshopToolMaskingError):
            engine.assert_safe_filters({})


class Refusals(Case):
    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(engine.WorkshopToolMaskingError, ValueError))

    def test_boost(self):
        self.refused('allow_boost_over_tool', True, 1, 0, 'no', None)

    def test_session(self):
        self.refused('session_duration_min', 0, -1, 240.001, 300, *NO_NUMBERS)

    def test_music(self):
        self.refused('music_spl_dba', 0, -1, 115.001, *NO_NUMBERS)

    def test_tool_level(self):
        self.refused('tool_spl_dba', -0.001, 130.001, *NO_NUMBERS)

    def test_nrr(self):
        self.refused('hearing_protection_nrr', -0.001, 40.001, *NO_NUMBERS)

    def test_shelf_q(self):
        self.refused('shelf_q', 0, -0.5, 1e-300, 0.70711, 1, *NO_NUMBERS)

    def test_limiter(self):
        self.refused('limiter_db', 0, -0.05, -12.001, 3, *NO_NUMBERS)

    def test_tool_name(self):
        self.refused('tool', 'chainsaw', '', None, 3, ['table_saw'])

    def test_content_mode(self):
        self.refused('content_mode', 'karaoke', 'SPEECH', None, True)

    def test_unknown_parameter(self):
        self.refused('volume', 3)

    def test_inclusive_bounds(self):
        for values in ({'session_duration_min': 240}, {'music_spl_dba': 115}, {'tool_spl_dba': 0},
                       {'tool_spl_dba': 130}, {'hearing_protection_nrr': 40}, {'shelf_q': 0.7071},
                       {'limiter_db': -12}, {'limiter_db': -0.1}):
            engine.analyze(**values)

    def test_unknown_preset(self):
        with self.assertRaises(engine.WorkshopToolMaskingError):
            engine.analyze_preset('nope')


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_flags(self):
        loud = ['AUTO_DUCK_OR_PAUSE_RECOMMENDED', 'HEARING_PROTECTION_REQUIRED', 'SPEECH_MASKED_SEVERE']
        for name, flags in ((QUIET, ['WORKSHOP_QUIET_NORMAL']), (DUST, ['CUT_ONLY_SPEECH_CLARITY_ACTIVE']),
                            (VAC, loud), (SAW, loud)):
            self.assertEqual(engine.analyze_preset(name)['flags'], flags, name)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(engine.WorkshopToolMaskingError):
                engine.analyze_preset(name)

    def test_preset_values_are_a_copy(self):
        engine.preset_values(QUIET)['tool'] = 'table_saw'
        self.assertEqual(engine.preset_values(QUIET)['tool'], 'quiet_bench')


class Configuration(Case):
    def clean(self, config):
        lint = lint_dsp_config(config)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name=name):
                self.clean(engine.camilladsp_config(engine.analyze_preset(name)))

    def test_emitted_text_is_the_checked_configuration(self):
        for name in SAFE:
            with self.subTest(name=name):
                report = engine.analyze_preset(name)
                parsed = parse_yaml(engine.emit_yaml(report))
                self.assertEqual(json.dumps(parsed, sort_keys=True),
                                 json.dumps(engine.camilladsp_config(report), sort_keys=True))
                self.clean(parsed)

    def test_every_tool_and_mode_passes_the_linter(self):
        for tool in LEVELS:
            for mode in engine.CONTENT_MODES:
                for q in (0.01, 0.7071):
                    self.clean(engine.camilladsp_config(engine.analyze(tool=tool, content_mode=mode, shelf_q=q)))

    def test_limiter_is_last(self):
        for name in SAFE:
            config = engine.camilladsp_config(engine.analyze_preset(name))
            self.assertEqual(config['pipeline'][-1]['names'][-1], 'output_limiter')

    def test_tampered_report_is_refused(self):
        report = engine.analyze_preset(VAC)
        report['filters']['tool_duck']['parameters']['gain'] = 6.0
        with self.assertRaises(engine.WorkshopToolMaskingError):
            engine.emit_yaml(report)

    def test_pause_is_written_in_the_text(self):
        self.assertIn('# PAUSE playback', engine.emit_yaml(engine.analyze_preset(SAW)))
        self.assertNotIn('PAUSE', engine.emit_yaml(engine.analyze_preset(VAC)))


class CommandLine(Case):
    def rejected(self, *args):
        done = cli(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''), args)
        self.assertIn('error:', done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_default(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('WORKSHOP_QUIET_NORMAL', done.stdout)

    def test_json_for_every_safe_preset(self):
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual(done.returncode, 0, done.stderr)
            report = json.loads(done.stdout)
            self.assertEqual(report['preset'], name)
            self.assertEqual(report['flags'], engine.analyze_preset(name)['flags'])

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[1] for line in done.stdout.splitlines()], list(engine.PRESETS))

    def test_emit_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stdout, engine.emit_yaml(engine.analyze_preset(name)))

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for more in ((), ('--json',), ('--emit-yaml',)):
                self.rejected('--preset', name, *more)

    def test_unsafe_boost(self):
        self.rejected('--allow-boost-over-tool')

    def test_unsafe_session(self):
        for value in ('240.1', '0', 'nan', 'inf'):
            self.rejected('--session-duration-min', value)

    def test_unsafe_levels(self):
        self.rejected('--music-spl-dba', '116')
        self.rejected('--tool-spl-dba', '131')
        self.rejected('--hearing-protection-nrr', '41')

    def test_unsafe_filter_values(self):
        self.rejected('--shelf-q', '0.8')
        self.rejected('--limiter-db', '0')
        self.rejected('--limiter-db', '-12.5')

    def test_unknown_names(self):
        self.rejected('--preset', 'nope')
        self.rejected('--tool', 'chainsaw')
        self.rejected('--content-mode', 'karaoke')

    def test_override(self):
        report = json.loads(cli('--tool', 'shop_vac', '--tool-spl-dba', '91', '--json').stdout)
        self.assertEqual((report['inputs']['tool_spl_dba'], report['recommended_duck_db']), (91.0, -15.6))


class Documentation(Case):
    def test_examples_are_verbatim(self):
        """Every console block is real output; a line of only ``...`` stands for left out lines."""
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ?([^\n]*)\n(.*?)```', PAGE.read_text(), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for module, args, shown in blocks:
            with self.subTest(args=args):
                self.assertEqual(module, MODULE)
                done, at = cli(*args.split()), 0
                output = done.stdout + done.stderr
                for part in re.split(r'^\.\.\.\n', shown, flags=re.M):
                    found = output.find(part, at)
                    self.assertGreaterEqual(found, 0, part)
                    at = found + len(part)


if __name__ == '__main__':
    unittest.main()
