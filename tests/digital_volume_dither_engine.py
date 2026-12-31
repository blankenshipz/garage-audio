"""The digital volume and dither engine: formulas, flags, advice, hard limits, YAML, presets, command line and guide.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Expected values are worked
out here again from the formulas and not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/digital_volume_dither_engine.py.
"""
import ast
import json
import math
import re
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import digital_volume_dither_engine as dv
from garage_audio.dsp_linter import lint_dsp_config

MODULE = ROOT / 'garage_audio/digital_volume_dither_engine.py'
GUIDE = ROOT / 'docs/digital-volume-dither-engine.md'
SAFE = ('umc1820_24bit_daytime_transparent', 'late_night_minus48db_turn_down_amp_knob',
        'budget_16bit_usb_dongle_needs_tpdf', 'pro_24bit_high_gain_pa_hiss_floor')
UNSAFE = ('unsafe_positive_digital_volume', 'unsafe_12bit_unsupported')
BASE = {'source_bit_depth': 16, 'dac_bit_depth': 24, 'dac_real_snr_db': 106.0, 'sample_rate_hz': 48000,
        'digital_attenuation_db': -12.0, 'dsp_cut_headroom_db': 0.0, 'dither_type': 'none', 'amp_max_spl_db': 102.0,
        'room_noise_floor_dba': 38.0, 'limiter_db': -1.0}


def analyze(**changes):
    return dv.analyze_digital_volume(**{**BASE, **changes})


def results(**changes):
    return analyze(**changes)['results']


def flags(**changes):
    return analyze(**changes)['flags']


def emit(**changes):
    return dv.emit_camilladsp_yaml(**{**BASE, **changes})


def rss(*snrs):
    return -10 * math.log10(sum(math.pow(10, -snr / 10) for snr in snrs))


def cli(*argv):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.digital_volume_dither_engine', *argv], cwd=ROOT,
                          timeout=60, capture_output=True, text=True)


