"""Tests of the measurement sweep validity engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import measurement_sweep_validity_engine as engine
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.measurement_sweep_validity_engine'
DOC = ROOT / 'docs' / 'measurement-sweep-validity-engine.md'
CLEAN = 'quiet_garage_umik1_clean_valid'
HVAC = 'hvac_rumble_low_snr_sub_masked_avg_needed'
BUZZ = 'garage_door_buzz_thd_masked_partial'
PORTED = 'ported_sub_quiet_night_averaged_valid'
CLIPPED = 'clipped_mic_and_short_sweep_invalid'
SAFE = (CLEAN, HVAC, BUZZ, PORTED, CLIPPED)
UNSAFE = ('unsafe_sweep_minus6dbfs_ceiling_violation', 'unsafe_identify_minus10dbfs_violation')


def band(sweep=80.0, noise=40.0, thd=1.0):
    return {'sweep_spl_db': sweep, 'noise_floor_spl_db': noise, 'thd_pct': thd}


def request(*bands, **more):
    """A clean request with these bands, from the lowest up; without any, all nine are clean."""
    bands = bands or [band()] * 9
    return {'sweep_level_dbfs': -18.0, 'mic_peak_input_dbfs': -14.0, 'sweep_duration_s': 10.0, 'room_rt60_s': 1.0,
            'octave_bands': dict(zip(engine.BANDS_HZ, copy.deepcopy(list(bands)))), **more}


def run_cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def run_main(*args):
    """(exit status, stdout, stderr) without a new process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Snr(unittest.TestCase):
    def test_averaging_gain(self):
        for count, gain in ((1, 0.0), (2, 3.010299957), (4, 6.020599913), (10, 10.0), (16, 12.041199827)):
            with self.subTest(count=count):
                self.assertAlmostEqual(engine.averaging_gain_db(count), gain, places=8)

    def test_effective_snr_is_raw_plus_gain(self):
        for count in (1, 2, 4, 10, 16, 64):
            with self.subTest(count=count):
                item = engine.analyze(request(band(70, 55), synchronous_averages=count))['bands'][0]
                self.assertEqual(item['raw_snr_db'], 15.0)
                self.assertAlmostEqual(item['effective_snr_db'], 15 + 10 * math.log10(count), places=4)

    def test_averages_leave_raw_snr_level_and_thd_alone(self):
        one, many = (engine.analyze(request(synchronous_averages=count)) for count in (1, 16))
        self.assertEqual(one['inputs']['sweep_level_dbfs'], many['inputs']['sweep_level_dbfs'])
        for key in ('raw_snr_db', 'thd_pct'):
            self.assertEqual([item[key] for item in one['bands']], [item[key] for item in many['bands']])

    def test_negative_raw_snr(self):
        self.assertEqual(engine.analyze(request(band(40, 60)))['bands'][0]['raw_snr_db'], -20.0)

    def test_averages_make_a_band_trusted(self):
        for count, trusted in ((1, False), (3, False), (4, True)):
            with self.subTest(count=count):
                report = engine.analyze(request(band(70, 55), synchronous_averages=count))
                self.assertIs(report['bands'][0]['eq_trusted'], trusted)


