"""Tests of the gain staging and noise-floor engine. Every chain in here is synthetic."""
import ast
import contextlib
import dataclasses
import io
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import gain_staging_engine as gs  # noqa: E402

SOURCE = ROOT / 'garage_audio/gain_staging_engine.py'
# 1 V, 0 dB and 1 ohm-friendly values, so that most expected numbers can be checked by hand:
# 2 Vrms * 10 (20 dB) = 20 Vrms into 8 ohm = 50 W, of an amplifier that clips at 40 Vrms (200 W).
BASE = {'limiter_ceiling_dbfs': -0.1, 'digital_trim_db': -20.0, 'dac_max_vrms': 2.0, 'dac_dynamic_range_db': 120.0,
        'output_topology': 'balanced_trs_xlr', 'amp_gain_db': 20.0, 'amp_rated_watts': 200.0,
        'load_impedance_ohm': 8.0, 'speaker_sensitivity_db_1w1m': 90.0, 'speaker_max_continuous_watts': 200.0,
        'listening_distance_m': 1.0, 'num_speakers': 1, 'amp_snr_db': 120.0}
REQUIRED = ('limiter_ceiling_dbfs', 'dac_max_vrms', 'dac_dynamic_range_db', 'output_topology', 'amp_gain_db',
            'amp_rated_watts', 'load_impedance_ohm', 'speaker_max_continuous_watts', 'listening_distance_m')
PREAMP_FIELDS = ('preamp_gain_db', 'preamp_max_input_vrms', 'preamp_max_output_vrms', 'preamp_ein_dbu')
NUMBERS = (*gs.LIMITS, *gs.POSITIVE_LIMITS)
SAFETY = ('POSITIVE_DIGITAL_GAIN_FORBIDDEN', 'UNSAFE_LIMITER_CEILING', 'UNSAFE_MEASUREMENT_LEVEL',
          'PLAY_CAP_EXCEEDED')
# name: (status, exit status, finding codes, hiss class, bottleneck, recommended trim, recommended attenuator)
PRESETS = {
    'balanced-pro-21-garage': ('PASS', 0, (), 'INAUDIBLE', 'amp_clip', -1.0, -9.8),
    'consumer-rca-bookshelf': ('PASS', 0, (), 'INAUDIBLE', 'amp_clip', -1.0, -7.3),
    'wide-open-pa-amp-hiss': ('WARN', 0, ('EXCESSIVE_DIGITAL_ATTENUATION_WARN', 'AUDIBLE_HISS_WARN'),
                              'AUDIBLE_HISS_WARN', 'speaker_thermal', -1.0, -28.0),
    'hot-dac-clips-amp-input': ('FAIL', 1, ('AMP_INPUT_CLIP_FAIL', 'AMP_CLIP_WARN'), 'INAUDIBLE', 'amp_clip',
                                -0.1, -17.9),
    'high-eff-horn-tweeter-hiss': ('FAIL', 1, ('EXCESSIVE_HISS_FAIL',), 'EXCESSIVE_HISS_FAIL', 'speaker_thermal',
                                   -3.0, -7.0),
    'positive-digital-boost-refused': ('FAIL', 1, ('POSITIVE_DIGITAL_GAIN_FORBIDDEN',), 'INAUDIBLE', 'dac',
                                       -1.0, 0.0),
    'unsafe-limiter-0dbfs': ('FAIL', 1, ('UNSAFE_LIMITER_CEILING',), 'INAUDIBLE', 'amp_clip', -0.1, -10.7),
    'play-cap-exceeded-300m': ('FAIL', 1, ('PLAY_CAP_EXCEEDED',), 'INAUDIBLE', 'amp_clip', -1.0, -9.8),
}


def chain(**changes):
    """BASE with changes; a change to ``...`` removes the field."""
    return {name: value for name, value in {**BASE, **changes}.items() if value is not ...}


def with_preamp(**changes):
    return chain(preamp_enabled=True, **changes)


def value_for(name, value):
    """A chain in which only ``name`` can be wrong."""
    changes = {name: value}
    if name in PREAMP_FIELDS:
        changes['preamp_enabled'] = True
    if name == 'speaker_sensitivity_db_283v1m':
        changes['speaker_sensitivity_db_1w1m'] = ...
    return chain(**changes)


def evaluate(**changes):
    return gs.evaluate_chain(chain(**changes))


def run_main(*argv, stdin=b''):
    """Exit status, stdout and stderr of an in-process run."""
    out, err = io.StringIO(), io.StringIO()
    with (mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(stdin))),
          contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
        code = gs.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def run_json(values):
    return run_main('--input', '-', '--json', stdin=json.dumps(values).encode())


def add(cls, name, check):
    """Attach one generated test and refuse to replace another."""
    name = 'test_' + re.sub(r'\W+', '_', name)
    if hasattr(cls, name):
        raise AssertionError(f'duplicate test {name}')
    check.__name__ = name
    setattr(cls, name, check)


class Case(unittest.TestCase):
    def near(self, actual, expected, places=9):
        self.assertAlmostEqual(actual, expected, places=places)

    def refused(self, name, values):
        with self.assertRaises(gs.GainStagingError) as caught:
            gs.evaluate_chain(values)
        self.assertTrue(str(caught.exception).startswith(name + ':'), caught.exception)


class ConversionTests(Case):
    def test_zero_dbu_is_the_voltage_of_a_milliwatt_in_600_ohm(self):
        self.near(gs.power_watts(gs.dbu_to_vrms(0.0), 600.0), 0.001)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(gs.GainStagingError, ValueError))

    def test_dbu_is_2_218_db_above_dbv(self):
        self.near(gs.vrms_to_dbu(3.3) - gs.vrms_to_dbv(3.3), 2.218487, 6)

    def test_very_large_level_is_refused(self):
        with self.assertRaises(gs.GainStagingError):
            gs.db_to_ratio(1e9)

    def test_doubling_the_voltage_is_four_times_the_power(self):
        self.near(gs.power_watts(4.0, 8.0) / gs.power_watts(2.0, 8.0), 4.0)


def _add_conversion_tests():
    for volts, dbu in ((0.7745966692414834, 0.0), (1.0, 2.2184875), (1.2276, 3.9996), (2.0, 8.2390874),
                       (4.9, 16.022409), (6.153, 18.000374), (0.0775, -19.99548)):
        def check(self, volts=volts, dbu=dbu):
            self.near(gs.vrms_to_dbu(volts), dbu, 3)
            self.near(gs.dbu_to_vrms(gs.vrms_to_dbu(volts)), volts)
        add(ConversionTests, f'dbu_{volts}', check)
    for volts, dbv in ((1.0, 0.0), (10.0, 20.0), (0.001, -60.0), (2.0, 6.0205999), (0.316227766, -10.0)):
        def check(self, volts=volts, dbv=dbv):
            self.near(gs.vrms_to_dbv(volts), dbv, 6)
            self.near(gs.dbv_to_vrms(dbv), volts, 6)
        add(ConversionTests, f'dbv_{volts}', check)
    for db, ratio in ((0.0, 1.0), (20.0, 10.0), (-20.0, 0.1), (26.0, 19.952623), (6.0205999, 2.0)):
        def check(self, db=db, ratio=ratio):
            self.near(gs.db_to_ratio(db), ratio, 6)
            self.near(gs.ratio_to_db(ratio), db, 6)
        add(ConversionTests, f'ratio_{db}', check)
    for watts, ohm, volts in ((100.0, 8.0, 28.2842712), (100.0, 4.0, 20.0), (50.0, 8.0, 20.0), (150.0, 6.0, 30.0),
                              (25.0, 16.0, 20.0), (1.0, 8.0, 2.8284271)):
        def check(self, watts=watts, ohm=ohm, volts=volts):
            self.near(gs.clip_vrms(watts, ohm), volts, 6)
            self.near(gs.power_watts(volts, ohm), watts, 4)
        add(ConversionTests, f'power_{watts}_w_{ohm}_ohm', check)
    for ohm, offset in ((2.0, -6.0206), (4.0, -3.0103), (6.0, -1.249387), (8.0, 0.0), (16.0, 3.0103)):
        def check(self, ohm=ohm, offset=offset):
            self.near(gs.sensitivity_1w_from_283v(88.0, ohm), 88.0 + offset, 5)
        add(ConversionTests, f'sensitivity_{ohm}_ohm', check)

        def same_chain(self, ohm=ohm):
            volts = evaluate(load_impedance_ohm=ohm, speaker_sensitivity_db_1w1m=...,
                             speaker_sensitivity_db_283v1m=88.0)
            watts = evaluate(load_impedance_ohm=ohm,
                             speaker_sensitivity_db_1w1m=gs.sensitivity_1w_from_283v(88.0, ohm))
            self.assertEqual(volts.acoustic, watts.acoustic)
        add(ConversionTests, f'both_sensitivities_agree_{ohm}_ohm', same_chain)

        def at_283(self, ohm=ohm):
            # By definition: sqrt(8) V at 1 m gives the 2.83 V sensitivity, whatever the load is.
            self.near(gs.spl_at_ear(math.sqrt(8.0), ohm, gs.sensitivity_1w_from_283v(88.0, ohm), 1.0), 88.0)
        add(ConversionTests, f'definition_of_283v_{ohm}_ohm', at_283)
    for function, name in ((gs.vrms_to_dbu, 'dbu'), (gs.vrms_to_dbv, 'dbv'), (gs.ratio_to_db, 'ratio')):
        for value in (0.0, -1.0, math.nan, math.inf, True, '1', None):
            def check(self, function=function, value=value):
                with self.assertRaises(gs.GainStagingError):
                    function(value)
            add(ConversionTests, f'{name}_refuses_{value!r}_{type(value).__name__}'.replace('-', 'minus'), check)


