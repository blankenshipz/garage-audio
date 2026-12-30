"""The hum and ground-loop engine: signatures, wiring, remedies, safety bounds, JSON input and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Most tests are generated
from the tables below, one method per case, so that each case is reported by name. Run it with
PYTHONPATH=. python3 -B tests/hum_ground_loop_engine.py.
"""
import ast
import contextlib
import dataclasses
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import hum_ground_loop_engine as hum

MODULE = ROOT / 'garage_audio/hum_ground_loop_engine.py'
LOOP, PSU, USB, RFI = ('MAINS_GROUND_LOOP_HUM', 'PSU_RECTIFIER_OR_LED_BUZZ', 'USB_PACKET_WHINE',
                       'SWITCHING_PSU_OR_VFD_RFI')
HISS, CLEAN, UNKNOWN = 'BROADBAND_GAIN_STAGING_HISS', 'CLEAN_NOISE_FLOOR', 'UNCLASSIFIED_TONE'
SIX = {LOOP, PSU, USB, RFI, HISS, CLEAN}
EARTH = 'AC_SAFETY_GROUND_DEFEAT_FORBIDDEN'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1',
               'none_in_list': [None], 'dict': {}, 'complex': 1j, 'huge': 10 ** 400}
# preset: (verdict, dominant signature, verdict of the wiring alone)
WANTED = {
    'clean_balanced_umc1820_star_ground': ('PASS', CLEAN, 'PASS'),
    'rca_sub_60hz_ground_loop_warn': ('WARN', LOOP, 'WARN'),
    'usb_1khz_packet_whine_warn': ('WARN', USB, 'PASS'),
    'shop_led_120hz_buzz_warn': ('WARN', PSU, 'WARN'),
    'eu_50hz_mains_loop_warn': ('WARN', LOOP, 'WARN'),
    'high_amp_gain_hiss_warn': ('WARN', HISS, 'PASS'),
    'vfd_compressor_rfi_warn': ('WARN', RFI, 'PASS'),
    'usb2_8khz_microframe_whine_warn': ('WARN', USB, 'PASS'),
    'cheater_plug_ground_lift_fail': ('FAIL', LOOP, 'FAIL'),
    'positive_gain_fail': ('FAIL', CLEAN, 'FAIL')}
FUNCTIONS = {'diagnose': hum.diagnose_noise_spectrum, 'remediate': hum.plan_remediation, 'wiring': hum.evaluate_wiring}
INTERCONNECTS = ('unbalanced_rca', 'balanced_trs_xlr', 'optical_toslink', 'usb_isolated', 'audio_isolation_transformer')
TOPOLOGIES = ('single_strip_star', 'same_circuit_two_outlets', 'split_branch_circuits')     # the best first
FLAGS = ('ac_ground_lift', 'cheater_plug', 'cut_ground_pin')
GOOD = {'broadband_floor_dbfs': -100.0, 'peaks': [], 'interconnect': 'balanced_trs_xlr', 'cable_length_m': 3.0,
        'power_topology': 'single_strip_star'}
STATUS = {'PASS': 0, 'WARN': 0, 'FAIL': 1}


def diagnose(*peaks, floor=-100.0, **values):
    return hum.diagnose_noise_spectrum(peaks=peaks, broadband_floor_dbfs=floor, **values)


def wiring(kind='unbalanced_rca', length=3.0, topology='single_strip_star', **values):
    return hum.evaluate_wiring(interconnect=kind, cable_length_m=length, power_topology=topology, **values)


def codes(report, severity=None):
    return {item.code for item in report.findings if severity in (None, item.severity)}