class Mask(unittest.TestCase):
    def reasons(self, item, **more):
        found = engine.analyze(request(item, **more))['bands'][0]
        self.assertIs(found['eq_trusted'], not found['mask_reasons'])
        return found['mask_reasons']

    def test_clean_band(self):
        self.assertEqual(self.reasons(band()), [])

    def test_snr_of_exactly_20_is_trusted(self):
        self.assertEqual(self.reasons(band(60, 40)), [])

    def test_snr_just_below_20_is_masked(self):
        self.assertEqual(self.reasons(band(59.99, 40)), ['LOW_SNR'])

    def test_rounding_does_not_mask_20(self):
        self.assertLess(80.1 - 60.1, 20)
        self.assertEqual(self.reasons(band(80.1, 60.1)), [])

    def test_ten_averages_reach_exactly_20(self):
        self.assertEqual(self.reasons(band(50, 40), synchronous_averages=10), [])

    def test_thd_of_exactly_5_is_trusted(self):
        self.assertEqual(self.reasons(band(thd=5.0)), [])

    def test_thd_just_above_5_is_masked(self):
        self.assertEqual(self.reasons(band(thd=5.01)), ['HIGH_THD'])

    def test_averages_do_not_help_thd(self):
        self.assertEqual(self.reasons(band(thd=9), synchronous_averages=64), ['HIGH_THD'])

    def test_every_reason_is_listed(self):
        self.assertEqual(self.reasons(band(45, 40, 9), mic_peak_input_dbfs=0, sweep_duration_s=1),
                         ['LOW_SNR', 'HIGH_THD', 'MIC_CLIPPED', 'SWEEP_TOO_SHORT'])

    def test_masks_are_per_band(self):
        report = engine.analyze(request(band(50, 40), band(thd=8), band(), band()))
        self.assertEqual([item['mask_reasons'] for item in report['bands']], [['LOW_SNR'], ['HIGH_THD'], [], []])


class Clipping(unittest.TestCase):
    def flags(self, peak):
        return engine.analyze(request(mic_peak_input_dbfs=peak))

    def test_at_and_above_the_threshold(self):
        for peak in (-1.0, -0.5, 0.0, 1.5):
            with self.subTest(peak=peak):
                report = self.flags(peak)
                self.assertIn(engine.MIC_ADC_CLIPPING_DETECTED, report['flags'])
                self.assertEqual(report['verdict'], engine.INVALID_RETAKE_SWEEP)
                self.assertEqual(report['trusted_bands'], 0)

    def test_below_the_threshold(self):
        for peak in (-1.01, -14.0, -60.0):
            with self.subTest(peak=peak):
                self.assertEqual(self.flags(peak)['verdict'], engine.VALID_FOR_EQ)


class Wraparound(unittest.TestCase):
    def test_minimum(self):
        for rt60, shortest in ((0.4, 2.0), (0.8, 2.0), (1.0, 2.5), (2.0, 5.0), (5.0, 12.5)):
            with self.subTest(rt60=rt60):
                self.assertAlmostEqual(engine.min_sweep_duration_s(rt60), shortest)
                self.assertEqual(engine.analyze(request(room_rt60_s=rt60))['min_sweep_duration_s'], shortest)

    def test_too_short(self):
        for duration, rt60 in ((1.99, 0.4), (2.49, 1.0), (4.99, 2.0)):
            with self.subTest(duration=duration):
                report = engine.analyze(request(sweep_duration_s=duration, room_rt60_s=rt60))
                self.assertIn(engine.SWEEP_WRAPAROUND_TOO_SHORT, report['flags'])
                self.assertEqual(report['verdict'], engine.INVALID_RETAKE_SWEEP)

    def test_exactly_the_minimum(self):
        for duration, rt60 in ((2.0, 0.4), (2.5, 1.0), (5.0, 2.0)):
            with self.subTest(duration=duration):
                report = engine.analyze(request(sweep_duration_s=duration, room_rt60_s=rt60))
                self.assertEqual(report['verdict'], engine.VALID_FOR_EQ)


