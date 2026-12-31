"""PA announcement ducking engine. Synthetic: no audio device, network or host is used."""
import contextlib
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import pa_announcement_ducking_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402
from garage_audio.feedback_margin_advisor import audit_feedback_margin  # noqa: E402

MODULE = 'garage_audio.pa_announcement_ducking_engine'
GUIDE = ROOT / 'docs/pa-announcement-ducking-engine.md'
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', None, [], {}, 1j, 10 ** 400)
RISK = 'omnidirectional_mic_feedback_howl_risk'
VERDICTS = {
    'tts_door_alert_over_workshop_music': 'PASS', 'backyard_cookout_announcement_duck': 'PASS',
    'workbench_cardioid_intercom_safe': 'PASS', RISK: 'FEEDBACK_RISK',
    'unsafe_positive_duck_gain': 'REFUSED', 'unsafe_low_feedback_margin': 'REFUSED'}
SAFE = [name for name, verdict in VERDICTS.items() if verdict != 'REFUSED']
UNSAFE = [name for name, verdict in VERDICTS.items() if verdict == 'REFUSED']


def lin(level):
    return 10 ** (level / 20)


def ducking(**values):
    return {'music_lufs': -20.0, 'music_peak_dbfs': -6.0, 'speech_lufs': -18.0, 'speech_peak_dbfs': -6.0, **values}


def mic(**values):
    return {'d0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0, 'ds_m': 0.5, **values}


def profile(live_mic=None, filters=None, **values):
    return {'ducking': ducking(**values), **({'live_mic': live_mic} if live_mic is not None else {}),
            **({'filters': filters} if filters is not None else {})}


def run(*args, stdin=None):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, input=stdin, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=60,
                          **({'stdin': subprocess.DEVNULL} if stdin is None else {}))


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(engine.AnnouncementEngineError) as caught:
            function(*args, **kwargs)
        self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        return caught.exception

    def refused_profile(self, start, value):
        """Refused by the function, and with exit code 2 by the command."""
        self.refused(start, engine.analyze, value)
        done = run('--input', '-', '--json', stdin=json.dumps(value))
        self.assertEqual((done.returncode, done.stderr), (2, ''))
        self.assertTrue(json.loads(done.stdout)['error']['message'].startswith(start), done.stdout)


