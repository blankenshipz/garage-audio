"""The source switching and hum engine: levels, trims, hum diagnosis, hard bounds, DSP output, command line, page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The yaml.safe_load check is
skipped without PyYAML. Run with PYTHONPATH=. python3 -B tests/source_switching_hum_engine.py.
"""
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
from garage_audio import dsp_linter
from garage_audio import source_switching_hum_engine as engine

try:
    import yaml as _yaml
except ImportError:
    _yaml = None

DOC = ROOT / 'docs/source-switching-hum-engine.md'
MODULE = 'garage_audio.source_switching_hum_engine'
UNSAFE = {'unsafe_positive_source_boost': 'positive_gain', 'unsafe_invalid_mains_hz': 'invalid_mains_hz'}
SAFE = [name for name in engine.PRESETS if name not in UNSAFE]
NOT_FINITE = (math.nan, math.inf, -math.inf, 10 ** 400)
NOT_NUMBERS = (True, False, None, '1', [1], {}, 1j)
RCA = 'consumer_rca_minus10dbv'
PRO = 'pro_balanced_plus4dbu'


def main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*argv):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def refused(self, code, function, *args, **values):
        with self.assertRaises(engine.SourceSwitchingHumError) as caught:
            function(*args, **values)
        self.assertEqual(caught.exception.code, code, caught.exception.message)

    def codes(self, report):
        return [item['code'] for item in report['findings']]


class Conversions(Case):
    def test_0_dbu_is_the_root_of_0_6(self):
        self.assertAlmostEqual(engine.dbu_to_vrms(0), math.sqrt(0.6), places=12)
        self.assertAlmostEqual(engine.dbu_to_vrms(0), 0.77459667, places=8)

    def test_0_dbv_is_one_volt(self):
        self.assertEqual(engine.dbv_to_vrms(0), 1.0)

    def test_plus_4_dbu(self):
        self.assertAlmostEqual(engine.dbu_to_vrms(4), 1.228, places=3)

    def test_minus_10_dbv(self):
        self.assertAlmostEqual(engine.dbv_to_vrms(-10), 0.3162, places=4)

    def test_pro_is_11_79_db_above_consumer(self):
        ratio = 20 * math.log10(engine.dbu_to_vrms(4) / engine.dbv_to_vrms(-10))
        self.assertAlmostEqual(ratio, 11.79, delta=0.02)

    def test_dbv_to_dbu_offset(self):
        self.assertAlmostEqual(engine.vrms_to_dbu(1.0), 2.2185, places=4)

    def test_round_trips(self):
        for level in (-60, -10, 0, 4, 18, 24.5):
            self.assertAlmostEqual(engine.vrms_to_dbu(engine.dbu_to_vrms(level)), level, places=10)
            self.assertAlmostEqual(engine.vrms_to_dbv(engine.dbv_to_vrms(level)), level, places=10)

    def test_clip_point_is_0_dbfs(self):
        for ceiling in (4, 18, 24):
            self.assertAlmostEqual(engine.vrms_to_dbfs(engine.dbu_to_vrms(ceiling), ceiling), 0, places=10)

    def test_plus_4_dbu_at_the_default_adc(self):
        self.assertAlmostEqual(engine.vrms_to_dbfs(engine.dbu_to_vrms(4)), -14, places=10)

    def test_volts_must_be_positive(self):
        for function in (engine.vrms_to_dbu, engine.vrms_to_dbv, engine.vrms_to_dbfs):
            for volts in (0, 0.0, -0.0, -1):
                self.refused('non_positive_vrms', function, volts)

    def test_not_finite_and_not_numbers(self):
        for function in (engine.vrms_to_dbu, engine.vrms_to_dbv, engine.dbu_to_vrms, engine.dbv_to_vrms):
            for value in NOT_FINITE:
                self.refused('non_finite_number', function, value)
            for value in NOT_NUMBERS:
                self.refused('invalid_argument', function, value)

    def test_overflow_and_underflow_are_refused(self):
        for value in (1e6, -1e6):
            self.refused('invalid_argument', engine.dbu_to_vrms, value)


