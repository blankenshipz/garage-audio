"""The commissioning suite: gates, limits, blocking, certificate, comparison, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/commissioning_suite.py.
"""
import ast
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import commissioning_suite as cs

MODULE = ROOT / 'garage_audio/commissioning_suite.py'
HOST, DAC, DSP, ZERO, IDENTIFY, SWEEP, PLAYBACK = ORDER = (
    'host_policy_gate', 'dac_clock_gate', 'dsp_safety_gate', 'zero_check_gate', 'channel_identify_gate',
    'sweep_calibration_gate', 'playback_acceptance_gate')
PREREQUISITES = {HOST: [], DAC: [], DSP: [], ZERO: [DAC, DSP], IDENTIFY: [DSP, ZERO], SWEEP: [IDENTIFY],
                 PLAYBACK: [HOST, SWEEP]}
P, W, F, S = 'PASS', 'WARN', 'FAIL', 'SKIPPED_BLOCKED'
CLEAN, BIAMP = 'clean-2-1-rig', 'biamp-4ch-rig'
SHA = 'ab' * 32
# Statuses of the seven gates, verdict and exit status of each preset.
EXPECTED = {
    'clean-2-1-rig': ((P, P, P, P, P, P, P), 'CERTIFIED', 0),
    'biamp-4ch-rig': ((P, P, P, P, P, P, P), 'CERTIFIED', 0),
    'fresh-install-warnings': ((P, W, P, W, P, W, P), 'CERTIFIED_WITH_WARNINGS', 0),
    'biamp-missing-tweeter-hpf': ((P, P, F, S, S, S, S), 'BLOCKED', 1),
    'excessive-sweep-level': ((P, P, P, P, P, F, S), 'BLOCKED', 1),
    'restart-always-policy': ((F, P, P, P, P, P, S), 'BLOCKED', 1),
    'excessive-identify-level': ((P, P, P, P, F, S, S), 'BLOCKED', 1),
    'boost-eq-and-bad-limiter': ((P, P, F, S, S, S, S), 'BLOCKED', 1)}
# A change of the clean rig that makes a gate fail, and one that makes it warn.
BREAK = {HOST: {'restart_policy': 'always'}, DAC: {'clock_locked': False}, DSP: {'config_syntax_valid': False},
         ZERO: {'zero_signal_verified': False}, IDENTIFY: {'channel_map_verified': False},
         SWEEP: {'mic_cal_loaded': False}, PLAYBACK: {'rollback_snapshot_recorded': False}}
SOFTEN = {HOST: {'host_pin_owner_root': False}, DAC: {'sample_rate_hz': 44100}, ZERO: {'dc_offset_mv': 10},
          SWEEP: {'snr_db': 27}, PLAYBACK: {'backup_sources_degraded': True}}


def spec(base=CLEAN, **changes):
    return {**cs.preset_spec(base), **changes}


def certify(base=CLEAN, **changes):
    return cs.evaluate_commissioning(spec(base, **changes))


def gate(cert, gate_id):
    return next(item for item in cert['gates'] if item['gate_id'] == gate_id)


def check(cert, gate_id, check_id):
    return next(item for item in gate(cert, gate_id)['checks'] if item['check_id'] == check_id)


def statuses(cert):
    return tuple(item['status'] for item in cert['gates'])


def resign(cert):
    cert['content_sha256'] = cs.canonical_sha256(cert)
    return cert


def limiters(value, base=CLEAN):
    return dict.fromkeys(cs.preset_spec(base)['routed_channels'], value)


def eq(*gains):
    return [{'channel': 'main_left', 'freq_hz': 100.0, 'q': 1.0, 'gain_db': gain} for gain in gains]