class DuckingTests(Case):
    def test_snr_duck_by_hand(self):
        self.assertAlmostEqual(engine.snr_duck_db(-20, -18, 12), -10, 12)

    def test_default_target_is_12_db(self):
        self.assertEqual(engine.snr_duck_db(-20, -18), engine.snr_duck_db(-20, -18, 12))

    def test_quiet_music_is_never_turned_up(self):
        self.assertEqual(engine.snr_duck_db(-50, -18, 12), 0)
        report = engine.analyze(profile(music_lufs=-50.0, music_peak_dbfs=-36.0))['ducking']
        self.assertEqual(report['duck_db'], 0)
        self.assertAlmostEqual(report['achieved_snr_db'], 32)

    def test_louder_music_needs_as_much_more_duck(self):
        self.assertAlmostEqual(engine.snr_duck_db(-14, -18) - engine.snr_duck_db(-20, -18), -6, 12)

    def test_peak_duck_by_hand(self):
        self.assertAlmostEqual(engine.peak_duck_db(-6, -6, -1), 20 * math.log10(lin(-1) - lin(-6)) + 6, 12)

    def test_peak_duck_fills_the_room_exactly(self):
        duck = engine.peak_duck_db(0, -3, -1)
        self.assertLess(duck, 0)
        self.assertAlmostEqual(lin(-3) + lin(duck), lin(-1), 12)

    def test_peak_duck_is_never_a_boost(self):
        self.assertEqual(engine.peak_duck_db(-40, -20, -1), 0)

    def test_peak_duck_without_room(self):
        self.assertIsNone(engine.peak_duck_db(-6, -3, -6))
        self.assertIsNone(engine.peak_duck_db(-6, -3, -3))

    def test_peak_sum_is_correlated(self):
        self.assertAlmostEqual(engine.peak_sum_dbfs(-6, -6), -6 + 20 * math.log10(2), 12)

    def test_grid_is_cut_only_and_clip_free(self):
        count = 0
        for music_peak in (0.0, -3.0, -12.0):
            for speech_peak in (-1.0, -6.0, -14.0):
                for limiter in (-0.1, -1.0, -6.0, -12.0):
                    for music in (-8.0, -20.0, -40.0):
                        report = engine.analyze(profile(music_peak_dbfs=music_peak, speech_peak_dbfs=speech_peak,
                                                        limiter_dbfs=limiter, music_lufs=music))['ducking']
                        self.assertLessEqual(report['duck_db'], 0)
                        if report['problem'] is None:
                            count += 1
                            total = lin(speech_peak) + lin(music_peak + report['duck_db'])
                            self.assertLessEqual(total, lin(limiter) + 1e-6)
                            self.assertGreaterEqual(report['achieved_snr_db'], 12 - 1e-6)
        self.assertGreater(count, 50)

    def test_the_deeper_duck_wins(self):
        by_snr = engine.analyze(profile())['ducking']
        self.assertEqual(by_snr['duck_db'], by_snr['duck_snr_db'])
        by_peak = engine.analyze(profile(music_lufs=-40.0, music_peak_dbfs=0.0))['ducking']
        self.assertEqual(by_peak['duck_db'], by_peak['duck_peak_db'])
        self.assertAlmostEqual(by_peak['limiter_headroom_db'], 0, 5)

    def test_a_given_duck_can_only_deepen(self):
        self.assertAlmostEqual(engine.analyze(profile(duck_db=-20.0))['ducking']['duck_db'], -20)
        self.assertAlmostEqual(engine.analyze(profile(duck_db=-2.0))['ducking']['duck_db'], -10)

    def test_achieved_snr_and_headroom(self):
        report = engine.analyze(profile())['ducking']
        self.assertAlmostEqual(report['achieved_snr_db'], 12)
        self.assertAlmostEqual(report['peak_sum_dbfs'], 20 * math.log10(lin(-6) + lin(-16)), 5)
        self.assertAlmostEqual(report['limiter_headroom_db'], -1 - report['peak_sum_dbfs'], 5)

    def test_speech_above_the_limiter_fails_without_a_configuration(self):
        report = engine.analyze(profile(speech_peak_dbfs=-6.0, limiter_dbfs=-9.0))
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertTrue(report['ducking']['speech_exceeds_limiter'])
        self.assertIsNone(report['dsp'])
        self.assertLessEqual(report['ducking']['duck_db'], 0)
        self.assertIn('3.0 dB', report['ducking']['advice'][0])

    def test_speech_at_the_limiter_fails(self):
        report = engine.analyze(profile(speech_peak_dbfs=-6.0, limiter_dbfs=-6.0))
        self.assertEqual((report['verdict'], report['ducking']['problem']), ('FAIL', 'duck_too_deep'))

    def test_no_configuration_is_refused(self):
        error = self.refused('ducking', engine.dsp_config, profile(limiter_dbfs=-9.0))
        self.assertEqual(error.code, 'no_safe_config')

    def test_hot_speech_warns(self):
        good = {'speech_reference_spl_dba': 80.0}
        self.assertEqual(engine.analyze(profile(**good))['verdict'], 'PASS')
        self.assertEqual(engine.analyze(profile(speech_peak_dbfs=-5.9, **good))['verdict'], 'WARN')

    def test_speech_margin_limits(self):
        for ambient, verdict in ((55.0, 'PASS'), (55.5, 'WARN'), (60.0, 'WARN'), (60.5, 'FAIL')):
            with self.subTest(ambient=ambient):
                report = engine.analyze(profile(speech_reference_spl_dba=70.0, ambient_dba=ambient))
                self.assertEqual(report['verdict'], verdict)
                self.assertEqual(report['ducking']['speech_margin']['margin_db'], 70 - ambient)


