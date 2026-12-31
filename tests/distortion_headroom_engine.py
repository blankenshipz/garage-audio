"""Distortion, clipping classification and clean-headroom engine. Offline: no audio device, no network."""
import ast
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import distortion_headroom_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.distortion_headroom_engine'
SOURCE = ROOT / 'garage_audio' / 'distortion_headroom_engine.py'
CLEAN, CLIPPING, EXCURSION = (
    'CLEAN_HEADROOM_VERIFIED', 'AMP_CLIPPING_ODD_HARMONIC_HAZARD', 'DRIVER_EXCURSION_NONLINEARITY_WARN')
SAFE = ('clean_12in_woofer_low_thd', 'ported_15in_sub_excursion_thd_trimmed', 'clipping_pa_amp_odd_harmonic_hazard',
        'horn_tweeter_protected_clean_headroom')
UNSAFE = ('unsafe_allow_amp_clipping', 'unsafe_measurement_above_neg12_dbfs', 'unsafe_tweeter_hpf_below_800hz')
NOT_NUMBERS = (True, False, math.nan, math.inf, -math.inf, '40', [40], {}, 10 ** 400, 1j)
NUMBERS = ('fundamental_spl_db', 'test_freq_hz', 'h2_db_below_f1', 'h3_db_below_f1', 'h4_db_below_f1',
           'h5_db_below_f1', 'drive_level_dbfs', 'measurement_level_dbfs', 'limiter_db')


def values(h2=60.0, h3=60.0, h4=60.0, h5=60.0, **changes):
    """A clean sealed woofer, with these harmonics and changes."""
    return {'driver_band': 'woofer', 'fundamental_spl_db': 100.0, 'drive_level_dbfs': -10.0,
            'h2_db_below_f1': h2, 'h3_db_below_f1': h3, 'h4_db_below_f1': h4, 'h5_db_below_f1': h5, **changes}


def tweeter(*harmonics, **changes):
    return values(*harmonics, **{'driver_band': 'tweeter', 'tweeter_hpf_hz': 1500.0, **changes})


def ported(*harmonics, **changes):
    return values(*harmonics, **{'driver_band': 'subwoofer', 'enclosure_type': 'ported', 'fb_hz': 40.0, **changes})


def filters_of(config, kind):
    return [item['parameters'] for item in config['filters'].values() if item['type'] == kind]


