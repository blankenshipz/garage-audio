"""The PA feedback notch engine: physics, notches, refusals, presets, CamillaDSP output and the command line.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
python3 -m unittest tests/pa_feedback_notch_engine.py.
"""
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import feedback_margin_advisor as advisor
from garage_audio import pa_feedback_notch_engine as pa
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.subwoofer_excursion_protection_engine import parse_yaml

STABLE, KARAOKE = 'cardioid_pa_rear_of_speakers_stable', 'garage_karaoke_2_ringing_modes'
OMNI, PANEL = 'omni_talkback_severe_feedback_runaway', 'multi_mic_panel_4_open_mics_trim'
SAFE, UNSAFE = (STABLE, KARAOKE, OMNI, PANEL), ('unsafe_positive_notch_boost', 'unsafe_limiter_0db')
BAD_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '2', None, [2], 10 ** 400)


def cli(*args):
    return subprocess.run([sys.executable, '-m', 'garage_audio.pa_feedback_notch_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def run(**values):
    return pa.analyze(KARAOKE, **values)


class CriticalDistance(unittest.TestCase):
    def test_known_value(self):
        self.assertAlmostEqual(pa.critical_distance_m(100, 1), 0.57)

    def test_four_times_the_volume_doubles_it(self):
        self.assertAlmostEqual(pa.critical_distance_m(400, 1), 1.14)

    def test_four_times_the_rt60_halves_it(self):
        self.assertAlmostEqual(pa.critical_distance_m(100, 4), 0.285)

    def test_report_says_when_the_speaker_is_beyond_it(self):
        report = run()
        self.assertTrue(report['mic_beyond_critical_distance'])
        self.assertIn('critical distance', report['notes'][0])
        self.assertFalse(run(d1_m=0.3)['mic_beyond_critical_distance'])


class Polar(unittest.TestCase):
    def test_front_is_zero_for_every_pattern(self):
        for pattern in pa.PATTERNS:
            self.assertAlmostEqual(pa.polar_response_db(pattern, 0), 0)

    def test_cardioid_at_90(self):
        self.assertAlmostEqual(pa.polar_response_db('cardioid', 90), -6.0206, places=4)

    def test_cardioid_at_120(self):
        self.assertAlmostEqual(pa.polar_response_db('cardioid', 120), -12.0412, places=4)

    def test_cardioid_null_at_180_has_the_floor(self):
        self.assertAlmostEqual(pa.polar_response_db('cardioid', 180), -30)

    def test_supercardioid_null_near_125(self):
        self.assertAlmostEqual(pa.polar_response_db('supercardioid', 125), -30)
        self.assertEqual(min(range(181), key=lambda angle: abs(0.366 + 0.634 * math.cos(math.radians(angle)))), 125)

    def test_supercardioid_rear_lobe(self):
        self.assertAlmostEqual(pa.polar_response_db('supercardioid', 180), 20 * math.log10(0.268), places=6)

    def test_omni_is_zero_everywhere(self):
        for angle in range(0, 181, 15):
            self.assertEqual(pa.polar_response_db('omnidirectional', angle), 0)

    def test_rejection_is_the_magnitude(self):
        self.assertAlmostEqual(pa.polar_rejection_db('cardioid', 90), 6.0206, places=4)

    def test_always_finite_and_in_range(self):
        for pattern in pa.PATTERNS:
            for angle in range(181):
                self.assertTrue(-30.000001 <= pa.polar_response_db(pattern, angle) <= 0)


class Gain(unittest.TestCase):
    def test_pag_by_hand(self):
        # 20 log10(8 * 4 / (0.5 * 4)) = 24.0824, minus 6 dB FSM
        self.assertAlmostEqual(pa.pag_db(8, 4, 4, 0.5), 18.0824, places=4)

    def test_nag_by_hand(self):
        self.assertAlmostEqual(pa.nag_db(5, 0.5), 20)

    def test_doubling_nom_costs_3_db(self):
        for nom in (1, 2, 4, 8):
            self.assertAlmostEqual(pa.nom_penalty_db(2 * nom) - pa.nom_penalty_db(nom), 3.0103, places=4)
            self.assertAlmostEqual(pa.pag_db(8, 4, 4, 0.5, nom) - pa.pag_db(8, 4, 4, 0.5, 2 * nom), 3.0103, places=4)

    def test_one_microphone_has_no_penalty(self):
        self.assertEqual(pa.nom_penalty_db(1), 0)

    def test_half_ds_gives_6_db(self):
        self.assertAlmostEqual(pa.pag_db(8, 4, 4, 0.25) - pa.pag_db(8, 4, 4, 0.5), 6.0206, places=4)

    def test_target_margin_is_subtracted(self):
        self.assertAlmostEqual(pa.pag_db(8, 4, 4, 0.5, 1, 3) - pa.pag_db(8, 4, 4, 0.5, 1, 9), 6)

    def test_rejection_credit_is_capped_at_12_db(self):
        gain = pa.pag_db(8, 4, 4, 0.5, polar_pattern='cardioid', angle_deg=180) - pa.pag_db(8, 4, 4, 0.5)
        self.assertAlmostEqual(gain, 12)

    def test_same_free_field_pag_as_the_advisor(self):
        for mine, theirs in (('cardioid', 'cardioid'), ('supercardioid', 'supercardioid'), ('omnidirectional', 'omni')):
            for angle in (0, 60, 90, 125, 180):
                rejection = advisor.effective_rejection_db(theirs, angle)
                self.assertAlmostEqual(pa.pag_db(7, 3, 4, 0.2, 3, 6, mine, angle),
                                       advisor.potential_acoustic_gain_db(7, 3, 4, 0.2, 3, 6, rejection))

    def test_headroom_and_gbf_in_the_report(self):
        report = run()
        self.assertAlmostEqual(report['headroom_db'], report['pag_db'] - report['nag_db'], places=5)
        self.assertAlmostEqual(report['gbf_db'], report['pag_db'] + 6 + report['notch_improvement_db'], places=5)


class Notches(unittest.TestCase):
    def test_peaking_center_and_far_away(self):
        self.assertAlmostEqual(pa.peaking_db(1000, 1000, -6, 10), -6)
        self.assertAlmostEqual(pa.peaking_db(50, 1000, -6, 10), 0, places=2)

    def test_response_matches_the_linter(self):
        report = pa.analyze(PANEL)
        points = [300.0, 1000.0, 3000.0, 6100.0]
        found = analyze_chain_response(pa.build_camilladsp_config(report), frequencies_hz=points)
        for freq, level in zip(points, found['channels'][0]['magnitude_db']):
            highpass = -10 * math.log10(1 + (100 / freq) ** 8)
            wanted = pa.residual_db((freq, 0.0, 1.0), report['notches']) + report['broadband_trim_db'] + highpass
            self.assertAlmostEqual(level, wanted, places=2)

    def test_gain_formula(self):
        notches, needed = pa.design_notches([(1000, -2, 100)])
        self.assertEqual((needed, notches[0]['gain_db'], notches[0]['q']), (1, -4, 10))

    def test_q_is_clamped(self):
        wide, narrow = (pa.design_notches([(1000, 0, width)])[0][0] for width in (900, 5))
        self.assertEqual((wide['q'], narrow['q'], wide['q_clamped'], narrow['q_clamped']), (4, 25, True, True))

    def test_clamped_q_gives_a_note(self):
        self.assertTrue(any('clamped' in note for note in run(peaks=[(1000, -2, 900)])['notes']))

    def test_worst_first(self):
        gains = [notch['loop_gain_db'] for notch in pa.analyze(PANEL)['notches']]
        self.assertEqual(gains, sorted(gains, reverse=True))
        self.assertEqual(gains[0], -0.5)

    def test_peak_exactly_at_the_target_needs_none(self):
        report = run(peaks=[(1000, -6, 50)])
        self.assertEqual((report['notches'], report['broadband_trim_db']), ([], 0))

    def test_small_excess_is_covered_by_rounding_down(self):
        report = run(peaks=[(1000, -5.9999, 50)])
        self.assertEqual(report['notches'][0]['gain_db'], -0.01)
        self.assertGreaterEqual(report['post_notch_fsm_db'], 6)

    def test_max_notches_is_kept(self):
        for count in (1, 3, 12):
            self.assertEqual(len(pa.analyze(PANEL, max_notches=count)['notches']), min(count, 10))

    def test_depth_cap_leads_to_a_trim(self):
        report = run(peaks=[(1000, 10, 60)])
        self.assertEqual((report['notches'][0]['gain_db'], report['notches'][0]['depth_capped']), (-12, True))
        self.assertAlmostEqual(report['broadband_trim_db'], -4)
        self.assertIn('BROADBAND_TRIM_REQUIRED', report['flags'])

    def test_cap_of_zero_leaves_everything_to_the_trim(self):
        self.assertAlmostEqual(run(max_notch_cut_db=0)['broadband_trim_db'], -5)

    def test_always_cut_only_and_convergent(self):
        for target in (3, 6, 9.5):
            for gain in (-9, -5.123, -0.7, 0, 4.321, 20):
                for width in (3, 60, 700):
                    report = run(target_fsm_db=target, peaks=[(700, gain, width), (760, gain - 1, width), (5000, -3.3, 99)])
                    self.assertTrue(all(notch['gain_db'] <= 0 and 4 <= notch['q'] <= 25 for notch in report['notches']))
                    self.assertLessEqual(report['broadband_trim_db'], 0)
                    self.assertGreaterEqual(report['post_trim_fsm_db'], target - 1e-6)
                    self.assertEqual(report['post_notch_fsm_db'] < target - 1e-6,
                                     'BROADBAND_TRIM_REQUIRED' in report['flags'])
                    self.assertIn('PA_LOOP_STABLE', report['flags'])

    def test_residuals_belong_to_the_peaks_as_given(self):
        report = run()
        self.assertEqual([item['freq_hz'] for item in report['residual_peaks']], [400, 1250, 2800])
        self.assertAlmostEqual(-max(item['residual_db'] for item in report['residual_peaks']),
                               report['post_notch_fsm_db'])


class Flags(unittest.TestCase):
    def test_runaway_starts_at_0_db(self):
        self.assertIn('FEEDBACK_RUNAWAY_IMMINENT', run(peaks=[(1000, 0, 50)])['flags'])
        self.assertNotIn('FEEDBACK_RUNAWAY_IMMINENT', run(peaks=[(1000, -0.1, 50)])['flags'])

    def test_low_margin(self):
        self.assertIn('LOW_STABILITY_MARGIN_WARN', run()['flags'])
        self.assertNotIn('LOW_STABILITY_MARGIN_WARN', run(peaks=[(1000, -6, 50)])['flags'])

    def test_omni(self):
        self.assertIn('OMNI_MIC_HIGH_RING_RISK', run(polar_pattern='omnidirectional')['flags'])
        self.assertNotIn('OMNI_MIC_HIGH_RING_RISK', run()['flags'])

    def test_in_front_below_60_degrees(self):
        self.assertIn('MIC_IN_FRONT_OF_SPEAKER_WARN', run(angle_deg=59.9)['flags'])
        self.assertNotIn('MIC_IN_FRONT_OF_SPEAKER_WARN', run(angle_deg=60)['flags'])

    def test_more_than_6_notches(self):
        for count in (6, 7):
            peaks = [(500 * number, -5, 20) for number in range(1, count + 1)]
            self.assertEqual('EXCESSIVE_NOTCH_COUNT_WARN' in run(peaks=peaks)['flags'], count == 7)


class Presets(unittest.TestCase):
    def test_stable(self):
        report = pa.analyze(STABLE)
        self.assertEqual((report['notches'], report['broadband_trim_db'], report['flags']), ([], 0, ['PA_LOOP_STABLE']))
        self.assertGreater(report['headroom_db'], 0)

    def test_karaoke(self):
        report = pa.analyze(KARAOKE)
        self.assertEqual((len(report['notches']), report['broadband_trim_db']), (2, 0))
        self.assertGreaterEqual(report['post_notch_fsm_db'], 6)

    def test_omni(self):
        self.assertLessEqual({'FEEDBACK_RUNAWAY_IMMINENT', 'OMNI_MIC_HIGH_RING_RISK'}, set(pa.analyze(OMNI)['flags']))

    def test_panel(self):
        report = pa.analyze(PANEL)
        self.assertEqual((report['inputs']['nom'], report['notches_needed'], len(report['notches'])), (4, 10, 8))
        self.assertLessEqual({'EXCESSIVE_NOTCH_COUNT_WARN', 'BROADBAND_TRIM_REQUIRED'}, set(report['flags']))
        self.assertLess(report['broadband_trim_db'], 0)

    def test_unsafe_ones_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(pa.PaFeedbackNotchError):
                pa.analyze(name)

    def test_list(self):
        self.assertEqual({item['name']: item['refused'] for item in pa.list_presets()},
                         {**dict.fromkeys(SAFE, False), **dict.fromkeys(UNSAFE, True)})

    def test_defaults(self):
        values = {name: value for name, value in pa.PRESETS[KARAOKE].items() if name not in ('description', 'nom')}
        inputs = pa.analyze(**values)['inputs']
        self.assertEqual({name: inputs[name] for name in pa.DEFAULTS}, pa.DEFAULTS)


class Refusals(unittest.TestCase):
    def refused(self, name, *bad):
        for value in bad:
            with self.subTest(value=repr(value)[:40]), self.assertRaisesRegex(pa.PaFeedbackNotchError, name):
                run(**{name: value})

    def test_is_a_value_error(self):
        self.assertTrue(issubclass(pa.PaFeedbackNotchError, ValueError))

    def test_positive_boost(self):
        self.refused('allow_positive_notch_boost', True, 1, None, 'no')

    def test_d0(self):
        self.refused('d0_m', 0, -1)

    def test_d1(self):
        self.refused('d1_m', 0, -1)

    def test_d2(self):
        self.refused('d2_m', 0, -1)

    def test_ds(self):
        self.refused('ds_m', 0, -1)

    def test_volume(self):
        self.refused('room_volume_m3', 0, -1)

    def test_rt60(self):
        self.refused('rt60_s', 0, -1)

    def test_nom(self):
        self.refused('nom', 0, -1, 1.5, True, math.nan)

    def test_target(self):
        self.refused('target_fsm_db', 2.99, 0, -6)

    def test_max_notches(self):
        self.refused('max_notches', 0, 13, 2.0, True)

    def test_cut_depth(self):
        self.refused('max_notch_cut_db', 0.01, 6)

    def test_highpass(self):
        self.refused('vocal_hpf_hz', 39.9, 300.1)

    def test_limiter(self):
        self.refused('limiter_db', 0, -0.09, -12.1, 3)

    def test_pattern(self):
        self.refused('polar_pattern', 'figure8', '', None, 1, ['cardioid'])

    def test_angle(self):
        self.refused('angle_deg', -1, 180.1)

    def test_nan_infinity_bool_and_text_everywhere(self):
        for name in pa.LIMITS:
            self.refused(name, *BAD_NUMBERS)

    def test_peak_list(self):
        self.refused('peaks', [], None, 'text', [1], [(1, 2)], [(1000, -3, 50, 1)])

    def test_peak_values(self):
        self.refused('peaks', [(0, -3, 50)], [(-5, -3, 50)], [(1000, -3, 0)], [(1000, -3, -1)])
        for bad in BAD_NUMBERS:
            self.refused('peaks', [(bad, -3, 50)], [(1000, bad, 50)], [(1000, -3, bad)])

    def test_unknown_missing_and_preset(self):
        for call in (lambda: run(surprise=1), lambda: pa.analyze(polar_pattern='cardioid'), lambda: pa.analyze('nope')):
            self.assertRaises(pa.PaFeedbackNotchError, call)

    def test_limits_themselves_are_allowed(self):
        for name, values in {'target_fsm_db': (3,), 'max_notches': (1, 12), 'max_notch_cut_db': (0,), 'angle_deg': (0, 180),
                             'vocal_hpf_hz': (40, 300), 'limiter_db': (-12, -0.1), 'nom': (1,)}.items():
            for value in values:
                self.assertEqual(run(**{name: value})['inputs'][name], value)


class Camilla(unittest.TestCase):
    def test_linter_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            found = lint_dsp_config(parse_yaml(pa.emit_yaml(pa.analyze(name))))
            self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []), name)

    def test_linter_is_clean_at_the_limits(self):
        for hpf in (40, 300):
            for limiter in (-12, -0.1):
                pa.emit_yaml(pa.analyze(PANEL, vocal_hpf_hz=hpf, limiter_db=limiter, max_notches=12))

    def test_yaml_is_the_configuration(self):
        for name in SAFE:
            report = pa.analyze(name)
            self.assertEqual(parse_yaml(pa.emit_yaml(report)), pa.build_camilladsp_config(report))

    def test_highpass_first_and_limiter_last(self):
        for name in SAFE:
            config = pa.build_camilladsp_config(pa.analyze(name))
            for step in config['pipeline'][1:]:
                kinds = [config['filters'][item]['type'] for item in step['names']]
                self.assertEqual((kinds[0], kinds[-1], kinds.count('Limiter')), ('BiquadCombo', 'Limiter', 1))

    def test_highpass_and_limiter_values(self):
        filters = pa.build_camilladsp_config(run(vocal_hpf_hz=120, limiter_db=-3))['filters']
        self.assertEqual(filters['vocal_highpass']['parameters'], {'type': 'ButterworthHighpass', 'freq': 120, 'order': 4})
        self.assertEqual(filters['output_limiter']['parameters']['clip_limit'], -3)

    def test_trim_only_if_required(self):
        self.assertNotIn('broadband_trim', pa.build_camilladsp_config(run())['filters'])
        report = pa.analyze(PANEL)
        self.assertEqual(pa.build_camilladsp_config(report)['filters']['broadband_trim']['parameters']['gain'],
                         report['broadband_trim_db'])

    def test_tampered_boost_is_refused(self):
        for key, value in (('gain_db', 3.0), ('gain_db', math.nan)):
            report = run()
            report['notches'][0][key] = value
            self.assertRaises(pa.PaFeedbackNotchError, pa.emit_yaml, report)