class EnvelopeTests(Case):
    def test_points(self):
        found = engine.duck_envelope(-10, 50, 1500, 800, 4000)
        self.assertEqual([(item['time_ms'], item['gain_db']) for item in found['points']],
                         [(0, 0), (50, -10), (5550, -10), (6350, 0)])

    def test_duck_is_complete_while_speech_plays(self):
        found = engine.duck_envelope(-10, 50, 0, 800, 4000)
        for time in (found['speech_start_ms'], 2000, found['speech_end_ms']):
            self.assertAlmostEqual(engine.envelope_gain_db(found, time), -10)

    def test_ramps_are_linear_in_db(self):
        found = engine.duck_envelope(-10, 100, 0, 200, 1000)
        self.assertAlmostEqual(engine.envelope_gain_db(found, 50), -5)
        self.assertAlmostEqual(engine.envelope_gain_db(found, 1200), -5)

    def test_outside_is_unity(self):
        found = engine.duck_envelope(-10)
        self.assertEqual([engine.envelope_gain_db(found, time) for time in (-1, found['total_ms'], 1e9)], [0, 0, 0])

    def test_zero_times(self):
        found = engine.duck_envelope(-10, 0, 0, 0, 100)
        self.assertEqual([engine.envelope_gain_db(found, time) for time in (0, 99, 100)], [-10, -10, 0])

    def test_never_positive(self):
        found = engine.duck_envelope(-7.3)
        self.assertTrue(all(-7.3 <= engine.envelope_gain_db(found, time) <= 0 for time in range(0, 7000, 7)))