def cli(*arguments):
    return subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def run_main(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = engine.main(list(arguments))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def refused(self, given, code=None, text=''):
        with self.assertRaises(engine.DistortionHeadroomError) as caught:
            engine.analyze(given)
        self.assertIn(text, str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)

    def close(self, one, two, places=9):
        self.assertAlmostEqual(one, two, places=places)


class PhysicsTests(Base):
    def test_40_db_below_is_one_percent(self):
        self.close(engine.harmonic_amplitude(40.0) * 100, 1.0)

    def test_20_db_below_is_ten_percent(self):
        self.close(engine.harmonic_amplitude(20.0) * 100, 10.0)

    def test_6_db_below_is_about_half(self):
        self.close(engine.harmonic_amplitude(6.0), 0.501187233627, 11)

    def test_single_harmonic_dominates(self):
        report = engine.analyze(values(40.0, 120.0, 120.0, 120.0))
        self.close(report['thd_percent'], 1.0, 6)
        self.close(report['thd_db'], -40.0, 5)

    def test_four_equal_harmonics_double_the_amplitude(self):
        report = engine.analyze(values(40.0, 40.0, 40.0, 40.0))
        self.close(report['thd_percent'], 2.0)
        self.close(report['thd_db'], -33.979400086720375)
        self.close(report['odd_to_even_db'], 0.0)

    def test_three_four_five_triangle(self):
        metrics = engine.harmonic_metrics(-20 * math.log10(0.03), -20 * math.log10(0.04), 120.0, 120.0)
        self.close(metrics['thd_percent'], 5.0, 6)
        self.close(metrics['odd_to_even_db'], 20 * math.log10(4 / 3), 6)

    def test_amplitudes_are_reported_per_harmonic(self):
        found = engine.analyze(values(20.0, 40.0, 60.0, 80.0))['harmonic_amplitudes']
        for name, expected in (('h2', 0.1), ('h3', 0.01), ('h4', 0.001), ('h5', 0.0001)):
            self.close(found[name], expected, 12)

    def test_even_and_odd_ratios(self):
        report = engine.analyze(values(40.0, 30.0, 50.0, 35.0))
        self.close(report['even_ratio'], math.hypot(10 ** -2, 10 ** -2.5), 12)
        self.close(report['odd_ratio'], math.hypot(10 ** -1.5, 10 ** -1.75), 12)

    def test_even_and_odd_power_add_up_to_thd(self):
        report = engine.analyze(values(33.0, 41.0, 52.0, 47.0))
        self.close(report['even_ratio'] ** 2 + report['odd_ratio'] ** 2, report['thd_ratio'] ** 2, 12)

    def test_random_metrics_against_power_sums(self):
        pick = random.Random(386)
        for _ in range(300):
            levels = [pick.uniform(6, 120) for _ in range(4)]
            p2, p3, p4, p5 = (math.exp(-level * math.log(10) / 10) for level in levels)     # power, not amplitude
            report = engine.analyze(values(*levels))
            self.close(report['thd_percent'], 100 * math.sqrt(p2 + p3 + p4 + p5))
            self.close(report['thd_db'], 10 * math.log10(p2 + p3 + p4 + p5))
            self.close(report['odd_to_even_db'], 10 * math.log10((p3 + p5) / (p2 + p4)))

    def test_logarithm_floor(self):
        self.close(engine.ratio_db(0.0), -240.0)

    def test_band_limits(self):
        self.assertEqual(engine.BAND_LIMITS_PCT, {'subwoofer': 10.0, 'woofer': 3.0, 'midrange': 1.5, 'tweeter': 1.0})
        for band, label in (('subwoofer', -20.0), ('woofer', -30.46), ('midrange', -36.48), ('tweeter', -40.0)):
            self.close(engine.band_limit_db(band), label, 2)


class ClassifierTests(Base):
    def test_odd_harmonics_are_clipping(self):
        self.assertEqual(engine.analyze(values(40.0, 20.0, 50.0, 26.0))['classification'], CLIPPING)

    def test_even_harmonics_are_driver_nonlinearity(self):
        self.assertEqual(engine.analyze(values(20.0, 40.0, 26.0, 50.0))['classification'], EXCURSION)

    def test_swapping_odd_and_even_swaps_the_class(self):
        one, two = engine.analyze(values(20.0, 40.0, 26.0, 50.0)), engine.analyze(values(40.0, 20.0, 50.0, 26.0))
        self.close(one['thd_percent'], two['thd_percent'])
        self.close(one['odd_to_even_db'], -two['odd_to_even_db'])

    def test_low_odd_harmonics_are_clean(self):
        report = engine.analyze(values(80.0, 45.0, 90.0, 60.0))
        self.assertGreater(report['odd_to_even_db'], 6)
        self.assertEqual(report['classification'], CLEAN)

    def test_six_db_is_clipping(self):
        self.assertEqual(engine.classify(5.0, 6.0, 3.0), CLIPPING)

    def test_just_below_six_db_is_excursion(self):
        self.assertEqual(engine.classify(5.0, math.nextafter(6.0, 0), 3.0), EXCURSION)

    def test_equal_to_the_limit_is_clean_in_every_band(self):
        for band, limit in engine.BAND_LIMITS_PCT.items():
            for balance in (-20.0, 20.0):
                self.assertEqual(engine.classify(limit, balance, limit), CLEAN)
            self.assertEqual(engine.clean_ceiling_cut_db(limit, engine.band_limit_db(band), band), 0.0)

    def test_just_above_the_limit_is_not_clean_in_every_band(self):
        for band, limit in engine.BAND_LIMITS_PCT.items():
            above = math.nextafter(limit, 100)
            self.assertEqual(engine.classify(above, 20.0, limit), CLIPPING)
            self.assertEqual(engine.classify(above, -20.0, limit), EXCURSION)
            self.assertEqual(engine.clean_ceiling_cut_db(above, engine.band_limit_db(band), band), -1.0)

    def test_the_same_two_percent_in_every_band(self):
        found = {}
        for band in engine.BAND_LIMITS_PCT:
            changes = {'tweeter_hpf_hz': 1500.0} if band == 'tweeter' else {}
            found[band] = engine.analyze(values(34.0, 60.0, 60.0, 60.0, driver_band=band, **changes))['classification']
        self.assertEqual(found, {'subwoofer': CLEAN, 'woofer': CLEAN, 'midrange': EXCURSION, 'tweeter': EXCURSION})


class CutTests(Base):
    def test_exact_cut(self):
        report = engine.analyze(values(20.0, 120.0, 120.0, 120.0))
        self.close(report['clean_ceiling_cut_db'], -0.5 * (-20 - 20 * math.log10(0.03)), 6)

    def test_spl_ceiling_follows_the_cut(self):
        report = engine.analyze(values(20.0, 30.0))
        self.close(report['clean_spl_ceiling_db'], 100.0 + report['clean_ceiling_cut_db'])

    def test_clean_has_no_cut(self):
        report = engine.analyze(values())
        self.assertEqual((report['clean_ceiling_cut_db'], report['clean_spl_ceiling_db']), (0.0, 100.0))
        self.assertIsNone(report['estimated_drive_at_band_limit_dbfs'])

    def test_smallest_cut_is_one_db(self):
        report = engine.analyze(values(30.0, 60.0, 60.0, 60.0))
        self.assertEqual(report['clean_ceiling_cut_db'], -1.0)

    def test_largest_cut_is_18_db_and_says_that_it_is_not_enough(self):
        report = engine.analyze(tweeter(6.0, 6.0, 6.0, 6.0))
        self.assertEqual(report['clean_ceiling_cut_db'], -18.0)
        self.assertFalse(report['cut_reaches_band_limit_estimate'])

    def test_cut_is_never_a_boost(self):
        pick = random.Random(1)
        for _ in range(300):
            report = engine.analyze(values(*(pick.uniform(6, 60) for _ in range(4))))
            cut = report['clean_ceiling_cut_db']
            self.assertLessEqual(cut, 0.0)
            if report['classification'] == CLEAN:
                self.assertEqual(cut, 0.0)
            else:
                self.assertTrue(-18.0 <= cut <= -1.0)

    def test_drive_estimate(self):
        report = engine.analyze(values(20.0, 30.0))
        self.close(report['estimated_drive_at_band_limit_dbfs'],
                   -10.0 - (report['thd_db'] - report['band_limit_db']) / 2)
        self.assertTrue(report['cut_reaches_band_limit_estimate'])


class FlagTests(Base):
    ALWAYS = ['MEASUREMENT_CEILING_VERIFIED', 'CUT_ONLY_NO_BOOST_VERIFIED']

    def test_clean(self):
        self.assertEqual(engine.analyze(values())['flags'], [CLEAN, *self.ALWAYS])

    def test_clipping(self):
        self.assertEqual(engine.analyze(values(40.0, 20.0))['flags'],
                         [CLIPPING, 'CLEAN_CEILING_CUT_APPLIED', *self.ALWAYS])

    def test_excursion(self):
        self.assertEqual(engine.analyze(values(20.0, 40.0))['flags'],
                         [EXCURSION, 'CLEAN_CEILING_CUT_APPLIED', *self.ALWAYS])

    def test_verdict(self):
        self.assertEqual(engine.analyze(values())['verdict'], 'pass')
        self.assertEqual(engine.analyze(values(20.0))['verdict'], 'warn')

    def test_nothing_is_applied(self):
        report = engine.analyze(values())
        self.assertEqual((report['applied'], report['live_sound_changed'], report['refused']), (False,) * 3)


class SafetyTests(Base):
    def test_override_flags(self):
        for name in ('allow_amp_clipping', 'allow_excessive_thd', 'allow_positive_eq_boost'):
            with self.subTest(name):
                self.refused(values(**{name: True}), 'unsafe_override', name)

    def test_override_flags_may_be_false(self):
        engine.analyze(values(allow_amp_clipping=False, allow_excessive_thd=False, allow_positive_eq_boost=False))

    def test_override_flags_must_be_bool(self):
        for value in (1, 0, 'false', None):
            self.refused(values(allow_amp_clipping=value), 'invalid_input')

    def test_measurement_at_the_ceiling(self):
        self.assertIn('MEASUREMENT_CEILING_VERIFIED', engine.analyze(values(measurement_level_dbfs=-12.0))['flags'])

    def test_measurement_above_the_ceiling(self):
        for value in (math.nextafter(-12.0, 0), -11.9, 0, 6):
            self.refused(values(measurement_level_dbfs=value), 'unsafe_measurement_level')

    def test_measurement_default(self):
        self.assertEqual(engine.analyze(values())['inputs']['measurement_level_dbfs'], -15.0)

    def test_limiter_edges(self):
        for value in (-12, -12.0, -0.1):
            config = engine.dsp_config(values(limiter_db=value))
            self.assertEqual(filters_of(config, 'Limiter')[0]['clip_limit'], value)

    def test_limiter_outside(self):
        for value in (-12.001, -0.099, 0, 0.0, 3):
            self.refused(values(limiter_db=value), 'unsafe_limiter')

    def test_tweeter_hpf_at_the_floor(self):
        config = engine.dsp_config(tweeter(tweeter_hpf_hz=800.0))
        self.assertEqual(filters_of(config, 'Biquad')[0]['freq'], 800.0)

    def test_tweeter_hpf_below_the_floor(self):
        for value in (math.nextafter(800.0, 0), 799.9, 100, 0, -1):
            self.refused(tweeter(tweeter_hpf_hz=value), 'unsafe_tweeter_hpf')

    def test_tweeter_hpf_missing(self):
        self.refused(tweeter(tweeter_hpf_hz=None), 'unsafe_tweeter_hpf', 'mandatory')

    def test_tweeter_hpf_on_another_driver(self):
        self.refused(values(tweeter_hpf_hz=1000.0), 'invalid_input')

    def test_subsonic_floor(self):
        for fb, floor in ((15.0, 18.0), (24.0, 18.0), (32.0, 24.0), (40.0, 30.0)):
            self.close(engine.subsonic_floor_hz(fb), floor)

    def test_subsonic_default_is_the_floor(self):
        for fb, floor in ((20.0, 18.0), (40.0, 30.0)):
            report = engine.analyze(ported(fb_hz=fb))
            self.assertEqual(report['inputs']['subsonic_hpf_hz'], floor)
            self.assertEqual(report['safety']['subsonic_floor_hz'], floor)

    def test_subsonic_at_the_floor(self):
        for fb, floor in ((20.0, 18.0), (40.0, 30.0)):
            config = engine.dsp_config(ported(fb_hz=fb, subsonic_hpf_hz=floor))
            self.assertEqual(filters_of(config, 'Biquad')[0]['freq'], floor)

    def test_subsonic_below_the_floor(self):
        for fb, value in ((40.0, math.nextafter(30.0, 0)), (40.0, 20.0), (20.0, 17.9), (20.0, 1.0)):
            self.refused(ported(fb_hz=fb, subsonic_hpf_hz=value), 'unsafe_subsonic_hpf')

    def test_ported_without_tuning(self):
        self.refused(ported(fb_hz=None), 'missing_port_tuning')

    def test_tuning_without_port(self):
        self.refused(values(fb_hz=40.0), 'invalid_input')
        self.refused(values(enclosure_type='sealed', fb_hz=40.0), 'invalid_input')

    def test_ported_tweeter(self):
        self.refused(tweeter(enclosure_type='ported', fb_hz=40.0), 'invalid_input')


class ValidationTests(Base):
    def test_not_numbers(self):
        for name in NUMBERS:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(values(**{name: value}), text=name)

    def test_not_numbers_for_the_high_passes(self):
        for value in NOT_NUMBERS:
            self.refused(tweeter(tweeter_hpf_hz=value), text='tweeter_hpf_hz')
            self.refused(ported(fb_hz=value), text='fb_hz')
            self.refused(ported(subsonic_hpf_hz=value), text='subsonic_hpf_hz')

    def test_ranges(self):
        ranges = {'fundamental_spl_db': (60, 125), 'test_freq_hz': (10, 20000), 'drive_level_dbfs': (-40, 0),
                  **{f'h{k}_db_below_f1': (6, 120) for k in (2, 3, 4, 5)}}
        for name, (low, high) in ranges.items():
            with self.subTest(name):
                engine.analyze(values(**{name: low}))
                engine.analyze(values(**{name: high}))
                self.refused(values(**{name: low - 0.01}), 'invalid_input', name)
                self.refused(values(**{name: high + 0.01}), 'invalid_input', name)

    def test_required_inputs(self):
        for name in values():
            given = values()
            del given[name]
            with self.subTest(name):
                self.refused(given, 'invalid_input', name)

    def test_driver_band(self):
        for value in ('Woofer', 'horn', '', None, 1, True, ['woofer']):
            self.refused(values(driver_band=value), 'invalid_input', 'driver_band')

    def test_enclosure_type(self):
        for value in ('Ported', 'bandpass', '', 1, True, ['sealed']):
            self.refused(values(enclosure_type=value), 'invalid_input', 'enclosure_type')

    def test_unknown_input(self):
        self.refused(values(gain_db=3), 'invalid_input', 'gain_db')

    def test_not_a_dict(self):
        for value in (None, [], 'woofer', 1):
            self.refused(value, 'invalid_input')

    def test_input_is_not_changed(self):
        given = ported()
        before = dict(given)
        engine.analyze(given)
        self.assertEqual(given, before)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(engine.DistortionHeadroomError, ValueError))