# gate, check, changes of the clean rig, status of the check
BOUNDARIES = {
    'restart_no': (HOST, 'restart_policy', {'restart_policy': 'no'}, P),
    'restart_always': (HOST, 'restart_policy', {'restart_policy': 'always'}, F),
    'restart_on_failure': (HOST, 'restart_policy', {'restart_policy': 'on-failure'}, F),
    'restart_on_abnormal': (HOST, 'restart_policy', {'restart_policy': 'on-abnormal'}, F),
    'restart_uppercase': (HOST, 'restart_policy', {'restart_policy': 'No'}, F),
    'restart_empty': (HOST, 'restart_policy', {'restart_policy': ''}, F),
    'play_cap_240': (HOST, 'play_cap', {'play_cap_minutes': 240}, P),
    'play_cap_241': (HOST, 'play_cap', {'play_cap_minutes': 241}, F),
    'play_cap_240_01': (HOST, 'play_cap', {'play_cap_minutes': 240.01}, F),
    'play_cap_small': (HOST, 'play_cap', {'play_cap_minutes': 0.5}, P),
    'play_cap_zero': (HOST, 'play_cap', {'play_cap_minutes': 0}, F),
    'play_cap_negative': (HOST, 'play_cap', {'play_cap_minutes': -1}, F),
    'pin_missing': (HOST, 'host_pin_present', {'host_pin_present': False}, F),
    'pin_mode_0600': (HOST, 'host_pin_mode', {'host_pin_mode': '0600'}, P),
    'pin_mode_0444': (HOST, 'host_pin_mode', {'host_pin_mode': '0444'}, P),
    'pin_mode_0644': (HOST, 'host_pin_mode', {'host_pin_mode': '0644'}, F),
    'pin_mode_0777': (HOST, 'host_pin_mode', {'host_pin_mode': '0777'}, F),
    'pin_mode_empty': (HOST, 'host_pin_mode', {'host_pin_mode': ''}, F),
    'pin_owner_other': (HOST, 'host_pin_owner_root', {'host_pin_owner_root': False}, W),
    'dac_absent': (DAC, 'dac_enumerated', {'dac_enumerated': False}, F),
    'dac_name_empty': (DAC, 'dac_enumerated', {'dac_name': ''}, F),
    'dac_name_blank': (DAC, 'dac_enumerated', {'dac_name': '  '}, F),
    'dac_channels_equal': (DAC, 'dac_channels', {'dac_channels': 3}, P),
    'dac_channels_too_few': (DAC, 'dac_channels', {'dac_channels': 2}, F),
    'outputs_two': (DAC, 'dac_channels', {'dac_channels': 2, 'required_outputs': 2}, P),
    'outputs_one': (DAC, 'dac_channels', {'dac_channels': 2, 'required_outputs': 1}, F),
    'outputs_zero': (DAC, 'dac_channels', {'dac_channels': 0, 'required_outputs': 0}, F),
    'outputs_negative': (DAC, 'dac_channels', {'dac_channels': 2, 'required_outputs': -2}, F),
    'rate_44100': (DAC, 'sample_rate', {'sample_rate_hz': 44100}, W),
    'rate_48000': (DAC, 'sample_rate', {'sample_rate_hz': 48000}, P),
    'rate_96000': (DAC, 'sample_rate', {'sample_rate_hz': 96000}, P),
    'rate_32000': (DAC, 'sample_rate', {'sample_rate_hz': 32000}, F),
    'rate_192000': (DAC, 'sample_rate', {'sample_rate_hz': 192000}, F),
    'rate_47999': (DAC, 'sample_rate', {'sample_rate_hz': 47999}, F),
    'clock_unlocked': (DAC, 'clock_locked', {'clock_locked': False}, F),
    'xruns_one': (DAC, 'xrun_count', {'xrun_count': 1}, F),
    'xruns_negative': (DAC, 'xrun_count', {'xrun_count': -1}, F),
    'slips_one': (DAC, 'clock_slip_count', {'clock_slip_count': 1}, F),
    'syntax_invalid': (DSP, 'config_syntax', {'config_syntax_valid': False}, F),
    'eq_zero': (DSP, 'eq_cut_only', {'eq_filters': eq(0.0), 'max_eq_gain_db': 0.0}, P),
    'eq_boost_0_01': (DSP, 'eq_cut_only', {'eq_filters': eq(0.01), 'max_eq_gain_db': 0.0}, F),
    'eq_one_boost_among_cuts': (DSP, 'eq_cut_only', {'eq_filters': eq(-3, -2, 0.5, -1)}, F),
    'eq_stated_boost': (DSP, 'eq_cut_only', {'eq_filters': eq(-3), 'max_eq_gain_db': 0.01}, F),
    'eq_stated_cut_hides_nothing': (DSP, 'eq_cut_only', {'eq_filters': eq(3), 'max_eq_gain_db': -3}, F),
    'eq_no_filters': (DSP, 'eq_cut_only', {'eq_filters': [], 'max_eq_gain_db': None}, P),
    'eq_no_stated_maximum': (DSP, 'eq_cut_only', {'max_eq_gain_db': None}, P),
    'limiter_minus_0_1': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': limiters(-0.1)}, P),
    'limiter_minus_0_09': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': limiters(-0.09)}, F),
    'limiter_zero': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': limiters(0.0)}, F),
    'limiter_minus_12': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': limiters(-12.0)}, P),
    'limiter_minus_12_1': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': limiters(-12.1)}, F),
    'limiter_one_bad': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': {**limiters(-1), 'sub_1': 0.0}}, F),
    'limiter_one_null': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': {**limiters(-1), 'sub_1': None}}, F),
    'limiter_one_absent': (DSP, 'limiter_ceilings',
                           {'limiter_ceilings_dbfs': {'main_left': -1, 'main_right': -1}}, F),
    'limiter_none': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': {}}, F),
    'limiter_unrouted_bad': (DSP, 'limiter_ceilings', {'limiter_ceilings_dbfs': {**limiters(-1), 'spare': 0}}, F),
    'limiter_unrouted_null': (DSP, 'limiter_ceilings',
                              {'limiter_ceilings_dbfs': {**limiters(-1), 'spare': None}}, P),
    'limiter_nothing_routed': (DSP, 'limiter_ceilings', {'routed_channels': []}, F),
    'routed_none': (DSP, 'routed_channels', {'routed_channels': []}, F),
    'routed_twice': (DSP, 'routed_channels', {'routed_channels': ['main_left', 'sub_1', 'sub_1']}, F),
    'routed_too_few': (DSP, 'routed_channels', {'routed_channels': ['main_left', 'main_right']}, F),
    'routed_as_many_as_the_dac_has': (DSP, 'routed_channels', {'dac_channels': 3}, P),
    'routed_more_than_the_dac_has': (DSP, 'routed_channels', {'dac_channels': 2, 'required_outputs': 2}, F),
    'subsonic_at_0_75': (DSP, 'subsonic_hpf', {'ported_sub_fb_hz': 40, 'subsonic_hpf_hz': 0.75 * 40}, P),
    'subsonic_at_0_74': (DSP, 'subsonic_hpf', {'ported_sub_fb_hz': 40, 'subsonic_hpf_hz': 0.74 * 40}, F),
    'subsonic_just_below': (DSP, 'subsonic_hpf', {'ported_sub_fb_hz': 40, 'subsonic_hpf_hz': 29.999}, F),
    'subsonic_missing': (DSP, 'subsonic_hpf', {'subsonic_hpf_hz': None}, F),
    'subsonic_no_tuning': (DSP, 'subsonic_hpf', {'ported_sub_fb_hz': None}, F),
    'subsonic_zero_tuning': (DSP, 'subsonic_hpf', {'ported_sub_fb_hz': 0}, F),
    'subsonic_negative_tuning': (DSP, 'subsonic_hpf', {'ported_sub_fb_hz': -40}, F),
    'subsonic_not_ported': (DSP, 'subsonic_hpf', {'ported_sub_enabled': False, 'subsonic_hpf_hz': None}, P),
    'sub_delay_0': (DSP, 'delays', {'sub_delay_ms': 0.0}, P),
    'sub_delay_20': (DSP, 'delays', {'sub_delay_ms': 20.0}, P),
    'sub_delay_minus_0_1': (DSP, 'delays', {'sub_delay_ms': -0.1}, F),
    'sub_delay_20_1': (DSP, 'delays', {'sub_delay_ms': 20.1}, F),
    'driver_delay_0_and_20': (DSP, 'delays', {'driver_delays_ms': {'a': 0, 'b': 20}}, P),
    'driver_delay_minus_0_1': (DSP, 'delays', {'driver_delays_ms': {'a': -0.1}}, F),
    'driver_delay_20_1': (DSP, 'delays', {'driver_delays_ms': {'a': 20.1}}, F),
    'driver_delay_null': (DSP, 'delays', {'driver_delays_ms': {'a': None}}, F),
    'delays_only_sub': (DSP, 'delays', {'driver_delays_ms': None}, P),
    'delays_only_drivers': (DSP, 'delays', {'sub_delay_ms': None}, P),
    'delays_none': (DSP, 'delays', {'sub_delay_ms': None, 'driver_delays_ms': {}}, F),
    'noise_minus_70': (ZERO, 'idle_noise_floor', {'idle_noise_floor_dbfs': -70.0}, P),
    'noise_minus_69_9': (ZERO, 'idle_noise_floor', {'idle_noise_floor_dbfs': -69.9}, W),
    'noise_minus_60': (ZERO, 'idle_noise_floor', {'idle_noise_floor_dbfs': -60.0}, W),
    'noise_minus_59_9': (ZERO, 'idle_noise_floor', {'idle_noise_floor_dbfs': -59.9}, F),
    'dc_5': (ZERO, 'dc_offset', {'dc_offset_mv': 5.0}, P),
    'dc_minus_5': (ZERO, 'dc_offset', {'dc_offset_mv': -5.0}, P),
    'dc_5_1': (ZERO, 'dc_offset', {'dc_offset_mv': 5.1}, W),
    'dc_minus_15': (ZERO, 'dc_offset', {'dc_offset_mv': -15.0}, W),
    'dc_15_1': (ZERO, 'dc_offset', {'dc_offset_mv': 15.1}, F),
    'dc_minus_15_1': (ZERO, 'dc_offset', {'dc_offset_mv': -15.1}, F),
    'zero_unverified': (ZERO, 'zero_signal', {'zero_signal_verified': False}, F),
    'amps_live': (ZERO, 'amps_muted', {'amps_muted_during_check': False}, F),
    'identify_minus_20': (IDENTIFY, 'identify_level', {'identify_level_dbfs': -20.0}, P),
    'identify_minus_19_9': (IDENTIFY, 'identify_level', {'identify_level_dbfs': -19.9}, F),
    'map_unverified': (IDENTIFY, 'channel_map', {'channel_map_verified': False}, F),
    'polarity_unverified': (IDENTIFY, 'polarity', {'polarity_verified': False}, F),
    'polarity_inverted': (IDENTIFY, 'polarity', {'polarity_inverted_channels': ['sub_1']}, F),
    'polarity_list_left_out': (IDENTIFY, 'polarity', {'polarity_inverted_channels': None}, P),
    'sweep_minus_12': (SWEEP, 'sweep_level', {'sweep_level_dbfs': -12.0}, P),
    'sweep_minus_11_9': (SWEEP, 'sweep_level', {'sweep_level_dbfs': -11.9}, F),
    'mic_cal_missing': (SWEEP, 'mic_cal_loaded', {'mic_cal_loaded': False}, F),
    'mic_sha_uppercase': (SWEEP, 'mic_cal_sha256', {'mic_cal_sha256': SHA.upper()}, P),
    'mic_sha_short': (SWEEP, 'mic_cal_sha256', {'mic_cal_sha256': SHA[:-1]}, F),
    'mic_sha_no_hex': (SWEEP, 'mic_cal_sha256', {'mic_cal_sha256': 'g' * 64}, F),
    'mic_sha_empty': (SWEEP, 'mic_cal_sha256', {'mic_cal_sha256': ''}, F),
    'snr_30': (SWEEP, 'snr', {'snr_db': 30.0}, P),
    'snr_29_9': (SWEEP, 'snr', {'snr_db': 29.9}, W),
    'snr_25': (SWEEP, 'snr', {'snr_db': 25.0}, W),
    'snr_24_9': (SWEEP, 'snr', {'snr_db': 24.9}, F),
    'peak_minus_0_51': (SWEEP, 'peak', {'peak_dbfs': -0.51}, P),
    'peak_minus_0_5': (SWEEP, 'peak', {'peak_dbfs': -0.5}, F),
    'peak_zero': (SWEEP, 'peak', {'peak_dbfs': 0}, F),
    'sources_unhealthy': (PLAYBACK, 'source_routing', {'source_routing_healthy': False}, F),
    'path_unconfirmed': (PLAYBACK, 'active_audio_path', {'active_audio_path_confirmed': False}, F),
    'no_rollback': (PLAYBACK, 'rollback_snapshot', {'rollback_snapshot_recorded': False}, F),
    'backup_degraded': (PLAYBACK, 'backup_sources', {'backup_sources_degraded': True}, W)}