class FeedbackTests(Case):
    def test_pag_by_hand(self):
        self.assertAlmostEqual(engine.potential_acoustic_gain_db(8, 4, 5, 0.5, 2, 6, 4.8),
                               20 * math.log10(8 * 4 / (5 * 0.5)) - 10 * math.log10(2) - 6 + 4.8, 12)

    def test_nag_by_hand(self):
        self.assertAlmostEqual(engine.needed_acoustic_gain_db(8, 2), 20 * math.log10(4), 12)
        self.assertEqual(engine.needed_acoustic_gain_db(2, 2), 0)

    def change(self, **values):
        base = mic()
        return engine.potential_acoustic_gain_db(**{**base, **values}) - engine.potential_acoustic_gain_db(**base)

    def test_twice_the_microphones_cost_3_db(self):
        self.assertAlmostEqual(self.change(nom=2), -3.0103, 4)

    def test_half_of_ds_gains_6_db(self):
        self.assertAlmostEqual(self.change(ds_m=0.25), 6.0206, 4)

    def test_microphone_farther_from_the_loudspeaker_gains_6_db(self):
        """D1 is above the fraction bar. The other way round, a microphone in front of the loudspeaker would pass."""
        self.assertAlmostEqual(self.change(d1_m=8.0), 6.0206, 4)

    def test_listener_farther_from_the_loudspeaker_costs_6_db(self):
        self.assertAlmostEqual(self.change(d2_m=10.0), -6.0206, 4)

    def test_fsm_and_credit_count_one_to_one(self):
        self.assertAlmostEqual(self.change(fsm_db=9.0), -3)
        self.assertAlmostEqual(self.change(directivity_credit_db=4.8), 4.8)

    def test_agrees_with_the_feedback_margin_advisor(self):
        for ds, d1, d2, nom in ((0.5, 4.0, 5.0, 1), (1.0, 1.5, 6.0, 3)):
            other = audit_feedback_margin(d0_m=8.0, d1_m=d1, d2_m=d2, ds_m=ds, nom=nom, fsm_db=6.0, ead_m=2.0,
                                          polar_pattern='omni').to_dict()
            self.assertAlmostEqual(engine.potential_acoustic_gain_db(8.0, d1, d2, ds, nom), other['pag_db'], 5)
            self.assertAlmostEqual(engine.needed_acoustic_gain_db(8.0, 2.0), other['nag_db'], 5)

    def judged(self, headroom, **values):
        """The report of a layout with this headroom, reached with Ds."""
        pag = engine.potential_acoustic_gain_db(**mic(), **values)
        ds = 0.5 * 10 ** ((pag - engine.needed_acoustic_gain_db(8, 2) - headroom) / 20)
        return engine.analyze(profile(mic(ds_m=ds, **values)))['feedback']

    def test_verdict_limits(self):
        for headroom, verdict in ((3.01, 'PASS'), (2.99, 'WARN'), (0.01, 'WARN'), (-0.01, 'FEEDBACK_RISK')):
            with self.subTest(headroom=headroom):
                found = self.judged(headroom)
                self.assertAlmostEqual(found['feedback_headroom_db'], headroom, 5)
                self.assertEqual(found['verdict'], verdict)

    def test_pag_below_nag_is_a_risk_with_advice(self):
        report = engine.analyze(engine.get_preset(RISK))
        found = report['feedback']
        self.assertLess(found['pag_db'], found['nag_db'])
        self.assertEqual(report['verdict'], 'FEEDBACK_RISK')
        text = ' '.join(found['advice'])
        for part in ('reduce Ds', 'cardioid', 'open microphones', 'increase D1'):
            self.assertIn(part, text)

    def test_the_advised_ds_passes(self):
        value = engine.get_preset(RISK)
        value['live_mic']['ds_m'] = 0.07
        self.assertEqual(engine.analyze(value)['feedback']['verdict'], 'PASS')

    def test_low_fsm_warns(self):
        self.assertEqual(engine.analyze(profile(mic(fsm_db=6.0)))['feedback']['verdict'], 'PASS')
        for fsm in (3.0, 5.9):
            found = engine.analyze(profile(mic(fsm_db=fsm)))['feedback']
            self.assertEqual(found['verdict'], 'WARN')
            self.assertIn('stability margin', found['advice'][-1])

    def test_low_fsm_does_not_hide_a_risk(self):
        self.assertEqual(self.judged(-5, fsm_db=3.0)['verdict'], 'FEEDBACK_RISK')

    def test_microphone_is_optional(self):
        self.assertIsNone(engine.analyze(profile())['feedback'])

    def test_feedback_risk_outranks_a_ducking_failure(self):
        report = engine.analyze(profile(engine.get_preset(RISK)['live_mic'], limiter_dbfs=-9.0))
        self.assertEqual((report['ducking']['verdict'], report['verdict']), ('FAIL', 'FEEDBACK_RISK'))