class Alignment(Case):
    def all_kinds(self):
        return engine.align_sources([{'kind': kind} for kind in engine.SOURCE_KINDS])

    def assert_aligned(self, rows):
        self.assertLessEqual(max(row['trim_db'] for row in rows), 0.0)
        self.assertEqual(len({row['aligned_nominal_dbfs'] for row in rows}), 1)
        for row in rows:
            self.assertAlmostEqual(row['nominal_dbfs'] + row['trim_db'], row['aligned_nominal_dbfs'], places=9)

    def test_every_kind_together(self):
        rows = self.all_kinds()
        self.assert_aligned(rows)
        self.assertEqual(max(row['trim_db'] for row in rows), 0.0)

    def test_every_pair_of_kinds(self):
        for pair in itertools.combinations(engine.SOURCE_KINDS, 2):
            with self.subTest(pair):
                self.assert_aligned(engine.align_sources([{'kind': kind} for kind in pair]))

    def test_many_levels(self):
        for step in range(40):
            self.assert_aligned(engine.align_sources([
                {'kind': PRO, 'dbu': -20 + step * 0.777}, {'kind': RCA, 'vrms': 0.01 + step / 7},
                {'kind': 'digital_stream', 'dbfs': -60 + step * 1.1, 'crest_db': 0}]))

    def test_quietest_source_is_untouched(self):
        rows = engine.align_sources([{'kind': PRO}, {'kind': RCA}])
        self.assertEqual(rows[1]['trim_db'], 0.0)
        self.assertAlmostEqual(rows[0]['trim_db'], -11.79, delta=0.02)

    def test_order_does_not_matter(self):
        rows = {row['name']: row['trim_db'] for row in self.all_kinds()}
        back = engine.align_sources([{'kind': kind} for kind in reversed(engine.SOURCE_KINDS)])
        self.assertEqual(rows, {row['name']: row['trim_db'] for row in back})

    def test_one_source_needs_no_trim(self):
        self.assertEqual(engine.align_sources([{'kind': RCA}])[0]['trim_db'], 0.0)

    def test_no_negative_zero(self):
        self.assertEqual(math.copysign(1, engine.align_sources([{'kind': RCA}])[0]['trim_db']), 1)

    def test_units_agree(self):
        rows = engine.align_sources([{'kind': RCA, 'name': 'a', 'dbv': 0}, {'kind': RCA, 'name': 'b', 'vrms': 1.0},
                                     {'kind': RCA, 'name': 'c', 'dbu': engine.vrms_to_dbu(1.0)}])
        self.assertEqual({row['nominal_dbfs'] for row in rows}, {rows[0]['nominal_dbfs']})
        self.assertEqual([row['trim_db'] for row in rows], [0, 0, 0])

    def test_requested_cut_is_met_and_everything_stays_equal(self):
        rows = engine.align_sources([{'kind': PRO}, {'kind': RCA, 'requested_gain_db': -6}])
        self.assert_aligned(rows)
        self.assertEqual(rows[1]['trim_db'], -6)
        rows = engine.align_sources([{'kind': PRO, 'requested_gain_db': -6}, {'kind': RCA}])
        self.assertLess(rows[0]['trim_db'], -11)
        self.assertEqual(rows[1]['trim_db'], 0)

    def test_snr(self):
        rows = engine.align_sources([{'kind': PRO}], adc_noise_dbfs=-100)
        self.assertEqual((rows[0]['nominal_dbfs'], rows[0]['snr_db']), (-14, 86))

    def test_defaults_of_the_kinds(self):
        rows = {row['kind']: row for row in self.all_kinds()}
        self.assertEqual((rows[RCA]['unit'], rows[RCA]['level'], rows[RCA]['crest_db']), ('dbv', -10, 14))
        self.assertEqual((rows[PRO]['unit'], rows[PRO]['level'], rows[PRO]['crest_db']), ('dbu', 4, 20))
        self.assertEqual((rows['digital_stream']['nominal_dbfs'], rows['digital_stream']['peak_dbfs']), (-14, -1))
        for kind in ('digital_stream', 'tv_optical_dac', 'bluetooth_receiver'):
            self.assertEqual((rows[kind]['path'], rows[kind]['vrms']), ('digital', None))

    def test_digital_sources_ignore_the_adc_clip_point(self):
        for ceiling in (10, 24):
            row = engine.align_sources([{'kind': 'digital_stream'}], adc_max_dbu=ceiling)[0]
            self.assertEqual(row['nominal_dbfs'], -14)

    def test_input_is_not_changed(self):
        sources = [{'kind': PRO}, {'kind': RCA}]
        before = copy.deepcopy(sources)
        engine.align_sources(sources)
        self.assertEqual(sources, before)