# What a field that is left out does to its check in the clean rig.
MISSING = {
    'restart_policy': (HOST, 'restart_policy', F), 'play_cap_minutes': (HOST, 'play_cap', F),
    'host_pin_present': (HOST, 'host_pin_present', F), 'host_pin_mode': (HOST, 'host_pin_mode', F),
    'host_pin_owner_root': (HOST, 'host_pin_owner_root', W), 'dac_enumerated': (DAC, 'dac_enumerated', F),
    'dac_name': (DAC, 'dac_enumerated', F), 'dac_channels': (DAC, 'dac_channels', F),
    'required_outputs': (DAC, 'dac_channels', F), 'sample_rate_hz': (DAC, 'sample_rate', F),
    'clock_locked': (DAC, 'clock_locked', F), 'xrun_count': (DAC, 'xrun_count', F),
    'clock_slip_count': (DAC, 'clock_slip_count', F), 'config_syntax_valid': (DSP, 'config_syntax', F),
    'eq_filters': (DSP, 'eq_cut_only', F), 'routed_channels': (DSP, 'routed_channels', F),
    'limiter_ceilings_dbfs': (DSP, 'limiter_ceilings', F), 'biamp_enabled': (DSP, 'tweeter_hpf', F),
    'ported_sub_enabled': (DSP, 'subsonic_hpf', F), 'ported_sub_fb_hz': (DSP, 'subsonic_hpf', F),
    'subsonic_hpf_hz': (DSP, 'subsonic_hpf', F), 'idle_noise_floor_dbfs': (ZERO, 'idle_noise_floor', F),
    'dc_offset_mv': (ZERO, 'dc_offset', F), 'zero_signal_verified': (ZERO, 'zero_signal', F),
    'amps_muted_during_check': (ZERO, 'amps_muted', F), 'identify_level_dbfs': (IDENTIFY, 'identify_level', F),
    'channel_map_verified': (IDENTIFY, 'channel_map', F), 'polarity_verified': (IDENTIFY, 'polarity', F),
    'sweep_level_dbfs': (SWEEP, 'sweep_level', F), 'mic_cal_loaded': (SWEEP, 'mic_cal_loaded', F),
    'mic_cal_sha256': (SWEEP, 'mic_cal_sha256', W), 'snr_db': (SWEEP, 'snr', F), 'peak_dbfs': (SWEEP, 'peak', F),
    'source_routing_healthy': (PLAYBACK, 'source_routing', F),
    'active_audio_path_confirmed': (PLAYBACK, 'active_audio_path', F),
    'rollback_snapshot_recorded': (PLAYBACK, 'rollback_snapshot', F),
    'backup_sources_degraded': (PLAYBACK, 'backup_sources', W)}
NOT_FINITE = (math.nan, math.inf, -math.inf, 10 ** 400)
WRONG = {'name': (1, True, '', ' ', 'x' * 81, 'a\nb', '\ud800', [], {}), 'text': (1, True, 'x' * 81, 'a\nb', [], {}),
         'number': (True, False, '1', [], {}, *NOT_FINITE),
         'int': (True, False, 1.0, '1', [], {}, *NOT_FINITE, 10 ** 10),
         'bool': (0, 1, 'true', 1.0, [], {}), 'channels': ('a', {}, True, [1], [''], [None], ['a'] * 33),
         'levels': ([], 1, True, 'a', {'a': True}, {'a': 'b'}, {'a': math.nan}, {'': 1}, {'a': []},
                    {str(number): -1 for number in range(33)}),
         'filters': ({}, 1, 'a', [1], [{}], [{'gain_db': True}], [{'gain_db': math.inf}], [{'gain_db': '0'}],
                     [{'gain_db': -1, 'gain': 3}], [{'gain_db': -1, 'q': 'a'}], eq(*[-1] * 65))}
OTHER = {'name': 'another', 'text': 'another', 'number': -77.25, 'int': 7, 'channels': ['another'],
         'levels': {'another': -2.0}, 'filters': eq(-9)}


class Case(unittest.TestCase):
    def rejects(self, function, *args, part=''):
        with self.assertRaises(cs.CommissioningError) as caught:
            function(*args)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIn(part, caught.exception.message)
        return caught.exception


class BoundaryTests(Case):
    """One test for each entry of BOUNDARIES."""


class MissingTests(Case):
    """One test for each entry of MISSING."""

    def test_every_field_is_covered(self):
        optional = {'rig_name', 'max_eq_gain_db', 'tweeter_hpf_hz', 'sub_delay_ms', 'driver_delays_ms',
                    'identify_includes_tweeter', 'polarity_inverted_channels'}      # each has tests of its own
        self.assertEqual(set(MISSING) | optional, set(cs.FIELDS))

    def test_nothing_but_a_name(self):
        self.assertEqual(statuses(cs.evaluate_commissioning({'rig_name': 'x'})), (F, F, F, S, S, S, S))


class WrongTypeTests(Case):
    """One test for each field."""

    def test_unknown_field(self):
        self.rejects(cs.evaluate_commissioning, spec(play_cap_minute=10), part='unknown field play_cap_minute')

    def test_no_object(self):
        for value in (None, [], 'a', 1, True, ()):
            self.rejects(cs.evaluate_commissioning, value, part='spec')

    def test_rig_name_is_required(self):
        for value in ({}, {'rig_name': None}):
            self.rejects(cs.evaluate_commissioning, value, part='rig_name: is required')

    def test_keys_have_to_be_texts(self):
        self.rejects(cs.evaluate_commissioning, spec(**{'limiter_ceilings_dbfs': {1: -1}}), part='keys')

    def test_no_foreign_types(self):
        for value in ((1,), {1}, b'a', 1j, object()):
            self.rejects(cs.evaluate_commissioning, spec(eq_filters=value))

    def test_a_deep_value(self):
        value = []
        for _ in range(100000):
            value = [value]
        self.assertEqual(self.rejects(cs.evaluate_commissioning, spec(eq_filters=value)).code, 'too_large')

    def test_a_cycle(self):
        value = []
        value.append(value)
        self.rejects(cs.evaluate_commissioning, spec(eq_filters=value), part='nested')

    def test_too_many_values(self):
        self.rejects(cs.evaluate_commissioning, spec(eq_filters=[0] * 20001), part='more than')

    def test_a_missing_gain(self):
        self.rejects(cs.evaluate_commissioning, spec(eq_filters=[{'freq_hz': 50}]), part='eq_filters[0].gain_db')

    def test_error_payload(self):
        error = self.rejects(cs.preset_spec, 'nope')
        self.assertEqual(cs.error_payload(error), {'code': 'unknown_preset', 'message': error.message})