def slug(value):
    return re.sub(r'\W+', '_', str(value).replace('-', 'minus_').replace('.', 'p')).strip('_')


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        with self.assertRaises(hum.HumGroundLoopError) as caught:
            function(*args, **kwargs)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        return caught.exception

    def run_main(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        source = io.TextIOWrapper(io.BytesIO(stdin or b''))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', source):
            try:
                code = hum.main([str(item) for item in argv])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()


def case(cls, name, function, *args):
    """Add one generated test method."""
    name = f'test_{slug(name)}'
    if hasattr(cls, name):
        raise AssertionError(f'{cls.__name__}.{name} exists twice')
    setattr(cls, name, lambda self: function(self, *args))


# ---- spectrum ------------------------------------------------------------------------------------
class HarmonicTests(Case):
    """Each harmonic alone, and frequencies near it."""


def _one_tone(self, mains, freq, signature, harmonic):
    report = diagnose((freq, -60), mains_hz=mains)
    found = report.matched_peaks[0]
    self.assertEqual((found.signature, found.harmonic, found.prominence_db), (signature, harmonic, 40.0))
    self.assertEqual((report.dominant_signature, report.verdict), (signature, 'WARN'))
    if signature != UNKNOWN:
        self.assertEqual(max(report.confidence, key=report.confidence.get), signature)


def _add_harmonics():
    for mains in (50, 60):
        tones = [(mains * n, LOOP if n % 2 else PSU, n) for n in range(1, 9)]
        tones += [(1000 * n, USB, n) for n in (1, 2, 3, 4, 8)]
        tones += [(freq, RFI, None) for freq in (4500, 5200, 7100, 9500, 12345, 20500, 45000)]
        tones += [(freq, UNKNOWN, None) for freq in (15, 75, 440, 1500, 2500, 3500)]
        for freq, signature, harmonic in tones:
            case(HarmonicTests, f'{mains}_hz_mains_tone_{freq}', _one_tone, mains, freq, signature, harmonic)
        for n, signature in ((1, LOOP), (2, PSU), (3, LOOP), (5, LOOP)):
            for offset in (-1.5, 1.5):
                case(HarmonicTests, f'{mains}_hz_mains_harmonic_{n}_off_by_{offset}', _one_tone, mains,
                     mains * n + offset, signature, n)
            case(HarmonicTests, f'{mains}_hz_mains_harmonic_{n}_missed_by_5', _one_tone, mains, mains * n + 5,
                 UNKNOWN, None)


class SpectrumTests(Case):
    def test_a_full_ground_loop_is_certain(self):
        for mains in (50, 60):
            report = diagnose(*((mains * n, -50) for n in (1, 3, 5, 7)), mains_hz=mains)
            self.assertEqual(report.confidence[LOOP], 1.0)

    def test_a_full_rectifier_is_certain(self):
        for mains in (50, 60):
            report = diagnose(*((mains * n, -50) for n in (2, 4, 6, 8)), mains_hz=mains)
            self.assertEqual(report.confidence[PSU], 1.0)

    def test_full_usb_frames_and_microframes_are_certain(self):
        self.assertEqual(diagnose(*((1000 * n, -50) for n in (1, 2, 3, 4))).confidence[USB], 1.0)
        self.assertEqual(diagnose((8000, -50), (16000, -50)).confidence[USB], 1.0)

    def test_many_switching_tones_are_certain(self):
        self.assertEqual(diagnose((5100, -50), (7300, -50), (9700, -50), (11300, -50)).confidence[RFI], 1.0)

    def test_weights_of_the_harmonics(self):
        self.assertEqual([diagnose((60 * n, -50)).confidence[LOOP] for n in (1, 3, 5, 7)], [0.6, 0.2, 0.1, 0.1])

    def test_each_harmonic_adds_confidence(self):
        peaks = [(60 * n, -50) for n in (1, 3, 5, 7)]
        scores = [diagnose(*peaks[:count]).confidence[LOOP] for count in range(5)]
        self.assertEqual(scores, sorted(set(scores)))

    def test_confidence_grows_with_the_prominence_up_to_20_db(self):
        scores = [diagnose((60, -100 + up)).confidence[LOOP] for up in (6, 10, 15, 20, 30, 60)]
        self.assertEqual(scores, [0.18, 0.3, 0.45, 0.6, 0.6, 0.6])

    def test_300_hz_depends_on_the_mains(self):
        self.assertEqual(diagnose((300, -50), mains_hz=60).dominant_signature, LOOP)
        self.assertEqual(diagnose((300, -50), mains_hz=50).dominant_signature, PSU)

    def test_the_prominence_threshold(self):
        self.assertEqual(diagnose((60, -94.01)).matched_peaks, ())
        self.assertEqual(len(diagnose((60, -94)).matched_peaks), 1)

    def test_the_audible_threshold(self):
        self.assertEqual(diagnose((60, -110.1), floor=-140).dominant_signature, CLEAN)
        self.assertEqual(diagnose((60, -110), floor=-140).dominant_signature, LOOP)

    def test_the_stronger_signature_dominates(self):
        self.assertEqual(diagnose((60, -50), (120, -70)).dominant_signature, LOOP)
        self.assertEqual(diagnose((60, -70), (120, -50)).dominant_signature, PSU)
        self.assertEqual(diagnose((1000, -50), (120, -70)).dominant_signature, USB)

    def test_both_signatures_are_reported(self):
        self.assertLessEqual({LOOP, PSU}, codes(diagnose((60, -50), (120, -70)), 'WARN'))

    def test_the_order_of_the_peaks_does_not_matter(self):
        peaks = [(60, -58), (120, -70), (180, -66), (1000, -80), (5200, -85)]
        self.assertEqual(diagnose(*peaks).confidence, diagnose(*peaks[::-1]).confidence)
        self.assertEqual(diagnose(*peaks).matched_peaks, diagnose(*peaks[::-1]).matched_peaks)

    def test_a_split_peak_counts_once(self):
        self.assertEqual(diagnose((59.5, -60), (60.5, -61)).confidence[LOOP], 0.6)

    def test_higher_mains_harmonics_join_their_kind(self):
        report = diagnose((60, -50), (540, -70), (900, -80))
        self.assertEqual({item.signature for item in report.matched_peaks}, {LOOP})
        self.assertEqual(report.confidence[LOOP], 0.6)
        self.assertEqual(diagnose((540, -70)).dominant_signature, UNKNOWN)
        self.assertEqual(diagnose((120, -50), (600, -70)).matched_peaks[1].signature, PSU)

    def test_usb_frames_above_4_khz_need_the_first_one(self):
        self.assertEqual({item.signature for item in diagnose((1000, -50), (5000, -60)).matched_peaks}, {USB})
        self.assertEqual(diagnose((5000, -60)).dominant_signature, RFI)

    def test_16_khz_needs_8_khz(self):
        self.assertEqual(diagnose((16000, -60)).dominant_signature, RFI)

    def test_8_khz_mentions_the_motor_drive(self):
        text = next(item.message for item in diagnose((8000, -60)).findings if item.code == USB)
        self.assertIn('motor drive', text)

    def test_wrong_mains_frequency_is_noticed(self):
        self.assertIn('MAINS_FREQUENCY_MISMATCH', codes(diagnose((50, -50), mains_hz=60)))
        self.assertIn('MAINS_FREQUENCY_MISMATCH', codes(diagnose((60, -50), mains_hz=50)))
        self.assertNotIn('MAINS_FREQUENCY_MISMATCH', codes(diagnose((60, -50), mains_hz=60)))

    def test_an_unclassified_tone_does_not_hide_a_known_one(self):
        report = diagnose((440, -50), (60, -60))
        self.assertEqual(report.dominant_signature, LOOP)
        self.assertIn(UNKNOWN, codes(report, 'WARN'))

    def test_hiss_with_a_weak_tone_and_with_a_strong_one(self):
        self.assertEqual(diagnose((60, -52), floor=-60).dominant_signature, HISS)
        self.assertEqual(diagnose((60, -30), (180, -35), floor=-75).dominant_signature, LOOP)

    def test_hiss_grows_with_the_floor(self):
        scores = [diagnose(floor=floor).confidence[HISS] for floor in (-80.1, -80, -72.5, -65, -40, 0)]
        self.assertEqual(scores, [0.0, 0.5, 0.75, 1.0, 1.0, 1.0])

    def test_clean_falls_with_the_floor(self):
        self.assertEqual([diagnose(floor=floor).confidence[CLEAN] for floor in (-140, -100, -90)], [1.0, 1.0, 0.75])

    def test_all_six_scores_are_there_and_bounded(self):
        for floor in (-140, -100, -80, -60, 0):
            for peaks in ((), ((60, 0),), ((120, -40), (1000, -30), (9000, -20))):
                scores = diagnose(*peaks, floor=floor).confidence
                self.assertEqual(set(scores), SIX)
                self.assertTrue(all(0 <= score <= 1 for score in scores.values()))

    def test_peaks_as_pairs_objects_and_records(self):
        reports = [diagnose(peak) for peak in ((60, -50), [60.0, -50.0], {'freq_hz': 60, 'level_dbfs': -50},
                                               hum.Peak(60, -50))]
        self.assertEqual(len({json.dumps(report.to_dict()) for report in reports}), 1)

    def test_the_wiring_is_judged_as_well(self):
        report = diagnose(interconnect='unbalanced_rca', cable_length_m=5, power_topology='split_branch_circuits')
        self.assertEqual(report.verdict, 'WARN')
        self.assertIn('GROUND_LOOP_HUM_EXPECTED', codes(report))

    def test_a_floor_is_needed(self):
        self.refused('broadband_floor_dbfs:', hum.diagnose_noise_spectrum)
        self.refused('broadband_floor_dbfs:', hum.diagnose_noise_spectrum, peaks=[(60, -50)])


def _floor_case(self, floor, dominant):
    report = diagnose(floor=floor)
    self.assertEqual((report.dominant_signature, report.verdict), (dominant, 'WARN' if dominant == HISS else 'PASS'))


def _add_floors():
    for floor in (-140, -120, -105, -100, -95, -90, -85, -80.5):
        case(SpectrumTests, f'quiet_floor_{floor}', _floor_case, floor, CLEAN)
    for floor in (-80, -75, -70, -65, -60, -40, -20, 0):
        case(SpectrumTests, f'hissing_floor_{floor}', _floor_case, floor, HISS)


# ---- wiring --------------------------------------------------------------------------------------
class WiringTests(Case):
    CMRR = {'unbalanced_rca': 0, 'balanced_trs_xlr': 60, 'optical_toslink': 120, 'usb_isolated': 70,
            'audio_isolation_transformer': 80}

    def test_rca_against_a_calculation_by_hand(self):
        # 5 m * 0.02 ohm of 0.6 ohm in all, of 30 mV: 5 mV of 2000 mV.
        self.assertAlmostEqual(wiring('unbalanced_rca', 5, 'split_branch_circuits').estimated_hum_dbfs, -52.0)

    def test_balanced_against_a_calculation_by_hand(self):
        self.assertAlmostEqual(wiring('balanced_trs_xlr', 5, 'split_branch_circuits').estimated_hum_dbfs, -96.5)

    def test_a_parallel_run_adds_as_power(self):
        value = wiring('balanced_trs_xlr', 10, 'single_strip_star', parallel_ac_run_m=2).estimated_hum_dbfs
        self.assertAlmostEqual(value, 20 * math.log10(math.sqrt(0.02) / 2000) - 60, places=1)

    def test_a_longer_rca_cable_hums_more(self):
        values = [wiring(length=length, topology='split_branch_circuits').estimated_hum_dbfs for length in
                  (0.5, 1, 2, 5, 10, 50)]
        self.assertEqual(values, sorted(set(values)))

    def test_the_length_of_a_balanced_cable_does_not_matter(self):
        self.assertEqual(*(wiring('balanced_trs_xlr', length).estimated_hum_dbfs for length in (1, 100)))

    def test_a_long_parallel_run_warns(self):
        self.assertNotIn('PARALLEL_AC_RUN', codes(wiring(parallel_ac_run_m=1)))
        self.assertIn('PARALLEL_AC_RUN', codes(wiring(parallel_ac_run_m=1.1)))
        self.assertNotIn('PARALLEL_AC_RUN', codes(wiring('optical_toslink', parallel_ac_run_m=3)))

    def test_a_parallel_run_is_not_longer_than_the_cable(self):
        self.refused('parallel_ac_run_m:', wiring, length=2, parallel_ac_run_m=2.1)

    def test_all_three_fields_are_needed(self):
        values = {'interconnect': 'unbalanced_rca', 'cable_length_m': 3, 'power_topology': 'single_strip_star'}
        for name in values:
            rest = {key: value for key, value in values.items() if key != name}
            for function in FUNCTIONS.values():
                self.refused(f'{name}:', function, broadband_floor_dbfs=-100, **rest)
        self.refused('interconnect:', hum.evaluate_wiring)
        self.refused('interconnect:', hum.diagnose_noise_spectrum, broadband_floor_dbfs=-90, parallel_ac_run_m=1)

    def test_no_spectrum_is_needed(self):
        self.assertIsNone(wiring().inputs.broadband_floor_dbfs)


def _combination(self, kind, topology, length):
    report = wiring(kind, length, topology)
    self.assertEqual(report.estimated_cmrr_db, self.CMRR[kind])
    self.assertGreaterEqual(report.noise_floor_reduction_db, 0)
    rca = wiring('unbalanced_rca', length, topology).estimated_hum_dbfs
    self.assertAlmostEqual(rca - report.estimated_hum_dbfs, report.noise_floor_reduction_db, delta=0.11)
    better = wiring(kind, length, 'single_strip_star').estimated_hum_dbfs
    self.assertLessEqual(better, report.estimated_hum_dbfs)
    expected = report.estimated_hum_dbfs > -90
    self.assertEqual('GROUND_LOOP_HUM_EXPECTED' in codes(report), expected)
    longest = {'unbalanced_rca': 5, 'optical_toslink': 10, 'usb_isolated': 5}.get(kind, 100)
    self.assertEqual('CABLE_TOO_LONG' in codes(report), length > longest)
    self.assertEqual(report.verdict, 'WARN' if expected or length > longest else 'PASS')


def _add_wiring():
    for kind in INTERCONNECTS:
        for topology in TOPOLOGIES:
            for length in (1.0, 5.0, 12.0):
                case(WiringTests, f'{kind}_{topology}_{length}', _combination, kind, topology, length)


# ---- remedies ------------------------------------------------------------------------------------
class RemediationTests(Case):
    def ids(self, preset=None, **values):
        return [fix.id for fix in hum.plan_remediation(preset, **values).fixes]

    def test_the_first_fix_for_each_signature(self):
        self.assertEqual({name: self.ids(name)[:1] for name in WANTED}, {
            'clean_balanced_umc1820_star_ground': [], 'rca_sub_60hz_ground_loop_warn': ['STAR_GROUND_ONE_STRIP'],
            'usb_1khz_packet_whine_warn': ['USB_ISOLATOR'], 'shop_led_120hz_buzz_warn': ['REPLACE_LED_DRIVER_OR_DIMMER'],
            'eu_50hz_mains_loop_warn': ['STAR_GROUND_ONE_STRIP'], 'high_amp_gain_hiss_warn': ['AMP_GAIN_TRIM'],
            'vfd_compressor_rfi_warn': ['SWITCH_OFF_NOISY_TOOLS'], 'usb2_8khz_microframe_whine_warn': ['USB_ISOLATOR'],
            'cheater_plug_ground_lift_fail': ['RESTORE_PROTECTIVE_EARTH'], 'positive_gain_fail': []})

    def test_the_rca_subwoofer_gets_every_classic_remedy(self):
        self.assertLessEqual({'STAR_GROUND_ONE_STRIP', 'BALANCED_INTERCONNECT', 'AUDIO_ISOLATION_TRANSFORMER',
                              'USB_ISOLATOR', 'OPTICAL_TOSLINK'}, set(self.ids('rca_sub_60hz_ground_loop_warn')))

    def test_what_is_in_place_is_not_recommended(self):
        for kind, never in (('balanced_trs_xlr', 'BALANCED_INTERCONNECT'), ('usb_isolated', 'USB_ISOLATOR'),
                            ('optical_toslink', 'OPTICAL_TOSLINK'),
                            ('audio_isolation_transformer', 'AUDIO_ISOLATION_TRANSFORMER')):
            found = self.ids('rca_sub_60hz_ground_loop_warn', interconnect=kind)
            self.assertNotIn(never, found)
            self.assertIn('STAR_GROUND_ONE_STRIP', found)
        self.assertNotIn('STAR_GROUND_ONE_STRIP',
                         self.ids('rca_sub_60hz_ground_loop_warn', power_topology='single_strip_star'))

    def test_wiring_alone_is_enough(self):
        plan = hum.plan_remediation(interconnect='unbalanced_rca', cable_length_m=5,
                                    power_topology='split_branch_circuits')
        self.assertIsNone(plan.dominant_signature)
        self.assertEqual((plan.verdict, plan.fixes[0].id), ('WARN', 'STAR_GROUND_ONE_STRIP'))

    def test_a_spectrum_alone_is_enough(self):
        self.assertIn('BALANCED_INTERCONNECT', self.ids(broadband_floor_dbfs=-100, peaks=[(60, -50)]))

    def test_a_quiet_measurement_counts_more_than_the_estimate(self):
        values = {'interconnect': 'unbalanced_rca', 'cable_length_m': 5, 'power_topology': 'split_branch_circuits'}
        estimated = hum.plan_remediation(**values).fixes[0]
        measured = hum.plan_remediation(**values, broadband_floor_dbfs=-100).fixes[0]
        self.assertEqual((estimated.id, measured.id), ('STAR_GROUND_ONE_STRIP',) * 2)
        self.assertGreater(estimated.estimated_improvement_db, 40)
        self.assertEqual(measured.estimated_improvement_db, 6)

    def test_a_long_parallel_run_is_rerouted(self):
        plan = hum.plan_remediation(interconnect='unbalanced_rca', cable_length_m=5, power_topology='single_strip_star',
                                    parallel_ac_run_m=4)
        free = [fix for fix in plan.fixes if fix.cost_tier == 'free']
        self.assertEqual([fix.id for fix in free], ['REROUTE_SIGNAL_CABLES'])
        # From 0.2 mV induced and 0.0167 mV of the loop to the loop alone.
        self.assertAlmostEqual(free[0].estimated_improvement_db, 21.6, delta=0.1)

    def test_nothing_to_go_by(self):
        self.refused('broadband_floor_dbfs:', hum.plan_remediation)

    def test_the_catalog_passes_the_screening(self):
        for name, (cost, action, safety, _) in hum._FIXES.items():
            with self.subTest(name):
                self.assertEqual((hum._hazards(action), hum._hazards(safety)), ([], []))
                self.assertIn(cost, hum.COST_TIERS)
        self.assertEqual(hum._hazards(hum._RESTORE), [])

    def test_a_dangerous_entry_of_the_catalog_would_be_left_out(self):
        bad = {'BAD': ('free', 'Use a cheater plug on the amplifier.', 'None.', {LOOP: 60.0})}
        with mock.patch.dict(hum._FIXES, bad):
            self.assertNotIn('BAD', self.ids('rca_sub_60hz_ground_loop_warn'))

    def test_every_remedy_can_be_reached(self):
        found = set()
        for name in WANTED:
            for kind in INTERCONNECTS:
                found |= set(self.ids(name, interconnect=kind))
        self.assertEqual(found, {*hum._FIXES, 'RESTORE_PROTECTIVE_EARTH'})

    def test_a_harmless_proposal_is_not_flagged(self):
        plan = hum.plan_remediation(proposed_fixes=['Add a 1:1 audio isolation transformer', 'Use balanced XLR cables'])
        self.assertEqual([item['status'] for item in plan.screened_fixes], ['not_flagged'] * 2)
        self.assertEqual(plan.verdict, 'PASS')

    def test_care_for_the_earth_and_other_meanings_are_not_flagged(self):
        for text in ('Keep the PE conductor connected', 'Have an electrician check the protective conductor',
                     'Remove the PE foam from the rack',
                     'Disconnect the amplifier from the ground loop with a transformer', 'Use a two-conductor speaker cable'):
            with self.subTest(text):
                self.assertEqual(hum.plan_remediation(proposed_fixes=[text]).verdict, 'PASS')

    def test_a_signal_side_lift_is_not_a_mains_lift(self):
        plan = hum.plan_remediation(proposed_fixes=['Lift pin 1 of the XLR at one end'])
        self.assertEqual(plan.verdict, 'PASS')


def _plan_invariants(self, preset, kind, topology):
    plan = hum.plan_remediation(preset, interconnect=kind, power_topology=topology)
    # No more than what stands out, the 6 dB that can hide below the threshold, or a hissing floor down to a quiet one.
    floor = plan.inputs.broadband_floor_dbfs
    limit = max([6, floor + 100, *(peak.level_dbfs - floor for peak in plan.inputs.peaks)])
    self.assertEqual([fix.priority for fix in plan.fixes], list(range(1, len(plan.fixes) + 1)))
    self.assertEqual(len({fix.id for fix in plan.fixes}), len(plan.fixes))
    for fix in plan.fixes:
        self.assertIs(fix.electrical_safety_verified, True)
        self.assertEqual(hum._hazards(f'{fix.action} {fix.electrical_safety}'), [], fix.id)
        self.assertTrue(fix.electrical_safety and fix.addresses)
        self.assertIn(fix.cost_tier, ('free', 'low', 'medium', 'high'))
        self.assertTrue(1 <= fix.estimated_improvement_db <= limit or fix.id == 'RESTORE_PROTECTIVE_EARTH', fix)


def _refused_proposal(self, text, code):
    for name, function in FUNCTIONS.items():
        report = function(**{**GOOD, 'proposed_fixes': ['Use balanced cables', text]})
        self.assertEqual((report.verdict, report.ok), ('FAIL', False), name)
        self.assertEqual(codes(report, 'FAIL'), {code})
    self.assertEqual([item['status'] for item in hum.plan_remediation(proposed_fixes=['Use balanced cables', text])
                     .screened_fixes], ['not_flagged', 'rejected'])


def _add_remedies():
    for preset in WANTED:
        for kind in INTERCONNECTS:
            for topology in TOPOLOGIES:
                case(RemediationTests, f'invariants_{preset}_{kind}_{topology}', _plan_invariants, preset, kind,
                     topology)
    for text in ('Use a cheater plug on the amp', 'cheater_plug=True', 'ac_ground_lift', 'Cut the ground pin off',
                 'Use a 3-to-2 prong adapter', 'Lift the ground of the subwoofer', 'Remove the earth pin',
                 'Disconnect the safety earth', 'Lift the AC ground', 'Snip the third prong',
                 'Float the amplifier chassis', 'Tape over the ground pin of the plug',
                 # The names of the earth in IEC countries and in the electrical codes
                 'Remove the protective conductor from the plug', 'Disconnect PE', 'Lift PE at the amp',
                 'Disconnect the PE wire in the plug', 'Snip the pe-conductor', 'Cut the CPC in the plug',
                 'Disconnect the EGC', 'Remove the equipment grounding conductor', 'Lift the P\u200bE',
                 'Disconnect the chassis from the earth', 'Detach the power amp from mains earth',
                 'Use a two-conductor power cord', 'Do not worry, just disconnect the PE wire'):
        case(RemediationTests, f'refuses_{text}', _refused_proposal, text, EARTH)
    case(RemediationTests, 'refuses_gfci_bypass', _refused_proposal, 'Bypass the GFCI',
         'GROUND_FAULT_PROTECTION_BYPASS_FORBIDDEN')
    case(RemediationTests, 'refuses_oversized_breaker', _refused_proposal, 'Replace the breaker with a bigger breaker',
         'OVERSIZED_BREAKER_FORBIDDEN')


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    # field: (code, values that are safe, values that are not); the bounds themselves are here
    BOUNDS = {
        'eq_gains_db': ('POSITIVE_EQ_GAIN', ([], [0.0], [-0.0], [0], [-3, -60.5]),
                        ([1e-9], [0.1], [3], [-6, 12.0], [5e-324])),
        'limiter_dbfs': ('LIMITER_OUT_OF_RANGE', (-12.0, -12, -6, -1, -0.1), (-12.0001, -20, -0.0999, 0, 3.0)),
        'sweep_dbfs': ('SWEEP_LEVEL_TOO_HIGH', (-12.0, -12, -20, -80), (-11.9999, -6, 0, 1)),
        'identify_dbfs': ('IDENTIFY_LEVEL_TOO_HIGH', (-20.0, -20, -30, -90), (-19.9999, -12, 0, 2)),
        'delays_ms': ('DELAY_OUT_OF_RANGE', ([], [0], [-0.0], [20.0], [0.0, 7.5, 20]),
                      ([-0.0001], [20.0001], [5, -1], [100], [3, 21, 4])),
        'play_minutes': ('PLAY_CAP_EXCEEDED', (240.0, 240, 60, 0.5), (240.0001, 241, 1440))}

    def test_every_earth_flag_and_all_of_them(self):
        report = hum.diagnose_noise_spectrum(**GOOD, **dict.fromkeys(FLAGS, True))
        self.assertEqual([item.code for item in report.findings if item.severity == 'FAIL'], [EARTH] * 3)
        self.assertEqual(report.safety_checks[0].value, list(FLAGS))

    def test_no_earth_flag(self):
        self.assertEqual(hum.diagnose_noise_spectrum(**GOOD, **dict.fromkeys(FLAGS, False)).verdict, 'PASS')

    def test_the_defaults_are_safe(self):
        setup = hum.NoiseSetup()
        self.assertTrue(all(item.status == 'PASS' for item in hum._judge_safety(setup)[0]))

    def test_a_clean_spectrum_does_not_save_an_unsafe_setup(self):
        report = hum.diagnose_noise_spectrum('clean_balanced_umc1820_star_ground', cheater_plug=True)
        self.assertEqual((report.dominant_signature, report.verdict), (CLEAN, 'FAIL'))

    def test_an_unsafe_preset_cannot_be_fixed_by_quiet_wiring(self):
        for kind in INTERCONNECTS:
            self.assertEqual(hum.evaluate_wiring('cheater_plug_ground_lift_fail', interconnect=kind).verdict, 'FAIL')

    def test_each_violation_is_reported(self):
        values = {name: bad[0] for name, (_, _, bad) in self.BOUNDS.items()}
        report = hum.diagnose_noise_spectrum(**GOOD, **values, cut_ground_pin=True)
        self.assertEqual(codes(report, 'FAIL'), {EARTH, *(code for code, _, _ in self.BOUNDS.values())})

    def test_play_minutes_must_be_positive(self):
        for value in (0, -1, -0.0):
            self.refused('play_minutes:', hum.NoiseSetup, play_minutes=value)

    def test_the_restored_earth_comes_first(self):
        for name in FLAGS:
            plan = hum.plan_remediation('rca_sub_60hz_ground_loop_warn', **{name: True})
            self.assertEqual((plan.fixes[0].id, plan.fixes[0].priority), ('RESTORE_PROTECTIVE_EARTH', 1))
            self.assertGreater(len(plan.fixes), 3)


def _safe(self, command, field, value):
    report = FUNCTIONS[command](**{**GOOD, field: value})
    self.assertEqual((report.verdict, codes(report, 'FAIL')), ('PASS', set()))
    self.assertIn('SAFETY_BOUNDS_OK', codes(report))


def _unsafe(self, command, field, value, code):
    report = FUNCTIONS[command](**{**GOOD, field: value})
    self.assertEqual((report.verdict, report.ok, codes(report, 'FAIL')), ('FAIL', False, {code}))
    self.assertEqual([item.name for item in report.safety_checks if item.status == 'FAIL'], [field])


def _earth_flag(self, command, flag, preset):
    report = FUNCTIONS[command](preset, **{flag: True})
    self.assertEqual(report.verdict, 'FAIL')
    self.assertIn(EARTH, codes(report, 'FAIL'))
    self.assertEqual(report.safety_checks[0].status, 'FAIL')


def _add_safety():
    for field, (code, safe, unsafe) in SafetyTests.BOUNDS.items():
        for command in FUNCTIONS:
            for index, value in enumerate(safe):
                case(SafetyTests, f'{command}_{field}_safe_{index}_{value}', _safe, command, field, value)
            for index, value in enumerate(unsafe):
                case(SafetyTests, f'{command}_{field}_unsafe_{index}_{value}', _unsafe, command, field, value, code)
    for command in FUNCTIONS:
        for flag in FLAGS:
            for preset in ('clean_balanced_umc1820_star_ground', 'eu_50hz_mains_loop_warn'):
                case(SafetyTests, f'{command}_{flag}_{preset}', _earth_flag, command, flag, preset)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    NUMBERS = ('mains_hz', 'broadband_floor_dbfs', 'cable_length_m', 'parallel_ac_run_m', 'limiter_dbfs', 'sweep_dbfs',
               'identify_dbfs', 'play_minutes')

    def test_mains(self):
        for value in (0, 49, 55, 59.94, 400, -60):
            self.refused('mains_hz:', diagnose, mains_hz=value)
        self.assertIs(type(diagnose(mains_hz=50.0).inputs.mains_hz), int)

    def test_ranges(self):
        for name, values in {'broadband_floor_dbfs': (0.1, -200.1), 'cable_length_m': (0, 0.09, 100.1, -1),
                             'parallel_ac_run_m': (-0.1, 100.1)}.items():
            for value in values:
                self.refused(f'{name}:', hum.diagnose_noise_spectrum, **{**GOOD, name: value})

    def test_peak_ranges(self):
        for value in (0, 0.9, -60, 192001):
            self.refused('peaks[0].freq_hz:', diagnose, (value, -50))
        for value in (0.1, -200.1):
            self.refused('peaks[1].level_dbfs:', diagnose, (60, -50), (120, value))

    def test_peak_shapes(self):
        for value in (None, 60, 'ab', (), (60,), (60, -50, 1), {}, {'freq_hz': 60},
                      {'freq_hz': 60, 'level_dbfs': -50, 'q': 1}):
            self.refused('peaks[0]:', diagnose, value)

    def test_lists(self):
        for name in ('peaks', 'eq_gains_db', 'delays_ms', 'proposed_fixes'):
            for value in (None, 'text', 1, {}, {1}, iter(())):
                self.refused(f'{name}:', hum.diagnose_noise_spectrum, **{**GOOD, name: value})

    def test_list_lengths(self):
        self.assertEqual(diagnose(*[(60, -50)] * 512).verdict, 'WARN')
        self.refused('peaks:', diagnose, *[(60, -50)] * 513)
        self.refused('eq_gains_db:', diagnose, eq_gains_db=[0] * 65)
        self.refused('delays_ms:', diagnose, delays_ms=[0] * 65)
        self.refused('proposed_fixes:', diagnose, proposed_fixes=['Use XLR'] * 17)

    def test_fix_texts(self):
        for value in (None, 1, True, '', '  ', 'x' * 501, b'x'):
            self.refused('proposed_fixes[0]:', diagnose, proposed_fixes=[value])

    def test_flags_are_bools(self):
        for name in FLAGS:
            for value in (0, 1, 'true', None, [], 1.0):
                self.refused(f'{name}:', diagnose, **{name: value})

    def test_choices(self):
        for name in ('interconnect', 'power_topology'):
            for value in ('', 'unknown', 'UNBALANCED_RCA', 1, True, [], {}):
                self.refused(f'{name}:', hum.evaluate_wiring, **{**GOOD, name: value})

    def test_presets(self):
        for value in ('', 'unknown', 1, True, [], {}):
            for function in FUNCTIONS.values():
                self.refused('preset:', function, value)

    def test_unknown_fields(self):
        for name in ('gain', 'description', 'ground_lifted', 'x\n\x1b[31m'):
            error = self.refused('', diagnose, **{name: 1})
            self.assertIn('is not a known field', error.message)
            self.assertTrue(error.message.isprintable())

    def test_the_error_is_a_value_error_with_a_code(self):
        error = self.refused('mains_hz:', diagnose, mains_hz=1)
        self.assertIsInstance(error, ValueError)
        self.assertEqual(hum.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_an_invalid_value_is_no_verdict(self):
        self.refused('limiter_dbfs:', diagnose, cheater_plug=True, limiter_dbfs=NAN)


def _bad_number(self, field, value):
    for function in FUNCTIONS.values():
        self.refused(f'{field}:', function, **{**GOOD, field: value})


def _bad_entry(self, value):
    self.refused('eq_gains_db[1]:', diagnose, eq_gains_db=[0, value])
    self.refused('delays_ms[0]:', diagnose, delays_ms=[value])
    self.refused('peaks[0].freq_hz:', diagnose, (value, -50))
    self.refused('peaks[0].level_dbfs:', diagnose, (60, value))


def _add_validation():
    for label, value in NOT_NUMBERS.items():
        for field in ValidationTests.NUMBERS:
            case(ValidationTests, f'{field}_is_not_{label}', _bad_number, field, value)
        case(ValidationTests, f'entries_are_not_{label}', _bad_entry, value)


# ---- JSON input ----------------------------------------------------------------------------------
def nested(levels):
    """A JSON object with this many levels in all."""
    return b'{"peaks":' + b'[' * (levels - 1) + b']' * (levels - 1) + b'}'


class JsonTests(Case):
    def test_round_trip(self):
        self.assertEqual(hum.parse_input(json.dumps(GOOD)), GOOD)

    def test_the_size_cap(self):
        text = json.dumps(GOOD).encode()
        self.assertEqual(hum.parse_input(text.ljust(256 * 1024)), GOOD)
        self.assertEqual(self.refused('input:', hum.parse_input, text.ljust(256 * 1024 + 1)).code, 'too_large')

    def test_the_size_counts_bytes(self):
        text = '{"proposed_fixes": ["' + '\u00e9' * 140_000 + '"]}'
        self.assertEqual(self.refused('input:', hum.parse_input, text).code, 'too_large')

    def test_the_depth_guard(self):
        self.assertIn('peaks', hum.parse_input(nested(32)))
        for levels in (33, 1000, 100_000):
            self.assertEqual(self.refused('input:', hum.parse_input, nested(levels)).code, 'too_large')
        self.assertEqual(self.refused('input:', hum.parse_input, b'[' * 200_000).code, 'too_large')
        self.assertEqual(self.refused('input:', hum.parse_input, b'{"a":' * 50_000).code, 'too_large')

    def test_brackets_in_texts_are_no_levels(self):
        value = {'proposed_fixes': ['[{' * 100, '"\\' + '[' * 100]}
        self.assertEqual(hum.parse_input(json.dumps(value)), value)

    def test_many_short_lists_are_not_deep(self):
        self.assertEqual(len(hum.parse_input(json.dumps({'peaks': [[]] * 1000}))['peaks']), 1000)

    def test_a_repeated_field_cannot_hide_an_unsafe_one(self):
        self.refused('input: has the same field twice', hum.parse_input, b'{"cheater_plug":true,"cheater_plug":false}')
        self.refused('input: has the same field twice', hum.parse_input, b'{"peaks":[{"freq_hz":1,"freq_hz":2}]}')

    def test_other_types(self):
        for value in (None, 1, {}, bytearray(b'{}')):
            self.refused('input:', hum.parse_input, value)


def _bad_json(self, data):
    self.refused('input:', hum.parse_input, data)
    code, out, err = self.run_main('diagnose', '--input', '-', stdin=data)
    self.assertEqual((code, out), (2, ''))
    self.assertRegex(err, r'\Aerror: input: [^\n]+\n\Z')


def _add_json():
    for name, data in {
            'empty': b'', 'text': b'"x"', 'list': b'[]', 'null': b'null', 'number': b'1', 'cut': b'{"mains_hz":',
            'trailing': b'{} {}', 'comment': b'{} // x', 'nan': b'{"mains_hz":NaN}', 'infinity': b'{"mains_hz":Infinity}',
            'minus_infinity': b'{"mains_hz":-Infinity}', 'overflow': b'{"mains_hz":1e999}', 'not_utf8': b'{"\xff":1}',
            'utf16': '{}'.encode('utf-16'), 'bom': b'\xef\xbb\xbf{}', 'digits': b'{"mains_hz":' + b'9' * 5000 + b'}',
            'unbalanced': b']' * 100, 'deep': nested(5000), 'control': b'{"a\n":1}'}.items():
        case(JsonTests, f'refuses_{name}', _bad_json, data)


# ---- presets and reports -------------------------------------------------------------------------
class PresetTests(Case):
    def test_the_presets(self):
        self.assertEqual(set(hum.PRESETS), set(WANTED))

    def test_the_list_is_a_copy(self):
        hum.list_presets()['positive_gain_fail']['eq_gains_db'].clear()
        self.assertEqual(hum.PRESETS['positive_gain_fail']['eq_gains_db'], [-4.0, 3.0])

    def test_the_failing_codes(self):
        self.assertEqual(codes(hum.diagnose_noise_spectrum('cheater_plug_ground_lift_fail'), 'FAIL'), {EARTH})
        self.assertEqual(codes(hum.diagnose_noise_spectrum('positive_gain_fail'), 'FAIL'), {'POSITIVE_EQ_GAIN'})

    def test_values_replace_those_of_the_preset(self):
        report = hum.diagnose_noise_spectrum('positive_gain_fail', eq_gains_db=[-3])
        self.assertEqual((report.verdict, report.inputs.eq_gains_db), ('PASS', (-3.0,)))


def _preset(self, name, command):
    verdict, dominant, wired = WANTED[name]
    report = FUNCTIONS[command](name)
    self.assertEqual(report.verdict, wired if command == 'wiring' else verdict)
    if command != 'wiring':
        self.assertEqual(report.dominant_signature, dominant)


def _preset_report(self, name, command):
    report = FUNCTIONS[command](name).to_dict()
    self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
    self.assertLessEqual({'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'verdict', 'preset', 'inputs',
                          'findings', 'safety_checks', 'safety_note'}, set(report))
    self.assertEqual((report['applied'], report['live_sound_changed'], report['preset']), (False, False, name))
    # The inputs of a report give the same report again.
    again = FUNCTIONS[command](**report['inputs']).to_dict()
    self.assertEqual({**again, 'preset': name}, report)


def _preset_command(self, name, command, as_json):
    wanted = FUNCTIONS[command](name).to_dict()
    code, out, err = self.run_main(command, '--preset', name, *(['--json'] if as_json else []))
    self.assertEqual((code, err), (STATUS[wanted['verdict']], ''))
    if as_json:
        self.assertEqual(json.loads(out), wanted)
    else:
        self.assertIn(f": {wanted['verdict']} ({name})", out.splitlines()[0])
        for item in wanted['findings']:
            self.assertIn(item['code'], out)
        self.assertIn(hum.SAFETY_NOTE, out)


def _add_presets():
    for name in WANTED:
        for command in FUNCTIONS:
            case(PresetTests, f'{command}_{name}', _preset, name, command)
            case(PresetTests, f'{command}_{name}_report', _preset_report, name, command)
            for as_json in (False, True):
                case(PresetTests, f"{command}_{name}_{'json' if as_json else 'text'}", _preset_command, name, command,
                     as_json)


# ---- command line --------------------------------------------------------------------------------
class CommandLineTests(Case):
    CLEAN_ARGS = ('--preset', 'clean_balanced_umc1820_star_ground')

    def bad(self, *argv, stdin=None):
        code, out, err = self.run_main(*argv, stdin=stdin)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err

    def test_all(self):
        for command in FUNCTIONS:
            code, out, err = self.run_main(command, '--all', '--json')
            value = json.loads(out)
            self.assertEqual((code, err, value['verdict'], value['ok']), (1, '', 'FAIL', False))
            self.assertEqual([item['preset'] for item in value['reports']], list(hum.PRESETS))
            code, out, _ = self.run_main(command, '--all')
            self.assertEqual(code, 1)
            self.assertIn('Summary:\n', out)

    def test_presets(self):
        self.assertEqual(json.loads(self.run_main('presets', '--json')[1]), hum.PRESETS)
        self.assertEqual(json.loads(self.run_main('presets', '--all', '--json')[1]), hum.PRESETS)
        one = json.loads(self.run_main('presets', '--preset', 'positive_gain_fail', '--json')[1])
        self.assertEqual(list(one), ['positive_gain_fail'])
        code, out, _ = self.run_main('presets')
        self.assertEqual(code, 0)
        self.assertTrue(all(name in out for name in WANTED))
        self.bad('presets', '--preset', 'unknown')

    def test_input_from_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'setup.json')
            path.write_text(json.dumps({**GOOD, 'peaks': [[60, -50]]}))
            for command, verdict in (('diagnose', 'WARN'), ('remediate', 'WARN'), ('wiring', 'PASS')):
                code, out, _ = self.run_main(command, '--input', path, '--json')
                self.assertEqual((code, json.loads(out)['verdict']), (0, verdict))
            path.write_text(json.dumps({**GOOD, 'cut_ground_pin': True}))
            self.assertEqual(self.run_main('wiring', '--input', path)[0], 1)
            self.assertIn('cannot read', self.bad('wiring', '--input', folder))
            self.assertIn('cannot read', self.bad('wiring', '--input', Path(folder, 'missing')))
        self.bad('wiring', '--input', 'a\0b')

    def test_input_from_standard_input(self):
        data = json.dumps(GOOD).encode()
        self.assertEqual(self.run_main('diagnose', '--input', '-', stdin=data)[0], 0)
        self.assertEqual(self.run_main('diagnose', '--input', '-', '--cheater-plug', stdin=data)[0], 1)
        self.bad('diagnose', '--input', '-', stdin=data.ljust(256 * 1024 + 1))

    def test_no_standard_input(self):
        with mock.patch.object(hum.sys, 'stdin', None), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hum.main(['diagnose', '--input', '-']), 2)

    def test_the_input_cannot_choose_a_preset(self):
        self.bad('diagnose', '--input', '-', stdin=b'{"preset":"positive_gain_fail"}')

    def test_options_without_a_preset(self):
        code, out, _ = self.run_main(
            'diagnose', '--mains-hz', 50, '--broadband-floor-dbfs', -98, '--peak', '50:-60', '--peak', '150:-70',
            '--interconnect', 'unbalanced_rca', '--cable-length-m', 4, '--power-topology', 'split_branch_circuits',
            '--parallel-ac-run-m', 0.5, '--eq-gain-db', -3, '--eq-gain-db', 0, '--limiter-dbfs', -2, '--sweep-dbfs', -14,
            '--identify-dbfs', -25, '--delay-ms', 3, '--delay-ms', 20, '--play-minutes', 90, '--proposed-fix', 'Use XLR',
            '--json')
        value = json.loads(out)
        self.assertEqual((code, value['dominant_signature']), (0, LOOP))
        self.assertEqual(value['inputs'], {
            'mains_hz': 50, 'broadband_floor_dbfs': -98, 'peaks': [{'freq_hz': 50, 'level_dbfs': -60},
                                                                   {'freq_hz': 150, 'level_dbfs': -70}],
            'interconnect': 'unbalanced_rca', 'cable_length_m': 4, 'power_topology': 'split_branch_circuits',
            'parallel_ac_run_m': 0.5, 'ac_ground_lift': False, 'cheater_plug': False, 'cut_ground_pin': False,
            'proposed_fixes': ['Use XLR'], 'eq_gains_db': [-3, 0], 'limiter_dbfs': -2, 'sweep_dbfs': -14,
            'identify_dbfs': -25, 'delays_ms': [3, 20], 'play_minutes': 90})

    def test_unsafe_options_exit_1(self):
        for options in (('--ac-ground-lift',), ('--cheater-plug',), ('--cut-ground-pin',), ('--eq-gain-db', '0.1'),
                        ('--limiter-dbfs', '0'), ('--limiter-dbfs', '-12.5'), ('--sweep-dbfs', '-11'),
                        ('--identify-dbfs', '-19'), ('--delay-ms', '-1'), ('--delay-ms', '20.5'), ('--play-minutes', '241'),
                        ('--proposed-fix', 'Use a cheater plug')):
            for command in FUNCTIONS:
                with self.subTest(options=options, command=command):
                    self.assertEqual(self.run_main(command, *self.CLEAN_ARGS, *options)[0], 1)

    # The last safe and the first unsafe value of each bound, as typed
    EDGES = {'--eq-gain-db': (('0.0', '-0.001', '-12'), ('0.001', '+0.001')),
             '--limiter-dbfs': (('-12.0', '-0.1'), ('-12.01', '-0.09', '0.0')),
             '--sweep-dbfs': (('-12.0',), ('-11.99',)), '--identify-dbfs': (('-20.0',), ('-19.99',)),
             '--delay-ms': (('0.0', '20.0'), ('-0.01', '20.01')), '--play-minutes': (('240', '240.0'), ('240.01', '241'))}

    def test_the_exit_status_at_each_bound(self):
        for option, edges in self.EDGES.items():
            field = {'--eq-gain-db': 'eq_gains_db', '--delay-ms': 'delays_ms'}.get(option, option[2:].replace('-', '_'))
            for status, values in enumerate(edges):
                for value in values:
                    stated = [float(value)] if field in ('eq_gains_db', 'delays_ms') else float(value)
                    data = json.dumps({**GOOD, field: stated}).encode()
                    for command in FUNCTIONS:
                        with self.subTest(option=option, value=value, command=command):
                            self.assertEqual(self.run_main(command, *self.CLEAN_ARGS, option, value)[0], status)
                            self.assertEqual(self.run_main(command, '--input', '-', stdin=data)[0], status)

    def test_json_values_that_are_no_numbers_exit_2(self):
        for field in (*ValidationTests.NUMBERS, 'eq_gains_db', 'delays_ms'):
            for value in ('true', 'false', '"1"', '"-1.0"', 'NaN', 'Infinity', '-Infinity', '1e999', '1' + '0' * 400, '{}'):
                stated = f'[{value}]' if field in ('eq_gains_db', 'delays_ms') else value
                data = json.dumps({**GOOD, field: None}).replace(f'"{field}": null', f'"{field}": {stated}').encode()
                with self.subTest(field=field, value=value[:20]):
                    self.bad('diagnose', '--input', '-', stdin=data)

    def test_invalid_options_exit_2(self):
        for options in (('--mains-hz', '55'), ('--mains-hz', 'nan'), ('--limiter-dbfs', 'inf'), ('--peak', '60'),
                        ('--peak', 'a:b'), ('--peak', 'nan:-50'), ('--eq-gain-db', 'x'), ('--play-minutes', '0'),
                        ('--interconnect', 'x'), ('--all',), ('--input', '-'), ('--unknown',), ('--chea',)):
            with self.subTest(options):
                self.bad('diagnose', *self.CLEAN_ARGS, *options)

    def test_usage_errors_exit_2(self):
        for argv in ((), ('unknown',), ('diagnose',), ('remediate',), ('wiring',), ('--json',),
                     ('diagnose', '--preset', 'unknown'), ('diagnose', '--preset')):
            with self.subTest(argv):
                self.bad(*argv)

    def test_an_error_as_json(self):
        code, out, err = self.run_main('diagnose', '--preset', 'unknown', '--json')
        value = json.loads(out)
        self.assertEqual((code, value['code'], err), (2, 'invalid_argument', f"error: {value['message']}\n"))

    def test_help(self):
        for argv in (('--help',), *((command, '--help') for command in (*FUNCTIONS, 'presets'))):
            code, out, err = self.run_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('usage:', out)

    def test_a_proposed_text_cannot_control_the_terminal(self):
        text = '\x1b[31mUse XLR\u00e9\ud800'
        data = json.dumps({'proposed_fixes': [text]}).encode()
        code, out, _ = self.run_main('remediate', '--input', '-', stdin=data)
        self.assertEqual(code, 0)
        self.assertTrue(out.isascii() and '\x1b' not in out)