class DigitalTests(Case):
    def test_trim_sets_the_peak(self):
        self.near(evaluate(digital_trim_db=-7.5).digital.effective_peak_dbfs, -7.5)

    def test_source_peak_and_trim_add(self):
        self.near(evaluate(source_peak_dbfs=-3.0, digital_trim_db=-7.0).digital.effective_peak_dbfs, -10.0)

    def test_limiter_stops_the_peak(self):
        digital = evaluate(digital_trim_db=-2.0, limiter_ceiling_dbfs=-6.0).digital
        self.near(digital.effective_peak_dbfs, -6.0)
        self.near(digital.limiter_reduction_db, 4.0)

    def test_limiter_does_nothing_below_its_ceiling(self):
        self.assertEqual(evaluate(limiter_ceiling_dbfs=-6.0).digital.limiter_reduction_db, 0.0)

    def test_eq_cut_is_not_counted_as_level(self):
        self.assertEqual(evaluate(eq_max_cut_db=-9.0).amp, evaluate().amp)

    def test_noise_does_not_depend_on_the_trim(self):
        self.assertEqual(evaluate(digital_trim_db=-3.0).amp.amp_output_noise_vrms,
                         evaluate(digital_trim_db=-40.0).amp.amp_output_noise_vrms)

    def test_physics_are_there_for_an_unsafe_chain(self):
        report = evaluate(digital_trim_db=6.0, limiter_ceiling_dbfs=3.0)
        self.near(report.digital.effective_peak_dbfs, 3.0)
        self.near(report.dac.dac_clip_margin_db, -3.0)
        self.assertIn('DAC_CLIP_FAIL', report.finding_codes)

    def test_dac_clip_is_not_reported_at_full_scale(self):
        report = evaluate(digital_trim_db=0.0, limiter_ceiling_dbfs=0.0)
        self.assertEqual(report.dac.dac_clip_margin_db, 0.0)
        self.assertNotIn('DAC_CLIP_FAIL', report.finding_codes)


def _add_digital_tests():
    for bits, floor in ((16, -98.0905), (24, -146.2553), (32, -194.4201)):
        def check(self, bits=bits, floor=floor):
            self.near(gs.quantization_noise_dbfs(bits), floor, 4)
            # The same from first principles: a step of 2 / 2^N has an RMS error of step / sqrt(12).
            self.near(gs.quantization_noise_dbfs(bits), 20 * math.log10(2 / 2 ** bits / math.sqrt(12) * math.sqrt(2)))
        add(DigitalTests, f'quantization_{bits}', check)

        def in_chain(self, bits=bits, floor=floor):
            report = evaluate(bit_depth=bits)
            self.near(report.digital.quant_noise_dbfs, floor, 4)
            self.near(20 * math.log10(report.dac.digital_quant_noise_vrms / 2.0), floor, 4)
        add(DigitalTests, f'quantization_in_chain_{bits}', in_chain)
    for bits in (0, 8, 20, 23, -16, 24.0, '24', True, None, [24], {'n': 24}, math.nan):
        def check(self, bits=bits):
            self.refused('bit_depth', chain(bit_depth=bits))
        add(DigitalTests, f'refuses_bit_depth_{type(bits).__name__}_{bits!r}'.replace('-', 'minus'), check)


class DacTests(Case):
    def test_levels(self):
        dac = evaluate(dac_max_vrms=4.0, digital_trim_db=-20.0).dac
        self.near(dac.dac_peak_vrms, 0.4)
        self.near(dac.dac_peak_dbv, 20 * math.log10(0.4))
        self.near(dac.dac_peak_dbu, 20 * math.log10(0.4 / math.sqrt(0.6)))

    def test_own_noise(self):
        self.near(evaluate(dac_max_vrms=2.0, dac_dynamic_range_db=120.0).dac.dac_self_noise_vrms, 2e-6, 15)

    def test_noise_is_the_root_of_the_sum_of_squares(self):
        dac = evaluate(bit_depth=16, dac_dynamic_range_db=98.0).dac
        self.near(dac.dac_noise_vrms ** 2, dac.dac_self_noise_vrms ** 2 + dac.digital_quant_noise_vrms ** 2, 18)
        self.assertGreater(dac.dac_noise_vrms, 1.4 * dac.dac_self_noise_vrms * 0.99)

    def test_sixteen_bit_limits_a_good_dac(self):
        self.assertGreater(evaluate(bit_depth=16).dac.dac_noise_vrms, 10 * evaluate(bit_depth=24).dac.dac_noise_vrms)

    def test_noise_dbu(self):
        dac = evaluate().dac
        self.near(gs.dbu_to_vrms(dac.dac_noise_dbu), dac.dac_noise_vrms, 15)

    def test_margin_is_the_distance_to_full_scale(self):
        self.near(evaluate(digital_trim_db=-7.0).dac.dac_clip_margin_db, 7.0)

    def test_topologies(self):
        for topology in ('balanced_trs_xlr', 'unbalanced_rca'):
            self.assertEqual(evaluate(output_topology=topology).dac.output_topology, topology)