class Headroom(Case):
    def row(self, crest, ceiling=18.0):
        return engine.align_sources([{'kind': PRO, 'dbu': 4, 'crest_db': crest}], adc_max_dbu=ceiling)[0]

    def test_thresholds(self):
        for crest, status in ((8, 'pass'), (8.01, 'warn'), (13, 'warn'), (13.01, 'critical'), (20, 'critical')):
            with self.subTest(crest):
                row = self.row(crest)
                self.assertAlmostEqual(row['headroom_db'], 14 - crest, places=9)
                self.assertEqual(row['headroom_status'], status)

    def test_headroom_status_function(self):
        self.assertEqual([engine.headroom_status(value) for value in (6, 5.99, 1, 0.99, -3)],
                         ['pass', 'warn', 'warn', 'critical', 'critical'])

    def test_a_higher_clip_point_helps(self):
        self.assertEqual(self.row(14, 24)['headroom_status'], 'pass')

    def test_pro_default_clips_the_default_adc(self):
        report = engine.analyze([{'kind': PRO}])
        self.assertEqual((report['status'], report['ok']), ('critical', False))
        self.assertIn('ADC_CLIPPING', self.codes(report))
        self.assertIn('by at least 12.00 dB', report['recommendations'][0])

    def test_warn_report(self):
        report = engine.analyze([{'kind': PRO, 'crest_db': 10}])
        self.assertEqual((report['status'], report['ok']), ('warn', True))
        self.assertIn('HEADROOM_LOW', self.codes(report))

    def test_digital_text_does_not_blame_the_adc(self):
        report = engine.analyze([{'kind': 'digital_stream'}])
        self.assertEqual(report['sources'][0]['headroom_status'], 'warn')
        self.assertIn('do not pass the ADC', report['findings'][0]['message'])
        self.assertFalse(any('pad' in text for text in report['recommendations']))