class TweeterTests(Case):
    def test_exact_limit(self):
        for corner, status in ((800.0, P), (800, P), (799.9, F), (400, F), (0, F), (-800, F), (None, F), (2200, P)):
            with self.subTest(corner=corner):
                cert = certify(BIAMP, tweeter_hpf_hz=corner)
                self.assertEqual(check(cert, DSP, 'tweeter_hpf')['status'], status)
                self.assertIs(gate(cert, DSP)['details']['tweeter_hpf_verified'], status == P)

    def test_an_unverified_tweeter_blocks_identify(self):
        for corner in (None, 799.9):
            cert = certify(BIAMP, tweeter_hpf_hz=corner)
            self.assertEqual(statuses(cert), (P, P, F, S, S, S, S))
            self.assertEqual(gate(cert, IDENTIFY)['blocked_by'], [DSP, ZERO])

    def test_identify_of_a_tweeter_in_a_rig_that_is_not_biamped(self):
        for corner, status in ((None, F), (799.9, F), (800, P)):
            cert = certify(identify_includes_tweeter=True, tweeter_hpf_hz=corner)
            self.assertEqual((gate(cert, DSP)['status'], gate(cert, IDENTIFY)['status']), (P, status))
            self.assertEqual(check(cert, IDENTIFY, 'tweeter_protection')['status'], status)
            self.assertEqual(gate(cert, SWEEP)['status'], S if status == F else P)

    def test_leaving_out_the_tweeter_does_not_excuse_the_highpass(self):
        cert = certify(BIAMP, identify_includes_tweeter=False, tweeter_hpf_hz=None)
        self.assertEqual(gate(cert, IDENTIFY)['status'], S)

    def test_includes_tweeter_left_out(self):
        for base in (CLEAN, BIAMP):
            self.assertEqual(certify(base, identify_includes_tweeter=None)['verdict'], 'CERTIFIED')

    def test_no_highpass_is_needed_without_biamp(self):
        cert = certify(tweeter_hpf_hz=None)
        self.assertEqual(check(cert, DSP, 'tweeter_hpf')['status'], P)
        self.assertIs(gate(cert, DSP)['details']['tweeter_hpf_verified'], False)

    def test_remediation_names_the_floor(self):
        self.assertIn('800 Hz', gate(certify(BIAMP, tweeter_hpf_hz=None), DSP)['remediation'][0])

    def test_no_route_authorizes_an_unprotected_tweeter(self):
        """Whatever else is stated, identify never passes with a tweeter and no verified high-pass."""
        for biamp in (True, False, None):
            for wanted in (True, False, None):
                for corner in (None, 0, 799.99, 800):
                    status = gate(certify(biamp_enabled=biamp, identify_includes_tweeter=wanted,
                                          tweeter_hpf_hz=corner), IDENTIFY)['status']
                    if corner != 800 and (biamp is not False or wanted):
                        self.assertIn(status, (F, S), (biamp, wanted, corner))


class SubsonicTests(Case):
    def test_rounding_does_not_fail_a_stated_product(self):
        for tenth in range(150, 600):
            tuning = tenth / 10
            corner = float(f'{0.75 * tuning:.10g}')
            self.assertEqual(check(certify(ported_sub_fb_hz=tuning, subsonic_hpf_hz=corner), DSP,
                                   'subsonic_hpf')['status'], P, tuning)

    def test_remediation_has_the_corner(self):
        self.assertIn('at least 30 Hz', gate(certify(ported_sub_fb_hz=40, subsonic_hpf_hz=20), DSP)['remediation'][0])


class BlockingTests(Case):
    """Also one test for each edge between two gates."""

    def test_order_and_prerequisites(self):
        gates = certify()['gates']
        self.assertEqual([(item['order'], item['gate_id']) for item in gates], list(enumerate(ORDER, 1)))
        self.assertEqual({item['gate_id']: item['prerequisites'] for item in gates}, PREREQUISITES)

    def test_both_prerequisites(self):
        cert = certify(clock_locked=False, config_syntax_valid=False)
        self.assertEqual(gate(cert, ZERO)['blocked_by'], [DAC, DSP])
        for name in (DAC, DSP):
            self.assertIn(name, gate(cert, ZERO)['remediation'][0])

    def test_the_cause_behind_a_blocked_gate(self):
        self.assertIn(f'caused by {DAC}', gate(certify(clock_locked=False), PLAYBACK)['remediation'][0])

    def test_host_policy_blocks_only_playback(self):
        cert = certify(**BREAK[HOST])
        self.assertEqual((statuses(cert), gate(cert, PLAYBACK)['blocked_by']), ((F, P, P, P, P, P, S), [HOST]))

    def test_blocked_checks_are_not_judged_but_shown(self):
        cert = certify(clock_locked=False, sweep_level_dbfs=0)
        item = check(cert, SWEEP, 'sweep_level')
        self.assertEqual((item['status'], item['observed']), (S, 0.0))
        self.assertEqual({entry['status'] for entry in gate(cert, SWEEP)['checks']}, {S})

    def test_warnings_do_not_block(self):
        changes = {key: value for item in SOFTEN.values() for key, value in item.items()}
        cert = certify(**changes)
        self.assertEqual((statuses(cert), cert['verdict']), ((W, W, P, W, P, W, W), 'CERTIFIED_WITH_WARNINGS'))

    def test_everything_broken(self):
        changes = {key: value for item in BREAK.values() for key, value in item.items()}
        self.assertEqual(statuses(certify(**changes)), (F, F, F, S, S, S, S))

    def test_a_failure_outweighs_a_warning(self):
        self.assertEqual(gate(certify(sample_rate_hz=44100, clock_locked=False), DAC)['status'], F)


class CertificateTests(Case):
    def test_structure(self):
        cert = certify()
        self.assertEqual(set(cert), {'schema_version', 'suite_name', 'rig_name', 'verdict', 'exit_code', 'summary',
                                     'gates', 'remediation_plan', 'content_sha256'})
        self.assertEqual((cert['schema_version'], cert['suite_name'], cert['rig_name']),
                         ('1.0', 'garage-audio-commissioning-acceptance', CLEAN))
        for item in cert['gates']:
            self.assertEqual(set(item), {'gate_id', 'order', 'status', 'prerequisites', 'blocked_by', 'checks',
                                         'details', 'remediation'})
            for entry in item['checks']:
                self.assertEqual(set(entry), {'check_id', 'status', 'message', 'observed', 'expected'})

    def test_summary(self):
        self.assertEqual(certify(clock_locked=False, host_pin_owner_root=False)['summary'], {
            P: 1, W: 1, F: 1, S: 4, 'total_gates': 7, 'blocked_gates': [ZERO, IDENTIFY, SWEEP, PLAYBACK],
            'warning_gates': [HOST], 'failed_gates': [DAC]})

    def test_a_pass_has_no_remediation(self):
        cert = certify()
        self.assertEqual((cert['remediation_plan'], [item['remediation'] for item in cert['gates']]), ([], [[]] * 7))

    def test_every_failed_check_has_one_remediation(self):
        for name in EXPECTED:
            for item in certify(name)['gates']:
                wanted = 1 if item['status'] == S else sum(entry['status'] != P for entry in item['checks'])
                self.assertEqual(len(item['remediation']), wanted)
                self.assertTrue(all(item['remediation']))

    def test_the_plan_is_in_the_order_of_the_gates(self):
        cert = certify('boost-eq-and-bad-limiter')
        self.assertEqual(cert['remediation_plan'], [fix for item in cert['gates'] for fix in item['remediation']])
        self.assertEqual(len(cert['remediation_plan']), 7)

    def test_messages_do_not_round_a_violation_away(self):
        cert = certify(identify_level_dbfs=-19.9999999)
        self.assertIn('-19.9999999', check(cert, IDENTIFY, 'identify_level')['message'])

    def test_the_specification_is_not_changed_or_shared(self):
        given = spec()
        before = copy.deepcopy(given)
        cert = cs.evaluate_commissioning(given)
        self.assertEqual(given, before)
        check(cert, DSP, 'eq_cut_only')['observed']['eq_filters'].clear()
        self.assertEqual(given, before)

    def test_plain_json(self):
        for name in EXPECTED:
            cert = certify(name)
            self.assertEqual(json.loads(json.dumps(cert, allow_nan=False)), cert)


