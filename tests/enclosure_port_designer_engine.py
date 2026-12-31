"""Tests of the enclosure and port designer engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import enclosure_port_designer_engine as box
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.enclosure_port_designer_engine'
DOC = ROOT / 'docs' / 'enclosure-port-designer-engine.md'
OPTIMAL, COMPACT, BOOMY, CHUFFING = SAFE = (
    'garage_15in_ported_28hz_flared_optimal', 'compact_12in_sealed_qtc_071',
    'undersized_12in_sealed_boomy_cut_trimmed', 'small_port_15in_chuffing_warn')
UNSAFE = ('unsafe_unprotected_ported_sub', 'unsafe_positive_linkwitz_boost', 'unsafe_subsonic_below_floor')


def ported(**more):
    return {**box.preset_request(OPTIMAL), **more}


def sealed(**more):
    return {**box.preset_request(COMPACT), **more}


def slot(**more):
    request = ported(port_shape='slot', slot_width_cm=30.0, slot_height_cm=5.0, port_count=1)
    del request['port_diameter_cm']
    return {**request, **more}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = box.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def helmholtz(area_cm2, count, k, fb, liters, celsius=20.0):
    """(effective, physical) length in cm, independent of the engine: F_b = c / (2 pi) sqrt(S / (V L))."""
    c = 331.3 * (1 + celsius / 273.15) ** 0.5
    effective = area_cm2 / 1e4 / (liters / 1e3) * (c / (2 * math.pi * fb)) ** 2 * 100
    return effective, effective - 2 * k * (area_cm2 / count / math.pi) ** 0.5


class Case(unittest.TestCase):
    def refused(self, request, text, code=None):
        with self.assertRaises(box.EnclosureDesignError) as caught:
            box.design(request)
        self.assertIn(text, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)


class SealedTests(Case):
    def test_hand_computed_alignment(self):
        # alpha = 60 / 20 = 3, so everything doubles: Qtc 0.8, fc 60 Hz.
        found = box.sealed_alignment(30, 0.4, 60, 20)
        self.assertAlmostEqual(found['alpha'], 3.0)
        self.assertAlmostEqual(found['qtc'], 0.8)
        self.assertAlmostEqual(found['fc_hz'], 60.0)
        # a = 1 / 1.28 - 1 = -0.21875; sqrt(a + sqrt(a^2 + 1)) = 0.897160
        self.assertAlmostEqual(found['f3_hz'], 53.8296, places=3)

    def test_design_uses_the_alignment(self):
        found = box.design(sealed(fs_hz=30, qts=0.4, vas_liters=60, net_volume_liters=20))['sealed']
        self.assertAlmostEqual(found['qtc'], 0.8)
        self.assertAlmostEqual(found['fc_hz'], 60.0)

    def test_f3_equals_fc_for_butterworth(self):
        found = box.sealed_alignment(30, 1 / math.sqrt(8), 60, 20)
        self.assertAlmostEqual(found['f3_hz'], 60.0)

    def test_response_is_3_db_down_at_f3(self):
        for qts in (0.2, 0.35, 0.5, 0.9):
            found = box.sealed_alignment(30, qts, 60, 20)
            level = box.sealed_response_db(found['f3_hz'], found['fc_hz'], found['qtc'])
            self.assertAlmostEqual(level, 10 * math.log10(0.5))

    def test_response_at_fc_is_qtc(self):
        self.assertAlmostEqual(box.sealed_response_db(50, 50, 1.3), 20 * math.log10(1.3))

    def test_no_peak_up_to_butterworth(self):
        self.assertEqual(box.sealed_peak(50, 0.5), (0.0, None))
        self.assertEqual(box.sealed_peak(50, box.BUTTERWORTH_Q), (0.0, None))

    def test_peak_of_qtc_1(self):
        level, freq = box.sealed_peak(50, 1.0)
        self.assertAlmostEqual(level, 1.249387, places=5)       # 20 log10(1 / sqrt(0.75))
        self.assertAlmostEqual(freq, 70.710678, places=5)       # 50 sqrt(2)

    def test_peak_matches_the_response(self):
        level, freq = box.sealed_peak(50, 1.4)
        highest = max(box.sealed_response_db(hz / 10, 50, 1.4) for hz in range(200, 3000))
        self.assertAlmostEqual(level, highest, places=4)
        self.assertAlmostEqual(level, box.sealed_response_db(freq, 50, 1.4))

    def test_compact_preset(self):
        report = box.design(COMPACT)
        self.assertAlmostEqual(report['sealed']['qtc'], 0.707, delta=0.005)
        self.assertEqual(report['flags'], [box.ENCLOSURE_ALIGNMENT_OPTIMAL, box.CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED])
        self.assertIsNone(report['protection']['boom_trim'])
        self.assertIsNone(report['ported'])

    def test_sealed_default_subsonic(self):
        self.assertEqual(box.design(COMPACT)['protection']['subsonic_hpf_hz'], 18.0)

    def test_sealed_subsonic_given(self):
        self.assertEqual(box.design(sealed(subsonic_hpf_hz=22))['protection']['subsonic_hpf_hz'], 22.0)

    def test_sealed_subsonic_too_low(self):
        for value in (-5, 0, 9, 17.9):
            self.refused(sealed(subsonic_hpf_hz=value), 'below the 18 Hz', 'unsafe_request')


class BoomTrimTests(Case):
    def test_preset(self):
        report = box.design(BOOMY)
        self.assertGreater(report['sealed']['qtc'], 1.0)
        self.assertGreater(report['sealed']['peak_db'], 1.5)
        self.assertIn(box.HIGH_QTC_BOOM_CUT_TRIM_APPLIED, report['flags'])
        self.assertNotIn(box.ENCLOSURE_ALIGNMENT_OPTIMAL, report['flags'])

    def test_gain_is_the_negative_peak(self):
        report = box.design(BOOMY)
        trim = report['protection']['boom_trim']
        self.assertAlmostEqual(trim['gain_db'], -report['sealed']['peak_db'], delta=0.0501)
        self.assertAlmostEqual(trim['freq_hz'], report['sealed']['peak_hz'], delta=0.0051)

    def test_never_positive(self):
        for liters in (10, 15, 20, 30, 60, 200, 600):
            for qts in (0.18, 0.5, 0.7, 1.0):
                trim = box.design(sealed(qts=qts, net_volume_liters=liters))['protection']['boom_trim']
                if trim:
                    self.assertLess(trim['gain_db'], 0)

    def test_threshold(self):
        base = {'fc_hz': 50.0, 'peak_hz': 60.0, 'qtc': 1.07}
        self.assertIsNone(box.boom_trim({**base, 'peak_db': 1.5}))
        self.assertIsNotNone(box.boom_trim({**base, 'peak_db': 1.5001}))

    def test_no_trim_for_qtc_1(self):
        self.assertIsNone(box.boom_trim(box.sealed_alignment(30, 0.5, 60, 20)))

    def test_trim_flattens_the_peak(self):
        for qts in (0.55, 0.7, 1.0):
            report = box.design({**box.preset_request(BOOMY), 'qts': qts})
            left = report['protection']['boom_trim']['highest_level_after_db']
            self.assertLess(left, 0.2 * report['sealed']['peak_db'])

    def test_narrow_peak_gets_a_narrow_cut(self):
        wide = box.boom_trim(box.sealed_alignment(30, 0.6, 60, 20))
        narrow = box.boom_trim(box.sealed_alignment(30, 1.0, 780, 20))
        self.assertGreater(narrow['q'], 2 * wide['q'])

    def test_filter_is_in_the_yaml(self):
        report = box.design(BOOMY)
        found = parse_emitted_yaml(report['yaml'])['filters']['boom_cut']['parameters']
        self.assertEqual(found['gain'], report['protection']['boom_trim']['gain_db'])
        self.assertEqual(found['type'], 'Peaking')


class PortTests(Case):
    def test_speed_of_sound(self):
        self.assertAlmostEqual(box.speed_of_sound(0), 331.3)
        self.assertAlmostEqual(box.speed_of_sound(20), 343.214, places=2)

    def check(self, request, area, count, k):
        port = box.design(request)['ported']
        effective, physical = helmholtz(area, count, k, 28, 150, request.get('temperature_c', 20.0))
        self.assertAlmostEqual(port['total_area_cm2'], area)
        self.assertAlmostEqual(port['effective_length_cm'], effective)
        self.assertAlmostEqual(port['physical_length_cm'], physical)

    def test_round_flared(self):
        self.check(ported(), 2 * math.pi * 25, 2, 0.85)

    def test_round_unflared(self):
        self.check(ported(port_flared=False), 2 * math.pi * 25, 2, 0.732)

    def test_slot_flared(self):
        self.check(slot(), 150, 1, 0.85)

    def test_slot_unflared(self):
        self.check(slot(port_flared=False), 150, 1, 0.732)

    def test_two_slots(self):
        self.check(slot(port_count=2, slot_width_cm=15.0), 150, 2, 0.85)

    def test_temperature(self):
        self.check(ported(temperature_c=-10.0), 2 * math.pi * 25, 2, 0.85)
        self.check(ported(temperature_c=45.0), 2 * math.pi * 25, 2, 0.85)

    def test_literal_length(self):
        # c = 343.214, S = 0.01570796 m2: 1850.31 / (39.4784 * 784 * 0.15) = 0.39855 m, less 2 * 0.85 * 5 cm
        port = box.design(OPTIMAL)['ported']
        self.assertAlmostEqual(port['effective_length_cm'], 39.855, delta=0.01)
        self.assertAlmostEqual(port['physical_length_cm'], 31.355, delta=0.01)

    def test_equivalent_radius(self):
        self.assertAlmostEqual(box.design(OPTIMAL)['ported']['equivalent_radius_cm'], 5.0)
        self.assertAlmostEqual(box.design(slot())['ported']['equivalent_radius_cm'], math.sqrt(150 / math.pi))

    def test_unflared_needs_a_longer_tube(self):
        self.assertGreater(box.design(ported(port_flared=False))['ported']['physical_length_cm'],
                           box.design(ported())['ported']['physical_length_cm'])

    def test_impossible_length(self):
        self.refused(ported(port_diameter_cm=4.0, port_count=1, target_fb_hz=60.0, crossover_hz=100.0),
                     'impossible', 'impossible_port')

    def test_pipe_resonance(self):
        port = box.design(OPTIMAL)['ported']
        effective, _ = helmholtz(2 * math.pi * 25, 2, 0.85, 28, 150)
        self.assertAlmostEqual(port['pipe_resonance_hz'], 331.3 * math.sqrt(1 + 20 / 273.15) / (2 * effective / 100))

    def test_pipe_resonance_warning(self):
        report = box.design(ported(port_diameter_cm=16.0))
        self.assertLess(report['ported']['pipe_resonance_hz'], 200)
        self.assertIn(box.PORT_PIPE_RESONANCE_IN_PASSBAND_WARN, report['flags'])
        self.assertNotIn(box.ENCLOSURE_ALIGNMENT_OPTIMAL, report['flags'])

    def test_pipe_resonance_threshold(self):
        limit = box.design(ported(port_diameter_cm=16.0))['ported']['pipe_resonance_hz'] / 2.5
        for crossover, warned in ((limit - 0.01, False), (limit + 0.01, True)):
            flags = box.design(ported(port_diameter_cm=16.0, crossover_hz=crossover))['flags']
            self.assertEqual(box.PORT_PIPE_RESONANCE_IN_PASSBAND_WARN in flags, warned)

    def test_optimal_preset(self):
        report = box.design(OPTIMAL)
        self.assertEqual(report['flags'], [box.ENCLOSURE_ALIGNMENT_OPTIMAL, box.PORTED_SUBSONIC_HPF_VERIFIED,
                                           box.CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED])
        self.assertEqual(report['advice'], [])
        self.assertIsNone(report['sealed'])


class VelocityTests(Case):
    FLOW = 2 * math.pi * 28 * 0.081 * 0.014         # m3/s of the 15 inch presets

    def test_velocity(self):
        self.assertAlmostEqual(box.design(OPTIMAL)['ported']['velocity_m_s'], self.FLOW / (2 * math.pi * 0.05 ** 2))

    def test_slot_velocity(self):
        self.assertAlmostEqual(box.design(slot())['ported']['velocity_m_s'], self.FLOW / 0.015)

    def test_limits(self):
        self.assertEqual(box.design(ported())['ported']['velocity_limit_m_s'], 25.0)
        self.assertEqual(box.design(ported(port_flared=False))['ported']['velocity_limit_m_s'], 17.0)

    def test_thresholds(self):
        for flared, limit in ((True, 25.0), (False, 17.0)):
            self.assertFalse(box.is_chuffing(limit, flared))
            self.assertTrue(box.is_chuffing(limit + 0.001, flared))

    def test_same_port_only_chuffs_unflared(self):
        area = self.FLOW / 20 * 1e4                 # 20 m/s, between the two limits
        for flared in (True, False):
            flags = box.design(slot(slot_width_cm=area / 5, port_flared=flared))['flags']
            self.assertEqual(box.PORT_CHUFFING_WARN in flags, not flared)

    def test_preset(self):
        report = box.design(CHUFFING)
        self.assertIn(box.PORT_CHUFFING_WARN, report['flags'])
        self.assertNotIn(box.ENCLOSURE_ALIGNMENT_OPTIMAL, report['flags'])
        self.assertIn('cm2', report['advice'][0])

    def test_minimum_area(self):
        for flared, limit in ((True, 25), (False, 17)):
            larger = box.design({**box.preset_request(CHUFFING), 'port_flared': flared})['ported']['recommendation']
            self.assertAlmostEqual(larger['minimum_total_area_cm2'], self.FLOW / limit * 1e4)
            self.assertAlmostEqual(larger['minimum_diameter_per_port_cm'],
                                   2 * math.sqrt(self.FLOW / limit * 1e4 / math.pi))

    def test_minimum_diameter_is_per_port(self):
        larger = box.design(ported(port_diameter_cm=6.0))['ported']['recommendation']
        self.assertAlmostEqual(2 * math.pi * (larger['minimum_diameter_per_port_cm'] / 2) ** 2,
                               larger['minimum_total_area_cm2'])

    def test_recommended_port_is_quiet(self):
        for flared in (True, False):
            request = {**box.preset_request(CHUFFING), 'port_flared': flared}
            larger = box.design(request)['ported']['recommendation']
            again = box.design({**request, 'port_diameter_cm': larger['minimum_diameter_per_port_cm']})
            self.assertNotIn(box.PORT_CHUFFING_WARN, again['flags'])
            self.assertAlmostEqual(again['ported']['physical_length_cm'], larger['physical_length_cm'])

    def test_larger_port_is_longer(self):
        port = box.design(CHUFFING)['ported']
        self.assertGreater(port['recommendation']['physical_length_cm'], port['physical_length_cm'])

    def test_no_recommendation_without_chuffing(self):
        self.assertIsNone(box.design(OPTIMAL)['ported']['recommendation'])

    def test_recommendation_warns_of_its_pipe_resonance(self):
        report = box.design(ported(port_diameter_cm=10.0, xmax_mm=45.0, net_volume_liters=100.0))
        self.assertFalse(report['ported']['recommendation']['pipe_resonance_ok'])
        self.assertTrue(any('longer port would resonate' in text for text in report['advice']))


class VolumeTests(Case):
    def test_ported(self):
        volume = box.design(OPTIMAL)['volume']
        area = 2 * math.pi * 25
        port = area * helmholtz(area, 2, 0.85, 28, 150)[1] / 1000
        self.assertAlmostEqual(volume['port_displacement_liters'], port)
        self.assertAlmostEqual(volume['gross_liters'], 150 + 4.5 + port)

    def test_sealed(self):
        volume = box.design(sealed(driver_displacement_liters=2.5))['volume']
        self.assertEqual(volume['port_displacement_liters'], 0.0)
        self.assertAlmostEqual(volume['gross_liters'], 53.7)

    def test_default_driver_displacement(self):
        self.assertEqual(box.design(COMPACT)['volume']['driver_displacement_liters'], 3.0)


class SubsonicTests(Case):
    def test_floor(self):
        self.assertEqual(box.subsonic_floor_hz(), 18.0)
        self.assertEqual(box.subsonic_floor_hz(20), 18.0)
        self.assertEqual(box.subsonic_floor_hz(24), 18.0)
        self.assertEqual(box.subsonic_floor_hz(40), 30.0)

    def test_default_is_the_floor(self):
        for tuning in (18.0, 24.0, 28.0, 33.3, 45.0):
            safe = box.design(ported(target_fb_hz=tuning, port_diameter_cm=15.0))['protection']
            self.assertEqual(safe['subsonic_hpf_hz'], max(18.0, 0.75 * tuning))

    def test_at_the_floor(self):
        report = box.design(ported(subsonic_hpf_hz=21))
        self.assertIn(box.PORTED_SUBSONIC_HPF_VERIFIED, report['flags'])

    def test_decimal_at_the_floor(self):
        for tenths in range(240, 400):
            tuning = tenths / 10
            request = ported(target_fb_hz=tuning, port_diameter_cm=15.0, subsonic_hpf_hz=round(tuning * 0.75, 3))
            self.assertGreaterEqual(box.validate(request)['subsonic_hpf_hz'], 0.75 * tuning)

    def test_above_the_floor(self):
        report = box.design(ported(subsonic_hpf_hz=25))
        self.assertEqual(parse_emitted_yaml(report['yaml'])['filters']['subsonic_hpf']['parameters']['freq'], 25.0)

    def test_below_the_floor(self):
        for value in (0, 15, 20.99):
            self.refused(ported(subsonic_hpf_hz=value), 'below the 21 Hz', 'unsafe_request')

    def test_not_a_number(self):
        for value in (True, math.nan, math.inf, '21'):
            self.refused(ported(subsonic_hpf_hz=value), 'subsonic_hpf_hz')

    def test_above_the_crossover(self):
        self.refused(ported(subsonic_hpf_hz=80), 'not below the crossover')


class RefusalTests(Case):
    def test_unprotected(self):
        self.refused(ported(allow_unprotected_ported_box=True), 'allow_unprotected_ported_box', 'unsafe_request')
        self.refused(sealed(allow_unprotected_ported_box=True), 'allow_unprotected_ported_box', 'unsafe_request')

    def test_boost(self):
        self.refused(sealed(allow_positive_box_eq_boost=True), 'allow_positive_box_eq_boost', 'unsafe_request')

    def test_flags_must_be_booleans(self):
        for name in box.BOOLEANS:
            for value in (1, 0, 'yes'):
                self.refused(ported(**{name: value}), name)

    def test_volume(self):
        for value in (0, -50, 9.9, 601):
            self.refused(sealed(net_volume_liters=value), 'net_volume_liters')

    def test_thiele_small_not_positive(self):
        for name in ('fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm'):
            for value in (0, -1):
                self.refused(sealed(**{name: value}), name)

    def test_every_number_is_checked(self):
        for name, (low, high, _) in box.LIMITS.items():
            request = slot() if name.startswith('slot') else ported()
            for value in (True, math.nan, math.inf, -math.inf, '30', [30], 10 ** 400, low - 0.01, high + 0.01):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused({**request, name: value}, name)

    def test_both_ends_are_allowed(self):
        for name in ('fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm', 'driver_displacement_liters',
                     'net_volume_liters', 'crossover_hz', 'temperature_c', 'limiter_db'):
            for value in box.LIMITS[name][:2]:
                self.assertTrue(box.design(sealed(**{name: value}))['ok'])

    def test_limiter(self):
        for value in (0, 0.0, -0.05, 3, -12.1):
            self.refused(ported(limiter_db=value), 'limiter_db', 'unsafe_request')

    def test_enums(self):
        for name in box.CHOICES:
            for value in ('horn', 'Sealed', 5, True, ['round']):
                self.refused(ported(**{name: value}), name)

    def test_port_count(self):
        for value in (0, 5, -1, 2.0, True, '2'):
            self.refused(ported(port_count=value), 'port_count')

    def test_missing_ported_inputs(self):
        for name in ('target_fb_hz', 'port_shape', 'port_diameter_cm'):
            self.refused(ported(**{name: None}), f'{name}: is required')
        for name in ('slot_width_cm', 'slot_height_cm'):
            self.refused(slot(**{name: None}), f'{name}: is required')

    def test_missing_required(self):
        for name in box.REQUIRED:
            request = sealed()
            del request[name]
            self.refused(request, f'{name}: is required')

    def test_inputs_that_do_not_apply(self):
        self.refused(sealed(target_fb_hz=30), 'does not apply')
        self.refused(ported(slot_width_cm=30), 'does not apply')

    def test_unknown_field_and_wrong_type(self):
        self.refused(sealed(fb=30), 'unknown field')
        self.refused([1], 'must be an object')
        self.refused('no_such_preset', 'must be one of', 'unknown_preset')

    def test_input_is_not_changed(self):
        request = ported()
        before = dict(request)
        box.design(request)
        self.assertEqual(request, before)


class YamlTests(Case):
    def test_lint_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            report = box.design(name)
            config, tuning = parse_emitted_yaml(report['yaml']), report['inputs']['target_fb_hz']
            options = {} if tuning is None else {'ported_sub_channels': [0], 'port_tuning_hz': tuning}
            with self.subTest(name=name):
                lint = lint_dsp_config(config, **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_chain(self):
        for name in SAFE:
            config = parse_emitted_yaml(box.design(name)['yaml'])
            self.assertEqual(set(config), {'devices', 'filters', 'pipeline'})
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual((step['names'][0], step['names'][-1]), ('subsonic_hpf', 'limiter'))
                self.assertEqual(set(step['names']), set(config['filters']))

    def test_highpass(self):
        found = parse_emitted_yaml(box.design(OPTIMAL)['yaml'])['filters']['subsonic_hpf']
        self.assertEqual(found, {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': 21.0, 'order': 4}})

    def test_limiter_value(self):
        for value in (-12.0, -3.0, -0.1):
            found = parse_emitted_yaml(box.design(sealed(limiter_db=value))['yaml'])['filters']['limiter']
            self.assertEqual(found['parameters']['clip_limit'], value)

    def test_no_gain_anywhere(self):
        for name in SAFE:
            response = analyze_chain_response(parse_emitted_yaml(box.design(name)['yaml']))
            for channel in response['channels']:
                self.assertLessEqual(channel['peak_gain_db'], 0.001)

    def audit(self, name='', **changes):
        """The audit of the ported preset with changed parameters of one filter."""
        config = parse_emitted_yaml(box.design(BOOMY)['yaml'])
        config['filters'][name]['parameters'].update(changes)
        return box.audit_yaml(box.to_yaml(config), 24.0)[1]

    def test_audit_finds_tampering(self):
        self.assertEqual(self.audit('limiter'), [])
        self.assertTrue(self.audit('boom_cut', gain=1.0))
        self.assertTrue(self.audit('limiter', clip_limit=0.0))
        self.assertTrue(self.audit('subsonic_hpf', freq=15.0))

    def test_audit_finds_a_moved_limiter(self):
        config = parse_emitted_yaml(box.design(COMPACT)['yaml'])
        config['pipeline'][0]['names'].reverse()
        self.assertIn('pipeline: one limiter must be last.', box.audit_yaml(box.to_yaml(config))[1])


class CommandTests(Case):
    def test_safe_presets(self):
        for name in SAFE:
            code, out, err = run('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn(name, out)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            code, out, err = run('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('error: '))

    def test_unsafe_presets_as_json(self):
        for name in UNSAFE:
            code, out, _ = run('--preset', name, '--json')
            found = json.loads(out)
            self.assertEqual((code, found['refused'], found['ok'], found['error']['code']),
                             (2, True, False, 'unsafe_request'))

    def test_unsafe_presets_emit_no_yaml(self):
        for name in UNSAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml')[:2], (2, ''))

    def test_json(self):
        for name in SAFE:
            code, out, _ = run('--preset', name, '--json')
            self.assertEqual((code, json.loads(out)), (0, box.design(name)))

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml'), (0, box.design(name)['yaml'], ''))

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_json(self):
        found = json.loads(run('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_direct_inputs(self):
        argv = [f"--{name.replace('_', '-')}={value}" for name, value in sealed().items()]
        code, out, _ = run(*argv, '--json')
        self.assertEqual((code, json.loads(out)), (0, box.design(sealed())))

    def test_preset_with_changes(self):
        code, out, _ = run('--preset', OPTIMAL, '--no-port-flared', '--limiter-db', '-3', '--json')
        found = json.loads(out)
        self.assertEqual((code, found['name'], found['inputs']['port_flared'], found['inputs']['limiter_db']),
                         (0, 'custom', False, -3.0))

    def test_refused_inputs(self):
        for argv in (['--allow-unprotected-ported-box'], ['--allow-positive-box-eq-boost'], ['--limiter-db', '0'],
                     ['--net-volume-liters', '0'], ['--fs-hz', 'nan'], ['--subsonic-hpf-hz', '20'],
                     ['--port-count', '5'], ['--port-diameter-cm', '4', '--target-fb-hz', '60'],
                     ['--enclosure-type', 'horn'], ['--xmax-mm', 'much']):
            self.assertEqual(run('--preset', OPTIMAL, *argv)[0], 2, argv)

    def test_nothing_given(self):
        self.assertEqual(run()[0], 2)
        self.assertEqual(run('--preset', 'nope')[0], 2)


class RepositoryTests(Case):
    def test_runner(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('enclosure_port_designer_engine.py', tests)

    def test_documented_output_is_real(self):
        blocks = re.findall(r'```console\n\$ (.*?)\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, expected in blocks:
            with self.subTest(command=command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                _, out, err = run(*words[3:])
                self.assertEqual(out + err, expected)

    def test_document_names_every_flag_and_preset(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*box.PRESETS, box.ENCLOSURE_ALIGNMENT_OPTIMAL, box.PORT_CHUFFING_WARN,
                     box.PORT_PIPE_RESONANCE_IN_PASSBAND_WARN, box.HIGH_QTC_BOOM_CUT_TRIM_APPLIED,
                     box.PORTED_SUBSONIC_HPF_VERIFIED, box.CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED):
            self.assertIn(name, text)

    def test_deterministic(self):
        self.assertEqual(box.design(CHUFFING), box.design(CHUFFING))


if __name__ == '__main__':
    unittest.main()