class Hum(Case):
    def kind(self, *peaks, **values):
        return engine.classify_hum(*peaks, **values)['classification']

    def test_ground_loop(self):
        self.assertEqual(self.kind(24, 12, 9, 5), 'ground_loop_hum')

    def test_ground_loop_bounds(self):
        self.assertEqual(self.kind(10, 10, 0, 0), 'ground_loop_hum')
        self.assertEqual(self.kind(9.99, 9, 0, 0), 'no_significant_hum')

    def test_ripple(self):
        self.assertEqual(self.kind(8, 26, 6, 4), 'power_supply_rectifier_ripple')

    def test_ripple_bounds(self):
        self.assertEqual(self.kind(12, 15, 0, 0), 'unclassified_hum')
        self.assertEqual(self.kind(12, 15.01, 0, 0), 'power_supply_rectifier_ripple')
        self.assertEqual(self.kind(0, 9.99, 0, 0), 'no_significant_hum')

    def test_buzz_from_the_third_or_the_fifth(self):
        self.assertEqual(self.kind(9, 6, 22, 5), 'dimmer_or_motor_buzz')
        self.assertEqual(self.kind(9, 6, 5, 22), 'dimmer_or_motor_buzz')

    def test_buzz_must_be_above_the_mains_peak(self):
        self.assertEqual(self.kind(20, 5, 20, 20), 'ground_loop_hum')

    def test_no_hum(self):
        found = engine.classify_hum(3, 2, -1, 0)
        self.assertEqual((found['classification'], found['significant'], found['recommendations']),
                         ('no_significant_hum', False, []))

    def test_the_highest_own_peak_wins(self):
        found = engine.classify_hum(12, 11, 20, 5)
        self.assertEqual((found['classification'], found['also_fits']), ('dimmer_or_motor_buzz', ['ground_loop_hum']))
        found = engine.classify_hum(5, 25, 12, 5)
        self.assertEqual((found['classification'], found['also_fits']),
                         ('power_supply_rectifier_ripple', ['dimmer_or_motor_buzz']))

    def test_a_tie_goes_to_ripple(self):
        self.assertEqual(self.kind(5, 20, 20, 5), 'power_supply_rectifier_ripple')

    def test_frequencies_of_both_grids(self):
        for mains, expected in ((60, [60, 120, 180, 300]), (50, [50, 100, 150, 250])):
            found = engine.classify_hum(24, 12, 9, 5, mains_hz=mains)
            self.assertEqual([item['freq_hz'] for item in found['harmonics']], expected)

    def test_the_classification_is_the_same_on_50_hz(self):
        for peaks in ((24, 12, 9, 5), (8, 26, 6, 4), (9, 6, 22, 17), (1, 1, 1, 1), (12, 14, 0, 0)):
            self.assertEqual(self.kind(*peaks, mains_hz=50.0), self.kind(*peaks, mains_hz=60.0))

    def test_advice(self):
        advice = {name: ' '.join(texts) for name, texts in engine.HUM_ADVICE.items()}
        for word in ('balanced TRS or XLR', 'isolation transformer', 'shared outlet strip', 'Never lift'):
            self.assertIn(word, advice['ground_loop_hum'])
        self.assertIn('linear', advice['power_supply_rectifier_ripple'])
        for word in ('dimmers', 'fluorescent', 'chargers'):
            self.assertIn(word, advice['dimmer_or_motor_buzz'])

    def test_without_peaks_there_is_no_diagnosis(self):
        report = engine.analyze([{'kind': RCA}])
        self.assertIsNone(report['hum'])
        self.assertEqual(report['status'], 'pass')

    def test_bad_peaks(self):
        for hum in ((1, 2, 3), (1, 2, 3, 4, 5), 'abcd', 7):
            self.refused('invalid_argument', engine.analyze, [{'kind': RCA}], hum=hum)
        self.refused('non_finite_number', engine.classify_hum, math.nan, 0, 0, 0)


class Notches(Case):
    def notches(self, *peaks, **values):
        return engine.analyze([{'kind': RCA}], hum=peaks, notches=True, **values)['notches']

    def test_only_where_the_peak_counts(self):
        self.assertEqual([item['freq_hz'] for item in self.notches(24, 12, 9, 5)], [60, 120])
        self.assertEqual([item['freq_hz'] for item in self.notches(24, 9, 9, 5)], [60])
        self.assertEqual([item['freq_hz'] for item in self.notches(8, 26, 6, 4)], [120])

    def test_eu_grid(self):
        self.assertEqual([item['freq_hz'] for item in self.notches(24, 12, 9, 5, mains_hz=50)], [50, 100])

    def test_cut_only_and_narrow(self):
        for item in self.notches(60, 12, 9, 5):
            self.assertLessEqual(item['gain_db'], 0)
            self.assertGreaterEqual(item['q'], 12)
            self.assertIs(item['temporary'], True)

    def test_depth_follows_the_peak_up_to_18_db(self):
        self.assertEqual([item['gain_db'] for item in self.notches(60, 12, 9, 5)], [-18, -12])
        self.assertEqual([item['gain_db'] for item in self.notches(60, 12, 9, 5, notch_gain_db=-6)], [-6, -6])

    def test_not_without_being_asked(self):
        report = engine.analyze([{'kind': RCA}], hum=(24, 12, 9, 5))
        self.assertEqual(report['notches'], [])
        self.assertNotIn('TEMPORARY', report['yaml'])

    def test_labelled_temporary(self):
        report = engine.analyze([{'kind': RCA}], hum=(24, 12, 9, 5), notches=True)
        self.assertIn('# TEMPORARY: remove', report['yaml'])
        self.assertIn('TEMPORARY_hum_notch_60hz', report['config']['filters'])
        self.assertIn('TEMPORARY', report['recommendations'][-1])

    def test_nothing_to_notch_is_said(self):
        report = engine.analyze([{'kind': RCA}], hum=(9, 6, 22, 17), notches=True)
        self.assertEqual(report['notches'], [])
        self.assertIn('NO_NOTCH', self.codes(report))

    def test_need_peaks(self):
        self.refused('missing_field', engine.analyze, [{'kind': RCA}], notches=True)

    def test_a_digital_source_gets_none(self):
        report = engine.analyze([{'kind': 'digital_stream'}], hum=(24, 12, 9, 5), notches=True)
        self.assertEqual(report['notches'], [])
        self.assertIn('HUM_AFTER_DAC', self.codes(report))