class DigestTests(Case):
    """Also one test for each field, whose change has to change the digest."""

    def test_repeated_runs(self):
        for name in EXPECTED:
            self.assertEqual(len({certify(name)['content_sha256'] for _ in range(5)}), 1)

    def test_other_processes(self):
        code = ('from garage_audio import commissioning_suite as c;'
                f'print(c.evaluate_commissioning(c.preset_spec({BIAMP!r}))["content_sha256"])')
        for seed in ('0', '1', '99'):
            done = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, capture_output=True, text=True,
                                  env={**os.environ, 'PYTHONHASHSEED': seed})
            self.assertEqual(done.stdout.strip(), certify(BIAMP)['content_sha256'])

    def test_worked_out_here(self):
        cert = certify()
        digest = cert.pop('content_sha256')
        text = json.dumps(cert, sort_keys=True, separators=(',', ':'), allow_nan=False)
        self.assertEqual(digest, hashlib.sha256(text.encode()).hexdigest())

    def test_order_of_keys(self):
        def turned(value):
            if isinstance(value, dict):
                return {key: turned(value[key]) for key in reversed(value)}
            return [turned(item) for item in value] if isinstance(value, list) else value
        for name in EXPECTED:
            self.assertEqual(cs.evaluate_commissioning(turned(spec(name))), certify(name))

    def test_order_of_keys_in_messages(self):
        left = certify(limiter_ceilings_dbfs={'main_left': 0, 'main_right': 1, 'sub_1': 2})
        right = certify(limiter_ceilings_dbfs={'sub_1': 2, 'main_right': 1, 'main_left': 0})
        self.assertEqual(left, right)

    def test_equal_numbers(self):
        self.assertEqual(certify(play_cap_minutes=240, sub_delay_ms=-0.0), certify(play_cap_minutes=240.0,
                                                                                   sub_delay_ms=0))

    def test_null_is_like_left_out(self):
        without = spec()
        del without['snr_db']
        self.assertEqual(cs.evaluate_commissioning(without), certify(snr_db=None))

    def test_a_change_behind_a_blocked_gate(self):
        self.assertNotEqual(certify(clock_locked=False)['content_sha256'],
                            certify(clock_locked=False, snr_db=41)['content_sha256'])


class DiffTests(Case):
    """Also one test for each pair of statuses."""

    def test_equal(self):
        diff = cs.diff_certificates(certify(), certify())
        self.assertEqual((diff['digest_changed'], diff['has_regressions'], diff['config_drift']), (False, False, []))
        self.assertEqual(diff['unchanged_gates'], list(ORDER))
        self.assertEqual(diff['verdict_change'], {'from': 'CERTIFIED', 'to': 'CERTIFIED', 'direction': 'unchanged'})

    def test_regression(self):
        diff = cs.diff_certificates(certify(), certify(**BREAK[SWEEP]))
        self.assertEqual((diff['regressions'], diff['has_regressions']), ([SWEEP, PLAYBACK], True))
        self.assertEqual(diff['verdict_change'], {'from': 'CERTIFIED', 'to': 'BLOCKED', 'direction': 'regressed'})

    def test_fixed(self):
        diff = cs.diff_certificates(certify(**BREAK[SWEEP]), certify())
        self.assertEqual((diff['newly_fixed'], diff['has_regressions']), ([SWEEP, PLAYBACK], False))
        self.assertEqual(diff['verdict_change']['direction'], 'improved')

    def test_verdicts(self):
        certs = [certify(), certify(snr_db=27), certify(snr_db=20)]
        for old, before in enumerate(certs):
            for new, after in enumerate(certs):
                wanted = 'regressed' if new > old else 'improved' if new < old else 'unchanged'
                self.assertEqual(cs.diff_certificates(before, after)['verdict_change']['direction'], wanted)

    def test_a_mixed_change(self):
        diff = cs.diff_certificates(certify(**BREAK[HOST]), certify(**BREAK[SWEEP]))
        self.assertEqual((diff['regressions'], diff['newly_fixed'], diff['still_failing'], diff['unchanged_gates']),
                         ([SWEEP], [HOST], [PLAYBACK], [DAC, DSP, ZERO, IDENTIFY]))
        self.assertEqual((diff['verdict_change']['direction'], diff['has_regressions']), ('unchanged', True))

    def test_each_gate_is_in_one_group(self):
        for before in EXPECTED:
            for after in EXPECTED:
                diff = cs.diff_certificates(certify(before), certify(after))
                groups = diff['regressions'] + diff['newly_fixed'] + diff['still_failing'] + diff['unchanged_gates']
                self.assertEqual(sorted(groups), sorted(ORDER))
                self.assertEqual([item['gate_id'] for item in diff['gate_transitions']], list(ORDER))

    def test_drift(self):
        diff = cs.diff_certificates(certify(), certify(snr_db=41))
        self.assertEqual(diff['config_drift'], [{
            'gate_id': SWEEP, 'check_id': 'snr', 'before': 42.0, 'after': 41.0, 'before_status': P,
            'after_status': P}])
        self.assertEqual((diff['digest_changed'], diff['has_regressions']), (True, False))

    def test_drift_behind_a_blocked_gate(self):
        diff = cs.diff_certificates(certify(), certify(clock_locked=False, snr_db=41))
        self.assertEqual([item['check_id'] for item in diff['config_drift']], ['clock_locked', 'snr'])

    def test_a_status_alone_is_no_drift(self):
        diff = cs.diff_certificates(certify(), certify(clock_locked=False))
        self.assertEqual([item['check_id'] for item in diff['config_drift']], ['clock_locked'])

    def test_another_name_is_no_drift(self):
        diff = cs.diff_certificates(certify(), certify(rig_name='other'))
        self.assertEqual((diff['rig_name'], diff['digest_changed'], diff['config_drift']),
                         ({'from': CLEAN, 'to': 'other'}, True, []))

    def test_a_check_on_one_side_only(self):
        after = certify()
        gate(after, HOST)['checks'].pop()
        drift = cs.diff_certificates(certify(), resign(after))['config_drift']
        self.assertEqual(drift, [{'gate_id': HOST, 'check_id': 'host_pin_owner_root', 'before': True, 'after': None,
                                  'before_status': P, 'after_status': None}])

    def test_the_arguments_are_not_changed_or_shared(self):
        before, after = certify(), certify(eq_filters=[])
        copies = copy.deepcopy((before, after))
        cs.diff_certificates(before, after)['config_drift'][0]['before']['eq_filters'].clear()
        self.assertEqual((before, after), copies)

    def test_after_a_round_trip(self):
        for name in EXPECTED:
            again = json.loads(json.dumps(certify(name), indent=2))
            self.assertFalse(cs.diff_certificates(certify(name), again)['digest_changed'])

    def test_the_largest_certificate(self):
        names = [f'{number:02d}'.rjust(80, 'x') for number in range(32)]
        filters = [{'channel': names[0], 'type': 'y' * 80, 'freq_hz': 1 / 3, 'q': 1 / 3, 'gain_db': 1 / 3}] * 64
        cert = certify(eq_filters=filters, routed_channels=names, limiter_ceilings_dbfs=dict.fromkeys(names, 1 / 3),
                       driver_delays_ms=dict.fromkeys(names, -1 / 3), polarity_inverted_channels=names)
        self.assertEqual(cs.diff_certificates(cert, cert)['still_failing'], [DSP, ZERO, IDENTIFY, SWEEP, PLAYBACK])