class CommandLine(unittest.TestCase):
    def refused(self, *args):
        found = cli(*args)
        self.assertEqual((found.returncode, found.stdout), (2, ''), args)
        self.assertIn('error:', found.stderr)
        self.assertNotIn('Traceback', found.stderr)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            self.refused('--preset', name)
            self.refused('--preset', name, '--emit-yaml')

    def test_unknown_preset(self):
        self.refused('--preset', 'nope')

    def test_every_unsafe_option(self):
        for option, value in (('--d0-m', '0'), ('--d1-m', '0'), ('--d2-m', '-1'), ('--ds-m', '0'), ('--rt60-s', '0'),
                              ('--room-volume-m3', '0'), ('--nom', '0'), ('--target-fsm-db', '2.9'), ('--max-notches', '13'),
                              ('--max-notch-cut-db', '1'), ('--vocal-hpf-hz', '39'), ('--limiter-db', '0'),
                              ('--polar-pattern', 'x'), ('--angle-deg', '181'), ('--d1-m', 'nan'), ('--rt60-s', 'inf'),
                              ('--peak', '0,-3,50'), ('--peak', '1000,-3,0'), ('--peak', '1000')):
            self.refused(option, value)

    def test_json_for_every_safe_preset(self):
        for name in SAFE:
            found = cli('--preset', name, '--json')
            self.assertEqual((found.returncode, json.loads(found.stdout)), (0, pa.analyze(name) | {
                'inputs': json.loads(json.dumps(pa.analyze(name)['inputs']))}))

    def test_json_with_yaml(self):
        report = json.loads(cli('--json', '--emit-yaml').stdout)
        self.assertEqual(report['camilladsp_yaml'], pa.emit_yaml(run()))

    def test_emit_yaml(self):
        found = cli('--preset', PANEL, '--emit-yaml')
        self.assertEqual((found.returncode, found.stdout), (0, pa.emit_yaml(pa.analyze(PANEL))))

    def test_list_presets(self):
        found = cli('--list-presets')
        self.assertEqual(found.returncode, 0)
        self.assertEqual([line.split(':')[0] for line in found.stdout.splitlines()], list(pa.PRESETS))

    def test_text_and_own_values(self):
        found = cli('--peak', '800,-1.5,50', '--nom', '2')
        self.assertEqual(found.returncode, 0)
        self.assertIn('with other nom, peaks', found.stdout)
        self.assertIn('800.0 Hz   -4.50 dB  Q 16.00', found.stdout)


class Page(unittest.TestCase):
    def test_every_example_is_what_the_command_prints(self):
        parts = (ROOT / 'docs/pa-feedback-notch-engine.md').read_text().split('```sh\n')[1:]
        checked = 0
        for part in parts:
            command, _, rest = part.partition('\n```')
            if '```text\n' not in rest or not command.startswith('python3 -m garage_audio.pa_feedback_notch_engine'):
                continue
            wanted = rest.split('```text\n')[1].split('```')[0].splitlines()
            found = cli(*command.replace('\\\n', ' ').split()[3:])
            printed = (found.stdout + found.stderr).splitlines()
            for line in wanted:
                if line != '...':
                    self.assertIn(line, printed)
            checked += 1
        self.assertGreaterEqual(checked, 4)


if __name__ == '__main__':
    unittest.main()