class Refusals(Case):
    def test_mains(self):
        for mains in (0, 49.99, 55, 60.0001, -60, 400):
            self.refused('invalid_mains_hz', engine.analyze, [{'kind': RCA}], mains_hz=mains)

    def test_source_boost(self):
        for gain in (1e-9, 0.1, 6, 100):
            self.refused('positive_gain', engine.analyze, [{'kind': RCA, 'requested_gain_db': gain}])

    def test_notch_boost_even_when_no_notch_is_asked_for(self):
        self.refused('positive_gain', engine.analyze, [{'kind': RCA}], notch_gain_db=0.1)

    def test_notch_q(self):
        for q in (0, 0.99, 1, 11.99, 101, -5):
            self.refused('unsafe_q', engine.analyze, [{'kind': RCA}], notch_q=q)

    def test_limiter(self):
        for level in (-12.01, -0.09, 0, 3):
            self.refused('limiter_out_of_bounds', engine.analyze, [{'kind': RCA}], limiter_dbfs=level)
        for level in (-12, -0.1):
            report = engine.analyze([{'kind': RCA}], limiter_dbfs=level)
            self.assertEqual(report['config']['filters']['limiter']['parameters']['clip_limit'], level)

    def test_empty_sources(self):
        for sources in ([], ()):
            self.refused('empty_sources', engine.analyze, sources)

    def test_source_volts(self):
        for volts in (0, -1):
            self.refused('non_positive_vrms', engine.analyze, [{'kind': RCA, 'vrms': volts}])

    def test_unknown_kind(self):
        for kind in ('cassette', '', None, 3, ['x']):
            self.refused('unknown_source_kind', engine.analyze, [{'kind': kind}])
        self.refused('unknown_source_kind', engine.analyze, [{}])

    def test_not_finite_anywhere(self):
        for value in NOT_FINITE:
            for name in ('adc_max_dbu', 'adc_noise_dbfs', 'mains_hz', 'notch_q', 'notch_gain_db', 'limiter_dbfs'):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused('non_finite_number', engine.analyze, [{'kind': RCA}], **{name: value})
            for name in ('dbu', 'dbv', 'vrms', 'crest_db', 'requested_gain_db'):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused('non_finite_number', engine.analyze, [{'kind': RCA, name: value}])
            self.refused('non_finite_number', engine.analyze, [{'kind': 'digital_stream', 'dbfs': value}])

    def test_units_that_do_not_fit(self):
        for source in ({'kind': RCA, 'dbfs': -14}, {'kind': 'digital_stream', 'dbu': 4},
                       {'kind': RCA, 'dbu': 4, 'dbv': -10}):
            self.refused('invalid_argument', engine.analyze, [source])

    def test_digital_above_full_scale(self):
        self.refused('invalid_argument', engine.analyze, [{'kind': 'digital_stream', 'dbfs': -10, 'crest_db': 11}])

    def test_names(self):
        for name in ('', '  ', 'a\nfilters:', 'a\u2028b', 'x' * 65, 5):
            self.refused('invalid_argument', engine.analyze, [{'kind': RCA, 'name': name}])
        self.refused('invalid_argument', engine.analyze, [{'kind': RCA}, {'kind': RCA}])

    def test_unknown_field_and_active_source(self):
        self.refused('invalid_argument', engine.analyze, [{'kind': RCA, 'shelf': 1}])
        self.refused('invalid_argument', engine.analyze, [{'kind': RCA}], active_source='nobody')

    def test_too_many_sources(self):
        self.refused('invalid_argument', engine.analyze, [{'kind': RCA, 'name': str(n)} for n in range(17)])