class ConfigTests(Base):
    def check(self, given):
        config = engine.dsp_config(given)
        self.assertEqual(len(config['pipeline']), 1)
        names = config['pipeline'][0]['names']
        self.assertEqual(sorted(names), sorted(config['filters']))
        self.assertEqual([config['filters'][name]['type'] for name in names].index('Limiter'), len(names) - 1)
        self.assertTrue(-12.0 <= filters_of(config, 'Limiter')[0]['clip_limit'] <= -0.1)
        for gain in filters_of(config, 'Gain'):
            self.assertLess(gain['gain'], 0.0)
        for item in filters_of(config, 'Biquad'):
            self.assertEqual(item['type'], 'Highpass')
        return config

    def test_presets(self):
        for name in SAFE:
            with self.subTest(name):
                self.check(engine.preset_values(name))

    def test_presets_have_no_findings_in_the_linter(self):
        for name in SAFE:
            given = engine.preset_values(name)
            options = {}
            if given['driver_band'] == 'tweeter':
                options = {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1]}
            if given['enclosure_type'] == 'ported':
                options = {'ported_sub_channels': [0, 1], 'port_tuning_hz': given['fb_hz']}
            with self.subTest(name):
                found = lint_dsp_config(engine.dsp_config(given), **options)
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                self.assertEqual(engine.analyze(given)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_random_configurations(self):
        pick = random.Random(7)
        for _ in range(150):
            harmonics = [pick.uniform(6, 60) for _ in range(4)]
            limiter = pick.uniform(-12, -0.1)
            floor = pick.uniform(15, 150)
            config = self.check(ported(*harmonics, fb_hz=floor, limiter_db=limiter))
            self.assertGreaterEqual(filters_of(config, 'Biquad')[0]['freq'], max(18.0, 0.75 * floor))
            corner = pick.uniform(800, 20000)
            config = self.check(tweeter(*harmonics, tweeter_hpf_hz=corner, limiter_db=limiter))
            self.assertGreaterEqual(filters_of(config, 'Biquad')[0]['freq'], corner)

    def test_gain_only_with_a_cut(self):
        self.assertEqual(filters_of(engine.dsp_config(values()), 'Gain'), [])
        report, config = engine.analyze(values(20.0)), engine.dsp_config(values(20.0))
        gain = filters_of(config, 'Gain')[0]['gain']
        self.assertLessEqual(gain, report['clean_ceiling_cut_db'])
        self.close(gain, report['clean_ceiling_cut_db'], 5)

    def test_sealed_subsonic_is_optional(self):
        self.assertEqual(filters_of(engine.dsp_config(values()), 'Biquad'), [])
        config = engine.dsp_config(values(enclosure_type='sealed', subsonic_hpf_hz=25.0))
        self.assertEqual(filters_of(config, 'Biquad')[0]['freq'], 25.0)

    def test_yaml_text(self):
        text = engine.render_yaml(engine.dsp_config(engine.preset_values('ported_15in_sub_excursion_thd_trimmed')))
        self.assertIn('      freq: 24.0\n', text)
        self.assertIn('names: [subsonic_highpass, clean_headroom_ceiling, limiter]\n', text)
        self.assertTrue(text.isascii())
        self.assertNotIn('\t', text)

    def test_yaml_refuses_other_text(self):
        with self.assertRaises(engine.DistortionHeadroomError):
            engine.render_yaml({'device': 'a: b'})

    def test_refusal_gives_no_configuration(self):
        with self.assertRaises(engine.DistortionHeadroomError):
            engine.dsp_config(values(allow_positive_eq_boost=True))


class PresetTests(Base):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)
        self.assertEqual(engine.SAFE_PRESETS, SAFE)

    def test_classification(self):
        for name, expected in zip(SAFE, (CLEAN, EXCURSION, CLIPPING, CLEAN)):
            report = engine.analyze(engine.preset_values(name))
            self.assertEqual((name, report['classification']), (name, expected))
            self.assertEqual(report['clean_ceiling_cut_db'] < 0, expected != CLEAN)

    def test_tweeter_preset_has_the_high_pass(self):
        self.assertGreaterEqual(engine.preset_values(SAFE[3])['tweeter_hpf_hz'], 800.0)

    def test_unsafe_presets(self):
        codes = ('unsafe_override', 'unsafe_measurement_level', 'unsafe_tweeter_hpf')
        for name, code in zip(UNSAFE, codes):
            self.refused(engine.preset_values(name), code)

    def test_unknown_preset(self):
        for name in ('nothing', None, 1, []):
            with self.assertRaises(engine.DistortionHeadroomError):
                engine.preset_values(name)