class Averages(unittest.TestCase):
    def test_formula(self):
        for raw, count in ((40, 1), (25, 1), (24.9, 2), (22, 2), (20, 4), (18, 6), (15, 10), (14, 13), (13, 16)):
            with self.subTest(raw=raw):
                self.assertEqual(engine.recommended_averages(raw), count)
                self.assertGreaterEqual(raw + engine.averaging_gain_db(count), 25 - 1e-9)
                if count > 1:
                    self.assertLess(raw + engine.averaging_gain_db(count - 1), 25)

    def test_rounding_does_not_add_a_sweep(self):
        self.assertEqual(engine.recommended_averages(80.1 - 65.1), 10)

    def test_cap(self):
        for raw in (12.9, 5, -40, -400):
            with self.subTest(raw=raw):
                self.assertEqual(engine.recommended_averages(raw), 16)
                self.assertGreater(engine.averages_needed(raw), 16)

    def test_capped_advice_is_to_quieten_the_room(self):
        report = engine.analyze(request(band(45, 40), band(), band()))
        self.assertEqual(report['recommended_averages'], 16)
        self.assertTrue(report['averaging']['quieten_room'])
        message = next(item['message'] for item in report['diagnostics'] if item['code'].startswith('LOW_SNR'))
        self.assertIn('quieten the room', message)

    def test_worst_band_decides(self):
        report = engine.analyze(request(band(), band(55, 40), band(58, 40)))
        self.assertEqual(report['averaging']['worst_band_hz'], 63.0)
        self.assertEqual(report['recommended_averages'], 10)
        self.assertEqual(report['averaging']['snr_with_recommended_db'], 25.0)

    def test_recommendation_is_a_total(self):
        for count in (1, 4):
            self.assertEqual(engine.analyze(request(band(55, 40), synchronous_averages=count))['recommended_averages'], 10)

    def test_following_the_advice_works(self):
        report = engine.analyze({**engine.preset_request(HVAC), 'synchronous_averages': 13})
        self.assertEqual(report['verdict'], engine.VALID_FOR_EQ)

    def test_no_advice_for_fewer_averages_than_were_used(self):
        report = engine.analyze(request(band(42, 40), band(), synchronous_averages=32))
        message = next(item['message'] for item in report['diagnostics'] if item['code'].startswith('LOW_SNR'))
        self.assertIn('32 averages are not enough', message)
        self.assertNotIn('Use 16', message)

    def test_low_snr_message_never_asks_for_level(self):
        message = engine.analyze(HVAC)['diagnostics'][0]['message']
        self.assertIn('13 synchronous averages', message)
        self.assertIn('Never raise the sweep above -12 dBFS', message)


class Verdict(unittest.TestCase):
    def verdict(self, good, bad):
        return engine.analyze(request(*[band()] * good, *[band(thd=9)] * bad))

    def test_all_trusted(self):
        report = self.verdict(9, 0)
        self.assertEqual(report['verdict'], engine.VALID_FOR_EQ)
        self.assertEqual(report['flags'], [engine.SWEEP_VALID_ALL_BANDS_TRUSTED, engine.MEASUREMENT_CEILINGS_VERIFIED])

    def test_partial(self):
        for good, bad in ((8, 1), (5, 4)):
            self.assertEqual(self.verdict(good, bad)['verdict'], engine.PARTIAL_MASKED_FOR_EQ)

    def test_exactly_half_is_partial(self):
        report = self.verdict(4, 4)
        self.assertEqual(report['trusted_pct'], 50.0)
        self.assertEqual(report['verdict'], engine.PARTIAL_MASKED_FOR_EQ)

    def test_less_than_half_is_invalid(self):
        for good, bad in ((4, 5), (0, 9)):
            report = self.verdict(good, bad)
            self.assertEqual(report['verdict'], engine.INVALID_RETAKE_SWEEP)
            self.assertNotIn(engine.SWEEP_VALID_ALL_BANDS_TRUSTED, report['flags'])

    def test_bands_not_measured(self):
        report = engine.analyze(request(band(), band()))
        self.assertEqual(report['bands_not_measured'], list(engine.BANDS_HZ[2:]))
        self.assertEqual(report['total_bands'], 2)


