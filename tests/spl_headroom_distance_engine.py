"""The SPL headroom and distance engine: falloff, boundary and coupling gains, watts, trim, refusals and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/spl_headroom_distance_engine.py.
"""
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
from garage_audio import spl_headroom_distance_engine as sh
from garage_audio.dsp_linter import lint_dsp_config

MODULE = ROOT / 'garage_audio/spl_headroom_distance_engine.py'
DOC = ROOT / 'docs/spl-headroom-distance-engine.md'
NEARFIELD = 'workbench_nearfield_bookshelf_safe'
DRIVEWAY = 'driveway_8m_underpowered_amp_clipping'
PARTY = 'high_efficiency_pa_100db_party_headroom'
CORNER = 'corner_loaded_sub_coherent_coupled'
SAFE = (NEARFIELD, DRIVEWAY, PARTY, CORNER)
UNSAFE = ('unsafe_allow_amp_clipping', 'unsafe_target_125db')
OUTDOORS = (1e9, 0.1)                       # volume and RT60 with next to no reverberant field
GARAGE = (120.0, 1.2)
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, None, '80', [80], 1j, 10 ** 400)
# One speaker with 90 dB at 1 m outdoors, 90 dB average and 100 dB peak: 1 W average and 10 W peak.
BASE = {'sensitivity_db_1w1m': 90.0, 'speaker_count': 1, 'distance_m': 1.0, 'room_volume_m3': 1e9, 'rt60_s': 0.1,
        'target_avg_spl_db': 90.0, 'crest_factor_db': 10.0, 'amp_watts_per_ch': 50.0, 'speaker_rms_watts': 50.0}
STEREO_DB = 10 * math.log10(2)


def analyze(**changes):
    return sh.analyze_spl_headroom(**{**BASE, **changes})