def parse_yaml(text):
    """The block YAML that the module writes: nested keys, one list of objects and flow lists of scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def scalar(word):
        if word.startswith('['):
            return [scalar(part.strip()) for part in word[1:-1].split(',')]
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        return float(word) if re.fullmatch(r'-?\d+\.\d+', word) else word

    def block(at, indent):
        if lines[at][1].startswith('- '):
            found = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                value, at = block(at, indent + 2)
                found.append(value)
            return found, at
        found = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, _, rest = lines[at][1].partition(':')
            at += 1
            if rest.strip():
                found[key] = scalar(rest.strip())
            else:
                found[key], at = block(at, lines[at][0])
        return found, at

    config, end = block(0, 0)
    assert end == len(lines), lines[end]
    return config


class QuantizationTests(unittest.TestCase):
    def check(self, bits, expected):
        self.assertAlmostEqual(results(dac_bit_depth=bits)['quantization_snr_db'], 6.0206 * bits + 1.7609, places=6)
        self.assertAlmostEqual(dv.quantization_snr_db(bits), expected, places=2)

    def test_16_bit(self):
        self.check(16, 98.09)

    def test_24_bit(self):
        self.check(24, 146.26)

    def test_32_bit(self):
        self.check(32, 194.42)

    def test_source_depth_is_only_reported(self):
        low, high = results(source_bit_depth=16), results(source_bit_depth=32)
        self.assertAlmostEqual(low.pop('source_quantization_snr_db'), 98.0905, places=6)
        self.assertAlmostEqual(high.pop('source_quantization_snr_db'), 194.4201, places=6)
        self.assertEqual(low, high)


class DitherPenaltyTests(unittest.TestCase):
    def check(self, kind, rate, expected):
        found = results(dac_bit_depth=16, dither_type=kind, sample_rate_hz=rate)
        self.assertAlmostEqual(found['dither_penalty_db'], expected, places=6)
        self.assertAlmostEqual(found['quantization_with_dither_snr_db'], 98.0905 + expected, places=6)

    def test_none(self):
        self.check('none', 48000, 0.0)

    def test_rectangular(self):
        self.check('rectangular', 48000, -3.01)

    def test_tpdf(self):
        self.check('triangular_tpdf', 48000, -4.77)

    def test_penalties_are_the_noise_powers(self):
        """The dither adds one or two more noises like that of the quantization."""
        self.assertAlmostEqual(dv.RECTANGULAR_PENALTY_DB, -10 * math.log10(2), places=2)
        self.assertAlmostEqual(dv.TPDF_PENALTY_DB, -10 * math.log10(3), places=2)

    def test_lipshitz_at_its_rate(self):
        self.check('lipshitz_441', 44100, -4.77 + 10)

    def test_f_weighted_at_its_rate(self):
        self.check('f_weighted_48', 48000, -4.77 + 12)

    def test_lipshitz_at_other_rates_is_tpdf(self):
        for rate in (48000, 88200, 96000, 192000):
            self.check('lipshitz_441', rate, -4.77)

    def test_f_weighted_at_other_rates_is_tpdf(self):
        for rate in (44100, 88200, 96000, 192000):
            self.check('f_weighted_48', rate, -4.77)

    def test_bonuses_are_in_the_published_ranges(self):
        self.assertTrue(8 <= dv.SHAPED_BONUS_DB['lipshitz_441'] <= 12)
        self.assertTrue(10 <= dv.SHAPED_BONUS_DB['f_weighted_48'] <= 15)


class DynamicRangeTests(unittest.TestCase):
    def test_combination(self):
        for bits, snr, kind, penalty in ((16, 94, 'none', 0), (16, 118, 'triangular_tpdf', -4.77),
                                         (24, 106, 'rectangular', -3.01), (24, 150, 'none', 0), (32, 118, 'none', 0)):
            with self.subTest(bits=bits, snr=snr):
                found = results(dac_bit_depth=bits, dac_real_snr_db=snr, dither_type=kind)
                self.assertAlmostEqual(found['combined_dac_dr_db'], rss(6.0206 * bits + 1.7609 + penalty, snr),
                                       places=5)

    def test_two_equal_noises_cost_3_db(self):
        self.assertAlmostEqual(dv.combine_snr_db(100, 100), 100 - 10 * math.log10(2), places=9)

    def test_never_better_than_the_worse_part(self):
        for snr in (40, 94, 98, 150):
            self.assertLess(results(dac_bit_depth=16, dac_real_snr_db=snr)['combined_dac_dr_db'], min(snr, 98.0905))

    def test_analog_noise_dominates_24_bit(self):
        self.assertAlmostEqual(results()['combined_dac_dr_db'], 106.0, places=2)

    def test_quantization_dominates_16_bit_on_a_good_dac(self):
        self.assertAlmostEqual(results(dac_bit_depth=16, dac_real_snr_db=130)['combined_dac_dr_db'], 98.09, places=2)

    def test_total_attenuation_is_the_sum(self):
        self.assertEqual(results(digital_attenuation_db=-12.5, dsp_cut_headroom_db=-3.25)['total_attenuation_db'],
                         -15.75)

    def test_effective_range(self):
        found = results(digital_attenuation_db=-20, dsp_cut_headroom_db=-5)
        self.assertAlmostEqual(found['effective_dr_db'], rss(146.2553, 106) - 25, places=5)

    def test_effective_bits(self):
        found = results(digital_attenuation_db=-20)
        self.assertAlmostEqual(found['effective_bits'], (rss(146.2553, 106) - 20 - 1.7609) / 6.0206, places=5)

    def test_one_bit_is_lost_per_6_db(self):
        self.assertAlmostEqual(results(digital_attenuation_db=0)['effective_bits']
                               - results(digital_attenuation_db=-6.0206)['effective_bits'], 1.0, places=5)

    def test_effective_bits_only_fall(self):
        found = [results(digital_attenuation_db=-step)['effective_bits'] for step in range(0, 121, 10)]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertLess(found[-1], 0)

    def test_acoustic_floor(self):
        self.assertAlmostEqual(results(amp_max_spl_db=120)['acoustic_dac_floor_dba'], 120 - rss(146.2553, 106),
                               places=5)

    def test_the_digital_volume_does_not_lower_the_hiss(self):
        self.assertEqual(results(digital_attenuation_db=0)['acoustic_dac_floor_dba'],
                         results(digital_attenuation_db=-60)['acoustic_dac_floor_dba'])


class KnobTests(unittest.TestCase):
    def knob(self, **changes):
        return results(**changes)['recommended_amp_knob_cut_db']

    def test_none_above_minus_30(self):
        self.assertEqual(self.knob(digital_attenuation_db=-29.9), 0.0)

    def test_from_minus_30_on(self):
        self.assertEqual(self.knob(digital_attenuation_db=-30), -10.0)

    def test_part_beyond_minus_20(self):
        self.assertEqual(self.knob(digital_attenuation_db=-48), -28.0)

    def test_rounded_towards_more_cut(self):
        self.assertEqual(self.knob(digital_attenuation_db=-40.2), -21.0)

    def test_never_more_than_the_volume_can_give_back(self):
        self.assertEqual(self.knob(digital_attenuation_db=-5.5, dsp_cut_headroom_db=-40), -5.0)
        self.assertEqual(self.knob(digital_attenuation_db=0, dsp_cut_headroom_db=-40), 0.0)

    def test_hiss_asks_for_a_cut_at_a_small_attenuation(self):
        found = results(amp_max_spl_db=130, room_noise_floor_dba=24, digital_attenuation_db=-12)
        self.assertEqual(found['recommended_amp_knob_cut_db'], -7.0)
        self.assertLessEqual(found['acoustic_floor_after_knob_cut_dba'], 18)

    def test_the_larger_cut_wins(self):
        self.assertEqual(self.knob(amp_max_spl_db=130, room_noise_floor_dba=24, digital_attenuation_db=-40), -20.0)

    def test_the_new_volume_is_never_a_boost(self):
        for volume in (0, -0.4, -3, -12, -30, -48.7, -90):
            for spl in (90, 135):
                found = results(digital_attenuation_db=volume, amp_max_spl_db=spl, room_noise_floor_dba=10)
                self.assertLessEqual(found['recommended_amp_knob_cut_db'], 0)
                self.assertLessEqual(found['digital_attenuation_after_knob_cut_db'], 0)

    def test_the_advice_turns_the_amplifier_down_first(self):
        text = ' '.join(analyze(digital_attenuation_db=-48)['recommendations'])
        self.assertIn('down by 28 dB first, and only then the digital volume up from -48 to -20 dB', text)

    def test_the_advice_says_when_the_cut_is_not_enough(self):
        text = ' '.join(analyze(digital_attenuation_db=-2, amp_max_spl_db=135, room_noise_floor_dba=20)
                        ['recommendations'])
        self.assertIn('not enough against the hiss', text)

    def test_the_advice_for_cuts_of_the_dsp(self):
        text = ' '.join(analyze(digital_attenuation_db=0, dsp_cut_headroom_db=-40)['recommendations'])
        self.assertIn('Cut less', text)


class DitherAdviceTests(unittest.TestCase):
    def dither(self, **changes):
        return results(**changes)['recommended_dither_type']

    def test_16_bit_wants_tpdf(self):
        for kind in ('none', 'rectangular', 'triangular_tpdf'):
            self.assertEqual(self.dither(dac_bit_depth=16, dither_type=kind), 'triangular_tpdf')

    def test_16_bit_keeps_a_matching_shaped_dither(self):
        self.assertEqual(self.dither(dac_bit_depth=16, dither_type='f_weighted_48'), 'f_weighted_48')
        self.assertEqual(self.dither(dac_bit_depth=16, dither_type='lipshitz_441', sample_rate_hz=44100),
                         'lipshitz_441')

    def test_16_bit_replaces_a_mismatched_shaped_dither(self):
        self.assertEqual(self.dither(dac_bit_depth=16, dither_type='lipshitz_441'), 'triangular_tpdf')

    def test_24_bit_dithers_itself(self):
        self.assertEqual(self.dither(), 'none')

    def test_24_bit_on_an_extremely_quiet_dac(self):
        self.assertEqual(self.dither(dac_real_snr_db=130), 'triangular_tpdf')

    def test_32_bit_never_needs_any(self):
        self.assertEqual(self.dither(dac_bit_depth=32, dac_real_snr_db=150), 'none')


class FlagTests(unittest.TestCase):
    def test_transparent(self):
        self.assertIn('DIGITAL_VOLUME_TRANSPARENT', flags())

    def test_a_modern_dac_is_transparent_down_to_minus_30(self):
        self.assertIn('DIGITAL_VOLUME_TRANSPARENT', flags(digital_attenuation_db=-30))
        self.assertNotIn('DIGITAL_VOLUME_TRANSPARENT', flags(digital_attenuation_db=-32))

    def test_not_transparent_with_audible_hiss(self):
        self.assertNotIn('DIGITAL_VOLUME_TRANSPARENT', flags(amp_max_spl_db=135, room_noise_floor_dba=20))

    def test_low_range_without_another_flag_warns(self):
        report = analyze(digital_attenuation_db=-33)
        self.assertEqual((report['verdict'], report['flags']), ('WARN', ['ANALOG_SELF_DITHERED_24BIT']))
        self.assertIn('Only 73.0 dB', report['recommendations'][0])

    def test_excessive_attenuation_at_its_limit(self):
        self.assertIn('EXCESSIVE_DIGITAL_ATTENUATION_WARN', flags(digital_attenuation_db=-35))
        self.assertNotIn('EXCESSIVE_DIGITAL_ATTENUATION_WARN', flags(digital_attenuation_db=-34.9))

    def test_excessive_attenuation_counts_the_dsp(self):
        self.assertIn('EXCESSIVE_DIGITAL_ATTENUATION_WARN',
                      flags(digital_attenuation_db=-30.1, dsp_cut_headroom_db=-4.9))

    def test_hiss(self):
        self.assertIn('AUDIBLE_DAC_NOISE_FLOOR_RISK', flags(amp_max_spl_db=130, room_noise_floor_dba=29.9))
        self.assertNotIn('AUDIBLE_DAC_NOISE_FLOOR_RISK', flags(amp_max_spl_db=130, room_noise_floor_dba=30.1))

    def test_16_bit_without_dither(self):
        self.assertIn('DITHER_RECOMMENDED_16BIT_DAC', flags(dac_bit_depth=16))
        self.assertNotIn('DITHER_RECOMMENDED_16BIT_DAC', flags(dac_bit_depth=16, dither_type='triangular_tpdf'))
        self.assertNotIn('DITHER_RECOMMENDED_16BIT_DAC', flags())

    def test_self_dithered(self):
        for bits in (24, 32):
            self.assertIn('ANALOG_SELF_DITHERED_24BIT', flags(dac_bit_depth=bits, dac_real_snr_db=129.9))
            self.assertNotIn('ANALOG_SELF_DITHERED_24BIT', flags(dac_bit_depth=bits, dac_real_snr_db=130))
        self.assertNotIn('ANALOG_SELF_DITHERED_24BIT', flags(dac_bit_depth=16))

    def test_mismatch(self):
        code = 'SAMPLE_RATE_SHAPED_DITHER_MISMATCH'
        self.assertIn(code, flags(dither_type='lipshitz_441', sample_rate_hz=48000))
        self.assertIn(code, flags(dither_type='f_weighted_48', sample_rate_hz=44100))
        self.assertNotIn(code, flags(dither_type='lipshitz_441', sample_rate_hz=44100))
        self.assertNotIn(code, flags(dither_type='f_weighted_48', sample_rate_hz=48000))
        self.assertNotIn(code, flags(dither_type='triangular_tpdf', sample_rate_hz=192000))

    def test_verdicts(self):
        self.assertEqual(analyze()['verdict'], 'PASS')
        for changes in ({'digital_attenuation_db': -35}, {'amp_max_spl_db': 135, 'room_noise_floor_dba': 20},
                        {'dac_bit_depth': 16}, {'dither_type': 'lipshitz_441'}):
            self.assertEqual(analyze(**changes)['verdict'], 'WARN', changes)


class RefusalTests(unittest.TestCase):
    def refuse(self, name, *values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                for function in (analyze, emit):
                    with self.assertRaises(dv.DigitalVolumeError) as caught:
                        function(**{name: value})
                    self.assertTrue(caught.exception.message.startswith(name + ': '), caught.exception.message)

    def test_positive_volume(self):
        self.refuse('digital_attenuation_db', 0.0001, 6, 1e300)

    def test_positive_dsp_gain(self):
        self.refuse('dsp_cut_headroom_db', 0.0001, 3)

    def test_a_boost_is_refused_even_if_the_sum_is_a_cut(self):
        with self.assertRaises(dv.DigitalVolumeError):
            analyze(digital_attenuation_db=-20, dsp_cut_headroom_db=1)

    def test_allow_positive_gain(self):
        self.refuse('allow_positive_digital_gain', True, 1, 'yes')

    def test_source_bits(self):
        self.refuse('source_bit_depth', 0, 8, 20, 24.5, -16)

    def test_dac_bits(self):
        self.refuse('dac_bit_depth', 0, 12, 20, 64)

    def test_dac_snr(self):
        self.refuse('dac_real_snr_db', 39.99, 150.01, -106)

    def test_sample_rate(self):
        self.refuse('sample_rate_hz', 0, -48000)

    def test_amp_max_spl(self):
        self.refuse('amp_max_spl_db', 49.99, 135.01)

    def test_room_noise(self):
        self.refuse('room_noise_floor_dba', -0.01, 100.01)

    def test_limiter(self):
        self.refuse('limiter_db', -12.01, -0.09, 0, 1)

    def test_dither_type(self):
        self.refuse('dither_type', 'shibata', '', 'NONE', None, 0, ['none'])

    def test_not_a_finite_number(self):
        for name in BASE:
            if name != 'dither_type':
                self.refuse(name, math.nan, math.inf, -math.inf, True, False, None, '24', [24], 10 ** 400)

    def test_a_sum_that_overflows(self):
        with self.assertRaises(dv.DigitalVolumeError):
            analyze(digital_attenuation_db=-1.7e308, dsp_cut_headroom_db=-1.7e308)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(dv.DigitalVolumeError):
                dv.analyze_digital_volume(**dv.preset_inputs(name))

    def test_unknown_preset(self):
        with self.assertRaises(dv.DigitalVolumeError) as caught:
            dv.preset_inputs('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class BoundaryTests(unittest.TestCase):
    def accept(self, name, *values):
        for value in values:
            self.assertEqual(analyze(**{name: value})['inputs'][name], value)

    def test_zero_gain(self):
        self.accept('digital_attenuation_db', 0, 0.0, -0.0)
        self.accept('dsp_cut_headroom_db', 0, -0.0)

    def test_bit_depths(self):
        self.accept('source_bit_depth', 16, 24, 32)
        self.accept('dac_bit_depth', 16, 24, 32)

    def test_dac_snr(self):
        self.accept('dac_real_snr_db', 40, 150)

    def test_sample_rates(self):
        self.accept('sample_rate_hz', 44100, 48000, 88200, 96000, 192000, 1)

    def test_amp_max_spl(self):
        self.accept('amp_max_spl_db', 50, 135)

    def test_room_noise(self):
        self.accept('room_noise_floor_dba', 0, 100)

    def test_limiter(self):
        self.accept('limiter_db', -12, -0.1)

    def test_allow_positive_gain_false(self):
        self.accept('allow_positive_digital_gain', False)

    def test_the_limiter_defaults_to_minus_1(self):
        self.assertEqual(dv.analyze_digital_volume()['inputs']['limiter_db'], -1.0)


class YamlTests(unittest.TestCase):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                values = dv.preset_inputs(name)
                config = parse_yaml(dv.emit_camilladsp_yaml(**values))
                lint = lint_dsp_config(config)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(config['devices']['samplerate'], values['sample_rate_hz'])
                self.assertEqual(config['filters']['digital_volume']['parameters']['gain'],
                                 values['digital_attenuation_db'] + values['dsp_cut_headroom_db'])
                self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], values['limiter_db'])

    def test_gain_then_limiter_and_nothing_else(self):
        config = parse_yaml(emit())
        self.assertEqual([item['type'] for item in config['filters'].values()], ['Gain', 'Limiter'])
        self.assertEqual(config['pipeline'], [
            {'type': 'Filter', 'channels': [0, 1], 'names': ['digital_volume', 'output_limiter']}])

    def test_neutral_devices(self):
        devices = parse_yaml(emit())['devices']
        self.assertEqual((devices['capture']['type'], devices['playback']['type']), ('Stdin', 'Stdout'))

    def test_limits_of_the_limiter(self):
        for limit in (-12.0, -0.1):
            config = parse_yaml(emit(limiter_db=limit))
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], limit)

    def test_rounding_is_never_louder(self):
        for gain in (-0.00001, -12.34567, -0.1 - 0.2):
            found = parse_yaml(emit(digital_attenuation_db=gain))['filters']['digital_volume']['parameters']['gain']
            self.assertLessEqual(found, round(gain, 9))
            self.assertAlmostEqual(found, gain, delta=0.00011)

    def test_dither_is_only_a_comment(self):
        text = emit(dac_bit_depth=16)
        self.assertIn('# Dither: triangular_tpdf is recommended', text)
        self.assertNotIn('Dither', '\n'.join(line for line in text.splitlines() if not line.startswith('#')))
        self.assertIn('# Dither: none is needed', emit())

    def test_a_gain_below_the_range_of_camilladsp_is_refused(self):
        self.assertIn('gain: -150.0', emit(digital_attenuation_db=-150))
        with self.assertRaises(dv.DigitalVolumeError):
            emit(digital_attenuation_db=-150.1)

    def test_a_sample_rate_camilladsp_cannot_use_is_refused(self):
        for rate in (1, 44100.5):
            with self.assertRaises(dv.DigitalVolumeError):
                emit(sample_rate_hz=rate)

    def test_an_objection_of_the_linter_stops_the_output(self):
        for lint in ({'verdict': 'fail', 'violations': ['x'], 'warnings': []},
                     {'verdict': 'pass', 'violations': [], 'warnings': ['x']}):
            with mock.patch.object(dv, 'lint_dsp_config', return_value=lint):
                with self.assertRaises(dv.DigitalVolumeError) as caught:
                    emit()
                self.assertEqual(caught.exception.code, 'unsafe_config')


class PresetTests(unittest.TestCase):
    def check(self, name, verdict, expected, knob):
        report = dv.analyze_digital_volume(**dv.preset_inputs(name))
        self.assertEqual((report['verdict'], report['flags']), (verdict, expected))
        self.assertEqual(report['results']['recommended_amp_knob_cut_db'], knob)

    def test_names(self):
        self.assertEqual(tuple(dv.PRESETS), SAFE + UNSAFE)

    def test_daytime(self):
        self.check(SAFE[0], 'PASS', ['DIGITAL_VOLUME_TRANSPARENT', 'ANALOG_SELF_DITHERED_24BIT'], 0.0)

    def test_late_night(self):
        self.check(SAFE[1], 'WARN', ['EXCESSIVE_DIGITAL_ATTENUATION_WARN', 'ANALOG_SELF_DITHERED_24BIT'], -32.0)

    def test_dongle(self):
        self.check(SAFE[2], 'WARN', ['DITHER_RECOMMENDED_16BIT_DAC'], 0.0)

    def test_loud_pa(self):
        self.check(SAFE[3], 'WARN', ['AUDIBLE_DAC_NOISE_FLOOR_RISK', 'ANALOG_SELF_DITHERED_24BIT'], -5.0)

    def test_list_is_a_copy(self):
        dv.list_presets()[SAFE[0]]['digital_attenuation_db'] = 6
        self.assertEqual(dv.PRESETS[SAFE[0]]['digital_attenuation_db'], -12.0)


class CommandLineTests(unittest.TestCase):
    def refuse(self, *argv):
        done = cli(*argv)
        self.assertEqual((done.returncode, done.stdout), (2, ''), argv)
        self.assertTrue(done.stderr.startswith('error: '), done.stderr)
        self.assertEqual(done.stderr.count('\n'), 1)

    def test_default_preset(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn(SAFE[0], done.stdout)

    def test_json(self):
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(json.loads(done.stdout), dv.analyze_digital_volume(**dv.preset_inputs(name)))

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in dv.PRESETS:
            self.assertIn(name, done.stdout)

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), dv.PRESETS)

    def test_emit_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(done.stdout, dv.emit_camilladsp_yaml(**dv.preset_inputs(name)))

    def test_options_replace_the_preset(self):
        done = cli('--json', '--digital-attenuation-db', '-40', '--dac-bit-depth', '16', '--dither-type',
                   'triangular_tpdf', '--sample-rate-hz', '44100')
        inputs = json.loads(done.stdout)['inputs']
        self.assertEqual([inputs[key] for key in ('digital_attenuation_db', 'dac_bit_depth', 'dither_type',
                                                  'sample_rate_hz')], [-40.0, 16, 'triangular_tpdf', 44100])

    def test_unsafe_presets(self):
        for name in UNSAFE:
            self.refuse('--preset', name)
            self.refuse('--preset', name, '--emit-yaml')

    def test_unsafe_preset_as_json(self):
        done = cli('--preset', UNSAFE[0], '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'positive_gain')
        self.assertIn('digital_attenuation_db', done.stderr)

    def test_unsafe_values(self):
        for option, value in (
                ('digital-attenuation-db', '0.1'), ('dsp-cut-headroom-db', '1'), ('source-bit-depth', '20'),
                ('dac-bit-depth', '12'), ('dac-real-snr-db', '39.9'), ('dac-real-snr-db', '150.1'),
                ('sample-rate-hz', '0'), ('amp-max-spl-db', '49.9'), ('amp-max-spl-db', '135.1'),
                ('room-noise-floor-dba', '-0.1'), ('room-noise-floor-dba', '100.1'), ('limiter-db', '0'),
                ('limiter-db', '-12.1'), ('dither-type', 'magic'), ('digital-attenuation-db', 'nan'),
                ('digital-attenuation-db', '-inf'), ('dac-bit-depth', 'many')):
            with self.subTest(option=option, value=value):
                self.refuse(f'--{option}={value}')

    def test_positive_gain_switch(self):
        self.refuse('--allow-positive-digital-gain')

    def test_wrong_arguments(self):
        for argv in (('--preset', 'nope'), ('--nope',), ('--json', '--emit-yaml')):
            done = cli(*argv)
            self.assertEqual(done.returncode, 2, argv)


class ModuleTests(unittest.TestCase):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_standard_library_only(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertTrue({item.name.split('.')[0] for item in node.names} <= sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue((node.level, node.module) == (1, 'dsp_linter')
                                or node.level == 0 and node.module in sys.stdlib_module_names, node.module)

    def test_reports_say_that_nothing_was_applied(self):
        report = analyze()
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))

    def test_registered_in_the_synthetic_runner(self):
        TESTS = runpy.run_path(str(ROOT / 'scripts/run-synthetic-tests'), run_name='runner')['TESTS']
        self.assertIn('digital_volume_dither_engine.py', TESTS)
        self.assertEqual(len(TESTS), len(set(TESTS)))

    def test_the_outputs_in_the_guide_are_real(self):
        """Every console block is one command and exactly what it prints."""
        blocks = re.findall(r'```console\n\$ python3 -m garage_audio\.digital_volume_dither_engine(.*)\n([\s\S]*?)```',
                            GUIDE.read_text(encoding='utf-8'))
        self.assertGreaterEqual(len(blocks), 6)
        for arguments, expected in blocks:
            with self.subTest(arguments):
                done = cli(*arguments.split())
                self.assertEqual(done.stdout + done.stderr, expected)


if __name__ == '__main__':
    unittest.main()