class PreampTests(Case):
    def test_absent_by_default(self):
        self.assertIsNone(evaluate().preamp)

    def test_unity_stage_changes_nothing(self):
        self.assertEqual(gs.evaluate_chain(with_preamp()).amp, evaluate().amp)

    def test_attenuator_lowers_signal_and_noise(self):
        plain, padded = evaluate(), gs.evaluate_chain(with_preamp(preamp_gain_db=-20.0))
        self.near(padded.amp.amp_input_vrms, plain.amp.amp_input_vrms / 10)
        self.near(padded.amp.amp_upstream_noise_vrms, plain.amp.amp_upstream_noise_vrms / 10, 15)

    def test_passive_attenuator_has_no_noise_of_its_own(self):
        self.assertEqual(gs.evaluate_chain(with_preamp(preamp_gain_db=-6.0)).preamp.preamp_ein_vrms, 0.0)

    def test_active_stage_gets_a_default_noise(self):
        preamp = gs.evaluate_chain(with_preamp(preamp_gain_db=6.0)).preamp
        self.near(preamp.preamp_ein_vrms, 0.7745966692e-6, 12)

    def test_noise_adds_as_the_root_of_the_sum_of_squares_before_the_gain(self):
        report = gs.evaluate_chain(with_preamp(preamp_gain_db=12.0, preamp_ein_dbu=-100.0))
        ein = math.sqrt(0.6) * 1e-5
        self.near(report.preamp.preamp_output_noise_vrms,
                  math.sqrt(report.dac.dac_noise_vrms ** 2 + ein ** 2) * 10 ** 0.6, 15)

    def test_margins(self):
        preamp = gs.evaluate_chain(with_preamp(preamp_gain_db=20.0, preamp_max_input_vrms=2.0,
                                               preamp_max_output_vrms=4.0)).preamp
        self.near(preamp.preamp_input_clip_margin_db, 20.0)
        self.near(preamp.preamp_output_vrms, 2.0)
        self.near(preamp.preamp_output_clip_margin_db, 6.0206, 4)

    def test_margins_without_limits_are_unknown(self):
        report = gs.evaluate_chain(with_preamp())
        self.assertIsNone(report.preamp.preamp_input_clip_margin_db)
        self.assertIsNone(report.preamp.preamp_output_clip_margin_db)
        self.assertNotIn('preamp_in', report.clip_margins_db)

    def test_input_clip_fails(self):
        report = gs.evaluate_chain(with_preamp(preamp_max_input_vrms=0.1))
        self.assertEqual(report.finding_codes, ('PREAMP_INPUT_CLIP_FAIL',))
        self.assertEqual(report.exit_code, 1)

    def test_output_clip_fails(self):
        report = gs.evaluate_chain(with_preamp(preamp_max_output_vrms=0.1))
        self.assertEqual(report.finding_codes, ('PREAMP_OUTPUT_CLIP_FAIL',))

    def test_exactly_at_the_limit_is_no_clip(self):
        report = gs.evaluate_chain(with_preamp(preamp_max_input_vrms=0.2, preamp_max_output_vrms=0.2))
        self.assertEqual(report.preamp.preamp_input_clip_margin_db, 0.0)
        self.assertEqual(report.status, 'PASS')

    def test_a_stage_field_without_the_stage_is_refused(self):
        for name, value in zip(PREAMP_FIELDS, (-6.0, 2.0, 2.0, -110.0)):
            with self.subTest(name=name):
                self.refused(name, chain(**{name: value}))


class AmpTests(Case):
    def test_hand_calculated_chain(self):
        amp = evaluate().amp
        self.near(amp.amp_gain_linear, 10.0)
        self.near(amp.amp_clip_vrms, 40.0)
        self.near(amp.amp_input_clip_vrms, 4.0)
        self.near(amp.amp_input_vrms, 0.2)
        self.near(amp.amp_peak_vrms, 2.0)
        self.near(amp.amp_input_clip_margin_db, 26.0206, 4)
        self.near(amp.amp_headroom_db, 26.0206, 4)

    def test_sensitivity_below_the_derived_one_clips_first(self):
        amp = evaluate(amp_input_sensitivity_vrms=0.4).amp
        self.near(amp.amp_input_clip_vrms, 0.4)
        self.near(amp.amp_input_clip_margin_db, 6.0206, 4)
        self.near(amp.amp_headroom_db, 26.0206, 4)
        self.assertEqual(amp.amp_clip_margin_db, amp.amp_input_clip_margin_db)

    def test_sensitivity_above_the_derived_one_does_not_help(self):
        self.near(evaluate(amp_input_sensitivity_vrms=9.0).amp.amp_input_clip_vrms, 4.0)

    def test_input_clip_alone(self):
        report = evaluate(amp_input_sensitivity_vrms=0.1)
        self.assertEqual(report.finding_codes, ('AMP_INPUT_CLIP_FAIL',))
        self.assertEqual(report.status, 'FAIL')

    def test_output_clip_reports_demand_and_stops_the_output(self):
        report = evaluate(amp_gain_db=60.0)
        self.near(report.amp.amp_peak_vrms_unclamped, 200.0)
        self.near(report.amp.amp_peak_vrms, 40.0)
        self.near(report.amp.amp_headroom_db, -13.9794, 4)
        self.assertEqual(report.finding_codes[:2], ('AMP_INPUT_CLIP_FAIL', 'AMP_CLIP_WARN'))

    def test_exactly_at_clip_passes(self):
        report = evaluate(amp_input_sensitivity_vrms=0.2, amp_rated_watts=0.5)
        self.assertEqual(report.amp.amp_headroom_db, 0.0)
        self.assertEqual(report.amp.amp_input_clip_margin_db, 0.0)
        self.assertEqual(report.finding_codes, ())

    def test_noise_from_snr_is_relative_to_rated_power(self):
        amp = evaluate(amp_snr_db=100.0).amp
        self.near(amp.amp_self_noise_vrms, 40e-5, 12)
        self.assertEqual(amp.amp_self_noise_source, 'amp_snr_db')

    def test_noise_from_microvolts(self):
        amp = evaluate(amp_snr_db=..., amp_output_noise_uv=250.0).amp
        self.near(amp.amp_self_noise_vrms, 250e-6, 12)
        self.assertEqual(amp.amp_self_noise_source, 'amp_output_noise_uv')

    def test_default_noise_is_105_db(self):
        amp = evaluate(amp_snr_db=...).amp
        self.near(amp.amp_self_noise_vrms, 40 * 10 ** -5.25, 12)
        self.assertEqual(amp.amp_self_noise_source, 'default_amp_snr_db')

    def test_two_noise_figures_use_the_larger_one(self):
        for microvolts, volts, source in ((100.0, 400e-6, 'amp_snr_db'), (900.0, 900e-6, 'amp_output_noise_uv')):
            amp = evaluate(amp_snr_db=100.0, amp_output_noise_uv=microvolts).amp
            self.near(amp.amp_self_noise_vrms, volts, 12)
            self.assertEqual(amp.amp_self_noise_source, source)

    def test_noise_adds_as_the_root_of_the_sum_of_squares(self):
        report = evaluate(amp_snr_db=..., amp_output_noise_uv=20.0)
        upstream = report.dac.dac_noise_vrms * 10
        self.near(report.amp.amp_output_noise_vrms, math.sqrt(upstream ** 2 + 20e-6 ** 2), 15)
        self.near(report.amp.amp_output_noise_uv, report.amp.amp_output_noise_vrms * 1e6)

    def test_noiseless_amplifier_passes_the_noise_of_the_dac(self):
        report = evaluate(amp_snr_db=..., amp_output_noise_uv=0)
        self.near(report.amp.amp_output_noise_vrms, report.dac.dac_noise_vrms * 10, 15)

    def test_dominant_source(self):
        self.assertEqual(evaluate(amp_snr_db=60.0).amp.dominant_noise_source, 'amp_self')
        self.assertEqual(evaluate(amp_gain_db=40.0).amp.dominant_noise_source, 'upstream')

    def test_whole_noise_chain_by_hand(self):
        report = gs.evaluate_chain(with_preamp(preamp_gain_db=6.0, preamp_ein_dbu=-105.0, bit_depth=16,
                                               amp_snr_db=100.0))
        dac = math.hypot(2e-6, 2 * 10 ** (-98.09051 / 20))
        preamp = math.hypot(dac, math.sqrt(0.6) * 10 ** -5.25) * 10 ** 0.3
        amp = math.hypot(preamp * 10, 40e-5)
        self.near(report.amp.amp_output_noise_vrms, amp, 9)
        self.near(report.acoustic.hiss_spl_at_listening_pos_db, 90 + 10 * math.log10(amp ** 2 / 8), 4)