class Config(Case):
    def test_lint_of_every_safe_preset_and_source(self):
        for name in SAFE:
            for source in engine.PRESETS[name]['sources']:
                with self.subTest(preset=name, source=source['name']):
                    report = engine.analyze_preset(name, active_source=source['name'])
                    lint = dsp_linter.lint_dsp_config(report['config'], speaker_mode='stereo')
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                    self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_lint_at_the_bounds(self):
        for q, gain, limiter in itertools.product((12, 100), (-24, 0), (-12, -0.1)):
            report = engine.analyze([{'kind': RCA}], hum=(24, 12, 9, 5), notches=True, notch_q=q, notch_gain_db=gain,
                                    limiter_dbfs=limiter)
            self.assertEqual(report['lint']['verdict'], 'pass')

    def test_limiter_is_last_and_every_gain_is_a_cut(self):
        for name in SAFE:
            config = engine.analyze_preset(name)['config']
            self.assertEqual(config['pipeline'][-1]['channels'], [0, 1])
            last = config['filters'][config['pipeline'][-1]['names'][-1]]
            self.assertEqual(last['type'], 'Limiter')
            self.assertTrue(-12 <= last['parameters']['clip_limit'] <= -0.1)
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_trim_of_the_active_source(self):
        report = engine.analyze([{'kind': RCA}, {'kind': PRO, 'crest_db': 6}], active_source=PRO)
        self.assertEqual(report['config']['filters']['source_trim']['parameters']['gain'],
                         report['sources'][1]['trim_db'])
        self.assertLess(report['sources'][1]['trim_db'], 0)

    def test_default_active_source(self):
        sources = [{'kind': 'digital_stream'}, {'kind': RCA}]
        self.assertEqual(engine.analyze(sources)['active_source'], 'digital_stream')
        self.assertEqual(engine.analyze(sources, hum=(24, 12, 9, 5))['active_source'], RCA)

    def test_devices_are_placeholders(self):
        devices = engine.analyze([{'kind': RCA}])['config']['devices']
        for side in ('capture', 'playback'):
            self.assertTrue(devices[side]['device'].startswith('hw:CHANGE_ME_'))

    def test_build_config_refuses_a_boost(self):
        self.refused('positive_gain', engine.build_config, 0.1)
        self.refused('positive_gain', engine.build_config, 0, [{'freq_hz': 60, 'q': 30, 'gain_db': 1}])
        self.refused('unsafe_q', engine.build_config, 0, [{'freq_hz': 60, 'q': 0.9, 'gain_db': -1}])

    def test_changed_configs_are_refused(self):
        def limiter_first(config):
            config['pipeline'][0]['names'].reverse()

        def one_output(config):
            config['pipeline'][0]['channels'] = [0]

        def volume(config):
            config['devices']['volume_limit'] = 6

        def shelf(config):
            config['filters']['shelf'] = {'type': 'Biquad', 'parameters': {'type': 'Lowshelf', 'freq': 80, 'q': 0.9,
                                                                           'gain': -3}}

        def linear(config):
            config['filters']['source_trim']['parameters']['scale'] = 'linear'

        def empty(config):
            config['pipeline'][0]['names'] = []

        good = engine.build_config(-3)
        self.assertTrue(engine.assert_safe_config(good))
        for change in (limiter_first, one_output, volume, shelf, linear, empty):
            with self.subTest(change.__name__):
                bad = copy.deepcopy(good)
                change(bad)
                with self.assertRaises(engine.SourceSwitchingHumError):
                    engine.assert_safe_config(bad)

    @unittest.skipUnless(_yaml, 'PyYAML is not installed')
    def test_yaml_is_the_config(self):
        for name in SAFE:
            report = engine.analyze_preset(name)
            self.assertEqual(_yaml.safe_load(report['yaml']), report['config'])

    def test_yaml_of_tiny_numbers(self):
        self.assertIn('gain: -1.0e-05', engine.to_yaml(engine.build_config(-0.00001)))