class ProcessTests(Case):
    """The module as its own process."""

    # preset: exit status
    VERDICTS = {'clean_balanced_umc1820_star_ground': 0, 'rca_sub_60hz_ground_loop_warn': 0,
                'cheater_plug_ground_lift_fail': 1, 'positive_gain_fail': 1}

    def module(self, *argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.hum_ground_loop_engine', *argv], cwd=ROOT,
                              text=True, timeout=60, **{'stdin': subprocess.DEVNULL, 'stderr': subprocess.PIPE, **options})

    def without_reader(self, *argv, both=False):
        read, write = os.pipe()
        os.close(read)
        try:
            done = self.module(*argv, stdout=write, **({'stderr': write} if both else {}))
        finally:
            os.close(write)
        return done.returncode, done.stderr

    def test_the_reader_of_help_and_presets_left(self):
        for argv in (('--help',), ('diagnose', '--help'), ('presets',), ('presets', '--json')):
            self.assertEqual(self.without_reader(*argv), (0, ''))

    def test_the_reader_of_all_left(self):
        for command in FUNCTIONS:
            self.assertEqual(self.without_reader(command, '--all'), (1, ''))

    def test_the_reader_leaves_after_the_first_bytes(self):
        # More than a pipe holds, so that the write is cut in the middle.
        peaks = json.dumps({**GOOD, 'peaks': [[60, -50]] * 512}).encode()
        for extra, status in (([], 0), (['--cheater-plug'], 1)):
            with subprocess.Popen(
                    [sys.executable, '-B', '-m', 'garage_audio.hum_ground_loop_engine', 'diagnose', '--input', '-', '--json',
                     *extra], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                process.stdin.write(peaks)
                process.stdin.close()
                self.assertEqual(process.stdout.read(1), b'{')
                process.stdout.close()
                self.assertEqual((process.stderr.read(), process.wait(60)), (b'', status))

    def test_an_error_is_still_an_error(self):
        code, err = self.without_reader('diagnose', '--preset', 'unknown', '--json')
        self.assertEqual((code, err.count('\n')), (2, 1))
        self.assertTrue(err.startswith('error: preset:'))

    def test_the_reader_of_both_streams_left(self):
        for argv, code in ((('diagnose', '--preset', 'unknown', '--json'), 2), (('diagnose', '--unknown'), 2),
                           (('diagnose', '--preset', 'positive_gain_fail'), 1)):
            self.assertEqual(self.without_reader(*argv, both=True)[0], code)

    def test_deep_json_leaves_no_traceback(self):
        done = self.module('diagnose', '--input', '-', stdin=None, input='[' * 200_000, stdout=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (2, '', 'error: input: is nested deeper than 32 levels\n'))

    def test_a_closed_standard_output(self):
        for name, code in self.VERDICTS.items():
            with mock.patch.object(hum.sys, 'stdout', None):
                self.assertEqual(hum.main(['diagnose', '--preset', name]), code)

    def test_a_broken_stream_that_is_no_file(self):
        stream = io.StringIO()
        with mock.patch.object(stream, 'write', side_effect=BrokenPipeError), contextlib.redirect_stdout(stream):
            self.assertEqual(hum.main(['diagnose', '--preset', 'positive_gain_fail']), 1)


def _broken_pipe(self, command, name, as_json):
    self.assertEqual(self.without_reader(command, '--preset', name, *(['--json'] if as_json else [])),
                     (self.VERDICTS[name], ''))


def _add_broken_pipes():
    for command in FUNCTIONS:
        for name in ProcessTests.VERDICTS:
            as_json = command == 'diagnose'
            case(ProcessTests, f'broken_pipe_{command}_{name}', _broken_pipe, command, name, as_json)


# ---- documentation -------------------------------------------------------------------------------
class DocumentationTests(Case):
    """The page shows what the commands really print."""

    TEXT = (ROOT / 'docs/hum-ground-loop-engine.md').read_text(encoding='utf-8')

    def test_the_shown_outputs_are_current(self):
        shown = re.findall(r'```sh\npython3 -m garage_audio\.hum_ground_loop_engine ([^\n]*); echo "exit \$\?"\n```\n\n'
                           r'```text\n(.*?)\nexit (\d)\n```', self.TEXT, re.S)
        self.assertGreaterEqual(len(shown), 6)
        for command, output, status in shown:
            with self.subTest(command):
                code, out, err = self.run_main(*shlex.split(command))
                self.assertEqual((code, (out + err).rstrip('\n')), (int(status), output))

    def test_every_preset_and_failing_code_is_explained(self):
        for name in (*WANTED, EARTH, *hum._HAZARD_CODES.values(), *(code for code, _, _ in SafetyTests.BOUNDS.values())):
            self.assertIn(f'`{name}`', self.TEXT)


# ---- module --------------------------------------------------------------------------------------
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library_and_the_screening(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names - {'garage_audio.power_grounding_advisor'}, sys.stdlib_module_names)
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_touches_the_system_only_for_a_broken_pipe(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_no_host_values(self):
        text = self.TEXT + json.dumps(hum.list_presets())
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\.local\b|\bhw:|://', text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(hum).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 7)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertIn("    'thermal_compression_advisor.py',\n    'hum_ground_loop_engine.py',\n", text)
        self.assertEqual(text.count("'hum_ground_loop_engine.py'"), 1)


_add_harmonics()
_add_floors()
_add_wiring()
_add_remedies()
_add_safety()
_add_validation()
_add_json()
_add_presets()
_add_broken_pipes()


if __name__ == '__main__':
    unittest.main()