class AcousticTests(Case):
    def test_one_watt_at_one_metre_is_the_sensitivity(self):
        self.near(gs.spl_at_ear(math.sqrt(8.0), 8.0, 90.0, 1.0), 90.0)

    def test_clip_and_thermal_levels(self):
        ear = evaluate(speaker_max_continuous_watts=100.0).acoustic
        self.near(ear.amp_clip_spl_db, 90 + 10 * math.log10(200))
        self.near(ear.speaker_thermal_spl_db, 110.0)
        self.near(ear.max_clean_spl_db, 110.0)

    def test_amplifier_limits_a_strong_speaker(self):
        ear = evaluate(speaker_max_continuous_watts=1000.0).acoustic
        self.assertEqual(ear.max_clean_spl_db, ear.amp_clip_spl_db)

    def test_input_stage_that_clips_first_limits_the_clean_level(self):
        # 0.4 Vrms * 10 = 4 Vrms into 8 ohm = 2 W, although the output could deliver 200 W.
        ear = evaluate(amp_input_sensitivity_vrms=0.4).acoustic
        self.near(ear.max_clean_spl_db, 90 + 10 * math.log10(2))
        self.near(ear.system_snr_db, ear.max_clean_spl_db - ear.hiss_spl_at_listening_pos_db)
        self.near(ear.amp_clip_spl_db, 90 + 10 * math.log10(200))

    def test_input_stage_with_room_to_spare_does_not_change_the_clean_level(self):
        self.assertEqual(evaluate(amp_input_sensitivity_vrms=9.0).acoustic, evaluate().acoustic)

    def test_full_scale_level(self):
        self.near(evaluate().acoustic.peak_spl_at_0dbfs_db, 90 + 10 * math.log10(0.5))

    def test_full_scale_level_ignores_the_source_peak(self):
        self.near(evaluate(source_peak_dbfs=-10.0).acoustic.peak_spl_at_0dbfs_db,
                  evaluate().acoustic.peak_spl_at_0dbfs_db)

    def test_full_scale_level_respects_the_limiter(self):
        self.near(evaluate(digital_trim_db=0.0, limiter_ceiling_dbfs=-10.0).acoustic.peak_spl_at_0dbfs_db,
                  evaluate(digital_trim_db=-10.0).acoustic.peak_spl_at_0dbfs_db)

    def test_full_scale_level_stops_at_clip(self):
        ear = evaluate(amp_gain_db=60.0).acoustic
        self.near(ear.peak_spl_at_0dbfs_db, ear.amp_clip_spl_db)

    def test_snr(self):
        ear = evaluate().acoustic
        self.near(ear.system_snr_db, ear.max_clean_spl_db - ear.hiss_spl_at_listening_pos_db)

    def test_thermal_warning(self):
        report = evaluate(digital_trim_db=-0.1, speaker_max_continuous_watts=20.0)
        self.assertEqual(report.finding_codes, ('SPEAKER_THERMAL_WARN',))
        self.assertEqual((report.status, report.exit_code), ('WARN', 0))
        self.assertLess(report.acoustic.speaker_thermal_margin_db, 0)

    def test_no_thermal_warning_if_the_amplifier_cannot_deliver_it(self):
        report = evaluate(amp_gain_db=60.0, speaker_max_continuous_watts=250.0)
        self.assertNotIn('SPEAKER_THERMAL_WARN', report.finding_codes)

    def test_speaker_power(self):
        self.near(evaluate().acoustic.speaker_peak_watts, 0.5)

    def test_hiss_class_belongs_to_the_level(self):
        for snr in (60.0, 80.0, 84.0, 90.0, 100.0):
            ear = evaluate(amp_snr_db=snr).acoustic
            self.assertEqual(ear.acoustic_hiss_class, gs.classify_hiss(ear.hiss_spl_at_listening_pos_db))


def _add_acoustic_tests():
    for spl, name in ((-40.0, 'INAUDIBLE'), (0.0, 'INAUDIBLE'), (17.999, 'INAUDIBLE'), (18.0, 'FAINT'),
                      (18.001, 'FAINT'), (21.0, 'FAINT'), (25.0, 'FAINT'), (25.001, 'AUDIBLE_HISS_WARN'),
                      (28.0, 'AUDIBLE_HISS_WARN'), (32.0, 'AUDIBLE_HISS_WARN'), (32.001, 'EXCESSIVE_HISS_FAIL'),
                      (60.0, 'EXCESSIVE_HISS_FAIL')):
        def check(self, spl=spl, name=name):
            self.assertEqual(gs.classify_hiss(spl), name)
        add(AcousticTests, f'class_at_{spl}'.replace('-', 'minus'), check)
    for edge in (18.0, 25.0, 32.0):
        def check(self, edge=edge):
            below, above = math.nextafter(edge, 0), math.nextafter(edge, 99)
            self.assertNotEqual(gs.classify_hiss(below), gs.classify_hiss(above))
        add(AcousticTests, f'class_changes_at_{edge}', check)
    # A noise-dominated amplifier: hiss = 90 + 10 log10(V^2 / 8) at 1 m.
    for spl, status, codes in ((15.0, 'PASS', ()), (21.0, 'PASS', ()), (28.0, 'WARN', ('AUDIBLE_HISS_WARN',)),
                               (36.0, 'FAIL', ('EXCESSIVE_HISS_FAIL',))):
        def check(self, spl=spl, status=status, codes=codes):
            volts = math.sqrt(8 * 10 ** ((spl - 90) / 10))
            report = evaluate(amp_snr_db=..., amp_output_noise_uv=volts * 1e6)
            self.near(report.acoustic.hiss_spl_at_listening_pos_db, spl, 1)
            self.assertEqual((report.status, report.finding_codes), (status, codes))
        add(AcousticTests, f'hiss_finding_at_{spl}', check)
    for field, value, change in (
            ('listening_distance_m', 0.5, 6.0206), ('listening_distance_m', 2.0, -6.0206),
            ('listening_distance_m', 3.0, -9.5424), ('listening_distance_m', 10.0, -20.0),
            ('num_speakers', 2, 3.0103), ('num_speakers', 4, 6.0206), ('num_speakers', 10, 10.0),
            ('room_gain_db', 3.0, 3.0), ('room_gain_db', -2.5, -2.5),
            ('speaker_sensitivity_db_1w1m', 104.0, 14.0)):
        def check(self, field=field, value=value, change=change):
            before, after = evaluate().acoustic, evaluate(**{field: value}).acoustic
            for level in ('amp_clip_spl_db', 'speaker_thermal_spl_db', 'max_clean_spl_db', 'peak_spl_at_0dbfs_db',
                          'hiss_spl_at_listening_pos_db'):
                self.near(getattr(after, level) - getattr(before, level), change, 4)
            self.near(after.system_snr_db, before.system_snr_db)
        add(AcousticTests, f'{field}_{value}'.replace('-', 'minus'), check)


class BottleneckTests(Case):
    def test_order_of_the_stages(self):
        report = gs.evaluate_chain(with_preamp(preamp_max_input_vrms=2.0, preamp_max_output_vrms=2.0))
        self.assertEqual(tuple(report.clip_margins_db), gs.STAGES)

    def test_stages_that_clip_together_give_the_first_one_despite_roundoff(self):
        for step in range(1, 200):
            report = gs.evaluate_chain(with_preamp(digital_trim_db=-step / 10, amp_gain_db=0.0,
                                                   preamp_max_input_vrms=2.0, preamp_max_output_vrms=2.0))
            self.assertEqual(report.clip_bottleneck_stage, 'dac', step)

    def test_a_bottleneck_that_clips_is_negative(self):
        report = evaluate(amp_input_sensitivity_vrms=0.1)
        self.near(report.clip_margins_db['amp_clip'], -6.0206, 4)