class Presets(Case):
    def test_expected_diagnoses(self):
        for name, expected in (('ground_loop_60hz_shop_charger', 'ground_loop_hum'),
                               ('noisy_wallwart_120hz_ripple', 'power_supply_rectifier_ripple'),
                               ('ground_loop_50hz_eu_garage', 'ground_loop_hum'),
                               ('led_dimmer_buzz_180hz', 'dimmer_or_motor_buzz')):
            self.assertEqual(engine.analyze_preset(name)['hum']['classification'], expected)

    def test_required_presets_exist(self):
        self.assertLessEqual({'mixed_spotify_turntable_tv', 'pro_balanced_and_consumer_rca_rig',
                              'ground_loop_60hz_shop_charger', 'noisy_wallwart_120hz_ripple', *UNSAFE},
                             set(engine.PRESETS))

    def test_unsafe_presets(self):
        for name, code in UNSAFE.items():
            self.refused(code, engine.analyze_preset, name)

    def test_alignment_of_every_safe_preset(self):
        for name in SAFE:
            rows = engine.analyze_preset(name)['sources']
            self.assertLessEqual(max(row['trim_db'] for row in rows), 0)
            self.assertEqual(len({row['aligned_nominal_dbfs'] for row in rows}), 1)

    def test_presets_are_copies(self):
        engine.list_presets()['mixed_spotify_turntable_tv']['sources'].clear()
        engine.preset_options('mixed_spotify_turntable_tv')['sources'].clear()
        self.assertEqual(len(engine.PRESETS['mixed_spotify_turntable_tv']['sources']), 3)