class Bands(unittest.TestCase):
    def bands(self, value):
        return engine.parse_request(request(octave_bands=value))['octave_bands']

    def test_forms_are_equal(self):
        expected = self.bands({31.5: band(), 1000.0: band()})
        for value in ({'31.5': band(), '1000': band()}, {1000: band(), 31.5: band()},
                      [{'freq_hz': 1000, **band()}, {'freq_hz': 31.5, **band()}]):
            self.assertEqual(self.bands(value), expected)

    def test_malformed(self):
        for value in ({}, [], None, 'x', 5, {100: band()}, {'x': band()}, {math.nan: band()}, {63: None}, {63: {}},
                      {63: {**band(), 'more': 1}}, {63: band(), '63': band()}, [band()], [5], [{'freq_hz': [], **band()}],
                      {True: band()}, {63: band(thd=-0.1)}, {63: band(sweep=math.nan)}, {63: band(noise='40')},
                      {63: band(thd=math.inf)}, {63: band(sweep=True)}, {63: band(sweep=10 ** 400)}):
            with self.subTest(value=str(value)[:60]), self.assertRaises(engine.SweepValidityError):
                self.bands(value)

    def test_input_is_not_changed(self):
        value = request()
        before = copy.deepcopy(value)
        engine.analyze(value)
        self.assertEqual(value, before)


