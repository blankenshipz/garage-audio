"""The balanced interconnect engine: cable, level and hum math, flags, refusals, CamillaDSP output and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers were
worked out by hand. Run it with PYTHONPATH=. python3 -B tests/balanced_interconnect_cmrr_engine.py.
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
from garage_audio import balanced_interconnect_cmrr_engine as bi
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = ROOT / 'garage_audio/balanced_interconnect_cmrr_engine.py'
PAGE = ROOT / 'docs/balanced-interconnect-cmrr-engine.md'
CLEAN, HOT, LONG, ISOLATED = ('balanced_xlr_pro_15m_clean', 'pro_dac_to_consumer_amp_rca_hot_hum',
                              'long_25m_rca_high_z_hf_rolloff', 'transformer_di_split_breaker_isolated')
SAFE = (CLEAN, HOT, LONG, ISOLATED)
UNSAFE = ('unsafe_positive_level_boost', 'unsafe_limiter_0db')
PRO, CONSUMER = 'pro_plus4_dbu', 'consumer_minus10_dbv'
RCA, XLR = 'unbalanced_rca_ts', 'balanced_xlr_trs'
OPTIMAL = ['INTERCONNECT_CLEAN_OPTIMAL']
NUMBERS = ('cable_length_m', 'cable_cap_pf_per_m', 'source_z_ohm', 'load_z_ohm', 'cmrr_db', 'mains_hz',
           'ground_diff_mv', 'limiter_db')


def run(*argv):
    """(exit status, stdout, stderr) of the command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = bi.main(list(argv))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def read_yaml(text):
    """The part of YAML that the engine writes: nested mappings, flow lists and one level of block list."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith('#')]

    def scalar(word):
        if word.startswith('['):
            return [scalar(part.strip()) for part in word[1:-1].split(',')]
        try:
            return json.loads(word)
        except ValueError:
            return word

    def block(indent):
        result = {}
        while lines:
            line = lines[0]
            depth = len(line) - len(line.lstrip())
            if depth < indent or line.lstrip().startswith('- '):
                break
            assert depth == indent, line
            key, _, value = lines.pop(0).strip().partition(':')
            assert key not in result, key
            if value.strip():
                result[key] = scalar(value.strip())
            elif lines[0].lstrip().startswith('- '):
                result[key] = []
                while lines and lines[0].lstrip().startswith('- '):
                    lines[0] = lines[0].replace('- ', '  ', 1)
                    result[key].append(block(len(lines[0]) - len(lines[0].lstrip())))
            else:
                result[key] = block(indent + 2)
        return result

    result = block(0)
    assert not lines, lines
    return result


class Case(unittest.TestCase):
    def refuses(self, field, *args, **values):
        with self.assertRaises(bi.InterconnectError) as caught:
            bi.analyze(*args, **values)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(caught.exception.message.startswith(field + ':'), caught.exception.message)

    def cli_refuses(self, *argv):
        status, out, err = run(*argv)
        self.assertEqual(status, 2)
        self.assertEqual(out, '')
        self.assertIn('error:', err)
        return err

    def assert_lint_clean(self, config):
        lint = lint_dsp_config(config)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))


class CableTests(Case):
    def test_total_capacitance(self):
        self.assertEqual(bi.analyze(cable_length_m=25, cable_cap_pf_per_m=100)['c_total_pf'], 2500.0)
        self.assertEqual(bi.analyze(cable_length_m=4, cable_cap_pf_per_m=52.5)['c_total_pf'], 210.0)

    def test_effective_resistance(self):
        # 600 * 10000 / 10600
        self.assertAlmostEqual(bi.effective_resistance_ohm(600, 10_000), 566.0377, places=4)

    def test_equal_resistances_halve(self):
        self.assertEqual(bi.effective_resistance_ohm(1000, 1000), 500.0)

    def test_cutoff_by_hand(self):
        # 1 / (2 pi * 1000 ohm * 1 nF) = 159154.943 Hz
        self.assertAlmostEqual(bi.cutoff_hz(2000, 2000, 1000), 159154.943, places=3)

    def test_cutoff_of_the_long_run(self):
        # 2200 || 47000 = 2101.626 ohm with 2.5 nF
        self.assertAlmostEqual(bi.analyze(LONG)['r_eff_ohm'], 2101.626016, places=6)
        self.assertAlmostEqual(bi.analyze(LONG)['f_c_hz'], 30291.774, delta=0.5)

    def test_hf_loss_at_the_cutoff_is_3_db(self):
        self.assertAlmostEqual(bi.hf_loss_db(20_000), -3.0103, places=4)

    def test_hf_loss_an_octave_above_the_cutoff(self):
        self.assertAlmostEqual(bi.hf_loss_db(10_000), -6.9897, places=4)

    def test_hf_loss_of_the_long_run(self):
        # -10 log10(1 + (20000 / 30291.77)^2)
        self.assertAlmostEqual(bi.analyze(LONG)['hf_loss_20khz_db'], -1.5711, places=3)

    def test_hf_loss_is_never_positive(self):
        for length in (0.01, 1, 10, 100, 300):
            for source in (0.1, 100, 600, 10_000):
                with self.subTest(length=length, source=source):
                    self.assertLessEqual(bi.analyze(cable_length_m=length, source_z_ohm=source)['hf_loss_20khz_db'], 0)

    def test_twice_the_length_halves_the_cutoff(self):
        short, long = bi.analyze(cable_length_m=10), bi.analyze(cable_length_m=20)
        self.assertAlmostEqual(short['f_c_hz'] / long['f_c_hz'], 2.0, places=6)

    def test_bridging_ratio(self):
        self.assertEqual(bi.analyze(source_z_ohm=200, load_z_ohm=10_000)['bridging_ratio'], 50.0)

    def test_matched_impedance_loses_6_db(self):
        self.assertAlmostEqual(bi.analyze(source_z_ohm=600, load_z_ohm=600)['divider_loss_db'], -6.0206, places=4)

    def test_divider_loss_at_a_ratio_of_ten(self):
        # 20 log10(10 / 11)
        self.assertAlmostEqual(bi.analyze(source_z_ohm=1000, load_z_ohm=10_000)['divider_loss_db'], -0.827854, places=6)


class LevelTests(Case):
    def test_nominal_levels(self):
        report = bi.analyze(HOT)
        self.assertEqual((report['source_level_dbu'], report['load_level_dbu']), (4.0, -7.788))
        self.assertEqual((report['source_level_vrms'], report['load_level_vrms']), (1.228, 0.3162))

    def test_dbu_and_volts_agree(self):
        for level, volts in bi.LEVELS_VRMS.items():
            self.assertAlmostEqual(20 * math.log10(volts / 0.7746), bi.LEVELS_DBU[level], delta=0.01)

    def test_pro_into_consumer(self):
        report = bi.analyze(source_level=PRO, load_level=CONSUMER)
        self.assertEqual((report['level_mismatch_db'], report['recommended_trim_db']), (11.788, -11.788))
        self.assertEqual(round(report['level_mismatch_db'], 2), 11.79)

    def test_consumer_into_pro_is_never_boosted(self):
        report = bi.analyze(source_level=CONSUMER, load_level=PRO)
        self.assertEqual((report['level_mismatch_db'], report['recommended_trim_db']), (-11.788, 0.0))

    def test_same_levels_need_no_trim(self):
        for level in (PRO, CONSUMER):
            report = bi.analyze(source_level=level, load_level=level)
            self.assertEqual((report['level_mismatch_db'], report['recommended_trim_db']), (0.0, 0.0))

    def test_no_combination_has_a_positive_gain(self):
        for topology in bi.TOPOLOGIES:
            for source in (PRO, CONSUMER):
                for load in (PRO, CONSUMER):
                    with self.subTest(topology=topology, source=source, load=load):
                        report = bi.analyze(topology=topology, source_level=source, load_level=load,
                                            apply_emergency_hum_notch=True)
                        self.assertLessEqual(report['recommended_trim_db'], 0)
                        for item in report['dsp']['config']['filters'].values():
                            self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_trim_function_is_cut_only(self):
        self.assertEqual([bi.cut_only_trim_db(value) for value in (-20, 0, 6)], [0.0, 0.0, -6])

    def test_no_negative_zero(self):
        for preset in SAFE:
            self.assertNotRegex(json.dumps(bi.analyze(preset)), r'-0\.0\b(?!\d)')


class HumTests(Case):
    def test_ground_voltage_in_dbu(self):
        # 20 log10(0.001 / 0.775)
        self.assertAlmostEqual(bi.millivolts_to_dbu(1), -57.786034, places=6)
        self.assertEqual(bi.millivolts_to_dbu(775), 0.0)

    def test_unbalanced_has_no_rejection(self):
        report = bi.analyze(topology=RCA, ground_diff_mv=1)
        self.assertEqual(report['rejection_db'], 0.0)
        self.assertAlmostEqual(report['hum_dbu'], -57.786034, places=6)
        self.assertAlmostEqual(report['hum_snr_db'], 61.786034, places=6)

    def test_cmrr_does_not_help_unbalanced(self):
        self.assertEqual(bi.analyze(topology=RCA, cmrr_db=90)['rejection_db'], 0.0)

    def test_balanced(self):
        report = bi.analyze(ground_diff_mv=1, cmrr_db=70)
        self.assertAlmostEqual(report['hum_dbu'], -127.786034, places=6)
        self.assertAlmostEqual(report['hum_snr_db'], 131.786034, places=6)

    def test_pseudo_balanced_uses_the_cmrr(self):
        report = bi.analyze(topology='pseudo_balanced_impedance', cmrr_db=40)
        self.assertEqual(report['rejection_db'], 40.0)
        self.assertAlmostEqual(report['hum_snr_db'], 101.786034, places=6)

    def test_transformer_adds_20_db(self):
        report = bi.analyze(topology='transformer_isolated_di', cmrr_db=70, ground_diff_mv=100)
        self.assertEqual(report['rejection_db'], 90.0)
        self.assertAlmostEqual(report['hum_snr_db'], 111.786034, places=6)

    def test_default_cmrr(self):
        expected = {XLR: 70.0, RCA: 0.0, 'pseudo_balanced_impedance': 70.0, 'transformer_isolated_di': 70.0}
        for topology, cmrr in expected.items():
            with self.subTest(topology=topology):
                self.assertEqual(bi.analyze(topology=topology)['inputs']['cmrr_db'], cmrr)

    def test_ten_times_the_voltage_is_20_db(self):
        low, high = bi.analyze(ground_diff_mv=2), bi.analyze(ground_diff_mv=20)
        self.assertAlmostEqual(high['hum_dbu'] - low['hum_dbu'], 20.0, places=5)

    def test_consumer_level_has_less_margin(self):
        pro, consumer = bi.analyze(source_level=PRO), bi.analyze(source_level=CONSUMER)
        self.assertAlmostEqual(pro['hum_snr_db'] - consumer['hum_snr_db'], 11.788, places=5)

    def test_no_ground_difference(self):
        report = bi.analyze(topology=RCA, ground_diff_mv=0)
        self.assertEqual((report['ground_diff_dbu'], report['hum_dbu'], report['hum_snr_db']), (None, None, None))
        self.assertEqual(report['flags'], OPTIMAL)
        self.assertIn('no ground difference', bi.format_report(report))

    def test_mains_frequency_does_not_change_the_hum(self):
        self.assertEqual(bi.analyze(mains_hz=50)['hum_dbu'], bi.analyze(mains_hz=60)['hum_dbu'])


class FlagTests(Case):
    def flags(self, **values):
        return bi.analyze(**values)['flags']

    def test_clean(self):
        self.assertEqual(self.flags(), OPTIMAL)

    def test_hot(self):
        self.assertEqual(self.flags(load_level=CONSUMER), ['LEVEL_MISMATCH_HOT_TRIM_REQUIRED'])

    def test_underdriven(self):
        report = bi.analyze(source_level=CONSUMER)
        self.assertEqual(report['flags'], ['UNDERDRIVEN_CONSUMER_TO_PRO_WARN'])
        self.assertRegex(' '.join(report['recommendations']), 'hardware gain stage.*DI box')

    def test_hum_threshold(self):
        # The SNR is 70 dB with a CMRR of 8.213966 dB
        self.assertEqual(self.flags(cmrr_db=8.22), OPTIMAL)
        self.assertEqual(self.flags(cmrr_db=8.21), ['GROUND_LOOP_HUM_AUDIBLE'])

    def test_long_unbalanced_threshold(self):
        self.assertEqual(self.flags(topology=RCA, ground_diff_mv=0, cable_length_m=5.0), OPTIMAL)
        self.assertEqual(self.flags(topology=RCA, ground_diff_mv=0, cable_length_m=5.01), ['LONG_UNBALANCED_RUN_WARN'])

    def test_long_balanced_is_fine(self):
        self.assertEqual(self.flags(cable_length_m=50), OPTIMAL)

    def test_rolloff_threshold(self):
        # -0.5 dB at 20 kHz is a cutoff of 57255 Hz: 2 nF with 1389.9 ohm, which is 1493.7 ohm into 20 kohm
        self.assertEqual(self.flags(cable_length_m=20, source_z_ohm=1490), OPTIMAL)
        self.assertEqual(self.flags(cable_length_m=20, source_z_ohm=1497), ['CABLE_HF_ROLLOFF_WARN'])

    def test_bridging_threshold(self):
        self.assertEqual(self.flags(source_z_ohm=1000, load_z_ohm=10_000), OPTIMAL)
        self.assertEqual(self.flags(source_z_ohm=1000, load_z_ohm=9999), ['LOW_BRIDGING_RATIO_WARN'])

    def test_many_flags_and_never_clean_with_another(self):
        flags = self.flags(topology=RCA, cable_length_m=50, source_z_ohm=5000, load_z_ohm=10_000, load_level=CONSUMER)
        self.assertEqual(flags, ['LEVEL_MISMATCH_HOT_TRIM_REQUIRED', 'GROUND_LOOP_HUM_AUDIBLE', 'LONG_UNBALANCED_RUN_WARN',
                                 'CABLE_HF_ROLLOFF_WARN', 'LOW_BRIDGING_RATIO_WARN'])

    def test_every_flag_has_advice(self):
        self.assertEqual(set(bi.ADVICE), set(bi.FLAGS))

    def test_hum_advice_keeps_the_earth(self):
        self.assertIn('Never lift the safety earth', bi.ADVICE['GROUND_LOOP_HUM_AUDIBLE'])

    def test_large_ground_voltage_needs_an_electrician(self):
        self.assertIn('electrician', ' '.join(bi.analyze(ground_diff_mv=1001)['recommendations']))
        self.assertNotIn('electrician', ' '.join(bi.analyze(ground_diff_mv=1000)['recommendations']))


class PresetTests(Case):
    def test_flags(self):
        expected = {CLEAN: OPTIMAL, HOT: ['LEVEL_MISMATCH_HOT_TRIM_REQUIRED', 'GROUND_LOOP_HUM_AUDIBLE'],
                    LONG: ['GROUND_LOOP_HUM_AUDIBLE', 'LONG_UNBALANCED_RUN_WARN', 'CABLE_HF_ROLLOFF_WARN'],
                    ISOLATED: OPTIMAL}
        self.assertEqual(set(expected), set(bi.PRESETS))
        for preset, flags in expected.items():
            with self.subTest(preset=preset):
                self.assertEqual(bi.analyze(preset)['flags'], flags)

    def test_isolation_is_what_makes_the_transformer_preset_clean(self):
        self.assertIn('GROUND_LOOP_HUM_AUDIBLE', bi.analyze(ISOLATED, topology=RCA)['flags'])

    def test_unsafe_presets_are_refused(self):
        self.refuses('allow_positive_level_boost', UNSAFE[0])
        self.refuses('limiter_db', UNSAFE[1])

    def test_other_values_do_not_rescue_an_unsafe_preset(self):
        self.refuses('allow_positive_level_boost', UNSAFE[0], allow_positive_level_boost=False)
        self.refuses('limiter_db', UNSAFE[1], limiter_db=-1.0)

    def test_values_replace_those_of_a_preset(self):
        self.assertEqual(bi.analyze(CLEAN, cable_length_m=7)['inputs']['cable_length_m'], 7.0)

    def test_unknown_preset(self):
        for preset in ('nope', '', 1, []):
            with self.subTest(preset=preset):
                self.refuses('preset', preset)


class RefusalTests(Case):
    def test_boost(self):
        self.refuses('allow_positive_level_boost', allow_positive_level_boost=True)

    def test_length(self):
        for value in (0, -1, 300.01):
            self.refuses('cable_length_m', cable_length_m=value)
        bi.analyze(cable_length_m=300)

    def test_capacitance(self):
        for value in (0, -100):
            self.refuses('cable_cap_pf_per_m', cable_cap_pf_per_m=value)

    def test_source_impedance(self):
        for value in (0, -150):
            self.refuses('source_z_ohm', source_z_ohm=value)

    def test_load_impedance(self):
        for value in (0, -1):
            self.refuses('load_z_ohm', load_z_ohm=value)

    def test_cmrr(self):
        for topology in bi.TOPOLOGIES:
            for value in (-0.1, 120.1):
                self.refuses('cmrr_db', topology=topology, cmrr_db=value)
        for value in (0, 120):
            bi.analyze(cmrr_db=value)

    def test_ground_difference(self):
        self.refuses('ground_diff_mv', ground_diff_mv=-0.001)

    def test_mains(self):
        for value in (0, 55, 59.9, 400):
            self.refuses('mains_hz', mains_hz=value)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refuses('limiter_db', limiter_db=value)
        for value in (-12, -0.1):
            self.assertEqual(bi.analyze(limiter_db=value)['dsp']['config']['filters']['safety_limiter']['parameters']
                             ['clip_limit'], value)

    def test_not_finite_numbers(self):
        for field in NUMBERS:
            for value in (math.nan, math.inf, -math.inf, True, '1', [1], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:10]):
                    self.refuses(field, **{field: value})

    def test_unknown_choices(self):
        for field in ('topology', 'source_level', 'load_level'):
            for value in ('nope', '', None, 4, []):
                with self.subTest(field=field, value=value):
                    self.refuses(field, **{field: value})

    def test_switches_must_be_booleans(self):
        for field in ('apply_emergency_hum_notch', 'allow_positive_level_boost'):
            self.refuses(field, **{field: 1})

    def test_unknown_field(self):
        self.refuses('gain_db', gain_db=3)

    def test_numbers_beyond_floating_point(self):
        for values in ({'cable_cap_pf_per_m': 5e-324}, {'cable_cap_pf_per_m': 1e308},
                       {'source_z_ohm': 1e308, 'load_z_ohm': 1e308}, {'source_z_ohm': 1e300, 'load_z_ohm': 1e-300}):
            with self.subTest(values=values):
                self.refuses('inputs', **values)


class DspTests(Case):
    def test_every_safe_preset_passes_the_linter(self):
        for preset in SAFE:
            for notch in (False, True):
                with self.subTest(preset=preset, notch=notch):
                    dsp = bi.analyze(preset, apply_emergency_hum_notch=notch)['dsp']
                    self.assert_lint_clean(dsp['config'])
                    self.assertEqual(dsp['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_yaml_text_is_the_checked_configuration(self):
        for preset in SAFE:
            for notch in (False, True):
                with self.subTest(preset=preset, notch=notch):
                    dsp = bi.analyze(preset, apply_emergency_hum_notch=notch)['dsp']
                    parsed = read_yaml(dsp['yaml'])
                    self.assertEqual(parsed, dsp['config'])
                    self.assert_lint_clean(parsed)

    def test_no_notch_by_default(self):
        dsp = bi.analyze(HOT)['dsp']
        self.assertEqual(dsp['notch_hz'], [])
        self.assertEqual(list(dsp['config']['filters']), ['level_match_trim', 'safety_limiter'])

    def test_notches_follow_the_mains(self):
        for mains in (50, 60):
            dsp = bi.analyze(mains_hz=mains, apply_emergency_hum_notch=True)['dsp']
            self.assertEqual(dsp['notch_hz'], [mains, 2 * mains])
            for freq in (mains, 2 * mains):
                self.assertEqual(dsp['config']['filters'][f'hum_notch_{freq}hz']['parameters'],
                                 {'type': 'Peaking', 'freq': freq, 'q': 16.0, 'gain': -12.0})

    def test_response(self):
        config = bi.analyze(HOT, apply_emergency_hum_notch=True)['dsp']['config']
        report = analyze_chain_response(config, frequencies_hz=[60.0, 1000.0])
        for channel in report['channels']:  # the notch at 120 Hz still takes 0.03 dB at 60 Hz
            self.assertAlmostEqual(channel['magnitude_db'][0], -11.788 - 12, delta=0.05)
            self.assertAlmostEqual(channel['magnitude_db'][1], -11.788, delta=0.01)
            self.assertLessEqual(channel['peak_gain_db'], -11.788)

    def test_limiter_is_last_on_both_channels(self):
        step, = bi.analyze(HOT, apply_emergency_hum_notch=True)['dsp']['config']['pipeline']
        self.assertEqual((step['channels'], step['names'][0], step['names'][-1]),
                         ([0, 1], 'level_match_trim', 'safety_limiter'))

    def test_config_function_refuses_a_boost(self):
        for trim in (0.01, 3, math.nan):
            with self.assertRaises(bi.InterconnectError):
                bi.camilladsp_config(trim)

    def test_config_function_refuses_a_bad_limiter_and_notch(self):
        for values in ({'limiter_db': 0.0}, {'limiter_db': -13}, {'notch_hz': [0]}, {'notch_hz': [30_000]}):
            with self.subTest(values=values), self.assertRaises(bi.InterconnectError):
                bi.camilladsp_config(**values)

    def test_emit_function(self):
        self.assertEqual(bi.emit_camilladsp_yaml(HOT), bi.analyze(HOT)['dsp']['yaml'])


class CommandTests(Case):
    def test_default_preset(self):
        status, out, err = run()
        self.assertEqual((status, err), (0, ''))
        self.assertIn(CLEAN, out)
        self.assertIn(OPTIMAL[0], out)

    def test_json(self):
        for preset in SAFE:
            status, out, _ = run('--preset', preset, '--json')
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(out), json.loads(json.dumps(bi.analyze(preset))))

    def test_text(self):
        for preset in SAFE:
            status, out, _ = run('--preset', preset)
            self.assertEqual(status, 0)
            self.assertIn(', '.join(bi.analyze(preset)['flags']), out)

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_json(self):
        presets = json.loads(run('--list-presets', '--json')[1])
        self.assertEqual({name for name, item in presets.items() if item['safe']}, set(SAFE))

    def test_emit_yaml(self):
        for preset in SAFE:
            status, out, _ = run('--preset', preset, '--emit-yaml', '--apply-emergency-hum-notch')
            self.assertEqual(status, 0)
            self.assertEqual(out, bi.emit_camilladsp_yaml(preset, apply_emergency_hum_notch=True))
            self.assert_lint_clean(read_yaml(out))

    def test_every_option_arrives(self):
        values = {'topology': RCA, 'cable_length_m': 4.0, 'cable_cap_pf_per_m': 80.0, 'source_z_ohm': 300.0,
                  'load_z_ohm': 12_000.0, 'source_level': CONSUMER, 'load_level': CONSUMER, 'cmrr_db': 30.0,
                  'mains_hz': 50.0, 'ground_diff_mv': 0.5, 'limiter_db': -3.0}
        argv = [text for name, value in values.items() for text in ('--' + name.replace('_', '-'), str(value))]
        status, out, _ = run('--json', '--apply-emergency-hum-notch', *argv)
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs'],
                         {**values, 'apply_emergency_hum_notch': True, 'allow_positive_level_boost': False})

    def test_unsafe_presets(self):
        for preset in UNSAFE:
            for mode in ((), ('--json',), ('--emit-yaml',)):
                with self.subTest(preset=preset, mode=mode):
                    self.cli_refuses('--preset', preset, *mode)

    def test_refused_values(self):
        for argv in (('--allow-positive-level-boost',), ('--cable-length-m', '0'), ('--cable-length-m', '301'),
                     ('--cable-cap-pf-per-m', '0'), ('--source-z-ohm', '0'), ('--load-z-ohm', '-1'),
                     ('--cmrr-db', '-1'), ('--cmrr-db', '121'), ('--ground-diff-mv', '-1'), ('--mains-hz', '55'),
                     ('--limiter-db', '0'), ('--limiter-db', '-12.5'), ('--source-z-ohm', 'nan'),
                     ('--load-z-ohm', 'inf'), ('--topology', 'nope'), ('--source-level', 'nope'),
                     ('--load-level', 'nope'), ('--preset', 'nope'), ('--preset', ''), ('--cable-length-m', 'long'),
                     ('--no-such-option',)):
            with self.subTest(argv=argv):
                self.cli_refuses(*argv)

    def test_as_a_module(self):
        command = [sys.executable, '-B', '-m', 'garage_audio.balanced_interconnect_cmrr_engine']
        done = subprocess.run([*command, '--json'], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout)['flags'], OPTIMAL)
        done = subprocess.run([*command, '--preset', UNSAFE[1]], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: limiter_db:'))


class SourceTests(Case):
    def test_only_harmless_imports(self):
        names = set()
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add('.' * node.level + (node.module or ''))
        self.assertEqual(names, {'argparse', 'json', 'math', 'os', 'sys', '.dsp_linter'})

    def test_page_shows_the_real_output(self):
        blocks = re.findall(r'```console\n(.*?)```', PAGE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            command, _, shown = block.partition('\n')
            with self.subTest(command=command):
                words = shlex.split(command.removeprefix('$ '))
                self.assertEqual(words[:3], ['python3', '-m', 'garage_audio.balanced_interconnect_cmrr_engine'])
                _, out, err = run(*words[3:])
                self.assertEqual(shown, out + err)

    def test_page_names_every_flag_and_preset(self):
        page = PAGE.read_text(encoding='utf-8')
        for name in (*bi.FLAGS, *bi.ALL_PRESETS, *bi.TOPOLOGIES):
            self.assertIn(f'`{name}`', page)


if __name__ == '__main__':
    unittest.main()