def _add_bottleneck_tests():
    for stage, changes in (
            ('dac', {'digital_trim_db': -0.1}),
            ('dac', {'digital_trim_db': -3.0, 'amp_gain_db': 10.0}),
            ('preamp_in', {'preamp_enabled': True, 'preamp_max_input_vrms': 0.3, 'preamp_max_output_vrms': 9.0}),
            ('preamp_in', {'preamp_enabled': True, 'preamp_gain_db': -20.0, 'preamp_max_input_vrms': 0.3,
                           'preamp_max_output_vrms': 0.3}),
            ('preamp_out', {'preamp_enabled': True, 'preamp_gain_db': 12.0, 'preamp_max_input_vrms': 1.0,
                            'preamp_max_output_vrms': 1.0}),
            ('amp_clip', {'amp_rated_watts': 1.0}),
            ('amp_clip', {'amp_input_sensitivity_vrms': 0.25}),
            ('speaker_thermal', {'speaker_max_continuous_watts': 1.0})):
        def check(self, stage=stage, changes=changes):
            report = evaluate(**changes)
            self.assertEqual(report.clip_bottleneck_stage, stage)
            self.assertEqual(min(report.clip_margins_db.values()), report.clip_margins_db[stage])
        add(BottleneckTests, f"{stage}_with_{'_'.join(changes)}", check)


class RecommendationTests(Case):
    def test_moves_the_cut_from_digital_to_analog(self):
        report = evaluate(amp_gain_db=36.0, digital_trim_db=-28.0, target_spl_db=95.0)
        advice = report.recommendation
        self.assertEqual(advice.digital_trim_db, -0.1)
        self.assertLess(advice.analog_attenuator_db, -10.0)
        self.assertGreater(advice.hiss_reduction_db, 5.0)
        self.near(advice.predicted_peak_spl_db, 95.0, 0)

    def test_meets_the_target_within_one_step_from_below(self):
        for target in (70.0, 85.5, 99.99, 105.0):
            advice = evaluate(target_spl_db=target).recommendation
            self.assertTrue(advice.goal_reachable)
            self.assertLessEqual(advice.predicted_peak_spl_db, target + 1e-9)
            self.assertGreater(advice.predicted_peak_spl_db, target - 0.1 - 1e-9)

    def test_without_a_target_the_goal_is_the_clean_maximum(self):
        report = evaluate(amp_gain_db=40.0)
        self.near(report.recommendation.goal_spl_db, report.acoustic.max_clean_spl_db)
        self.assertTrue(report.recommendation.goal_reachable)

    def test_target_above_the_clean_maximum_is_not_reachable(self):
        report = evaluate(amp_gain_db=40.0, target_spl_db=150.0)
        self.assertFalse(report.recommendation.goal_reachable)
        self.assertLessEqual(report.recommendation.predicted_peak_spl_db, report.acoustic.max_clean_spl_db + 1e-9)
        self.assertIn('cleanly', report.recommendation.summary)

    def test_weak_source_cannot_reach_the_target(self):
        advice = evaluate(amp_gain_db=0.0, target_spl_db=110.0).recommendation
        self.assertFalse(advice.goal_reachable)
        self.assertEqual(advice.analog_attenuator_db, 0.0)
        self.assertIn('without gain', advice.summary)

    def test_source_peak_is_taken_into_account(self):
        advice = evaluate(source_peak_dbfs=-6.0, amp_gain_db=40.0).recommendation
        self.assertEqual(advice.digital_trim_db, 0.0)

    def test_trim_keeps_the_source_below_the_limiter(self):
        self.assertEqual(evaluate(limiter_ceiling_dbfs=-3.0).recommendation.digital_trim_db, -3.0)

    def test_unsafe_limiter_is_replaced_by_the_nearest_safe_one(self):
        for ceiling, safe in ((0.0, -0.1), (5.0, -0.1), (-30.0, -12.0), (-6.0, -6.0)):
            self.assertEqual(evaluate(limiter_ceiling_dbfs=ceiling).recommendation.limiter_ceiling_dbfs, safe)

    def test_preamp_input_is_protected_by_the_digital_trim(self):
        advice = gs.evaluate_chain(with_preamp(preamp_max_input_vrms=1.0, digital_trim_db=0.0)).recommendation
        self.assertEqual(advice.digital_trim_db, -6.1)

    def test_preamp_output_is_protected_by_the_digital_trim(self):
        advice = gs.evaluate_chain(with_preamp(preamp_gain_db=6.0, preamp_max_output_vrms=1.0)).recommendation
        self.assertLess(advice.digital_trim_db, -12.0)

    def test_input_sensitivity_limits_the_goal(self):
        advice = evaluate(amp_input_sensitivity_vrms=0.2, digital_trim_db=0.0).recommendation
        self.assertGreaterEqual(advice.predicted_amp_input_clip_margin_db, 0.0)
        self.assertLess(advice.predicted_amp_input_clip_margin_db, 0.1 + 1e-9)

    def test_speaker_limit_is_respected(self):
        report = evaluate(amp_gain_db=40.0, speaker_max_continuous_watts=10.0)
        self.assertLessEqual(report.recommendation.predicted_peak_spl_db, 100.0 + 1e-9)

    def test_attenuation_is_named_before_raising_the_trim(self):
        text = gs.evaluate_preset('hot-dac-clips-amp-input').recommendation.summary
        self.assertLess(text.index('First attenuate'), text.index('then set the digital trim'))

    def test_amplifier_noise_that_stays_is_explained(self):
        self.assertIn('amplifier itself', gs.evaluate_preset('high-eff-horn-tweeter-hiss').recommendation.summary)

    def test_recommended_chain_passes_when_it_is_evaluated(self):
        report = gs.evaluate_preset('wide-open-pa-amp-hiss')
        advice = report.recommendation
        fixed = gs.evaluate_chain(dataclasses.replace(
            report.inputs, digital_trim_db=advice.digital_trim_db, preamp_enabled=True,
            preamp_gain_db=advice.analog_attenuator_db))
        self.assertEqual(fixed.status, 'PASS')
        self.near(fixed.acoustic.hiss_spl_at_listening_pos_db, advice.predicted_hiss_spl_db)
        self.near(fixed.acoustic.peak_spl_at_0dbfs_db, advice.predicted_peak_spl_db)

    def test_hot_dac_is_fixed_by_the_recommendation(self):
        report = gs.evaluate_preset('hot-dac-clips-amp-input')
        fixed = gs.evaluate_chain(dataclasses.replace(
            report.inputs, digital_trim_db=report.recommendation.digital_trim_db, preamp_enabled=True,
            preamp_gain_db=report.recommendation.analog_attenuator_db))
        self.assertEqual((fixed.status, fixed.finding_codes), ('PASS', ()))


def _add_recommendation_tests():
    # Properties that have to hold for any chain.
    for gain in (0.0, 14.0, 26.0, 36.0, 60.0):
        for trim in (-60.0, -28.0, -6.0, 0.0, 6.0):
            def check(self, gain=gain, trim=trim):
                for target in (None, 80.0, 180.0):
                    report = evaluate(amp_gain_db=gain, digital_trim_db=trim, target_spl_db=target)
                    advice = report.recommendation
                    self.assertLessEqual(advice.digital_trim_db, 0.0)
                    self.assertLessEqual(advice.analog_attenuator_db, 0.0)
                    self.assertGreaterEqual(advice.predicted_amp_input_clip_margin_db, 0.0)
                    self.assertGreaterEqual(advice.predicted_amp_headroom_db, 0.0)
                    self.assertGreaterEqual(advice.hiss_reduction_db, 0.0)
                    self.assertLessEqual(advice.predicted_peak_spl_db, report.acoustic.max_clean_spl_db + 1e-9)
            add(RecommendationTests, f'is_cut_only_and_clean_gain_{gain}_trim_{trim}'.replace('-', 'minus'), check)
    for trim, gain, warned in ((-24.0, 36.0, False), (-24.1, 36.0, True), (-24.1, 26.0, True), (-24.1, 25.9, False),
                               (-50.0, 10.0, False), (0.0, 36.0, False)):
        def check(self, trim=trim, gain=gain, warned=warned):
            report = evaluate(digital_trim_db=trim, amp_gain_db=gain)
            self.assertEqual('EXCESSIVE_DIGITAL_ATTENUATION_WARN' in report.finding_codes, warned)
        add(RecommendationTests, f'excessive_trim_{trim}_gain_{gain}'.replace('-', 'minus'), check)