def cli(*args):
    """(exit code, stdout, stderr) of the command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = sh.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class DistanceTest(unittest.TestCase):
    def test_reference_is_one_metre_in_a_free_field(self):
        self.assertAlmostEqual(sh.direct_field_gain_db(1.0), 0.0)
        self.assertAlmostEqual(sh.hopkins_stryker_gain_db(1.0, *OUTDOORS), 0.0, places=4)

    def test_direct_field_loses_6_db_per_doubling(self):
        for distance in (0.5, 1, 4, 32):
            loss = sh.direct_field_gain_db(distance) - sh.direct_field_gain_db(2 * distance)
            self.assertAlmostEqual(loss, 20 * math.log10(2))

    def test_outdoors_loses_6_db_per_doubling(self):
        for distance in (0.5, 1, 2, 4, 8):
            loss = sh.hopkins_stryker_gain_db(distance, *OUTDOORS) - sh.hopkins_stryker_gain_db(2 * distance, *OUTDOORS)
            self.assertAlmostEqual(loss, 6.02, places=2)

    def test_garage_beyond_critical_distance_loses_far_less(self):
        critical = sh.critical_distance_m(*GARAGE)
        loss = (sh.hopkins_stryker_gain_db(2 * critical, *GARAGE)
                - sh.hopkins_stryker_gain_db(4 * critical, *GARAGE))
        self.assertAlmostEqual(loss, 10 * math.log10((1 / 4 + 1) / (1 / 16 + 1)))
        self.assertLess(loss, 1.0)

    def test_reverberant_floor(self):
        floor = 10 * math.log10(16 * math.pi / sh.room_constant_m2(*GARAGE))
        self.assertAlmostEqual(sh.hopkins_stryker_gain_db(100, *GARAGE), floor, places=2)

    def test_level_never_rises_with_distance(self):
        for room in (OUTDOORS, GARAGE, (30, 3.0)):
            for place in sh.BOUNDARY_Q:
                levels = [sh.hopkins_stryker_gain_db(0.1 * 1.1 ** step, *room, place) for step in range(72)]
                self.assertEqual(levels, sorted(levels, reverse=True))

    def test_room_never_below_direct_field(self):
        for distance in (0.1, 1, 10, 100):
            self.assertGreater(sh.hopkins_stryker_gain_db(distance, *GARAGE), sh.direct_field_gain_db(distance))

    def test_matches_the_textbook_form(self):
        constant = 0.161 * 120 / 1.2
        for q, place in ((1, 'free_space'), (8, 'eighth_space_corner')):
            expected = (10 * math.log10(q / (4 * math.pi * 9) + 4 / constant) - 10 * math.log10(1 / (4 * math.pi)))
            self.assertAlmostEqual(sh.hopkins_stryker_gain_db(3, *GARAGE, place), expected)

    def test_report_shows_the_next_doubling(self):
        self.assertAlmostEqual(analyze()['next_doubling_loss_db'], 6.02, places=2)
        near, far = analyze(distance_m=2.0), analyze(distance_m=4.0)
        self.assertAlmostEqual(near['spl_at_1w_db'] - far['spl_at_1w_db'], near['next_doubling_loss_db'], places=3)


class CriticalDistanceTest(unittest.TestCase):
    def test_room_constant(self):
        self.assertAlmostEqual(sh.room_constant_m2(100, 0.5), 32.2)

    def test_formula(self):
        self.assertAlmostEqual(sh.critical_distance_m(120, 1.2), math.sqrt(0.161 * 100 / (16 * math.pi)))

    def test_rule_of_thumb(self):
        for q, place in ((1, 'free_space'), (4, 'quarter_space_wall_floor')):
            found = sh.critical_distance_m(120, 1.2, place)
            self.assertAlmostEqual(found / (0.057 * math.sqrt(q * 100)), 1, delta=0.01)

    def test_direct_equals_reverberant_there(self):
        for place in sh.BOUNDARY_Q:
            distance = sh.critical_distance_m(*GARAGE, place)
            excess = sh.hopkins_stryker_gain_db(distance, *GARAGE, place) - sh.direct_field_gain_db(distance, place)
            self.assertAlmostEqual(excess, STEREO_DB)

    def test_grows_with_the_root_of_q(self):
        self.assertAlmostEqual(sh.critical_distance_m(*GARAGE, 'quarter_space_wall_floor'),
                               2 * sh.critical_distance_m(*GARAGE))

    def test_far_field_flag_on_both_sides(self):
        critical = sh.critical_distance_m(*GARAGE)
        for share, expected in ((0.99, False), (1.01, True)):
            report = analyze(distance_m=critical * share, room_volume_m3=GARAGE[0], rt60_s=GARAGE[1])
            self.assertEqual(sh.FAR_FIELD_REVERB_DOMINATED in report['flags'], expected)


class BoundaryTest(unittest.TestCase):
    def gain(self, place):
        return sh.direct_field_gain_db(2, place) - sh.direct_field_gain_db(2)

    def test_wall(self):
        self.assertAlmostEqual(self.gain('half_space_wall'), 3.01, places=2)

    def test_wall_and_floor(self):
        self.assertAlmostEqual(self.gain('quarter_space_wall_floor'), 6.02, places=2)

    def test_corner(self):
        self.assertAlmostEqual(self.gain('eighth_space_corner'), 9.03, places=2)

    def test_q_values(self):
        self.assertEqual(sh.BOUNDARY_Q, {'free_space': 1, 'half_space_wall': 2, 'quarter_space_wall_floor': 4,
                                         'eighth_space_corner': 8})

    def test_corner_gain_shrinks_in_the_reverberant_field(self):
        gain = sh.hopkins_stryker_gain_db(20, *GARAGE, 'eighth_space_corner') - sh.hopkins_stryker_gain_db(20, *GARAGE)
        self.assertGreater(gain, 0)
        self.assertLess(gain, 0.1)

    def test_report_uses_the_placement(self):
        self.assertAlmostEqual(analyze(boundary_placement='eighth_space_corner')['spl_at_1w_db'], 99.03, places=2)


class CouplingTest(unittest.TestCase):
    def test_stereo_incoherent(self):
        self.assertAlmostEqual(sh.coupling_gain_db(2), 3.01, places=2)

    def test_stereo_coherent(self):
        self.assertAlmostEqual(sh.coupling_gain_db(2, 'coherent'), 6.02, places=2)

    def test_one_speaker_gains_nothing(self):
        for mode in sh.COUPLING_FACTOR:
            self.assertEqual(sh.coupling_gain_db(1, mode), 0)

    def test_eight_speakers(self):
        self.assertAlmostEqual(sh.coupling_gain_db(8), 9.03, places=2)
        self.assertAlmostEqual(sh.coupling_gain_db(8, 'coherent'), 18.06, places=2)

    def test_report_adds_the_gain(self):
        for mode, gain in (('incoherent', 3.01), ('coherent', 6.02)):
            report = analyze(speaker_count=2, coupling_mode=mode)
            self.assertAlmostEqual(report['spl_at_1w_db'] - report['spl_at_1w_one_speaker_db'], gain, places=2)

    def test_incoherent_pair_needs_the_same_total_power(self):
        one, two = analyze(), analyze(speaker_count=2)
        self.assertAlmostEqual(two['required_peak_watts_per_ch'], one['required_peak_watts_per_ch'] / 2, places=3)
        self.assertAlmostEqual(two['required_total_peak_watts'], one['required_total_peak_watts'], places=3)

    def test_coherent_pair_needs_a_quarter_per_channel(self):
        report = analyze(speaker_count=2, coupling_mode='coherent')
        self.assertAlmostEqual(report['required_peak_watts_per_ch'], 2.5, places=3)
        self.assertAlmostEqual(report['required_total_peak_watts'], 5.0, places=3)

    def test_per_channel_watts_really_give_the_target(self):
        """Adds up the intensity of N independent speakers, without the coupling gain of the module."""
        report = analyze(speaker_count=4, target_avg_spl_db=95.0)
        each = 90 + 10 * math.log10(report['required_avg_watts_per_ch'])
        self.assertAlmostEqual(10 * math.log10(4 * 10 ** (each / 10)), 95.0, places=3)


class PowerTest(unittest.TestCase):
    def test_known_case(self):
        report = analyze()
        self.assertAlmostEqual(report['required_avg_watts_per_ch'], 1.0, places=3)
        self.assertAlmostEqual(report['required_peak_watts_per_ch'], 10.0, places=3)
        self.assertEqual(report['target_peak_spl_db'], 100.0)

    def test_3_db_more_crest_doubles_the_peak_watts(self):
        ratio = (analyze(crest_factor_db=13)['required_peak_watts_per_ch']
                 / analyze(crest_factor_db=10)['required_peak_watts_per_ch'])
        self.assertAlmostEqual(ratio, 2, delta=0.01)

    def test_10_db_more_crest_is_ten_times_the_peak_watts(self):
        ratio = (analyze(crest_factor_db=20)['required_peak_watts_per_ch']
                 / analyze(crest_factor_db=10)['required_peak_watts_per_ch'])
        self.assertAlmostEqual(ratio, 10, places=3)

    def test_crest_leaves_the_average_alone(self):
        self.assertEqual(analyze(crest_factor_db=20)['required_avg_watts_per_ch'],
                         analyze(crest_factor_db=10)['required_avg_watts_per_ch'])

    def test_3_db_more_sensitivity_halves_the_watts(self):
        ratio = (analyze()['required_avg_watts_per_ch']
                 / analyze(sensitivity_db_1w1m=93.0)['required_avg_watts_per_ch'])
        self.assertAlmostEqual(ratio, 2, delta=0.01)

    def test_peak_limited_by_the_weaker_of_amplifier_and_speaker(self):
        self.assertAlmostEqual(analyze(amp_watts_per_ch=10)['max_clean_peak_spl_db'], 100, places=3)
        report = analyze(amp_watts_per_ch=1000, speaker_rms_watts=10, speaker_peak_watts=100)
        self.assertAlmostEqual(report['max_clean_peak_spl_db'], 110, places=3)
        self.assertAlmostEqual(report['max_clean_avg_spl_db'], 100, places=3)

    def test_speaker_peak_defaults_to_twice_the_rms(self):
        self.assertEqual(analyze()['inputs']['speaker_peak_watts'], 100.0)


class HeadroomTest(unittest.TestCase):
    def test_safe(self):
        report = analyze()
        self.assertEqual(report['flags'], [sh.SPL_HEADROOM_SAFE])
        self.assertEqual((report['recommended_trim_db'], report['verdict']), (0.0, 'pass'))
        self.assertAlmostEqual(report['headroom_margin_db'], 6.99, places=2)

    def test_exactly_enough_is_safe(self):
        report = analyze(amp_watts_per_ch=10.0000001)
        self.assertIn(sh.SPL_HEADROOM_SAFE, report['flags'])

    def test_amplifier_clips(self):
        report = analyze(amp_watts_per_ch=5)
        self.assertEqual(report['flags'], [sh.AMP_CLIPPING_RISK, sh.ANTI_CLIP_TRIM_APPLIED])
        self.assertAlmostEqual(report['recommended_trim_db'], -3.01, places=2)

    def test_speaker_peak_exceeded(self):
        report = analyze(speaker_rms_watts=3, speaker_peak_watts=5)
        self.assertEqual(report['flags'], [sh.SPEAKER_PEAK_LIMIT_EXCEEDED, sh.ANTI_CLIP_TRIM_APPLIED])

    def test_speaker_rms_exceeded(self):
        report = analyze(speaker_rms_watts=0.5, speaker_peak_watts=50)
        self.assertEqual(report['flags'], [sh.SPEAKER_RMS_LIMIT_EXCEEDED, sh.ANTI_CLIP_TRIM_APPLIED])
        self.assertAlmostEqual(report['recommended_trim_db'], -3.01, places=2)

    def test_far_field_may_coexist_with_safe(self):
        self.assertEqual(sh.analyze_preset(PARTY)['flags'], [sh.FAR_FIELD_REVERB_DOMINATED, sh.SPL_HEADROOM_SAFE])

    def test_trim_is_never_a_boost_and_converges(self):
        for target in range(60, 116, 5):
            for amp in (0.01, 1, 20, 500):
                for rms, peak in ((0.5, 80), (5, 5), (200, 400)):
                    limits = {'amp_watts_per_ch': amp, 'speaker_rms_watts': rms, 'speaker_peak_watts': peak}
                    report = analyze(target_avg_spl_db=target, **limits)
                    trim = report['recommended_trim_db']
                    self.assertLessEqual(trim, 0)
                    risky = bool(set(report['flags']) & set(sh.RISK_FLAGS))
                    self.assertEqual((risky, sh.SPL_HEADROOM_SAFE not in report['flags']), (trim < 0, trim < 0))
                    if target + trim >= 40:
                        after = analyze(target_avg_spl_db=target + trim, **limits)
                        self.assertEqual(after['recommended_trim_db'], 0)
                        self.assertIn(sh.SPL_HEADROOM_SAFE, after['flags'])
                        self.assertGreaterEqual(after['headroom_margin_db'], -1e-6)

    def test_trim_is_not_larger_than_needed(self):
        report = analyze(amp_watts_per_ch=2)
        self.assertAlmostEqual(report['recommended_trim_db'], report['headroom_margin_db'], delta=2e-4)

    def test_requested_limiter_is_kept(self):
        for limiter in (-12.0, -3.0, -0.1):
            self.assertEqual(analyze(limiter_db=limiter)['recommended_limiter_db'], limiter)
        self.assertEqual(analyze()['recommended_limiter_db'], -1.0)

    def test_note_if_the_limiter_cannot_protect_the_speaker(self):
        self.assertTrue(any('limiter alone' in note for note in analyze(amp_watts_per_ch=1000)['notes']))
        self.assertFalse(any('limiter alone' in note for note in analyze()['notes']))

    def test_hearing_note(self):
        self.assertTrue(any('hearing' in note for note in analyze()['notes']))
        self.assertEqual(analyze(target_avg_spl_db=80)['notes'], [])


class RefusalTest(unittest.TestCase):
    def refused(self, **changes):
        with self.assertRaises(sh.SplHeadroomError, msg=str(changes)) as caught:
            analyze(**changes)
        return caught.exception

    def test_amp_clipping(self):
        self.assertEqual(self.refused(allow_amp_clipping=True).code, 'amp_clipping_refused')
        for value in (1, 'yes', None):
            self.refused(allow_amp_clipping=value)

    def test_sensitivity(self):
        for value in (49.99, 125.01, -90):
            self.refused(sensitivity_db_1w1m=value)

    def test_speaker_count(self):
        for value in (0, -1, 9, 1.5, 2.0, True, '2', None, math.nan):
            self.refused(speaker_count=value)

    def test_distance(self):
        for value in (0, 0.099, 100.1, -1):
            self.refused(distance_m=value)

    def test_room_volume(self):
        for value in (0, -1):
            self.refused(room_volume_m3=value)

    def test_rt60(self):
        for value in (0, -0.5):
            self.refused(rt60_s=value)

    def test_room_ratio_overflow(self):
        self.refused(room_volume_m3=1e308, rt60_s=1e-10)
        self.refused(room_volume_m3=1e-308, rt60_s=1e20)

    def test_target(self):
        for value in (39.9, 115.1, 125):
            self.refused(target_avg_spl_db=value)

    def test_crest_factor(self):
        for value in (0, 2.9, 30.1):
            self.refused(crest_factor_db=value)

    def test_amplifier_and_speaker_watts(self):
        for field in ('amp_watts_per_ch', 'speaker_rms_watts', 'speaker_peak_watts'):
            for value in (0, -10):
                self.refused(**{field: value})

    def test_speaker_peak_below_rms(self):
        self.refused(speaker_peak_watts=49.9)
        analyze(speaker_peak_watts=50)

    def test_limiter(self):
        for value in (0, -0.09, -12.1, 3):
            self.refused(limiter_db=value)

    def test_not_finite_numbers(self):
        for field in sh.LIMITS:
            for value in NOT_NUMBERS:
                if not (field == 'speaker_peak_watts' and value is None):
                    self.refused(**{field: value})

    def test_unknown_choices(self):
        for value in ('', 'moon', 2, None, []):
            self.refused(boundary_placement=value)
            self.refused(coupling_mode=value)
            with self.assertRaises(sh.SplHeadroomError):
                sh.analyze_preset(value)

    def test_inclusive_bounds_are_accepted(self):
        for field, (low, high, _) in sh.LIMITS.items():
            for value in (low, high):
                if value is not None and math.isfinite(value):
                    self.assertTrue(analyze(**{field: value})['ok'])

    def test_name_cannot_inject_yaml(self):
        self.refused(name='x\nfilters:')


class YamlTest(unittest.TestCase):
    def test_every_safe_preset_lints_clean(self):
        for name in SAFE:
            report = sh.analyze_preset(name)
            self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
            config = sh.parse_emitted_yaml(report['yaml'])
            again = lint_dsp_config(config)
            self.assertEqual((again['violations'], again['warnings']), ([], []))

    def test_trim_then_limiter_on_both_outputs(self):
        report = sh.analyze_preset(DRIVEWAY, limiter_db=-2.0)
        config = sh.parse_emitted_yaml(report['yaml'])
        self.assertEqual(config['filters']['anti_clip_trim']['parameters']['gain'], report['recommended_trim_db'])
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -2.0)
        self.assertEqual([(step['channels'], step['names']) for step in config['pipeline']],
                         [([0], ['anti_clip_trim', 'limiter']), ([1], ['anti_clip_trim', 'limiter'])])

    def test_placeholder_devices(self):
        config = sh.build_camilladsp_config(0.0)
        self.assertEqual(config['devices']['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(config['devices']['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_builder_refuses_a_boost(self):
        for trim in (0.1, 6, math.nan, math.inf, -math.inf, True, None):
            with self.assertRaises(sh.SplHeadroomError):
                sh.build_camilladsp_config(trim)

    def test_builder_refuses_a_bad_limiter(self):
        for limiter in (0, -13, math.nan):
            with self.assertRaises(sh.SplHeadroomError):
                sh.build_camilladsp_config(-1, limiter)

    def test_audit_finds_a_boost_and_a_wrong_order(self):
        text = sh.analyze_preset(NEARFIELD)['yaml']
        self.assertTrue(sh.audit_yaml(text.replace('"gain": 0.0', '"gain": 3.0'))[1])
        self.assertTrue(sh.audit_yaml(text.replace('["anti_clip_trim", "limiter"]', '["limiter", "anti_clip_trim"]'))[1])


class PresetTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(sh.PRESETS), SAFE + UNSAFE)

    def test_nearfield(self):
        self.assertEqual(sh.analyze_preset(NEARFIELD)['flags'], [sh.SPL_HEADROOM_SAFE])

    def test_driveway(self):
        report = sh.analyze_preset(DRIVEWAY)
        self.assertEqual(report['inputs']['distance_m'], 8)
        self.assertEqual(report['flags'], [sh.AMP_CLIPPING_RISK, sh.ANTI_CLIP_TRIM_APPLIED])

    def test_party(self):
        report = sh.analyze_preset(PARTY)
        self.assertGreater(report['headroom_margin_db'], 10)
        self.assertEqual(report['recommended_trim_db'], 0)

    def test_corner_sub(self):
        report = sh.analyze_preset(CORNER)
        self.assertEqual(report['directivity_q'], 8)
        self.assertAlmostEqual(report['coupling_gain_db'], 6.02, places=2)
        self.assertIn(sh.SPL_HEADROOM_SAFE, report['flags'])

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(sh.SplHeadroomError):
                sh.analyze_preset(name)

    def test_request_is_a_copy(self):
        sh.preset_request(NEARFIELD)['distance_m'] = 50
        self.assertEqual(sh.preset_request(NEARFIELD)['distance_m'], 0.9)

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(sh.analyze_preset(name), sh.analyze_preset(name))


class CommandLineTest(unittest.TestCase):
    def test_default_preset(self):
        code, out, err = cli()
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(out.startswith(NEARFIELD))

    def test_json(self):
        for name in SAFE:
            code, out, _ = cli('--preset', name, '--json')
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), sh.analyze_preset(name))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])
        found = json.loads(cli('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, _ = cli('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, sh.analyze_preset(name)['yaml']))
            self.assertEqual(sh.audit_yaml(out)[1], [])

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for output in ([], ['--emit-yaml']):
                code, out, err = cli('--preset', name, *output)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_refusal_as_json(self):
        code, out, err = cli('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, json.loads(out)['error']['code']), (2, 'amp_clipping_refused'))
        self.assertTrue(err)

    def test_every_hard_limit_exits_2(self):
        for option, *values in (
                ('--sensitivity-db', 49, 126, 'nan'), ('--speaker-count', 0, 9, 1.5, 'nan', 'two'),
                ('--distance-m', 0.05, 101, 'inf'), ('--room-volume-m3', 0, -1), ('--rt60-s', 0, -1),
                ('--target-avg-spl-db', 39, 116), ('--crest-factor-db', 2, 31), ('--amp-watts-per-ch', 0, 1e-300),
                ('--speaker-rms-watts', 0, -5), ('--speaker-peak-watts', 1), ('--limiter-db', 0, -13),
                ('--coupling-mode', 'magic'), ('--boundary-placement', 'moon'), ('--preset', 'unknown')):
            for value in values:
                code, out, err = cli(f'{option}={value}')
                self.assertEqual((code, out), (2, ''), f'{option}={value}')
                self.assertIn('error: ', err)
        self.assertEqual(cli('--allow-amp-clipping')[0], 2)

    def test_every_override_reaches_the_report(self):
        values = {'--sensitivity-db': 91.0, '--speaker-count': 3, '--coupling-mode': 'coherent', '--distance-m': 2.5,
                  '--room-volume-m3': 70.0, '--rt60-s': 0.7, '--boundary-placement': 'free_space',
                  '--target-avg-spl-db': 77.0, '--crest-factor-db': 17.0, '--amp-watts-per-ch': 33.0,
                  '--speaker-rms-watts': 44.0, '--speaker-peak-watts': 99.0, '--limiter-db': -2.5}
        code, out, _ = cli('--json', *(f'{option}={value}' for option, value in values.items()))
        self.assertEqual(code, 0)
        report = json.loads(out)
        for option, value in values.items():
            field = 'sensitivity_db_1w1m' if option == '--sensitivity-db' else option[2:].replace('-', '_')
            self.assertEqual(report['inputs'][field], value)
        self.assertEqual(report['name'], f'{NEARFIELD} (modified)')

    def test_as_a_process(self):
        for args, expected in (([], 0), (['--preset', UNSAFE[1]], 2)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.spl_headroom_distance_engine', *args],
                                  cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, expected, done.stderr)


class SourceTest(unittest.TestCase):
    def test_standard_library_and_no_side_effects(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(imports, {'argparse', 'json', 'math', 'os', 'sys'})
        calls = {node.func.id for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(calls & {'open', 'exec', 'eval', '__import__'})

    def test_report_is_marked_as_not_applied(self):
        report = analyze()
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))

    def test_examples_of_the_guide_are_verbatim(self):
        blocks = re.findall(r'<!-- exit (\d) -->\n```sh\n(.+?)\n```\n\n```\w+\n(.*?)```', DOC.read_text(encoding='utf-8'),
                            re.DOTALL)
        self.assertGreaterEqual(len(blocks), 5)
        for expected, command, text in blocks:
            args = shlex.split(command)
            self.assertEqual(args[:3], ['python3', '-m', 'garage_audio.spl_headroom_distance_engine'])
            code, out, err = cli(*args[3:])
            self.assertEqual((code, out + err), (int(expected), text), command)


if __name__ == '__main__':
    unittest.main()