class CommandLine(Case):
    def test_exit_status_of_every_preset(self):
        for name in engine.PRESETS:
            code, out, err = main('--preset', name)
            if name in UNSAFE:
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith(f'error: {UNSAFE[name]}: '))
            else:
                self.assertEqual(code, 0 if engine.analyze_preset(name)['status'] == 'pass' else 1)
                self.assertEqual(err, '')

    def test_json_of_every_safe_preset(self):
        for name in SAFE:
            _, out, _ = main('--preset', name, '--json')
            report = json.loads(out)
            self.assertEqual(report, engine.analyze_preset(name))
            self.assertIs(report['applied'], False)
            for key in ('sources', 'hum', 'recommendations', 'safety_bounds', 'lint', 'config', 'yaml'):
                self.assertIn(key, report)

    def test_yaml(self):
        _, out, _ = main('--preset', 'mixed_spotify_turntable_tv', '--yaml')
        self.assertEqual(out, engine.analyze_preset('mixed_spotify_turntable_tv')['yaml'])

    def test_list_presets(self):
        code, out, _ = main('--list-presets')
        self.assertEqual(code, 0)
        for name in engine.PRESETS:
            self.assertIn(name, out)
        self.assertEqual(json.loads(main('--list-presets', '--json')[1]), engine.PRESETS)

    def test_own_sources(self):
        code, out, _ = main('--source', PRO + ',name=desk,dbu=0,crest=12', '--source', RCA + ',gain=-2,vrms=0.3',
                            '--active-source', 'desk', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['active_source']), (0, 'desk'))
        self.assertEqual(report['sources'][1]['trim_db'], -2)

    def test_options_replace_the_preset(self):
        _, out, _ = main('--preset', 'ground_loop_60hz_shop_charger', '--hum=-3,20,1,1', '--mains-hz', '50',
                         '--notch-q', '20', '--notch-gain-db', '-5', '--limiter-dbfs', '-3', '--json')
        report = json.loads(out)
        self.assertEqual(report['notches'], [{'freq_hz': 100.0, 'q': 20.0, 'temporary': True, 'gain_db': -5.0}])
        self.assertEqual(report['config']['filters']['limiter']['parameters']['clip_limit'], -3)

    REFUSED = (
        ((), 'empty_sources'),
        (('--source', RCA, '--mains-hz', '55'), 'invalid_mains_hz'),
        (('--source', RCA + ',gain=3'), 'positive_gain'),
        (('--source', RCA, '--notch-gain-db', '2'), 'positive_gain'),
        (('--source', RCA, '--notch-q', '0.5'), 'unsafe_q'),
        (('--source', RCA, '--limiter-dbfs', '0'), 'limiter_out_of_bounds'),
        (('--source', RCA, '--limiter-dbfs', '-13'), 'limiter_out_of_bounds'),
        (('--source', RCA + ',vrms=0'), 'non_positive_vrms'),
        (('--source', RCA + ',vrms=nan'), 'non_finite_number'),
        (('--source', RCA, '--adc-max-dbu', 'inf'), 'non_finite_number'),
        (('--source', 'cassette'), 'unknown_source_kind'),
        (('--source', RCA, '--hum', '1,2'), 'invalid_argument'),
        (('--source', RCA + ',loud'), 'invalid_argument'),
        (('--source', RCA, '--hum-notches'), 'missing_field'),
        (('--preset', 'nope'), 'invalid_argument'))

    def test_refusals_with_main(self):
        for argv, code in self.REFUSED:
            with self.subTest(argv):
                status, out, err = main(*argv)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith(f'error: {code}: '), err)
                self.assertEqual(err.count('\n'), 1)

    def test_refusals_with_the_module(self):
        for argv, code in (*self.REFUSED[:8], *((('--preset', name), code) for name, code in UNSAFE.items())):
            with self.subTest(argv):
                done = run(*argv)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertTrue(done.stderr.startswith(f'error: {code}: '), done.stderr)

    def test_refusal_as_json(self):
        code, out, _ = main('--preset', 'unsafe_positive_source_boost', '--json')
        self.assertEqual((code, json.loads(out)['code']), (2, 'positive_gain'))

    def test_wrong_arguments(self):
        for argv in (('--nope',), ('--json', '--yaml'), ('--preset',)):
            self.assertEqual(main(*argv)[0], 2)

    def test_module_json(self):
        done = run('--preset', 'pro_balanced_and_consumer_rca_rig', '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)['status']), (0, 'pass'))


class Page(unittest.TestCase):
    TEXT = DOC.read_text(encoding='utf-8')

    def test_examples_are_verbatim(self):
        found = re.findall(r'```sh\n(python3 -m [^\n]+)\n```\n\n```(?:text|yaml)\n(.*?)```', self.TEXT, re.S)
        self.assertEqual(len(found), self.TEXT.count('```sh\n'))
        for command, expected in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                _, out, err = main(*words[3:])
                self.assertEqual(out + err, expected)

    def test_python_example(self):
        code = re.search(r'```python\n(.*?)```', self.TEXT, re.S)[1]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, str(DOC), 'exec'), {})
        self.assertIn("('cd player', 0.0)", out.getvalue())

    def test_defaults_table(self):
        for kind, spec in engine.SOURCE_KINDS.items():
            row = re.search(rf'^\| `{kind}` \| (\w+) \| ([+-]\d+) (\w+) \| (\d+) dB \| ([+-]\d+) ', self.TEXT, re.M)
            self.assertEqual((row[1], float(row[2]), row[3].lower(), float(row[4]), float(row[5])),
                             (spec['path'], spec['level'], spec['unit'], spec['crest_db'],
                              spec['level'] + spec['crest_db']))


if __name__ == '__main__':
    unittest.main()