class SafetyTests(Case):
    def test_all_rules_at_once_in_order(self):
        report = evaluate(digital_trim_db=1.0, eq_max_cut_db=2.0, limiter_ceiling_dbfs=0.0, sweep_level_dbfs=-6.0,
                          identify_level_dbfs=-10.0, play_cap_minutes=500.0)
        self.assertEqual(report.finding_codes[:6], (SAFETY[0], SAFETY[0], SAFETY[1], SAFETY[2], SAFETY[2], SAFETY[3]))

    def test_message_names_the_field(self):
        for name, value in (('eq_max_cut_db', 1.0), ('identify_level_dbfs', -1.0), ('sweep_level_dbfs', -1.0),
                            ('play_cap_minutes', 241.0), ('limiter_ceiling_dbfs', 1.0)):
            self.assertIn(name, evaluate(**{name: value}).findings[0].message)

    def test_omitted_measurement_levels_and_play_cap_are_not_judged(self):
        self.assertEqual(evaluate().finding_codes, ())

    def test_limiter_has_no_default(self):
        self.refused('limiter_ceiling_dbfs', chain(limiter_ceiling_dbfs=...))

    def test_constants(self):
        self.assertEqual((gs.LIMITER_RANGE_DBFS, gs.MAX_SWEEP_DBFS, gs.MAX_IDENTIFY_DBFS, gs.MAX_PLAY_MINUTES),
                         ((-12.0, -0.1), -12.0, -20.0, 240.0))


def _add_safety_tests():
    positive, limiter, level, cap = SAFETY
    for name, value, code in (
            ('digital_trim_db', 0.001, positive), ('digital_trim_db', 4.0, positive), ('digital_trim_db', 0.0, None),
            ('digital_trim_db', 900.0, positive),
            ('digital_trim_db', -3.0, None), ('eq_max_cut_db', 0.001, positive), ('eq_max_cut_db', 3.0, positive),
            ('eq_max_cut_db', 0.0, None), ('eq_max_cut_db', -12.0, None),
            ('limiter_ceiling_dbfs', -12.0, None), ('limiter_ceiling_dbfs', -12.001, limiter),
            ('limiter_ceiling_dbfs', -900.0, limiter), ('limiter_ceiling_dbfs', -0.1, None),
            ('limiter_ceiling_dbfs', -0.099, limiter), ('limiter_ceiling_dbfs', 0.0, limiter),
            ('limiter_ceiling_dbfs', 6.0, limiter), ('limiter_ceiling_dbfs', -6.0, None),
            ('sweep_level_dbfs', -12.0, None), ('sweep_level_dbfs', -11.999, level), ('sweep_level_dbfs', 0.0, level),
            ('sweep_level_dbfs', -30.0, None), ('identify_level_dbfs', -20.0, None),
            ('identify_level_dbfs', -19.999, level), ('identify_level_dbfs', -12.0, level),
            ('identify_level_dbfs', -40.0, None), ('play_cap_minutes', 240.0, None), ('play_cap_minutes', 240, None),
            ('play_cap_minutes', 240.001, cap), ('play_cap_minutes', 300, cap), ('play_cap_minutes', 1.0, None)):
        def check(self, name=name, value=value, code=code):
            report = evaluate(**{name: value})
            codes = [item for item in report.finding_codes if item in SAFETY]
            self.assertEqual(codes, [code] if code else [])
            if code:
                self.assertEqual((report.status, report.exit_code), ('FAIL', 1))
                self.assertEqual(report.findings[0].severity, 'FAIL')
        add(SafetyTests, f'{name}_{value!r}'.replace('-', 'minus'), check)


class ValidationTests(Case):
    def test_setup_is_checked_on_creation_and_on_replace(self):
        setup = gs.ChainSetup(**BASE)
        with self.assertRaises(gs.GainStagingError):
            dataclasses.replace(setup, dac_max_vrms=-1.0)

    def test_integers_become_floats(self):
        self.assertIs(type(gs.ChainSetup(**chain(dac_max_vrms=2)).dac_max_vrms), float)

    def test_huge_integer(self):
        self.refused('dac_max_vrms', chain(dac_max_vrms=10 ** 400))

    def test_unknown_field(self):
        self.refused("'dac_volts'", chain(dac_volts=2.0))

    def test_not_a_mapping(self):
        for value in (None, [], 'chain', 3):
            self.refused('input', value)

    def test_exactly_one_sensitivity(self):
        self.refused('speaker_sensitivity_db_1w1m', chain(speaker_sensitivity_db_1w1m=...))
        self.refused('speaker_sensitivity_db_1w1m', chain(speaker_sensitivity_db_283v1m=90.0))

    def test_positive_source_peak(self):
        self.refused('source_peak_dbfs', chain(source_peak_dbfs=0.1))

    def test_negative_amplifier_noise(self):
        self.refused('amp_output_noise_uv', chain(amp_output_noise_uv=-1.0))

    def test_every_numeric_field_has_a_limit(self):
        other = {'output_topology', 'bit_depth', 'preamp_enabled', 'num_speakers'}
        self.assertEqual({field.name for field in dataclasses.fields(gs.ChainSetup)} - other, set(NUMBERS))

    def test_extreme_corners_give_finite_numbers(self):
        for low in (True, False):
            values = chain(speaker_sensitivity_db_1w1m=40.0 if low else 130.0, preamp_enabled=True)
            for name, limits in gs.LIMITS.items():
                if name != 'speaker_sensitivity_db_283v1m':
                    values[name] = limits[0 if low else 1]
            for name, high in gs.POSITIVE_LIMITS.items():
                values[name] = 1e-6 if low else high
            json.dumps(gs.evaluate_chain(values).to_dict(), allow_nan=False)


def _add_validation_tests():
    bad = {'nan': math.nan, 'inf': math.inf, 'minus_inf': -math.inf, 'true': True, 'false': False, 'text': '1.0',
           'list': [1.0]}
    for name in NUMBERS:
        for label, value in bad.items():
            def check(self, name=name, value=value):
                self.refused(name, value_for(name, value))
            add(ValidationTests, f'{name}_{label}', check)

        def out_of_range(self, name=name):
            for value in (-1e9, 1e9):
                self.refused(name, value_for(name, value))
        add(ValidationTests, f'{name}_out_of_range', out_of_range)
    for name in gs.POSITIVE_LIMITS:
        for label, value in (('zero', 0.0), ('negative', -1.0)):
            def check(self, name=name, value=value):
                self.refused(name, value_for(name, value))
            add(ValidationTests, f'{name}_{label}', check)
    for name in REQUIRED:
        def missing(self, name=name):
            self.refused(name, chain(**{name: ...}))
        add(ValidationTests, f'{name}_missing', missing)

        def none(self, name=name):
            self.refused(name, chain(**{name: None}))
        add(ValidationTests, f'{name}_none', none)
    for name in ('source_peak_dbfs', 'digital_trim_db', 'eq_max_cut_db', 'room_gain_db', 'num_speakers',
                 'preamp_enabled'):
        def none(self, name=name):
            self.refused(name, chain(**{name: None}))
        add(ValidationTests, f'{name}_none', none)
    for value in ('', 'xlr', 'BALANCED_TRS_XLR', 1, True, ['unbalanced_rca'], {}):
        def check(self, value=value):
            self.refused('output_topology', chain(output_topology=value))
        add(ValidationTests, f'output_topology_{type(value).__name__}_{value!r}', check)
    for value in (0, -1, 1001, 2.0, True, '2', math.nan):
        def check(self, value=value):
            self.refused('num_speakers', chain(num_speakers=value))
        add(ValidationTests, f'num_speakers_{type(value).__name__}_{value!r}'.replace('-', 'minus'), check)
    for value in (0, 1, 'true', 1.0):
        def check(self, value=value):
            self.refused('preamp_enabled', chain(preamp_enabled=value))
        add(ValidationTests, f'preamp_enabled_{type(value).__name__}_{value!r}', check)