class CommandLineTests(Base):
    DIRECT = ('--driver-band', 'woofer', '--fundamental-spl-db', '100', '--drive-level-dbfs', '-10',
              '--h2-db-below-f1', '40', '--h3-db-below-f1', '40', '--h4-db-below-f1', '40', '--h5-db-below-f1', '40')

    def test_default_shows_all_safe_presets(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for name in SAFE:
            self.assertIn(name + ':', done.stdout)
        self.assertNotIn('unsafe_', done.stdout)

    def test_default_json(self):
        code, out, _ = run_main('--json')
        self.assertEqual((code, tuple(json.loads(out)['presets'])), (0, SAFE))

    def test_preset_json_is_the_report(self):
        for name in SAFE:
            code, out, err = run_main('--preset', name, '--json')
            found = json.loads(out, parse_constant=self.fail)
            self.assertEqual((code, err, found.pop('preset'), found.pop('overrides')), (0, '', name, {}))
            self.assertEqual(found, engine.analyze(engine.preset_values(name)))

    def test_direct_inputs(self):
        code, out, _ = run_main(*self.DIRECT, '--json')
        self.assertEqual(code, 0)
        self.close(json.loads(out)['thd_percent'], 2.0)

    def test_missing_direct_input(self):
        code, out, err = run_main('--driver-band', 'woofer')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('fundamental_spl_db', err)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            done = cli('--preset', name)
            self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1), name)
            self.assertTrue(done.stderr.startswith('refused: '))

    def test_every_refusal_exits_2(self):
        woofer, sub, horn = (('--preset', name) for name in (SAFE[0], SAFE[1], SAFE[3]))
        cases = ((*woofer, '--allow-amp-clipping'), (*woofer, '--allow-excessive-thd'),
                 (*woofer, '--allow-positive-eq-boost'), (*woofer, '--measurement-level-dbfs', '-11.9'),
                 (*woofer, '--limiter-db', '0'), (*woofer, '--limiter-db', '-12.1'),
                 (*woofer, '--h2-db-below-f1', 'nan'), (*woofer, '--fundamental-spl-db', '126'),
                 (*woofer, '--enclosure-type', 'ported'), (*woofer, '--driver-band', 'tweeter'),
                 (*sub, '--subsonic-hpf-hz', '23.9'), (*horn, '--tweeter-hpf-hz', '799'), ('--preset', 'nothing'),
                 ('--allow-amp-clipping',))
        for arguments in cases:
            with self.subTest(arguments):
                done = cli(*arguments, '--emit-yaml')
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('refused: ', done.stderr)

    def test_refusal_as_json(self):
        code, out, _ = run_main('--preset', UNSAFE[2], '--json')
        found = json.loads(out)
        self.assertEqual((code, found['refused'], found['error']['code']), (2, True, 'unsafe_tweeter_hpf'))

    def test_list_presets(self):
        code, out, _ = run_main('--list-presets')
        self.assertEqual((code, tuple(line.split()[0] for line in out.splitlines())), (0, SAFE + UNSAFE))
        self.assertEqual(tuple(json.loads(run_main('--list-presets', '--json')[1])), SAFE + UNSAFE)

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, engine.render_yaml(engine.dsp_config(engine.preset_values(name)))))
            self.assertTrue(out.rstrip().endswith('limiter]'))

    def test_emit_yaml_needs_one_speaker(self):
        code, out, err = run_main('--emit-yaml')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('--preset', err)

    def test_changing_the_box_of_a_preset(self):
        for arguments, expected in ((('--enclosure-type', 'sealed'), None), (('--fb-hz', '40'), 30.0)):
            code, out, _ = run_main('--preset', SAFE[1], *arguments, '--json')
            self.assertEqual((code, json.loads(out)['inputs']['subsonic_hpf_hz']), (0, expected))


class RepositoryTests(Base):
    def test_registered(self):
        path = ROOT / 'scripts' / 'run-synthetic-tests'
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', str(path))
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        before, sys.dont_write_bytecode = sys.dont_write_bytecode, True     # no cache file next to the script
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = before
        self.assertIn('distortion_headroom_engine.py', module.TESTS)

    def test_only_the_standard_library(self):
        for node in ast.walk(ast.parse(SOURCE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.assertIn(item.name, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual((node.level, node.module), (1, 'dsp_linter'))

    def test_guide_has_the_real_output(self):
        guide = (ROOT / 'docs' / 'distortion-headroom-engine.md').read_text(encoding='utf-8')
        for arguments in (('--preset', SAFE[2]), ('--preset', SAFE[1], '--emit-yaml'), ('--list-presets',)):
            self.assertIn(run_main(*arguments)[1], guide)
        self.assertIn(run_main('--preset', UNSAFE[2])[2], guide)


if __name__ == '__main__':
    unittest.main()