class RefusalTests(Case):
    def test_positive_duck(self):
        self.refused_profile('ducking.duck_db', profile(duck_db=0.1))

    def test_positive_notch_gain(self):
        self.refused_profile('filters.notches[0].gain_db', profile(
            filters={'notches': [{'freq_hz': 1000.0, 'q': 12.0, 'gain_db': 0.1}]}))

    def test_wide_notch(self):
        self.refused_profile('filters.notches[0].q', profile(
            filters={'notches': [{'freq_hz': 1000.0, 'q': 9.99, 'gain_db': -3.0}]}))

    def test_limiter_too_high(self):
        self.refused_profile('ducking.limiter_dbfs', profile(limiter_dbfs=-0.09))

    def test_limiter_too_low(self):
        self.refused_profile('ducking.limiter_dbfs', profile(limiter_dbfs=-12.1))

    def test_limiter_ends_are_allowed(self):
        for limiter in (-0.1, -12.0):
            engine.validate_profile(profile(limiter_dbfs=limiter))

    def test_hot_speech(self):
        self.refused_profile('ducking.speech_peak_dbfs', profile(speech_peak_dbfs=-0.9))

    def test_distances(self):
        for name in ('d0_m', 'd1_m', 'd2_m', 'ds_m', 'ead_m'):
            for value in (0, -1.0):
                with self.subTest(name=name, value=value):
                    self.refused(f'live_mic.{name}', engine.analyze, profile(mic(**{name: value})))

    def test_zero_distance_on_the_command_line(self):
        self.refused_profile('live_mic.d1_m', profile(mic(d1_m=0)))

    def test_open_microphones(self):
        for value in (0, -1, 1.5, 33, True, '1', None):
            with self.subTest(value=value):
                self.refused('live_mic.nom', engine.analyze, profile(mic(nom=value)))

    def test_no_open_microphone_on_the_command_line(self):
        self.refused_profile('live_mic.nom', profile(mic(nom=0)))

    def test_low_fsm(self):
        self.refused_profile('live_mic.fsm_db', profile(mic(fsm_db=2.99)))

    def test_negative_credit(self):
        self.refused('live_mic.directivity_credit_db', engine.analyze, profile(mic(directivity_credit_db=-0.1)))

    def test_negative_times(self):
        for name in ('attack_ms', 'hold_ms', 'release_ms', 'announcement_ms'):
            with self.subTest(name=name):
                self.refused(f'ducking.{name}', engine.analyze, profile(**{name: -1.0}))

    def test_negative_time_on_the_command_line(self):
        self.refused_profile('ducking.attack_ms', profile(attack_ms=-1))

    def test_low_highpass(self):
        self.refused_profile('filters.speech_hpf_hz', profile(filters={'speech_hpf_hz': 99.0}))

    def test_not_numbers(self):
        for name in engine.LIMITS:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.refused(name, engine.check_number, name, value)

    def test_not_numbers_in_every_ducking_field(self):
        for name in engine.validate_profile(profile())['ducking']:
            for value in (math.nan, True, '1', None):
                with self.subTest(name=name, value=value):
                    self.refused(f'ducking.{name}', engine.analyze, profile(**{name: value}))

    def test_unknown_fields(self):
        for value in ({**profile(), 'x': 1}, profile(x=1), profile(mic(x=1)), profile(filters={'x': 1}),
                      profile(filters={'notches': [{'freq_hz': 500.0, 'q': 12.0, 'gain_db': -3.0, 'x': 1}]})):
            with self.subTest(value=value):
                with self.assertRaises(engine.AnnouncementEngineError) as caught:
                    engine.analyze(value)
                self.assertEqual(caught.exception.code, 'unknown_field')

    def test_unknown_field_on_the_command_line(self):
        self.refused_profile('ducking: unknown field', profile(makeup_gain_db=3.0))

    def test_missing_fields(self):
        for name in ducking():
            value = profile()
            del value['ducking'][name]
            self.refused(f'ducking.{name}: is missing', engine.analyze, value)
        self.refused('live_mic.d0_m: is missing', engine.analyze, profile({}))
        self.refused('ducking: is missing', engine.analyze, {})

    def test_wrong_shapes(self):
        for value in (None, [], 'x', 1, {'ducking': []}, {**profile(), 'live_mic': None},
                      {**profile(), 'filters': []}, profile(filters={'notches': {}}), {**profile(), 'label': ''},
                      profile(filters={'sample_rate_hz': 48000.0})):
            with self.subTest(value=value), self.assertRaises(engine.AnnouncementEngineError):
                engine.analyze(value)

    def test_too_many_notches(self):
        notch = {'freq_hz': 1000.0, 'q': 12.0, 'gain_db': -3.0}
        self.refused('filters.notches', engine.validate_notches, [notch] * 9)