class PresetTests(Case):
    def test_names_and_order(self):
        self.assertEqual(tuple(gs.PRESETS), tuple(PRESETS))

    def test_unknown_preset(self):
        for name in ('nope', '', None, 3, []):
            with self.assertRaises(gs.GainStagingError):
                gs.evaluate_preset(name)

    def test_hiss_ranges(self):
        def hiss(name):
            return gs.evaluate_preset(name).acoustic.hiss_spl_at_listening_pos_db
        self.assertLess(hiss('balanced-pro-21-garage'), 18.0)
        self.assertTrue(25.0 < hiss('wide-open-pa-amp-hiss') <= 32.0)
        self.assertGreater(hiss('high-eff-horn-tweeter-hiss'), 32.0)

    def test_stated_properties(self):
        pro = gs.preset_setup('balanced-pro-21-garage')
        self.assertEqual((pro.dac_max_vrms, pro.amp_gain_db, pro.speaker_sensitivity_db_1w1m), (4.9, 26.0, 89.0))
        self.assertEqual(gs.preset_setup('consumer-rca-bookshelf').output_topology, 'unbalanced_rca')
        wide = gs.preset_setup('wide-open-pa-amp-hiss')
        self.assertEqual((wide.amp_gain_db, wide.digital_trim_db), (36.0, -28.0))
        hot = gs.preset_setup('hot-dac-clips-amp-input')
        self.near(gs.vrms_to_dbu(hot.dac_max_vrms), 18.0, 2)
        self.assertEqual(hot.amp_input_sensitivity_vrms, 0.775)
        horn = gs.preset_setup('high-eff-horn-tweeter-hiss')
        self.assertEqual((horn.speaker_sensitivity_db_1w1m, horn.amp_gain_db), (104.0, 32.0))
        self.assertEqual(gs.preset_setup('positive-digital-boost-refused').digital_trim_db, 4.0)
        self.assertEqual(gs.preset_setup('unsafe-limiter-0dbfs').limiter_ceiling_dbfs, 0.0)
        self.assertEqual(gs.preset_setup('play-cap-exceeded-300m').play_cap_minutes, 300.0)


class CommandLineTests(Case):
    def test_all_text(self):
        code, out, err = run_main('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertIn('Summary:', out)
        for name, expected in PRESETS.items():
            self.assertIn(f'  {expected[0]}  {name}', out)

    def test_all_json(self):
        code, out, _ = run_main('--all', '--json')
        body = json.loads(out)
        self.assertEqual((code, body['status'], body['ok']), (1, 'FAIL', False))
        self.assertEqual([item['name'] for item in body['reports']], list(PRESETS))

    def test_list_presets(self):
        code, out, _ = run_main('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(PRESETS)))

    def test_list_presets_json(self):
        code, out, _ = run_main('--list-presets', '--json')
        self.assertEqual((code, [item['name'] for item in json.loads(out)]), (0, list(PRESETS)))

    def test_help(self):
        code, out, _ = run_main('--help')
        self.assertEqual(code, 0)
        for flag in ('--preset', '--all', '--list-presets', '--input', '--json'):
            self.assertIn(flag, out)

    def test_unknown_preset(self):
        code, out, err = run_main('--preset', 'nope')
        self.assertEqual((code, out), (2, ''))
        self.assertTrue(err.startswith("error: preset: unknown 'nope'"))

    def test_error_as_json(self):
        code, out, err = run_main('--preset', 'nope', '--json')
        self.assertEqual((code, json.loads(out)['status']), (2, 'ERROR'))
        self.assertTrue(err)

    def test_input_from_stdin(self):
        code, out, _ = run_json(BASE)
        body = json.loads(out)
        self.assertEqual((code, body['name'], body['status']), (0, 'custom', 'PASS'))
        self.assertEqual(body['inputs']['dac_max_vrms'], 2.0)

    def test_input_from_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, 'chain.json')
            path.write_text(json.dumps(chain(play_cap_minutes=241)), encoding='utf-8')
            code, out, _ = run_main('--input', str(path))
        self.assertEqual(code, 1)
        self.assertIn('PLAY_CAP_EXCEEDED', out)

    def test_missing_file_and_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in (os.path.join(folder, 'missing.json'), folder):
                code, out, err = run_main('--input', path)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('cannot be read', err)

    def test_preamp_row_is_printed(self):
        code, out, _ = run_main('--input', '-', stdin=json.dumps(with_preamp(preamp_gain_db=-6.0)).encode())
        self.assertEqual(code, 0)
        self.assertIn('Preamp output', out)

    def test_warning_exits_with_zero(self):
        self.assertEqual(run_json(chain(digital_trim_db=-0.1, speaker_max_continuous_watts=20.0))[0], 0)

    def test_null_is_fine_for_an_optional_field(self):
        self.assertEqual(run_json(chain(target_spl_db=None, sweep_level_dbfs=None))[0], 0)

    def test_as_a_program(self):
        for name, code in (('balanced-pro-21-garage', 0), ('unsafe-limiter-0dbfs', 1), ('nope', 2)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.gain_staging_engine', '--preset', name],
                                  cwd=ROOT, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, code)


class JsonGuardTests(Case):
    def refused_input(self, data, text):
        code, out, err = run_main('--input', '-', stdin=data)
        self.assertEqual((code, out), (2, ''))
        self.assertIn(text, err)
        self.assertEqual(err.count('\n'), 1)

    def test_size_limit_is_inclusive(self):
        body = json.dumps(BASE).encode()
        self.assertEqual(run_main('--input', '-', stdin=body.ljust(gs.MAX_INPUT_BYTES))[0], 0)
        self.refused_input(body.ljust(gs.MAX_INPUT_BYTES + 1), 'larger than')

    def test_size_limit_of_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, 'big.json')
            path.write_bytes(b' ' * (gs.MAX_INPUT_BYTES + 1))
            code, _, err = run_main('--input', str(path))
        self.assertEqual(code, 2)
        self.assertIn('larger than', err)

    def test_depth_limit(self):
        def nested(levels):
            return b'{"x":' + b'[' * (levels - 1) + b']' * (levels - 1) + b'}'
        self.refused_input(nested(17), 'nested deeper')
        self.refused_input(nested(16), 'unknown field')
        self.refused_input(nested(100_000), 'nested deeper')

    def test_brackets_in_texts_do_not_nest(self):
        self.refused_input(json.dumps({'x': '\\"' + '[' * 50}).encode(), 'unknown field')

    def test_field_given_twice(self):
        self.refused_input(b'{"amp_gain_db": 20, "amp_gain_db": 40}', 'twice')

    def test_number_that_overflows(self):
        data = json.dumps(BASE).replace('"dac_max_vrms": 2.0', '"dac_max_vrms": 1e999').encode()
        self.refused_input(data, 'dac_max_vrms: must be finite')

    def test_integer_with_too_many_digits(self):
        self.refused_input(b'{"amp_gain_db": ' + b'9' * 5000 + b'}', 'too long')

    def test_not_utf8(self):
        self.refused_input(b'\xff\xfe{}', 'UTF-8')

    def test_unknown_field_is_printed_in_ascii(self):
        self.refused_input(b'{"\\ud800\\n": 1}', "'\\ud800\\n': unknown field")


