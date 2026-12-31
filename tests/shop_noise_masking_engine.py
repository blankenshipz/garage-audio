"""Tests of the shop-noise masking and NIOSH exposure engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
import io
import itertools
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
from garage_audio import shop_noise_masking_engine as shop
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.shop_noise_masking_engine'
DOC = ROOT / 'docs' / 'shop-noise-masking-engine.md'
SAFE = ('quiet_garage_rock_music', 'box_fan_podcast_speech_clarity', 'shop_vac_sports_commentary_trimmed',
        'air_compressor_ear_protection_warn')
UNSAFE = ('unsafe_positive_vocal_boost', 'unsafe_drown_out_compressor', 'unsafe_exceed_4hr_play_cap')
RUMBLE = ('box_fan_hvac', 'shop_vac_running', 'idling_vehicle_exhaust')
SPEECH = ('podcast_speech', 'sports_commentary')


def request(**more):
    return {'machinery_profile': 'box_fan_hvac', 'program_type': 'podcast_speech', 'desired_playback_spl_dba': 72.0,
            'play_duration_min': 240, **more}


def run(**more):
    return shop.analyze(request(**more))


def by_type(report):
    return {item['type']: item for item in report['filters']}


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = shop.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class AmbientTests(unittest.TestCase):
    def test_every_profile_has_all_octave_bands(self):
        self.assertEqual(shop.OCTAVE_BANDS_HZ, (63, 125, 250, 500, 1000, 2000, 4000, 8000))
        for name in shop.MACHINERY_PROFILES:
            self.assertEqual(tuple(shop.ambient_levels(name)), shop.OCTAVE_BANDS_HZ)

    def test_stated_levels(self):
        self.assertEqual({name: item[0] for name, item in shop.MACHINERY_PROFILES.items()}, {
            'quiet_garage': 38, 'box_fan_hvac': 56, 'shop_vac_running': 79, 'dust_collector_woodshop': 82,
            'air_compressor_cycling': 88, 'idling_vehicle_exhaust': 74})

    def test_a_weighted_sum_agrees_with_the_stated_level(self):
        for name, (stated, _) in shop.MACHINERY_PROFILES.items():
            with self.subTest(name):
                self.assertAlmostEqual(shop.a_weighted_sum_dba(shop.ambient_levels(name)), stated, delta=1.0)

    def test_speech_band_is_part_of_the_whole(self):
        for name in shop.MACHINERY_PROFILES:
            levels = shop.ambient_levels(name)
            self.assertLess(shop.a_weighted_sum_dba(levels, shop.SPEECH_BANDS_HZ), shop.a_weighted_sum_dba(levels))

    def test_speech_band_by_hand(self):
        expected = 10 * math.log10(10 ** 5.08 + 10 ** 5.1 + 10 ** 4.82 + 10 ** 4.3)
        self.assertAlmostEqual(run()['ambient']['ambient_speech_band_dba'], expected, places=4)

    def test_vehicle_rumble_is_strongest_in_the_low_bands(self):
        levels = shop.ambient_levels('idling_vehicle_exhaust')
        self.assertGreater(min(levels[63], levels[125]), max(levels[band] for band in shop.OCTAVE_BANDS_HZ[2:]) + 10)

    def test_a_weighting(self):
        self.assertEqual(shop.A_WEIGHTING_DB[1000], 0)
        self.assertEqual(shop.A_WEIGHTING_DB[63], -26.2)

    def test_unknown_profile(self):
        with self.assertRaises(shop.ShopNoiseError):
            shop.ambient_levels('jet_engine')


class ExposureTests(unittest.TestCase):
    def test_niosh_maximum(self):
        for minutes, limit in ((240, 88), (120, 91), (60, 94), (30, 94), (1, 94), (0.001, 94)):
            self.assertAlmostEqual(shop.niosh_max_combined_dba(minutes), limit, places=9)

    def test_niosh_formula_between_the_points(self):
        self.assertAlmostEqual(shop.niosh_max_combined_dba(180), 85 + 3 * math.log2(480 / 180), places=9)

    def test_halving_the_time_allows_3_db(self):
        for minutes in (240, 200, 150, 125):
            self.assertAlmostEqual(shop.niosh_max_combined_dba(minutes / 2) - shop.niosh_max_combined_dba(minutes), 3)

    def test_the_maximum_is_a_full_dose_or_less(self):
        for minutes in (240, 120, 60, 30, 5):
            self.assertLessEqual(shop.niosh_dose_percent(shop.niosh_max_combined_dba(minutes), minutes), 100.0001)

    def test_dose_reference_points(self):
        for level, minutes in ((85, 480), (88, 240), (91, 120)):
            self.assertAlmostEqual(shop.niosh_dose_percent(level, minutes), 100)

    def test_equal_levels_add_3_db(self):
        self.assertAlmostEqual(shop.energy_sum_db((80, 80)), 80 + 10 * math.log10(2))

    def test_10_db_below_adds_under_half_a_db(self):
        self.assertAlmostEqual(shop.energy_sum_db((88, 78)) - 88, 0.4139, places=4)

    def test_combined_level_of_a_report(self):
        report = run()
        self.assertAlmostEqual(report['exposure']['combined_spl_dba'],
                               10 * math.log10(10 ** 5.6 + 10 ** 7.2), places=4)

    def test_no_cut_when_the_level_is_safe(self):
        exposure = run()['exposure']
        self.assertEqual(exposure['safe_ceiling_cut_db'], 0)
        self.assertEqual(exposure['effective_playback_spl_dba'], 72)

    def test_cut_lands_exactly_on_the_maximum(self):
        for minutes in (240, 180, 120, 60, 10):
            cut = shop.safe_ceiling_cut_db(79, 105, shop.niosh_max_combined_dba(minutes))
            self.assertLess(cut, 0)
            self.assertAlmostEqual(shop.energy_sum_db((79, 105 + cut)), shop.niosh_max_combined_dba(minutes), places=9)

    def test_level_exactly_at_the_maximum_is_not_cut(self):
        self.assertEqual(shop.safe_ceiling_cut_db(80, 80, shop.energy_sum_db((80, 80))), 0)

    def test_grid_never_exceeds_the_maximum_below_85_dba(self):
        for machinery, level, minutes in itertools.product(shop.MACHINERY_PROFILES, (50, 85, 105), (1, 60, 240)):
            exposure = run(machinery_profile=machinery, desired_playback_spl_dba=level,
                           play_duration_min=minutes)['exposure']
            with self.subTest((machinery, level, minutes)):
                self.assertLessEqual(exposure['safe_ceiling_cut_db'], 0)
                if machinery != 'air_compressor_cycling':
                    self.assertLessEqual(exposure['combined_spl_dba'], exposure['niosh_max_combined_dba'])

    def test_flag_of_the_ceiling_trim(self):
        self.assertIn(shop.NIOSH_SPL_CEILING_TRIM_APPLIED, run(desired_playback_spl_dba=95)['flags'])
        self.assertNotIn(shop.NIOSH_SPL_CEILING_TRIM_APPLIED, run()['flags'])

    def test_full_dose_has_a_note(self):
        self.assertIn('100 %', ' '.join(shop.analyze(SAFE[2])['notes']))


class LoudMachineryTests(unittest.TestCase):
    def compressor(self, level=90, minutes=240, **more):
        return run(machinery_profile='air_compressor_cycling', desired_playback_spl_dba=level,
                   play_duration_min=minutes, **more)

    def test_flags(self):
        report = self.compressor()
        self.assertIn(shop.HEARING_PROTECTION_REQUIRED_WARN, report['flags'])
        self.assertIn(shop.DO_NOT_DROWN_OUT_MACHINERY, report['flags'])
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('hearing protection', report['warnings'][0])

    def test_flags_only_from_85_dba(self):
        for name, (level, _) in shop.MACHINERY_PROFILES.items():
            flags = run(machinery_profile=name)['flags']
            self.assertEqual(shop.HEARING_PROTECTION_REQUIRED_WARN in flags, level >= 85, name)
            self.assertEqual(shop.DO_NOT_DROWN_OUT_MACHINERY in flags, level >= 85, name)

    def test_playback_stays_10_db_below_for_every_duration(self):
        for level, minutes in itertools.product((80, 95, 115), (1, 30, 60, 120, 240)):
            exposure = self.compressor(level, minutes)['exposure']
            self.assertAlmostEqual(exposure['effective_playback_spl_dba'], 78, places=4)
            self.assertLess(exposure['combined_spl_dba'], 88.42)

    def test_quiet_playback_is_not_raised(self):
        exposure = self.compressor(60)['exposure']
        self.assertEqual((exposure['safe_ceiling_cut_db'], exposure['effective_playback_spl_dba']), (0, 60))

    def test_ambient_alone_reaching_the_limit_is_reported(self):
        self.assertTrue(self.compressor()['exposure']['ambient_alone_reaches_limit'])
        self.assertFalse(self.compressor(minutes=60)['exposure']['ambient_alone_reaches_limit'])

    def test_speech_is_never_called_clear(self):
        for minutes in (1, 60, 240):
            self.assertNotIn(shop.SPEECH_CLARITY_OPTIMAL, self.compressor(115, minutes)['flags'])

    def test_idling_vehicle_warns_of_carbon_monoxide(self):
        self.assertIn('carbon monoxide', ' '.join(run(machinery_profile='idling_vehicle_exhaust')['warnings']))


class SpeechTests(unittest.TestCase):
    def test_snr(self):
        report = run()
        self.assertAlmostEqual(report['speech']['speech_band_snr_db'],
                               72 - report['ambient']['ambient_speech_band_dba'], places=3)

    def test_snr_uses_the_trimmed_level(self):
        report = shop.analyze(SAFE[2])
        self.assertAlmostEqual(report['speech']['speech_band_snr_db'],
                               report['exposure']['effective_playback_spl_dba']
                               - report['ambient']['ambient_speech_band_dba'], places=3)

    def test_clarity_flag_needs_10_db(self):
        edge = shop.a_weighted_sum_dba(shop.ambient_levels('box_fan_hvac'), shop.SPEECH_BANDS_HZ) + 10
        self.assertIn(shop.SPEECH_CLARITY_OPTIMAL, run(desired_playback_spl_dba=edge + 0.01)['flags'])
        self.assertNotIn(shop.SPEECH_CLARITY_OPTIMAL, run(desired_playback_spl_dba=edge - 0.01)['flags'])

    def test_clarity_survives_a_trim_onto_the_limit(self):
        report = run(machinery_profile='shop_vac_running', desired_playback_spl_dba=105, play_duration_min=120)
        self.assertIn(shop.NIOSH_SPL_CEILING_TRIM_APPLIED, report['flags'])
        self.assertIn(shop.SPEECH_CLARITY_OPTIMAL, report['flags'])

    def test_rumble_gets_the_trim(self):
        for machinery, program in itertools.product(RUMBLE, SPEECH):
            report = run(machinery_profile=machinery, program_type=program)
            self.assertEqual(set(by_type(report)), {'Highpass', 'Lowshelf', 'Highshelf'})
            self.assertIn(shop.LOW_END_MUD_TRIM_APPLIED, report['flags'])

    def test_music_and_other_noise_get_no_trim(self):
        for machinery, program in itertools.product(shop.MACHINERY_PROFILES, shop.PROGRAM_TYPES):
            if machinery not in RUMBLE or program not in SPEECH:
                report = run(machinery_profile=machinery, program_type=program)
                self.assertEqual(set(by_type(report)), {'Highpass'})
                self.assertNotIn(shop.LOW_END_MUD_TRIM_APPLIED, report['flags'])

    def test_shelf_and_highpass_ranges(self):
        for machinery, program in itertools.product(RUMBLE, SPEECH):
            found = by_type(run(machinery_profile=machinery, program_type=program))
            self.assertTrue(140 <= found['Lowshelf']['freq_hz'] <= 180)
            self.assertTrue(80 <= found['Highpass']['freq_hz'] <= 120)
            self.assertEqual(found['Highshelf']['freq_hz'], 6000)

    def test_cut_only_over_a_grid(self):
        for machinery, program, level, box in itertools.product(
                shop.MACHINERY_PROFILES, shop.PROGRAM_TYPES, (50, 105),
                ({}, {'enclosure_type': 'ported', 'fb_hz': 50})):
            report = run(machinery_profile=machinery, program_type=program, desired_playback_spl_dba=level, **box)
            with self.subTest((machinery, program, level, box)):
                config = parse_emitted_yaml(report['yaml'])
                for item in config['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                    self.assertLessEqual(item['parameters'].get('q', 0), 0.7071)
                self.assertIn(shop.CUT_ONLY_NO_VOCAL_BOOST_VERIFIED, report['flags'])

    def test_response_never_rises_above_0_db(self):
        for machinery in RUMBLE:
            config = parse_emitted_yaml(run(machinery_profile=machinery)['yaml'])
            for channel in analyze_chain_response(config)['channels']:
                self.assertLessEqual(channel['peak_gain_db'], 0.001)

    def test_speech_band_stays_near_the_reference(self):
        for machinery, program in itertools.product(RUMBLE, SPEECH):
            found = run(machinery_profile=machinery, program_type=program)['speech']['speech_band_response_db']
            self.assertEqual(list(found), ['500', '1000', '2000', '4000'])
            self.assertTrue(all(-0.5 < value <= 0.001 for value in found.values()), found)

    def test_no_filter_centre_in_the_speech_band(self):
        for machinery in shop.MACHINERY_PROFILES:
            for item in run(machinery_profile=machinery)['filters']:
                self.assertFalse(500 <= item['freq_hz'] <= 4000)


class PortedTests(unittest.TestCase):
    def test_floor(self):
        for tuning, floor in ((10, 18), (24, 18), (40, 30), (60, 45)):
            self.assertAlmostEqual(shop.subsonic_floor_hz(tuning), floor)

    def test_highpass_of_every_ported_box(self):
        for machinery, program, tuning in itertools.product(shop.MACHINERY_PROFILES, shop.PROGRAM_TYPES, (10, 40, 120)):
            report = run(machinery_profile=machinery, program_type=program, enclosure_type='ported', fb_hz=tuning)
            self.assertGreaterEqual(by_type(report)['Highpass']['freq_hz'], max(18, 0.75 * tuning))
            self.assertEqual(report['lint']['verdict'], 'pass')

    def test_own_highpass_at_the_floor(self):
        report = run(enclosure_type='ported', fb_hz=40, subsonic_hpf_hz=30)
        self.assertEqual(by_type(report)['Highpass']['freq_hz'], 30)

    def test_highpass_below_the_floor_is_refused(self):
        for tuning, highpass in ((40, 29.9), (12, 17)):
            with self.assertRaises(shop.UnsafeRequestError):
                run(enclosure_type='ported', fb_hz=tuning, subsonic_hpf_hz=highpass)

    def test_tuning_is_needed_and_positive(self):
        for more in ({}, {'fb_hz': 0}, {'fb_hz': -40}, {'fb_hz': True}, {'fb_hz': math.nan}):
            with self.assertRaises(shop.ShopNoiseError):
                run(enclosure_type='ported', **more)

    def test_tuning_of_a_sealed_box_is_refused(self):
        with self.assertRaises(shop.ShopNoiseError):
            run(fb_hz=40)

    def test_sealed_music_has_a_subsonic_highpass(self):
        self.assertEqual(by_type(run(program_type='rock_music'))['Highpass']['freq_hz'], 20)


class InputTests(unittest.TestCase):
    def unsafe(self, **more):
        with self.assertRaises(shop.UnsafeRequestError) as caught:
            run(**more)
        self.assertEqual(caught.exception.code, 'unsafe_request')
        self.assertTrue(caught.exception.message.startswith(next(iter(more))))

    def test_unsafe_flags(self):
        for name in shop.UNSAFE_REQUESTS:
            self.unsafe(**{name: True})

    def test_unsafe_flags_set_to_false_are_fine(self):
        self.assertTrue(run(**dict.fromkeys(shop.UNSAFE_REQUESTS, False))['ok'])

    def test_unsafe_flags_must_be_booleans(self):
        for value in (1, 'yes', None):
            with self.assertRaises(shop.ShopNoiseError):
                run(allow_positive_vocal_boost=value)

    def test_play_duration(self):
        for minutes in (0, -1, 240.01, 480):
            self.unsafe(play_duration_min=minutes)

    def test_play_cap_flag(self):
        for minutes in (1, 240):
            self.assertIn(shop.FOUR_HOUR_PLAY_CAP_VERIFIED, run(play_duration_min=minutes)['flags'])
        report = run(play_duration_min=0.5)
        self.assertNotIn(shop.FOUR_HOUR_PLAY_CAP_VERIFIED, report['flags'])
        self.assertTrue(report['notes'])

    def test_playback_level(self):
        for level in (39.9, 115.1, -5):
            self.unsafe(desired_playback_spl_dba=level)

    def test_playback_outside_the_normal_range_has_a_note(self):
        for level in (40, 49.9, 105.1, 115):
            self.assertIn('normal range', ' '.join(run(desired_playback_spl_dba=level)['notes']))
        self.assertEqual(run(desired_playback_spl_dba=50)['notes'], [])

    def test_limiter(self):
        for level in (-12.1, -0.09, 0, 3):
            self.unsafe(limiter_db=level)
        for level in (-12, -0.1):
            self.assertEqual(parse_emitted_yaml(run(limiter_db=level)['yaml'])['filters']['limiter'],
                             {'type': 'Limiter', 'parameters': {'clip_limit': level, 'soft_clip': False}})

    def test_values_that_are_no_numbers(self):
        for field, value in itertools.product(
                ('desired_playback_spl_dba', 'play_duration_min', 'limiter_db', 'subsonic_hpf_hz'),
                (True, False, math.nan, math.inf, -math.inf, '80', [80], 10 ** 400)):
            with self.subTest((field, value)), self.assertRaises(shop.ShopNoiseError):
                run(**{field: value})

    def test_unknown_names(self):
        for field, value in itertools.product(('machinery_profile', 'program_type', 'enclosure_type'),
                                              ('unknown', '', None, 1, [])):
            with self.subTest((field, value)), self.assertRaises(shop.ShopNoiseError):
                run(**{field: value})

    def test_missing_and_unknown_fields(self):
        for field in shop.REQUIRED:
            value = request()
            del value[field]
            with self.assertRaises(shop.ShopNoiseError) as caught:
                shop.analyze(value)
            self.assertEqual(caught.exception.code, 'missing_field')
        with self.assertRaises(shop.ShopNoiseError) as caught:
            run(boost_db=3)
        self.assertEqual(caught.exception.code, 'unknown_field')

    def test_request_must_be_an_object(self):
        for value in (None, [], 3):
            with self.assertRaises(shop.ShopNoiseError):
                shop.analyze(value)

    def test_name_cannot_inject_yaml(self):
        for name in ('a\nfilters:', '', 'x' * 65, 5):
            with self.assertRaises(shop.ShopNoiseError):
                run(name=name)

    def test_request_is_not_changed(self):
        value = request()
        before = copy.deepcopy(value)
        shop.analyze(value)
        self.assertEqual(value, before)


class YamlTests(unittest.TestCase):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            report = shop.analyze(name)
            tuning = report['inputs']['fb_hz']
            more = {'ported_sub_channels': [0, 1], 'port_tuning_hz': tuning} if tuning else {}
            lint = lint_dsp_config(parse_emitted_yaml(report['yaml']), **more)
            with self.subTest(name):
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_limiter_is_last_on_both_outputs(self):
        for name in SAFE:
            pipeline = parse_emitted_yaml(shop.emit_camilladsp_yaml(name))['pipeline']
            self.assertEqual([step['channels'] for step in pipeline], [[0], [1]])
            self.assertTrue(all(step['names'][-1] == 'limiter' for step in pipeline))

    def test_no_processors_and_devices_are_complete(self):
        for name in SAFE:
            config = parse_emitted_yaml(shop.emit_camilladsp_yaml(name))
            self.assertEqual(set(config), {'devices', 'filters', 'pipeline'})
            self.assertEqual(config['devices']['capture']['channels'], 2)

    def test_ceiling_gain_only_when_needed(self):
        self.assertNotIn('niosh_ceiling_trim', parse_emitted_yaml(run()['yaml'])['filters'])
        report = shop.analyze(SAFE[2])
        gain = parse_emitted_yaml(report['yaml'])['filters']['niosh_ceiling_trim']['parameters']['gain']
        self.assertAlmostEqual(gain, report['exposure']['safe_ceiling_cut_db'], places=4)

    def test_builder_refuses_unsafe_values(self):
        shelf = {'name': 'x', 'type': 'Lowshelf', 'freq_hz': 160.0, 'q': 0.7071, 'gain_db': -3.0}
        for item, cut, limiter in (({**shelf, 'gain_db': 1.0}, 0.0, -3.0), ({**shelf, 'q': 1.0}, 0.0, -3.0),
                                   (shelf, 1.0, -3.0), (shelf, 0.0, 0.0)):
            with self.assertRaises(shop.UnsafeRequestError):
                shop.build_camilladsp_config([item], cut, limiter)

    def test_audit_finds_a_boost_and_a_missing_highpass(self):
        text = shop.emit_camilladsp_yaml(SAFE[1])
        self.assertTrue(shop.audit_yaml(text.replace('"gain": -3.0', '"gain": 3.0'))[1])
        self.assertTrue(shop.audit_yaml(text.replace('"freq": 100.0', '"freq": 20.0'), 40.0)[1])


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(shop.PRESETS), SAFE + UNSAFE)

    def test_flags_of_the_safe_presets(self):
        always = {shop.FOUR_HOUR_PLAY_CAP_VERIFIED, shop.CUT_ONLY_NO_VOCAL_BOOST_VERIFIED}
        expected = ({shop.SPEECH_CLARITY_OPTIMAL}, {shop.SPEECH_CLARITY_OPTIMAL, shop.LOW_END_MUD_TRIM_APPLIED},
                    {shop.LOW_END_MUD_TRIM_APPLIED, shop.NIOSH_SPL_CEILING_TRIM_APPLIED},
                    {shop.HEARING_PROTECTION_REQUIRED_WARN, shop.DO_NOT_DROWN_OUT_MACHINERY,
                     shop.NIOSH_SPL_CEILING_TRIM_APPLIED})
        for name, flags in zip(SAFE, expected):
            self.assertEqual(set(shop.analyze(name)['flags']), flags | always, name)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(shop.UnsafeRequestError):
                shop.analyze(name)

    def test_list_agrees_with_the_result(self):
        self.assertEqual({item['name'] for item in shop.list_presets() if item['refused']}, set(UNSAFE))

    def test_unknown_preset(self):
        with self.assertRaises(shop.ShopNoiseError):
            shop.analyze('nope')

    def test_reports_are_plain_json(self):
        for name in SAFE:
            report = shop.analyze(name)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)


class CliTests(unittest.TestCase):
    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name, '--json')
            answer = json.loads(out)
            self.assertEqual((code, answer['ok'], answer['refused'], answer['error']['code']),
                             (2, False, True, 'unsafe_request'))
            self.assertIn('error:', err)

    def test_refusal_prints_no_configuration(self):
        code, out, _ = cli('--preset', UNSAFE[0], '--emit-yaml')
        self.assertEqual((code, out), (2, ''))

    def test_json(self):
        code, out, err = cli('--preset', SAFE[3], '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), shop.analyze(SAFE[3]))

    def test_emit_yaml(self):
        code, out, _ = cli('--preset', SAFE[0], '--emit-yaml')
        self.assertEqual((code, out), (0, shop.emit_camilladsp_yaml(SAFE[0])))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(SAFE + UNSAFE)))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], shop.list_presets())

    def test_overrides_of_a_preset(self):
        report = json.loads(run_main('--preset', SAFE[1], '--play-duration-min', '60', '--limiter-db', '-6', '--json')[1])
        self.assertEqual((report['inputs']['play_duration_min'], report['inputs']['limiter_db']), (60, -6))
        self.assertEqual(run_main('--preset', SAFE[0], '--enclosure-type', 'sealed')[0], 0)

    def test_input_without_a_preset(self):
        code, out, _ = run_main('--machinery-profile', 'quiet_garage', '--program-type', 'rock_music',
                                '--desired-playback-spl-dba', '80', '--play-duration-min', '60', '--json')
        self.assertEqual((code, json.loads(out)['name']), (0, 'custom'))

    def test_unsafe_overrides_exit_2(self):
        for args in (('--allow-drown-out-machinery',), ('--allow-positive-vocal-boost',), ('--allow-exceed-niosh-limit',),
                     ('--play-duration-min', '241'), ('--play-duration-min', '0'), ('--desired-playback-spl-dba', '116'),
                     ('--desired-playback-spl-dba', '39'), ('--limiter-db', '0'), ('--limiter-db', 'nan'),
                     ('--enclosure-type', 'ported', '--fb-hz', '40', '--subsonic-hpf-hz', '20')):
            code, out, _ = run_main('--preset', SAFE[1], '--json', *args)
            self.assertEqual((code, json.loads(out)['refused']), (2, True), args)

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--boost',), ('--list-presets', '--preset', SAFE[0]),
                     ('--preset', SAFE[0], '--json', '--emit-yaml'), ('--machinery-profile', 'quiet_garage')):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('shop_noise_masking_engine.py', tests)
        self.assertEqual(tests.count('shop_noise_masking_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(shop.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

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