class ConfigTests(Case):
    def test_every_safe_preset_is_clean(self):
        for name in SAFE:
            with self.subTest(name=name):
                config = engine.dsp_config(engine.get_preset(name))['config']
                for options in ({}, {'speaker_mode': 'stereo'}):
                    lint = lint_dsp_config(config, **options)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_extreme_profiles_are_clean(self):
        notches = [{'freq_hz': 100.0 * 1.8 ** step, 'q': 100.0, 'gain_db': -24.0} for step in range(8)]
        for value in (profile(music_lufs=-60.0, music_peak_dbfs=-60.0), profile(duck_db=-60.0),
                      profile(filters={'notches': notches, 'speech_hpf_hz': 400.0, 'sample_rate_hz': 44100})):
            lint = lint_dsp_config(engine.dsp_config(value)['config'])
            self.assertEqual((lint['violations'], lint['warnings']), ([], []))

    def test_response_is_cut_only(self):
        for name in SAFE:
            config = engine.dsp_config(engine.get_preset(name))['config']
            for output in analyze_chain_response(config)['channels']:
                self.assertLessEqual(output['peak_gain_db'], 0.001)

    def test_music_and_speech_get_the_same_trim(self):
        built = engine.dsp_config(profile())
        gains = {source['gain'] for row in built['config']['mixers']['announcement_mix']['mapping']
                 for source in row['sources']}
        self.assertEqual(gains, {built['mix_trim_db']})
        self.assertLessEqual(lin(built['mix_trim_db']) * (1 + lin(-10)), 1)

    def test_configured_duck_is_not_weaker_than_the_calculated_one(self):
        value = profile(music_lufs=-40.0, music_peak_dbfs=0.0)
        exact = engine.peak_duck_db(0, -6, -1)
        gain = engine.dsp_config(value)['config']['filters']['music_duck']['parameters']['gain']
        self.assertLessEqual(gain, exact)
        self.assertAlmostEqual(gain, exact, 3)

    def test_filters_act_on_the_speech_only(self):
        config = engine.dsp_config(engine.get_preset('workbench_cardioid_intercom_safe'))['config']
        self.assertEqual(config['pipeline'][0], {'type': 'Filter', 'channels': [0, 1], 'names': ['music_duck']})
        self.assertEqual(config['pipeline'][1]['channels'], [2])
        self.assertEqual(config['pipeline'][1]['names'], ['speech_highpass', 'speech_notch_1'])

    def test_limiter_is_last(self):
        config = engine.dsp_config(profile(limiter_dbfs=-2.0))['config']
        self.assertEqual(config['pipeline'][-1]['names'], ['output_limiter'])
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -2.0)

    def test_yaml(self):
        text = engine.dsp_config(profile())['yaml']
        self.assertIn('hw:CAPTURE_PLACEHOLDER', text)
        self.assertIn('hw:PLAYBACK_PLACEHOLDER', text)
        self.assertIn('      gain: -10.0\n', text)
        self.assertNotIn('HOWLING', text)
        self.assertIn('HOWLING', engine.dsp_config(engine.get_preset(RISK))['yaml'])

    def test_yaml_has_no_exponents(self):
        self.assertEqual(engine.to_yaml({'a': 1e-05, 'b': [True, 'x']}), 'a: 0.00001\nb: [true, "x"]')
        self.refused('yaml', engine.to_yaml, {'a': math.nan})


class PresetTests(Case):
    def test_verdicts(self):
        self.assertEqual({row['name']: row['verdict'] for row in engine.list_presets()['presets']}, VERDICTS)

    def test_safe_presets_have_safe_speech_peaks(self):
        for name in SAFE:
            self.assertLessEqual(engine.PRESETS[name]['ducking']['speech_peak_dbfs'], -6)

    def test_presets_are_copies(self):
        engine.get_preset(RISK)['live_mic']['nom'] = 1
        self.assertEqual(engine.get_preset(RISK)['live_mic']['nom'], 3)

    def test_unknown_preset(self):
        for name in ('nope', None, []):
            self.refused('preset', engine.get_preset, name)

    def test_input_is_not_changed(self):
        value = profile(mic())
        before = json.dumps(value)
        engine.analyze(value)
        self.assertEqual(json.dumps(value), before)