class BrokenPipeTests(Case):
    class Broken(io.StringIO):
        def write(self, text):
            raise BrokenPipeError

    def in_process(self, *argv):
        with mock.patch.object(sys, 'stdout', self.Broken()):
            return gs.main(list(argv))

    def as_program(self, *argv, stderr=subprocess.PIPE):
        """Run with a standard output nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.gain_staging_engine', *argv], cwd=ROOT,
                                  stdout=writer, stderr=writer if stderr is None else stderr, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_flush_that_breaks(self):
        stream = io.StringIO()
        with mock.patch.object(stream, 'flush', side_effect=BrokenPipeError), mock.patch.object(sys, 'stdout', stream):
            self.assertEqual(gs.main(['--preset', 'play-cap-exceeded-300m']), 1)

    def test_closed_standard_output(self):
        with mock.patch.object(sys, 'stdout', None):
            self.assertEqual(gs.main(['--preset', 'balanced-pro-21-garage']), 0)
            self.assertEqual(gs.main(['--preset', 'unsafe-limiter-0dbfs']), 1)

    def test_error_with_both_streams_broken(self):
        self.assertEqual(self.as_program('--preset', 'nope', '--json', stderr=None)[0], 2)


def _add_preset_tests():
    for name, (status, code, codes, hiss, stage, trim, attenuator) in PRESETS.items():
        label = name.replace('-', '_')

        def verdict(self, name=name, status=status, code=code, codes=codes):
            report = gs.evaluate_preset(name)
            self.assertEqual((report.name, report.status, report.exit_code, report.finding_codes),
                             (name, status, code, codes))
        add(PresetTests, f'verdict_{label}', verdict)

        def levels(self, name=name, hiss=hiss, stage=stage):
            report = gs.evaluate_preset(name)
            self.assertEqual((report.acoustic.acoustic_hiss_class, report.clip_bottleneck_stage), (hiss, stage))
        add(PresetTests, f'hiss_and_bottleneck_{label}', levels)

        def advice(self, name=name, trim=trim, attenuator=attenuator):
            advice = gs.evaluate_preset(name).recommendation
            self.assertEqual((advice.digital_trim_db, advice.analog_attenuator_db), (trim, attenuator))
            self.assertGreaterEqual(advice.predicted_amp_input_clip_margin_db, 0.0)
            self.assertGreaterEqual(advice.hiss_reduction_db, 0.0)
        add(PresetTests, f'recommendation_{label}', advice)

        def text(self, name=name, status=status, code=code, codes=codes):
            result, out, err = run_main('--preset', name)
            self.assertEqual((result, err), (code, ''))
            self.assertTrue(out.startswith(f'{status}  {name}\n'))
            for item in (*codes, 'Recommendation:', 'Hiss at the ear'):
                self.assertIn(item, out)
            self.assertTrue(out.isascii())
        add(CommandLineTests, f'text_{label}', text)

        def as_json(self, name=name, status=status, code=code, codes=codes):
            result, out, err = run_main('--preset', name, '--json')
            body = json.loads(out)
            self.assertEqual((result, err, body['status'], body['ok']), (code, '', status, code == 0))
            self.assertEqual(tuple(item['code'] for item in body['findings']), codes)
            self.assertIs(body['live_sound_changed'], False)
            self.assertEqual(body, gs.evaluate_preset(name).to_dict())
        add(CommandLineTests, f'json_{label}', as_json)


def _add_command_line_tests():
    for label, argv in (
            ('no_arguments', ()), ('json_alone', ('--json',)), ('unknown_flag', ('--all', '--loud')),
            ('abbreviated_flag', ('--list',)), ('preset_without_name', ('--preset',)),
            ('input_without_path', ('--input',)), ('positional', ('--all', 'extra')),
            ('preset_and_all', ('--preset', 'unsafe-limiter-0dbfs', '--all')),
            ('all_and_list', ('--all', '--list-presets')), ('preset_and_input', ('--preset', 'x', '--input', '-')),
            ('all_and_input', ('--all', '--input', '-'))):
        def check(self, argv=argv):
            code, out, err = run_main(*argv)
            self.assertEqual((code, out), (2, ''))
            self.assertIn('usage:', err)
        add(CommandLineTests, f'refuses_{label}', check)
    for label, data, text in (
            ('empty', b'', 'not valid JSON'), ('cut_off', b'{"amp_gain_db": 20', 'not valid JSON'),
            ('trailing', b'{} {}', 'not valid JSON'), ('comma', b'{"amp_gain_db": 20,}', 'not valid JSON'),
            ('closing_brackets', b']' * 50, 'not valid JSON'),
            ('list', b'[]', 'must be a JSON object'), ('text', b'"chain"', 'must be a JSON object'),
            ('number', b'1', 'must be a JSON object'), ('null', b'null', 'must be a JSON object'),
            ('nan', b'{"amp_gain_db": NaN}', 'NaN is not allowed'),
            ('infinity', b'{"amp_gain_db": Infinity}', 'Infinity is not allowed'),
            ('minus_infinity', b'{"amp_gain_db": -Infinity}', '-Infinity is not allowed'),
            ('nested_nan', b'{"x": [NaN]}', 'NaN is not allowed'),
            ('no_fields', b'{}', 'is required'), ('unknown_field', b'{"volume": 11}', "'volume': unknown field")):
        def check(self, data=data, text=text):
            self.refused_input(data, text)
        add(JsonGuardTests, label, check)
    for name, value in (('dac_max_vrms', True), ('dac_max_vrms', '2.0'), ('load_impedance_ohm', -8),
                        ('listening_distance_m', 0), ('bit_depth', 20), ('output_topology', 'optical'),
                        ('amp_rated_watts', None), ('num_speakers', 1.5)):
        def check(self, name=name, value=value):
            self.refused_input(json.dumps(chain(**{name: value})).encode(), f'error: {name}:')
        add(JsonGuardTests, f'bad_value_{name}_{type(value).__name__}_{value!r}'.replace('-', 'minus'), check)
    for label, argv, code in (
            ('pass', ('--preset', 'balanced-pro-21-garage'), 0), ('warn', ('--preset', 'wide-open-pa-amp-hiss'), 0),
            ('fail', ('--preset', 'hot-dac-clips-amp-input'), 1),
            ('pass_json', ('--preset', 'balanced-pro-21-garage', '--json'), 0),
            ('fail_json', ('--preset', 'hot-dac-clips-amp-input', '--json'), 1), ('all', ('--all',), 1),
            ('all_json', ('--all', '--json'), 1), ('list', ('--list-presets',), 0)):
        def program(self, argv=argv, code=code):
            self.assertEqual(self.as_program(*argv), (code, b''))
        add(BrokenPipeTests, f'program_{label}', program)

        def in_process(self, argv=argv, code=code):
            self.assertEqual(self.in_process(*argv), code)
        add(BrokenPipeTests, f'in_process_{label}', in_process)

    def usage(self):
        self.assertEqual(self.as_program('--help'), (0, b''))
    add(BrokenPipeTests, 'program_help', usage)


class ModuleTests(Case):
    TEXT = SOURCE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.assertIn(item.name.split('.')[0], sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                self.assertIn(node.module.split('.')[0], sys.stdlib_module_names)

    def test_no_host_specific_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\.local\b|\bhw:|://',
                                    self.TEXT))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_dataclasses_are_frozen(self):
        found = [value for value in vars(gs).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertEqual(len(found), 9)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)

    def test_report_is_plain_json(self):
        body = gs.evaluate_chain(with_preamp(preamp_max_input_vrms=2.0)).to_dict()
        self.assertEqual(json.loads(json.dumps(body, allow_nan=False)), body)
        self.assertEqual({key for key in body if key in gs.ChainSetup.__dataclass_fields__}, set())

    def test_evaluation_does_not_change_its_input(self):
        values = chain()
        gs.evaluate_chain(values)
        self.assertEqual(values, BASE)

    def test_setup_and_mapping_agree(self):
        self.assertEqual(gs.evaluate_chain(gs.ChainSetup(**BASE)), gs.evaluate_chain(BASE))


_add_conversion_tests()
_add_digital_tests()
_add_acoustic_tests()
_add_bottleneck_tests()
_add_recommendation_tests()
_add_safety_tests()
_add_validation_tests()
_add_preset_tests()
_add_command_line_tests()


if __name__ == '__main__':
    unittest.main()