class InvalidCertificateTests(Case):
    def bad(self, change, part='', sign=True):
        cert = certify('excessive-sweep-level')
        change(cert)
        if sign:
            resign(cert)
        self.rejects(cs.diff_certificates, cert, certify(), part='prev')
        self.rejects(cs.diff_certificates, certify(), cert, part='curr')
        self.rejects(cs.render_markdown, cert, part=part)

    def test_no_certificate(self):
        for value in (None, [], {}, 'a', 1, spec(), {'gates': []}):
            self.rejects(cs.diff_certificates, value, certify(), part='prev')
            self.rejects(cs.diff_certificates, certify(), value, part='curr')

    def test_edited(self):
        self.bad(lambda cert: check(cert, SWEEP, 'sweep_level').update(observed=-20.0), 'content_sha256', sign=False)

    def test_digest(self):
        for value in (None, 1, '', 'a' * 64):
            self.bad(lambda cert: cert.update(content_sha256=value), 'content_sha256', sign=False)

    def test_each_missing_key(self):
        for key in certify():
            self.bad(lambda cert: cert.pop(key), 'must be an object with exactly', sign=False)

    def test_additional_key(self):
        self.bad(lambda cert: cert.update(extra=1), 'exactly')

    def test_other_schema(self):
        self.bad(lambda cert: cert.update(schema_version='2.0'), 'schema_version')

    def test_other_suite(self):
        self.bad(lambda cert: cert.update(suite_name='other'), 'suite_name')

    def test_bad_name(self):
        self.bad(lambda cert: cert.update(rig_name=''), 'rig_name')

    def test_false_verdict(self):
        self.bad(lambda cert: cert.update(verdict='CERTIFIED'), 'verdict')

    def test_false_exit_code(self):
        for value in (0, True, None):
            self.bad(lambda cert: cert.update(exit_code=value), 'exit_code')

    def test_false_summary(self):
        self.bad(lambda cert: cert['summary'].update(FAIL=0), 'summary')

    def test_false_plan(self):
        self.bad(lambda cert: cert['remediation_plan'].pop(), 'remediation_plan')

    def test_gates(self):
        for change in (lambda cert: cert['gates'].pop(), lambda cert: cert['gates'].reverse(),
                       lambda cert: cert.update(gates={}), lambda cert: cert['gates'].insert(0, 1),
                       lambda cert: cert['gates'].__setitem__(0, 1)):
            self.bad(change, 'gates')

    def test_fields_of_a_gate(self):
        for key, value in (('order', True), ('order', 9), ('status', 'PASS'), ('status', []), ('status', 'OK'),
                           ('prerequisites', []), ('blocked_by', [HOST]), ('details', []), ('checks', []),
                           ('checks', None), ('remediation', []), ('remediation', 'a'), ('remediation', [1]),
                           ('gate_id', HOST)):
            self.bad(lambda cert: gate(cert, SWEEP).update({key: value}), key)

    def test_fields_of_a_check(self):
        for key, value in (('status', 'PASS'), ('status', 'OK'), ('status', S), ('status', {}), ('check_id', 1),
                           ('check_id', 'snr'), ('message', None)):
            self.bad(lambda cert: check(cert, SWEEP, 'sweep_level').update({key: value}), 'gates[5]')

    def test_a_blocked_gate_is_no_pass(self):
        def change(cert):
            gate(cert, PLAYBACK).update(status=P, blocked_by=[], remediation=[])
        self.bad(change, 'blocked_by')

    def test_not_finite(self):
        self.bad(lambda cert: check(cert, SWEEP, 'snr').update(observed=math.nan), 'finite', sign=False)

    def test_deep(self):
        value = []
        for _ in range(50000):
            value = [value]
        self.bad(lambda cert: check(cert, SWEEP, 'snr').update(observed=value), 'nested', sign=False)


class PresetTests(Case):
    """Also one test for each preset."""

    def test_names(self):
        self.assertEqual(list(cs.PRESETS), list(EXPECTED))

    def test_copies(self):
        cs.list_presets()[CLEAN]['spec']['eq_filters'].clear()
        cs.preset_spec(CLEAN)['eq_filters'].clear()
        self.assertEqual(len(cs.PRESETS[CLEAN]['spec']['eq_filters']), 3)

    def test_unknown(self):
        for name in ('', 'CLEAN', None, 1, []):
            self.rejects(cs.preset_spec, name, part='preset: must be one of')

    def test_findings(self):
        wanted = {'biamp-missing-tweeter-hpf': {'tweeter_hpf'}, 'excessive-sweep-level': {'sweep_level'},
                  'restart-always-policy': {'restart_policy', 'play_cap'},
                  'excessive-identify-level': {'identify_level'},
                  'boost-eq-and-bad-limiter': {'eq_cut_only', 'limiter_ceilings', 'delays'},
                  'fresh-install-warnings': {'sample_rate', 'idle_noise_floor', 'snr'}, CLEAN: set(), BIAMP: set()}
        for name, checks in wanted.items():
            found = {entry['check_id'] for item in certify(name)['gates'] for entry in item['checks']
                     if entry['status'] in (W, F)}
            self.assertEqual(found, checks, name)


class OverrideTests(Case):
    def test_none_changes_nothing(self):
        self.assertEqual(cs.apply_overrides(spec(), dict.fromkeys(cs.OVERRIDES)), cs.validate_spec(spec()))

    def test_the_limiter_of_every_channel(self):
        result = cs.apply_overrides(spec(limiter_ceilings_dbfs=None), {'limiter_ceiling_dbfs': -2})
        self.assertEqual(result['limiter_ceilings_dbfs'], limiters(-2.0))

    def test_unknown(self):
        self.rejects(cs.apply_overrides, spec(), {'boost': 1}, part='unknown field boost')
        self.rejects(cs.apply_overrides, spec(), [], part='overrides')

    def test_wrong_types(self):
        for name in cs.OVERRIDES:
            self.rejects(cs.apply_overrides, spec(), {name: True}, part=name)


class MarkdownTests(Case):
    def test_certificate(self):
        for name in EXPECTED:
            cert = certify(name)
            text = cs.render_markdown(cert)
            for part in (cert['verdict'], cert['content_sha256'], *ORDER, '## Remediation checklist'):
                self.assertIn(part, text)
            self.assertEqual(text.count('- [ ] '), len(cert['remediation_plan']))

    def test_nothing_to_do(self):
        self.assertIn('Nothing to do.', cs.render_markdown(certify()))

    def test_every_table_row_has_the_same_cells(self):
        cert = certify(rig_name='a|b`c<d>*e*[f](g)\\', restart_policy='x|y`z', dac_name='|', clock_locked=False)
        for text in (cs.render_markdown(cert), cs.render_diff_markdown(cs.diff_certificates(certify(), cert))):
            width = 0
            for line in text.splitlines():
                cells = len(re.findall(r'(?<!\\)(?:\\\\)*\|', line)) if line.startswith('|') else 0
                self.assertTrue(not width or not cells or cells == width, line)
                width = cells

    def test_text_is_not_active(self):
        text = cs.render_markdown(certify(rig_name='<script>[a](b)'))
        self.assertIn(r'\<script\>\[a\](b)', text)

    def test_diff(self):
        text = cs.render_diff_markdown(cs.diff_certificates(certify(), certify(**BREAK[SWEEP])))
        for part in ('**Result: REGRESSIONS**', 'CERTIFIED', 'BLOCKED', 'mic_cal_loaded', *ORDER):
            self.assertIn(part, text)

    def test_diff_without_a_change(self):
        text = cs.render_diff_markdown(cs.diff_certificates(certify(), certify()))
        self.assertIn('NO REGRESSIONS', text)
        self.assertIn('No observed value differs.', text)

    def test_no_diff(self):
        for value in (None, {}, [], certify()):
            self.rejects(cs.render_diff_markdown, value, part='diff')