class CommandTests(Case):
    def test_exit_codes_and_json(self):
        for name in SAFE:
            with self.subTest(name=name):
                done = run('--preset', name, '--json')
                self.assertEqual((done.returncode, done.stderr), (int(name == RISK), ''))
                self.assertEqual(json.loads(done.stdout), engine.analyze(engine.get_preset(name)))

    def test_unsafe_presets_exit_with_2(self):
        for name in UNSAFE:
            for option in ((), ('--json',), ('--yaml',)):
                with self.subTest(name=name, option=option):
                    done = run('--preset', name, *option)
                    self.assertEqual(done.returncode, 2)
                    if option == ('--json',):
                        self.assertEqual(json.loads(done.stdout)['error']['code'], 'invalid_parameter')
                    else:
                        self.assertEqual((done.stdout, done.stderr.count('\n')), ('', 1))

    def test_yaml(self):
        for name in SAFE:
            done = run('--preset', name, '--yaml')
            self.assertEqual(done.returncode, int(name == RISK))
            self.assertEqual(done.stdout, engine.dsp_config(engine.get_preset(name))['yaml'])

    def test_yaml_without_a_safe_configuration(self):
        done = run('--input', '-', '--yaml', stdin=json.dumps(profile(limiter_dbfs=-9.0)))
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn('speech_exceeds_limiter', done.stderr)

    def test_failing_ducking_exits_with_1(self):
        for option in ((), ('--json',)):
            self.assertEqual(run('--input', '-', *option, stdin=json.dumps(profile(limiter_dbfs=-9.0))).returncode, 1)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'setup.json')
            path.write_text(json.dumps(profile()), encoding='utf-8')
            self.assertEqual(run('--input', str(path)).returncode, 0)
            self.assertEqual(run('--input', str(path) + '.missing').returncode, 2)

    def test_bad_json(self):
        for text in ('', '{', '{"ducking": NaN}', '{"a": 1, "a": 2}', '[' * 20 + ']' * 20, '[' * 60_000,
                     ' ' * (engine.MAX_INPUT_BYTES + 1)):
            with self.subTest(text=text[:20]):
                self.refused('input', engine.parse_json, text.encode())
        self.refused('input', engine.parse_json, b'\xff')

    def test_usage_errors(self):
        for args in ((), ('--nope',), ('--preset', 'nope'), ('--preset', RISK, '--list-presets'),
                     ('--preset', RISK, '--json', '--yaml'), ('--list-presets', '--yaml')):
            with self.subTest(args=args):
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors):
                    try:
                        code = engine.main(list(args))
                    except SystemExit as stop:
                        code = stop.code
                self.assertEqual((code, errors.getvalue().count('\n')), (2, 1))

    def test_list_presets(self):
        done = run('--list-presets', '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, engine.list_presets()))
        self.assertEqual(len(run('--list-presets').stdout.splitlines()), len(VERDICTS))


class GuideTests(Case):
    def test_examples_are_real(self):
        """Every command of the guide prints what stands below it."""
        text = GUIDE.read_text(encoding='utf-8')
        setup = re.search(r'```json\n(.*?)```', text, re.S).group(1)
        pairs = re.findall(r'```sh\n(python3 [^\n]*)\n```\n\n```(?:text|yaml)\n(.*?)```', text, re.S)
        self.assertGreaterEqual(len(pairs), 5)
        for command, expected in pairs:
            with self.subTest(command=command), tempfile.TemporaryDirectory() as folder:
                path = Path(folder, 'setup.json')
                path.write_text(setup, encoding='utf-8')
                line, _, tail = command.partition(';')
                args = [str(path) if part == 'setup.json' else part for part in shlex.split(line)[3:]]
                done = run(*args)
                ending = f'exit {done.returncode}\n' if tail else ''
                self.assertEqual(done.stderr + done.stdout + ending, expected)

    def test_presets_and_limits_are_documented(self):
        text = GUIDE.read_text(encoding='utf-8')
        for name in (*VERDICTS, '-12.0 to -0.1 dBFS', '0.7071'):
            self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