class Refusals(unittest.TestCase):
    def refused(self, **more):
        with self.assertRaises(engine.SweepValidityError) as caught:
            engine.analyze(request(**more))
        return caught.exception

    def test_sweep_ceiling(self):
        for level in (-11.99, -6.0, 0.0, 6.0):
            with self.subTest(level=level):
                error = self.refused(sweep_level_dbfs=level)
                self.assertEqual(error.code, 'unsafe_request')
                self.assertIn('-12 dBFS', error.message)

    def test_sweep_limits_are_allowed(self):
        for level in (-12.0, -12, -60.0):
            self.assertEqual(engine.analyze(request(sweep_level_dbfs=level))['verdict'], engine.VALID_FOR_EQ)

    def test_sweep_too_quiet(self):
        self.assertEqual(self.refused(sweep_level_dbfs=-60.1).code, 'unsafe_request')

    def test_identify_ceiling(self):
        for level in (-19.99, -10.0, 0.0):
            error = self.refused(identify_level_dbfs=level)
            self.assertEqual(error.code, 'unsafe_request')
            self.assertIn('-20 dBFS', error.message)
        engine.analyze(request(identify_level_dbfs=-20.0))

    def test_overrides(self):
        for field in ('allow_unsafe_sweep_level', 'allow_clipped_measurement'):
            for value in (True, 1, 'yes', None):
                with self.subTest(field=field, value=value):
                    self.assertEqual(self.refused(**{field: value}).code, 'unsafe_request')
            engine.analyze(request(**{field: False}))

    def test_averages(self):
        for value in (0, -1, 65, 1.5, 4.0, True, '4', None):
            with self.subTest(value=value):
                self.refused(synchronous_averages=value)

    def test_duration(self):
        for value in (0, -1, 60.1, math.nan, math.inf, '10', None):
            with self.subTest(value=value):
                self.refused(sweep_duration_s=value)
        engine.analyze(request(sweep_duration_s=60))

    def test_rt60(self):
        for value in (0, -1, 5.1, math.nan, None):
            with self.subTest(value=value):
                self.refused(room_rt60_s=value)

    def test_limiter(self):
        for value in (-12.1, -0.05, 0, 3, math.nan, None):
            with self.subTest(value=value):
                self.refused(limiter_db=value)
        for value in (-12.0, -0.1):
            engine.analyze(request(limiter_db=value))

    def test_not_finite_or_not_a_number(self):
        for field in ('sweep_level_dbfs', 'identify_level_dbfs', 'mic_peak_input_dbfs'):
            for value in (math.nan, math.inf, -math.inf, 'x', True, [], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(**{field: value})

    def test_missing_and_unknown_fields(self):
        for field in engine._REQUIRED:
            value = request()
            del value[field]
            with self.assertRaisesRegex(engine.SweepValidityError, field):
                engine.analyze(value)
        self.assertEqual(self.refused(boost=3).code, 'unknown_field')

    def test_input_and_name(self):
        for value in (None, [], 5):
            with self.assertRaises(engine.SweepValidityError):
                engine.analyze(value)
        for name in ('', 'a\nfilters: x', 'x' * 65, 5):
            self.refused(name=name)

    def test_unknown_preset(self):
        with self.assertRaises(engine.SweepValidityError) as caught:
            engine.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class Enclosure(unittest.TestCase):
    def highpass(self, **more):
        return parse_emitted_yaml(engine.emit_camilladsp_yaml(request(**more)))['filters']['subsonic_highpass'][
            'parameters']['freq']

    def refused(self, **more):
        with self.assertRaises(engine.SweepValidityError):
            engine.analyze(request(**more))

    def test_default_is_the_floor(self):
        self.assertEqual(self.highpass(), 18.0)
        for tuning, floor in ((20, 18.0), (24, 18.0), (30, 22.5), (40, 30.0)):
            with self.subTest(tuning=tuning):
                self.assertEqual(self.highpass(enclosure_type='ported', fb_hz=tuning), floor)

    def test_below_the_ported_floor(self):
        self.refused(enclosure_type='ported', fb_hz=40, sub_hpf_hz=29.9)
        self.refused(enclosure_type='ported', fb_hz=20, sub_hpf_hz=17.9)

    def test_at_and_above_the_ported_floor(self):
        for corner in (30.0, 35.0):
            self.assertEqual(self.highpass(enclosure_type='ported', fb_hz=40, sub_hpf_hz=corner), corner)

    def test_sealed_floor(self):
        self.refused(sub_hpf_hz=17.9)
        self.assertEqual(self.highpass(sub_hpf_hz=25), 25.0)

    def test_ported_needs_a_tuning(self):
        self.refused(enclosure_type='ported')
        for tuning in (0, -30, 201, math.nan, 'x'):
            self.refused(enclosure_type='ported', fb_hz=tuning)

    def test_sealed_has_no_tuning(self):
        self.refused(fb_hz=30)

    def test_unknown_type(self):
        for kind in ('bandpass', '', None, 5, []):
            self.refused(enclosure_type=kind)

    def test_highpass_that_is_too_high(self):
        self.refused(sub_hpf_hz=201)


class Yaml(unittest.TestCase):
    def configs(self):
        ported = {'enclosure_type': 'ported', 'fb_hz': 40.0}
        for name in SAFE:
            yield name, engine.preset_request(name)
        for more in ({'sweep_level_dbfs': -12.0, 'limiter_db': -0.1}, {'sweep_level_dbfs': -60.0, 'limiter_db': -12.0},
                     {'sub_hpf_hz': 200.0}, ported, {**ported, 'fb_hz': 5.0}, {**ported, 'fb_hz': 200.0}):
            yield str(more), request(**more)

    def test_linter_is_clean(self):
        for name, value in self.configs():
            with self.subTest(name=name):
                config = parse_emitted_yaml(engine.emit_camilladsp_yaml(value))
                ported = value.get('enclosure_type') == 'ported'
                lint = lint_dsp_config(config, speaker_mode='stereo', ported_sub_channels=[0, 1] if ported else None,
                                       port_tuning_hz=value.get('fb_hz'))
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_chain(self):
        for name, value in self.configs():
            with self.subTest(name=name):
                config = parse_emitted_yaml(engine.emit_camilladsp_yaml(value))
                self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
                for step in config['pipeline']:
                    self.assertEqual(step['names'], ['subsonic_highpass', 'sweep_ceiling_guard', 'limiter'])
                self.assertLessEqual(config['filters']['sweep_ceiling_guard']['parameters']['gain'], -12.0)
                clip = config['filters']['limiter']['parameters']['clip_limit']
                self.assertTrue(-12.0 <= clip <= -0.1)
                self.assertEqual(config['devices']['volume_limit'], 0.0)

    def test_gain_is_the_sweep_level(self):
        config = parse_emitted_yaml(engine.emit_camilladsp_yaml(request(sweep_level_dbfs=-21.5)))
        self.assertEqual(config['filters']['sweep_ceiling_guard']['parameters']['gain'], -21.5)

    def test_any_lint_finding_stops_the_emission(self):
        for key, verdict in (('violations', 'fail'), ('warnings', 'warn')):
            lint = {'verdict': verdict, 'violations': [], 'warnings': [], key: ['Trouble.']}
            with self.subTest(key=key), mock.patch.object(engine, 'lint_dsp_config', return_value=lint):
                with self.assertRaises(engine.SweepValidityError) as caught:
                    engine.emit_camilladsp_yaml(CLEAN)
                self.assertEqual(caught.exception.code, 'lint_failed')

    def test_audit_finds_changes(self):
        checked = engine.parse_request(PORTED)
        good = engine.build_camilladsp_config(checked)
        self.assertEqual(engine.audit_config(good, checked)[1], [])
        for name, field, value in (('sweep_ceiling_guard', 'gain', -11.0), ('subsonic_highpass', 'freq', 21.0),
                                   ('limiter', 'clip_limit', 0.0)):
            config = copy.deepcopy(good)
            config['filters'][name]['parameters'][field] = value
            with self.subTest(name=name):
                self.assertTrue(engine.audit_config(config, checked)[1])
        config = copy.deepcopy(good)
        config['pipeline'][1]['names'].remove('limiter')
        self.assertTrue(engine.audit_config(config, checked)[1])

    def test_header_names_the_trusted_bands(self):
        text = engine.emit_camilladsp_yaml(BUZZ)
        self.assertIn('# Bands trusted for EQ, Hz: 31.5, 250, 500, 1000, 2000, 4000, 8000\n', text)
        self.assertIn('trusted for EQ, Hz: none\n', engine.emit_camilladsp_yaml(CLIPPED))


class Presets(unittest.TestCase):
    def check(self, name, verdict, *flags):
        report = engine.analyze(name)
        self.assertEqual(report['verdict'], verdict)
        self.assertEqual(report['flags'], [*flags, engine.MEASUREMENT_CEILINGS_VERIFIED])
        return report

    def test_clean(self):
        self.check(CLEAN, engine.VALID_FOR_EQ, engine.SWEEP_VALID_ALL_BANDS_TRUSTED)

    def test_hvac(self):
        report = self.check(HVAC, engine.PARTIAL_MASKED_FOR_EQ, engine.LOW_SNR_BANDS_MASKED_WARN)
        self.assertEqual([item['freq_hz'] for item in report['bands'] if not item['eq_trusted']], [31.5, 63.0])

    def test_buzz(self):
        report = self.check(BUZZ, engine.PARTIAL_MASKED_FOR_EQ, engine.RATTLE_OR_DISTORTION_THD_MASKED_WARN)
        self.assertEqual([item['freq_hz'] for item in report['bands'] if not item['eq_trusted']], [63.0, 125.0])

    def test_ported(self):
        self.check(PORTED, engine.VALID_FOR_EQ, engine.SWEEP_VALID_ALL_BANDS_TRUSTED)

    def test_clipped(self):
        self.check(CLIPPED, engine.INVALID_RETAKE_SWEEP, engine.MIC_ADC_CLIPPING_DETECTED,
                   engine.SWEEP_WRAPAROUND_TOO_SHORT)

    def test_unsafe(self):
        for name in UNSAFE:
            with self.assertRaises(engine.UnsafeRequestError):
                engine.analyze(name)

    def test_list(self):
        self.assertEqual({item['name']: item['refused'] for item in engine.list_presets()},
                         {**dict.fromkeys(SAFE, False), **dict.fromkeys(UNSAFE, True)})


class CommandLine(unittest.TestCase):
    def test_json(self):
        done = run_cli('--preset', HVAC, '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertEqual(report, engine.analyze(HVAC))
        self.assertEqual(report['recommended_averages'], 13)
        self.assertEqual(report['min_sweep_duration_s'], 2.5)
        self.assertEqual(report['inputs']['sweep_level_dbfs'], -18.0)
        self.assertLessEqual({'raw_snr_db', 'effective_snr_db', 'eq_trusted', 'mask_reasons'}, set(report['bands'][0]))

    def test_list_presets(self):
        done = run_cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(engine.PRESETS))
        code, out, _ = run_main('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)['presets']), (0, engine.list_presets()))

    def test_emit_yaml(self):
        done = run_cli('--preset', PORTED, '--emit-yaml')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(done.stdout, engine.emit_camilladsp_yaml(PORTED))

    def test_output_is_deterministic(self):
        for more in ((), ('--json',), ('--emit-yaml',)):
            self.assertEqual(run_cli('--preset', BUZZ, *more).stdout, run_cli('--preset', BUZZ, *more).stdout)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for more in ((), ('--json',), ('--emit-yaml',)):
                with self.subTest(name=name, more=more):
                    done = run_cli('--preset', name, *more)
                    self.assertEqual(done.returncode, 2)
                    self.assertIn('ceiling', done.stderr)
                    self.assertNotIn('Traceback', done.stderr)
                    if more == ('--json',):
                        self.assertEqual(json.loads(done.stdout)['error']['code'], 'unsafe_request')
                    else:
                        self.assertEqual(done.stdout, '')

    def test_unknown_preset(self):
        done = run_cli('--preset', 'nope')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn('must be one of', done.stderr)

    def test_an_invalid_sweep_is_a_finished_analysis(self):
        code, out, err = run_main('--preset', CLIPPED)
        self.assertEqual((code, err), (0, ''))
        self.assertIn('INVALID_RETAKE_SWEEP', out)

    def test_own_values(self):
        code, out, _ = run_main('--sweep-level-dbfs', '-15', '--mic-peak-input-dbfs', '-12', '--sweep-duration-s', '8',
                                '--room-rt60-s', '0.9', '--band', '63:78:60:2', '--band', '1000:80:30:0.5', '--json')
        self.assertEqual((code, json.loads(out)['verdict']), (0, engine.PARTIAL_MASKED_FOR_EQ))

    def test_changes_to_a_preset(self):
        code, out, _ = run_main('--preset', HVAC, '--synchronous-averages', '13', '--json')
        self.assertEqual((code, json.loads(out)['verdict']), (0, engine.VALID_FOR_EQ))

    def test_bad_values(self):
        for args in ((), ('--preset', CLEAN, '--sweep-level-dbfs', '-6'), ('--preset', CLEAN, '--sweep-level-dbfs', 'nan'),
                     ('--preset', CLEAN, '--synchronous-averages', '1.5'), ('--preset', CLEAN, '--band', '63:1:2'),
                     ('--preset', CLEAN, '--band', '63:a:b:c'), ('--sweep-level-dbfs', '-20'), ('--nope',),
                     ('--preset', CLEAN, '--list-presets'), ('--preset', CLEAN, '--json', '--emit-yaml')):
            with self.subTest(args=args):
                code, out, err = run_main(*args)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err)


class Repository(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(tests.count('measurement_sweep_validity_engine.py'), 1)

    def test_module_only_calculates(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(names, {'argparse', 'json', 'math', 'os', 'sys'})

    def test_doc(self):
        text = DOC.read_text(encoding='utf-8')
        self.assertNotIn('discussions', text.lower())
        for word in (*engine.PRESETS, engine.VALID_FOR_EQ, engine.PARTIAL_MASKED_FOR_EQ, engine.INVALID_RETAKE_SWEEP,
                     engine.LOW_SNR_BANDS_MASKED_WARN, engine.RATTLE_OR_DISTORTION_THD_MASKED_WARN,
                     engine.SWEEP_VALID_ALL_BANDS_TRUSTED, engine.MIC_ADC_CLIPPING_DETECTED,
                     engine.SWEEP_WRAPAROUND_TOO_SHORT, engine.MEASUREMENT_CEILINGS_VERIFIED):
            self.assertIn(word, text)

    def test_doc_examples_are_verbatim(self):
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ([^\n]*)\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for module, args, shown in blocks:
            with self.subTest(args=args):
                self.assertEqual(module, MODULE)
                _, out, err = run_main(*shlex.split(args))
                self.assertEqual(shown, out + err)


if __name__ == '__main__':
    unittest.main()