class CliTests(Case):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)

    def run_cli(self, *argv, **options):
        options = {'capture_output': True, 'text': True, 'timeout': 60, 'cwd': ROOT, **options}
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.commissioning_suite', *map(str, argv)],
                              **options)

    def ok(self, *argv, code=0, **options):
        done = self.run_cli(*argv, **options)
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        return done.stdout

    def bad(self, *argv, part='', **options):
        done = self.run_cli(*argv, **options)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1), done.stderr)
        self.assertRegex(done.stderr, r'\Aerror: ')
        self.assertIn(part, done.stderr)

    def file(self, name, value):
        path = self.folder / name
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def test_list_presets(self):
        out = self.ok('--list-presets')
        for name in EXPECTED:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(json.loads(self.ok('--list-presets', '--json')), cs.list_presets())

    def test_list_presets_markdown(self):
        self.assertEqual(self.ok('--list-presets', '--emit-markdown').count('\n- '), 8)

    def test_text(self):
        out = self.ok('--preset', 'excessive-sweep-level', code=1)
        for part in ('BLOCKED', '[FAIL] sweep_level', f'blocked by {SWEEP}', 'Remediation:', 'SHA-256', *ORDER):
            self.assertIn(part, out)

    def test_markdown(self):
        self.assertEqual(self.ok('--preset', CLEAN, '--emit-markdown'), cs.render_markdown(certify()) + '\n')

    def test_all_text(self):
        out = self.ok('--all', code=1)
        for name, (_, verdict, _) in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^  {name} +{verdict}$')

    def test_all_json(self):
        data = json.loads(self.ok('--all', '--json', code=1))
        self.assertEqual((data['exit_code'], data['certificates']), (1, [certify(name) for name in EXPECTED]))

    def test_all_markdown(self):
        out = self.ok('--all', '--emit-markdown', code=1)
        self.assertEqual(out.count('# Commissioning Acceptance Certificate'), 8)

    def test_all_certified(self):
        good = {CLEAN: cs.PRESETS[CLEAN], BIAMP: cs.PRESETS[BIAMP]}
        with mock.patch.object(cs, 'PRESETS', good), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cs.main(['--all']), 0)

    def test_input_file(self):
        path = self.file('spec.json', spec(BIAMP))
        self.assertEqual(json.loads(self.ok('--input', path, '--json')), certify(BIAMP))

    def test_input_stdin(self):
        out = self.ok('--input', '-', '--json', code=1, input=json.dumps(spec(snr_db=1)))
        self.assertEqual(json.loads(out), certify(snr_db=1))

    def test_input_missing_file(self):
        self.bad('--input', self.folder / 'none.json', part='cannot be read')

    def test_input_folder(self):
        self.bad('--input', self.folder, part='cannot be read')

    def test_input_invalid(self):
        for text in ('', '{', '[1,]', 'nope', '{"rig_name": "a"} x', '[]', '1', 'null', '{}', '1' * 5000):
            with self.subTest(text=text[:20]):
                self.bad('--input', '-', input=text)

    def test_input_no_utf8(self):
        path = self.folder / 'latin.json'
        path.write_bytes(b'{"rig_name": "\xe9"}')
        self.bad('--input', path, part='no valid JSON')

    def test_input_deep(self):
        for text in ('[' * 100000, '{"a":' * 100000, '[' * 13 + ']' * 13, '{"rig_name":' + '[' * 90000 + ']' * 90000):
            self.bad('--input', '-', input=text, part='nested deeper')

    def test_brackets_in_a_text_are_no_nesting(self):
        cert = json.loads(self.ok('--input', '-', '--json', input=json.dumps(spec(rig_name='[' * 40 + '\\"[['))))
        self.assertEqual(cert['verdict'], 'CERTIFIED')

    def test_input_too_large(self):
        self.bad('--input', '-', input=' ' * ((1 << 20) + 1), part='larger than')

    def test_input_numbers(self):
        for value in ('NaN', 'Infinity', '-Infinity', '1e999', 'true', '"5"'):
            self.bad('--input', '-', input=f'{{"rig_name": "a", "snr_db": {value}}}')

    def test_input_repeated_key(self):
        self.bad('--input', '-', input='{"rig_name": "a", "snr_db": 1, "snr_db": 90}', part='repeated')

    def test_input_unknown_field(self):
        self.bad('--input', '-', input='{"rig_name": "a", "x": 1}', part='unknown field x')

    def test_input_without_stdin(self):
        with mock.patch.object(cs.sys, 'stdin', None), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cs.main(['--input', '-']), 2)
        self.assertRegex(err.getvalue(), r'\Aerror: .*\n\Z')

    def test_error_with_json(self):
        done = self.run_cli('--preset', 'nope', '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)['code'], done.stderr.count('\n')),
                         (2, 'unknown_preset', 1))

    def test_a_name_that_the_terminal_cannot_show(self):
        out = self.ok('--input', '-', input=json.dumps(spec(rig_name='caf\u00e9')),
                      env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
        self.assertIn('caf\\xe9', out)

    def test_diff_files(self):
        good, bad = self.file('good.json', certify()), self.file('bad.json', certify(snr_db=1))
        self.assertIn('Regressions found', self.ok('--diff', good, bad, code=1))
        self.assertIn('No regressions', self.ok('--diff', bad, good))
        self.assertIn('Digest: unchanged', self.ok('--diff', bad, bad))

    def test_diff_json(self):
        good, bad = self.file('good.json', certify()), self.file('bad.json', certify(snr_db=1))
        self.assertEqual(json.loads(self.ok('--diff', good, bad, '--json', code=1)),
                         cs.diff_certificates(certify(), certify(snr_db=1)))

    def test_diff_markdown(self):
        out = self.ok('--diff', CLEAN, 'restart-always-policy', '--emit-markdown', code=1)
        self.assertIn('**Result: REGRESSIONS**', out)

    def test_diff_of_printed_certificates(self):
        paths = [self.file(f'{name}.json', self.ok('--preset', name, '--json', code=EXPECTED[name][2]))
                 for name in ('fresh-install-warnings', CLEAN)]
        self.assertIn('improved', self.ok('--diff', *paths))

    def test_diff_stdin(self):
        self.assertIn('No regressions', self.ok('--diff', '-', CLEAN, input=json.dumps(certify())))
        self.bad('--diff', '-', '-', input='{}', part='only one')

    def test_diff_invalid(self):
        good = self.file('good.json', certify())
        edited = self.file('edited.json', {**certify(), 'rig_name': 'other'})
        self.bad('--diff', good, edited, part='content_sha256')
        self.bad('--diff', edited, good, part='content_sha256')
        self.bad('--diff', good, self.file('spec.json', spec()), part='curr')
        self.bad('--diff', good, self.file('deep.json', '[' * 100000), part='nested deeper')
        self.bad('--diff', good, self.folder / 'none.json', part='cannot be read')
        self.bad('--diff', good)

    def test_overrides(self):
        for option, value, gate_id in (
                ('--restart-policy', 'always', HOST), ('--play-cap-minutes', '241', HOST),
                ('--sample-rate', '32000', DAC),
                ('--tweeter-hpf-hz', '799.9', DSP), ('--limiter-ceiling-dbfs', '0', DSP),
                ('--identify-level-dbfs', '-19.9', IDENTIFY), ('--sweep-level-dbfs', '-11.9', SWEEP),
                ('--max-eq-gain-db', '0.01', DSP), ('--sub-delay-ms', '-0.1', DSP)):
            with self.subTest(option=option):
                cert = json.loads(self.ok('--preset', BIAMP, option, value, '--json', code=1))
                self.assertEqual(gate(cert, gate_id)['status'], F)

    def test_overrides_repair_a_preset(self):
        for name, *argv in (('biamp-missing-tweeter-hpf', '--tweeter-hpf-hz', '800'),
                            ('excessive-sweep-level', '--sweep-level-dbfs', '-12'),
                            ('excessive-identify-level', '--identify-level-dbfs', '-20'),
                            ('restart-always-policy', '--restart-policy', 'no', '--play-cap-minutes', '240')):
            self.ok('--preset', name, *argv)

    def test_override_of_an_input(self):
        self.ok('--input', '-', '--sweep-level-dbfs', '-6', code=1, input=json.dumps(spec()))

    def test_override_of_all(self):
        data = json.loads(self.ok('--all', '--restart-policy', 'always', '--json', code=1))
        self.assertEqual({gate(cert, HOST)['status'] for cert in data['certificates']}, {F})

    def test_override_invalid(self):
        for value in ('nan', 'inf', '-inf', '1e999', 'low', ''):
            self.bad('--preset', CLEAN, f'--sweep-level-dbfs={value}')
        self.bad('--preset', CLEAN, '--sample-rate', '48000.5')

    def test_override_without_a_rig(self):
        self.bad('--diff', CLEAN, CLEAN, '--sub-delay-ms', '0', part='what-if')
        self.bad('--list-presets', '--sub-delay-ms', '0', part='what-if')

    def test_wrong_arguments(self):
        for argv in ((), ('--preset',), ('--preset', 'nope'), ('--preset', ''), ('--all', '--preset', CLEAN),
                     ('--all', '--json', '--emit-markdown'), ('--boost', '3'), ('--pres', CLEAN), ('two\nlines',)):
            with self.subTest(argv=argv):
                self.bad(*argv)

    def test_help(self):
        self.assertIn('Exit status', self.ok('--help'))

    def test_a_reader_that_left(self):
        """A pipe without a reader: no traceback, and the verdict still counts."""
        blocked = 'excessive-sweep-level'
        cases = [(('--help',), 0), (('--list-presets',), 0), (('--list-presets', '--json'), 0)]
        for form in ((), ('--json',), ('--emit-markdown',)):
            cases += [(('--preset', CLEAN, *form), 0), (('--preset', blocked, *form), 1), (('--all', *form), 1),
                      (('--diff', CLEAN, CLEAN, *form), 0), (('--diff', CLEAN, blocked, *form), 1)]
        for argv, code in cases:
            with self.subTest(argv=argv):
                done = self.into_closed_pipe(*argv)
                self.assertEqual((done.returncode, done.stderr), (code, ''))

    def test_an_error_for_a_reader_that_left(self):
        done = self.into_closed_pipe('--preset', 'nope', '--json')
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1))
        self.assertRegex(done.stderr, r'\Aerror: ')

    def test_errors_without_a_reader_of_stderr(self):
        for argv in (('--preset', 'nope'), ('--preset', 'nope', '--json'), ('--boost', '3'), ('--diff', CLEAN, 'none')):
            with self.subTest(argv=argv):
                self.assertEqual(self.into_closed_pipe(*argv, stdout=subprocess.PIPE, stderr=None).returncode, 2)

    def test_an_error_with_a_closed_stderr_stays_out_of_stdout(self):
        for argv in (['--preset', 'nope'], ['--boost', '3']):
            with mock.patch.object(cs.sys, 'stderr', None), contextlib.redirect_stdout(io.StringIO()) as out:
                try:
                    code = cs.main(argv)
                except SystemExit as stop:
                    code = stop.code
            self.assertEqual((code, out.getvalue()), (2, ''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_no_verdict(self):
        for argv in (('--help',), ('--list-presets',), ('--preset', CLEAN, '--json'), ('--all', '--emit-markdown'),
                     ('--preset', 'excessive-sweep-level'), ('--diff', CLEAN, CLEAN), ('--preset', 'nope', '--json')):
            with self.subTest(argv=argv), open('/dev/full', 'w', encoding='utf-8') as full:
                done = self.run_cli(*argv, capture_output=False, stdout=full, stderr=subprocess.PIPE)
                self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
                self.assertRegex(done.stderr, r'\Aerror: ')
                self.assertIn('preset: must' if 'nope' in argv else 'cannot be written', done.stderr)

    def into_closed_pipe(self, *argv, **streams):
        """Run with a pipe that nobody reads as stdout, or as the stream that is None in ``streams``."""
        read, write = os.pipe()
        os.close(read)
        streams = {'stdout': None, 'stderr': subprocess.PIPE, **streams}
        try:
            return self.run_cli(*argv, capture_output=False,
                                **{name: write if stream is None else stream for name, stream in streams.items()})
        finally:
            os.close(write)

    def test_a_closed_stdout(self):
        for name, code in ((CLEAN, 0), ('excessive-sweep-level', 1)):
            with mock.patch.object(cs.sys, 'stdout', None):
                self.assertEqual(cs.main(['--preset', name]), code)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_limits_of_the_runtime(self):
        self.assertEqual(cs.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(cs.TWEETER_HPF_MIN_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertFalse(names & {'subprocess', 'socket', 'urllib', 'ctypes', 'time', 'datetime', 'random'})

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_no_host_values(self):
        location = importlib.util.spec_from_file_location('host_values', ROOT / 'scripts/check-no-host-values.py')
        script = importlib.util.module_from_spec(location)
        location.loader.exec_module(script)
        texts = [self.TEXT, Path(__file__).read_text(encoding='utf-8'), json.dumps(cs.list_presets())]
        for text in texts:
            self.assertIsNone(script.PATTERN.search(text))
        for text in texts[::2]:
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b|/home/|\bhw:|://',
                                        text, re.IGNORECASE))


def _add(case, name, function):
    if hasattr(case, name):
        raise ValueError(f'duplicate test {name}')
    setattr(case, name, function)


def _add_boundary_tests():
    for name, (gate_id, check_id, changes, status) in BOUNDARIES.items():
        def test(self, gate_id=gate_id, check_id=check_id, changes=changes, status=status):
            cert = certify(**changes)
            self.assertEqual(check(cert, gate_id, check_id)['status'], status)
            if status != P:
                self.assertEqual(gate(cert, gate_id)['status'], status)
                self.assertTrue(gate(cert, gate_id)['remediation'])
            self.assertEqual(cert['exit_code'], int(any(item['status'] in (F, S) for item in cert['gates'])))
        _add(BoundaryTests, f'test_{name}', test)


def _add_field_tests():
    for name, (gate_id, check_id, status) in MISSING.items():
        def test_missing(self, name=name, gate_id=gate_id, check_id=check_id, status=status):
            cert = certify(**{name: None})
            self.assertEqual((check(cert, gate_id, check_id)['status'], gate(cert, gate_id)['status']),
                             (status, status))
        _add(MissingTests, f'test_{name}', test_missing)
    for name, kind in cs.FIELDS.items():
        def test_wrong(self, name=name, kind=kind):
            for value in WRONG[kind]:
                self.rejects(cs.evaluate_commissioning, spec(**{name: value}), part=name)

        def test_digest(self, name=name, kind=kind):
            before = spec(BIAMP)
            value = not before.get(name) if kind == 'bool' else OTHER[kind]
            self.assertNotEqual(certify(BIAMP, **{name: value})['content_sha256'], certify(BIAMP)['content_sha256'])
        _add(WrongTypeTests, f'test_{name}', test_wrong)
        _add(DigestTests, f'test_field_{name}', test_digest)


def _add_blocking_tests():
    for gate_id, prerequisites in PREREQUISITES.items():
        for blocker in prerequisites:
            def test_edge(self, gate_id=gate_id, blocker=blocker):
                item = gate(certify(**BREAK[blocker]), gate_id)
                self.assertEqual(item['status'], S)
                self.assertIn(blocker, item['blocked_by'])
                self.assertIn(blocker, item['remediation'][0])
            _add(BlockingTests, f'test_{gate_id}_after_{blocker}', test_edge)
    for gate_id in ORDER:
        def test_downstream(self, gate_id=gate_id):
            wanted = {gate_id: F}
            for name in ORDER:
                blocked = any(wanted[before] != P for before in PREREQUISITES[name])
                wanted.setdefault(name, S if blocked else P)
            self.assertEqual(statuses(certify(**BREAK[gate_id])), tuple(wanted[name] for name in ORDER))
        _add(BlockingTests, f'test_all_behind_{gate_id}', test_downstream)


def _add_preset_tests():
    for name, (gates, verdict, code) in EXPECTED.items():
        def test(self, name=name, gates=gates, verdict=verdict, code=code):
            cert = certify(name)
            self.assertEqual((statuses(cert), cert['verdict'], cert['exit_code']), (gates, verdict, code))

        def test_cli(self, name=name, code=code):
            self.assertEqual(json.loads(self.ok('--preset', name, '--json', code=code)), certify(name))
        _add(PresetTests, f"test_{name.replace('-', '_')}", test)
        _add(CliTests, f"test_preset_{name.replace('-', '_')}", test_cli)


def _add_diff_tests():
    """The last gate can have every status."""
    states = {P: {}, W: SOFTEN[PLAYBACK], F: BREAK[PLAYBACK], S: BREAK[HOST]}
    wanted = {(P, W): 'regressed', (P, F): 'regressed', (P, S): 'regressed', (W, F): 'regressed', (W, S): 'regressed',
              (W, P): 'newly_fixed', (F, P): 'newly_fixed', (S, P): 'newly_fixed', (F, W): 'newly_fixed',
              (S, W): 'newly_fixed', (F, F): 'still_failing', (S, S): 'still_failing', (F, S): 'still_failing',
              (S, F): 'still_failing', (P, P): 'unchanged', (W, W): 'unchanged'}
    lists = {'regressed': 'regressions', 'unchanged': 'unchanged_gates'}
    for (before, after), kind in wanted.items():
        def test(self, before=before, after=after, kind=kind):
            diff = cs.diff_certificates(certify(**states[before]), certify(**states[after]))
            self.assertEqual(diff['gate_transitions'][-1], {
                'gate_id': PLAYBACK, 'order': 7, 'before': before, 'after': after, 'classification': kind})
            self.assertIn(PLAYBACK, diff[lists.get(kind, kind)])
        _add(DiffTests, f'test_{before}_to_{after}'.lower(), test)


_add_boundary_tests()
_add_field_tests()
_add_blocking_tests()
_add_preset_tests()
_add_diff_tests()


if __name__ == '__main__':
    unittest.main()
