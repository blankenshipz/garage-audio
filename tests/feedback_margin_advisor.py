"""The feedback margin advisor: PAG and NAG, polar patterns, room, verdicts, options, filters, presets and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here from the formulas, not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/feedback_margin_advisor.py.
"""
import ast
import contextlib
import copy
import dataclasses
import io
import itertools
import json
import math
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import feedback_margin_advisor as fm
from garage_audio import speech_clarity_advisor as sc

MODULE = ROOT / 'garage_audio/feedback_margin_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '5', '', [5], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_NAMES = (0, 1, True, '', 'unknown', 'OMNI', [], ['omni'], {}, NAN, b'omni')
BASE = {'d0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0, 'ds_m': 0.5}
ROOM = {'room_volume_m3': 120.0, 'rt60_s': 1.2, 'speaker_q': 5.0}
DC = 0.057 * math.sqrt(5.0 * 120.0 / 1.2)
A = {'omni': 1.0, 'cardioid': 0.5, 'supercardioid': 0.366, 'hypercardioid': 0.25, 'figure8': 0.0}
REE = {name: a * a + (1 - a) ** 2 / 3 for name, a in A.items()}
STATUS = {'close-cardioid-workshop-pa-pass': 'PASS', 'podium-mic-live-garage-warn': 'WARN',
          'omni-mic-behind-speaker-fail': 'FAIL', 'band-four-open-mics-warn': 'WARN',
          'karaoke-close-to-speaker-fail': 'FAIL', 'treated-rehearsal-supercardioid-pass': 'PASS'}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs',
               'judged_on', 'pag_at_zero_fsm_db', 'pag_db', 'nag_db', 'headroom_db', 'actual_fsm_db',
               'effective_polar_rejection_db', 'microphone', 'room', 'free_field', 'reverberant', 'options', 'eq',
               'findings', 'recommendations', 'warnings', 'violations', 'not_judged', 'assumptions', 'safety_note'}


def db(ratio):
    return 20 * math.log10(ratio)


def eff(distance, dc=DC):
    return (distance ** -2 + dc ** -2) ** -0.5


def audit(preset=None, **values):
    return fm.audit_feedback_margin(preset, **values)


def base(**values):
    return audit(**{**BASE, **values})


def at_margin(actual, **values):
    """A free-field omni layout with this actual margin: D1 = D2 and EAD = 1 m, so it is -20 log10(Ds)."""
    return audit(d0_m=5, d1_m=5, d2_m=5, ead_m=1, ds_m=10 ** (-actual / 20), **values)


def option(report, action):
    return next((item for item in report.options if item.action == action), None)


class Case(unittest.TestCase):
    def codes(self, report):
        return [(item.code, item.severity) for item in report.findings]

    def has(self, report, code, severity):
        self.assertIn((code, severity), self.codes(report))

    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, fm.FeedbackMarginAdvisorError)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        return caught.exception


class PolarTests(Case):
    def test_front_is_one_for_every_pattern(self):
        for name in A:
            self.assertAlmostEqual(fm.polar_response(name, 0), 1.0)

    def test_omni_is_one_everywhere(self):
        for angle in range(0, 181, 15):
            self.assertEqual(fm.polar_response('omni', angle), 1.0)

    def test_formula(self):
        for (name, a), angle in itertools.product(A.items(), range(0, 181, 5)):
            self.assertAlmostEqual(fm.polar_response(name, angle), abs(a + (1 - a) * math.cos(math.radians(angle))))

    def test_cardioid_side_is_6_db_down(self):
        self.assertAlmostEqual(fm.polar_rejection_db('cardioid', 90), 6.0206, 4)

    def test_cardioid_back_is_a_null(self):
        self.assertAlmostEqual(fm.polar_response('cardioid', 180), 0)

    def test_figure8_picks_up_the_back(self):
        self.assertAlmostEqual(fm.polar_response('figure8', 180), 1)

    def test_figure8_side_is_a_null(self):
        self.assertAlmostEqual(fm.polar_response('figure8', 90), 0)

    def test_supercardioid_rear_lobe(self):
        self.assertAlmostEqual(fm.polar_rejection_db('supercardioid', 180), -db(0.268))

    def test_hypercardioid_rear_lobe_is_6_db_down(self):
        self.assertAlmostEqual(fm.polar_rejection_db('hypercardioid', 180), db(2))

    def test_null_is_limited_to_60_db(self):
        for name in ('cardioid', 'figure8'):
            self.assertAlmostEqual(fm.polar_rejection_db(name, fm.null_angle_deg(name)), 60)

    def test_null_angles(self):
        for name, angle in (('cardioid', 180), ('supercardioid', 125.26), ('hypercardioid', 109.47), ('figure8', 90)):
            self.assertAlmostEqual(fm.null_angle_deg(name), angle, 2)

    def test_omni_has_no_null(self):
        self.assertIsNone(fm.null_angle_deg('omni'))

    def test_response_at_the_null_is_zero(self):
        for name in A:
            if name != 'omni':
                self.assertAlmostEqual(fm.polar_response(name, fm.null_angle_deg(name)), 0)

    def test_real_rejection_is_capped_at_12_db(self):
        for name in A:
            for angle in range(181):
                value = fm.effective_rejection_db(name, angle)
                self.assertTrue(0 <= value <= 12)
                self.assertLessEqual(value, fm.polar_rejection_db(name, angle) + 1e-9)

    def test_below_the_cap_the_ideal_counts(self):
        self.assertAlmostEqual(fm.effective_rejection_db('cardioid', 90), db(2))

    def test_nothing_is_minus_zero(self):
        for value in (fm.polar_rejection_db('omni', 0), fm.effective_rejection_db('omni', 0),
                      fm.effective_rejection_db('omni', 0, 1, 1)):
            self.assertEqual(math.copysign(1, value), 1)

    def test_random_energy_efficiency(self):
        for name, value in (('omni', 1), ('cardioid', 1 / 3), ('supercardioid', 0.268), ('hypercardioid', 0.25),
                            ('figure8', 1 / 3)):
            self.assertAlmostEqual(fm.random_energy_efficiency(name), value, 3)

    def test_random_energy_efficiency_is_the_mean_over_the_sphere(self):
        for name in A:
            steps = 2000
            mean = math.fsum(fm.polar_response(name, 180 * (i + .5) / steps) ** 2
                             * math.sin(math.pi * (i + .5) / steps) for i in range(steps)) * math.pi / steps / 2
            self.assertAlmostEqual(fm.random_energy_efficiency(name), mean, 5)

    def test_angle_bounds(self):
        for angle in (-0.01, 180.01, 270, -90):
            self.refused('speaker_angle_deg:', fm.polar_response, 'cardioid', angle)

    def test_bad_angles(self):
        for angle in (*NOT_NUMBERS, None):
            self.refused('speaker_angle_deg:', fm.polar_rejection_db, 'cardioid', angle)

    def test_bad_patterns(self):
        for function in (fm.null_angle_deg, fm.random_energy_efficiency):
            for name in (*NOT_NAMES, None):
                self.refused('polar_pattern:', function, name)
        self.refused('polar_pattern:', fm.polar_response, 'shotgun', 0)


class DiffuseTests(Case):
    def test_formula(self):
        for name, angle, d1 in itertools.product(A, (0, 90, 130, 180), (0.3, 2, 20)):
            p = DC ** 2 / (DC ** 2 + d1 ** 2)
            r = max(10 ** -1.2, fm.polar_response(name, angle) ** 2)
            self.assertAlmostEqual(fm.effective_rejection_db(name, angle, d1, DC),
                                   -10 * math.log10(p * r + (1 - p) * REE[name]))

    def test_direct_fraction_at_the_critical_distance(self):
        self.assertAlmostEqual(fm.direct_fraction(2, 2), 0.5)

    def test_direct_fraction_far_away(self):
        self.assertAlmostEqual(fm.direct_fraction(10, 1), 1 / 101)

    def test_close_speaker_keeps_the_rejection(self):
        self.assertAlmostEqual(fm.effective_rejection_db('cardioid', 180, 0.05, 100), 12, 3)

    def test_far_speaker_leaves_the_diffuse_rejection(self):
        for name in A:
            self.assertAlmostEqual(fm.effective_rejection_db(name, 180, 200, 0.01), -10 * math.log10(REE[name]), 3)

    def test_cardioid_shrinks_to_4_8_db(self):
        self.assertAlmostEqual(fm.effective_rejection_db('cardioid', 180, 100, 0.1), 4.77, 2)

    def test_null_rejection_falls_with_the_distance(self):
        for name in ('cardioid', 'supercardioid', 'hypercardioid', 'figure8'):
            values = [fm.effective_rejection_db(name, fm.null_angle_deg(name), d1, 1) for d1 in (.1, .5, 1, 2, 5, 20)]
            self.assertEqual(values, sorted(values, reverse=True))

    def test_attenuated_beyond_the_critical_distance(self):
        self.assertLess(fm.effective_rejection_db('cardioid', 180, 2, 1), 7)

    def test_omni_never_rejects(self):
        for d1 in (0.1, 1, 50):
            self.assertAlmostEqual(fm.effective_rejection_db('omni', 180, d1, 1), 0)

    def test_angle_hardly_matters_far_away(self):
        front, back = (fm.effective_rejection_db('cardioid', angle, 50, 1) for angle in (0, 180))
        self.assertAlmostEqual(front, back, 1)

    def test_distance_is_required_with_a_room(self):
        self.refused('d1_m:', fm.effective_rejection_db, 'cardioid', 180, None, 1)

    def test_bad_critical_distance(self):
        self.refused('dc_m:', fm.direct_fraction, 1, 0)


class RoomTests(Case):
    def test_critical_distance(self):
        self.assertAlmostEqual(fm.critical_distance_m(120, 1.2, 5), DC)

    def test_critical_distance_by_hand(self):
        self.assertAlmostEqual(fm.critical_distance_m(100, 1, 4), 0.057 * 20)

    def test_default_q_is_2(self):
        self.assertEqual(fm.critical_distance_m(100, 1), fm.critical_distance_m(100, 1, 2))

    def test_same_as_the_speech_advisor(self):
        for volume, rt60, q in itertools.product((40, 150, 900), (.3, 1, 4), (1, 2, 12)):
            self.assertEqual(fm.critical_distance_m(volume, rt60, q), sc.critical_distance(volume, rt60, q))

    def test_constants_of_the_speech_advisor(self):
        self.assertEqual((fm.CRITICAL_DISTANCE_FACTOR, fm.SPEAKER_PRESETS, fm.DEFAULT_SPEAKER),
                         (sc.CRITICAL_DISTANCE_FACTOR, sc.SPEAKER_PRESETS, sc.DEFAULT_SPEAKER))
        for ours, theirs in (('room_volume_m3', 'volume_m3'), ('rt60_s', 'rt60_s'), ('speaker_q', 'q')):
            self.assertEqual(fm.LIMITS[ours], sc.LIMITS[theirs])

    def test_half_rt60_is_root_2(self):
        self.assertAlmostEqual(fm.critical_distance_m(100, .5) / fm.critical_distance_m(100, 1), math.sqrt(2))

    def test_volume(self):
        self.assertAlmostEqual(fm.room_volume_m3(6, 5, 3), 90)

    def test_volume_out_of_bounds(self):
        self.refused('room_volume_m3:', fm.room_volume_m3, 200, 200, 200)
        self.refused('room_volume_m3:', fm.room_volume_m3, .5, .5, .5)

    def test_effective_distance(self):
        self.assertAlmostEqual(fm.effective_distance_m(3, 4), 2.4)

    def test_effective_distance_at_dc(self):
        self.assertAlmostEqual(fm.effective_distance_m(2, 2), math.sqrt(2))

    def test_effective_distance_without_a_room(self):
        self.assertEqual(fm.effective_distance_m(7), 7)

    def test_plateau_at_dc(self):
        self.assertAlmostEqual(fm.effective_distance_m(200, 1), 1, 4)

    def test_close_distances_hardly_change(self):
        self.assertAlmostEqual(fm.effective_distance_m(0.05, 2), 0.05, 4)

    def test_never_above_either(self):
        for d, dc in itertools.product((.01, .5, 3, 100), (.1, 1, 10)):
            self.assertLess(fm.effective_distance_m(d, dc), min(d, dc))

    def test_all_ways_to_state_a_room_agree(self):
        volume = base(room_volume_m3=90, rt60_s=1, speaker_q=2)
        sizes = base(room_l_m=6, room_w_m=5, room_h_m=3, rt60_s=1, speaker='bookshelf_wide')
        stated = base(dc_m=0.057 * math.sqrt(180))
        for other in (sizes, stated):
            self.assertAlmostEqual(volume.judged.actual_fsm_db, other.judged.actual_fsm_db)

    def test_default_speaker(self):
        report = base(room_volume_m3=90, rt60_s=1)
        self.assertEqual(report.room.speaker_q, 2)
        self.assertIn('speaker_q:', ' '.join(report.not_judged))

    def test_speaker_types(self):
        for name, q in sc.SPEAKER_PRESETS.items():
            self.assertEqual(base(room_volume_m3=90, rt60_s=1, speaker=name).room.speaker_q, q)

    def test_no_room(self):
        report = base()
        self.assertEqual((report.room, report.reverberant), (None, None))
        self.assertIn('room:', ' '.join(report.not_judged))

    def test_stated_dc_has_no_volume(self):
        room = base(dc_m=1.5).room
        self.assertEqual((room.critical_distance_m, room.volume_m3, room.rt60_s, room.speaker_q),
                         (1.5, None, None, None))

    def test_reverberant_limited(self):
        self.assertTrue(base(dc_m=3.9).room.reverberant_limited)
        self.assertFalse(base(dc_m=4).room.reverberant_limited)

    def test_dc_conflicts(self):
        for name, value in {**ROOM, 'room_l_m': 5, 'speaker': 'horn_pa'}.items():
            self.refused(f'{name}:', base, dc_m=1, **{name: value}, code='conflict')

    def test_volume_and_sizes_conflict(self):
        self.refused('room_w_m:', base, **ROOM, room_w_m=3, code='conflict')

    def test_q_and_type_conflict(self):
        self.refused('speaker:', base, **ROOM, speaker='horn_pa', code='conflict')

    def test_missing_size(self):
        self.refused('room_h_m:', base, room_l_m=5, room_w_m=5, rt60_s=1, code='missing_field')

    def test_missing_rt60(self):
        self.refused('rt60_s:', base, room_volume_m3=90, code='missing_field')

    def test_missing_volume(self):
        for values in ({'rt60_s': 1}, {'speaker_q': 2}, {'speaker': 'horn_pa'}):
            self.refused('room_volume_m3:', base, **values, code='missing_field')

    def test_sizes_with_a_volume_out_of_bounds(self):
        self.refused('room_volume_m3:', base, room_l_m=200, room_w_m=200, room_h_m=200, rt60_s=1)


class GainMathTests(Case):
    def test_pag_by_hand(self):
        # 8 * 4 / (0.5 * 5) = 12.8
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 5, .5, fsm_db=0), db(12.8))

    def test_default_fsm_is_6(self):
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 5, .5), db(12.8) - 6)

    def test_unit_distances(self):
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(1, 1, 1, 1), -6)

    def test_half_ds_is_6_db(self):
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 5, .25) - fm.potential_acoustic_gain_db(8, 4, 5, .5),
                               db(2))

    def test_twice_d1_is_6_db(self):
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 8, 5, .5) - fm.potential_acoustic_gain_db(8, 4, 5, .5),
                               db(2))

    def test_twice_d2_costs_6_db(self):
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 10, .5)
                               - fm.potential_acoustic_gain_db(8, 4, 5, .5), -db(2))

    def test_nom(self):
        for nom, loss in ((1, 0), (2, 3.0103), (4, 6.0206), (10, 10)):
            self.assertAlmostEqual(fm.nom_loss_db(nom), loss, 4)
            self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 5, .5, nom=nom), db(12.8) - 6 - loss, 4)

    def test_rejection_adds(self):
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 5, .5, rejection_db=9), db(12.8) + 3)

    def test_pag_with_a_room(self):
        wanted = db(eff(8) * eff(4) / eff(.5) / eff(5)) - 6
        self.assertAlmostEqual(fm.potential_acoustic_gain_db(8, 4, 5, .5, dc_m=DC), wanted)

    def test_room_lowers_pag(self):
        self.assertLess(fm.potential_acoustic_gain_db(8, 4, 5, .5, dc_m=1), fm.potential_acoustic_gain_db(8, 4, 5, .5))

    def test_far_d1_brings_nothing_in_a_live_room(self):
        far = [fm.potential_acoustic_gain_db(8, d1, 5, .5, dc_m=.5) for d1 in (10, 20)]
        self.assertLess(far[1] - far[0], 0.02)

    def test_nag(self):
        self.assertAlmostEqual(fm.needed_acoustic_gain_db(12, 1.2), 20)

    def test_nag_default_ead(self):
        self.assertAlmostEqual(fm.needed_acoustic_gain_db(6), db(5))

    def test_nag_is_zero_at_the_ead(self):
        for dc in (None, 1):
            self.assertAlmostEqual(fm.needed_acoustic_gain_db(1.2, 1.2, dc), 0)

    def test_nag_is_negative_inside_the_ead(self):
        self.assertAlmostEqual(fm.needed_acoustic_gain_db(.6, 1.2), -db(2))

    def test_nag_with_a_room(self):
        self.assertAlmostEqual(fm.needed_acoustic_gain_db(8, 1.2, DC), db(eff(8) / eff(1.2)))

    def test_bad_distances(self):
        for index, name in enumerate(('d0_m', 'd1_m', 'd2_m', 'ds_m')):
            for value in (*NOT_NUMBERS, None, 0, -1):
                args = [8, 4, 5, .5]
                args[index] = value
                self.refused(f'{name}:', fm.potential_acoustic_gain_db, *args)

    def test_bad_nom(self):
        for value in (0, -1, 1.0, 2.5, True, False, '2', None, NAN, INF, [1], 129, 10 ** 400):
            self.refused('nom:', fm.nom_loss_db, value)

    def test_bad_rejection(self):
        self.refused('rejection_db:', fm.potential_acoustic_gain_db, 8, 4, 5, .5, rejection_db=-1)

    def test_bad_ead(self):
        self.refused('ead_m:', fm.needed_acoustic_gain_db, 8, 0)

    def test_bad_effective_distance(self):
        self.refused('distance_m:', fm.effective_distance_m, 0, 1)
        self.refused('dc_m:', fm.effective_distance_m, 1, NAN)


class BudgetTests(Case):
    def test_free_field(self):
        budget = base(nom=2, polar_pattern='cardioid', speaker_angle_deg=90, fsm_db=5).free_field
        zero = db(12.8) - 10 * math.log10(2) + db(2)
        self.assertAlmostEqual(budget.pag_at_zero_fsm_db, zero)
        self.assertAlmostEqual(budget.pag_db, zero - 5)
        self.assertAlmostEqual(budget.nag_db, db(8 / 1.2))
        self.assertAlmostEqual(budget.headroom_db, zero - 5 - db(8 / 1.2))
        self.assertAlmostEqual(budget.actual_fsm_db, zero - db(8 / 1.2))

    def test_reverberant(self):
        budget = base(**ROOM, nom=3, polar_pattern='supercardioid', speaker_angle_deg=125).reverberant
        p = DC ** 2 / (DC ** 2 + 16)
        rejection = -10 * math.log10(p * 10 ** -1.2 + (1 - p) * REE['supercardioid'])
        loss = 10 * math.log10((4 + DC ** -2) / (4 + REE['supercardioid'] * DC ** -2))
        zero = db(eff(8) * eff(4) / eff(.5) / eff(5)) - 10 * math.log10(3) + rejection - loss
        self.assertAlmostEqual(budget.effective_polar_rejection_db, rejection)
        self.assertAlmostEqual(budget.pag_at_zero_fsm_db, zero)
        self.assertAlmostEqual(budget.actual_fsm_db, zero - db(eff(8) / eff(1.2)))

    def test_effective_distances(self):
        budget = base(**ROOM).reverberant
        self.assertEqual([round(value, 9) for value in (budget.d0_eff_m, budget.d1_eff_m, budget.d2_eff_m,
                                                        budget.ds_eff_m, budget.ead_eff_m)],
                         [round(eff(value), 9) for value in (8, 4, 5, .5, 1.2)])

    def test_free_field_keeps_the_distances(self):
        budget = base(**ROOM).free_field
        self.assertEqual((budget.d0_eff_m, budget.d1_eff_m, budget.d2_eff_m, budget.ds_eff_m), (8, 4, 5, .5))

    def test_headroom_is_actual_minus_wanted(self):
        for fsm, more in itertools.product((0, 3, 6, 12), ({}, ROOM)):
            judged = base(fsm_db=fsm, **more).judged
            self.assertAlmostEqual(judged.headroom_db, judged.actual_fsm_db - fsm)

    def test_wanted_fsm_does_not_change_the_actual(self):
        self.assertAlmostEqual(base(fsm_db=1).judged.actual_fsm_db, base(fsm_db=15).judged.actual_fsm_db)

    def test_d0_cancels(self):
        self.assertAlmostEqual(base(d0_m=3).judged.actual_fsm_db, base(d0_m=9).judged.actual_fsm_db)

    def test_judged_on_the_free_field_without_a_room(self):
        report = base()
        self.assertIs(report.judged, report.free_field)
        self.assertEqual(report.to_dict()['judged_on'], 'free_field')

    def test_judged_on_the_room(self):
        report = base(**ROOM)
        self.assertIs(report.judged, report.reverberant)
        self.assertEqual(report.to_dict()['judged_on'], 'reverberant')

    def test_a_live_room_can_turn_pass_into_fail(self):
        values = {'d0_m': 7, 'd1_m': 6, 'd2_m': 2, 'ds_m': .6, 'polar_pattern': 'cardioid', 'speaker_angle_deg': 180}
        self.assertEqual(audit(**values).status, 'PASS')
        report = audit(**values, nom=3, dc_m=.6)
        self.assertEqual((report.free_field.verdict, report.status), ('PASS', 'FAIL'))
        self.has(report, 'ROOM_LOWERS_MARGIN', 'PASS')

    def test_a_room_can_raise_the_margin(self):
        report = base(d1_m=.5, d2_m=8, dc_m=1)
        self.assertGreater(report.judged.actual_fsm_db, report.free_field.actual_fsm_db)
        self.has(report, 'ROOM_RAISES_MARGIN', 'PASS')

    def test_a_large_dc_is_the_free_field(self):
        report = base(dc_m=1000, polar_pattern='cardioid', speaker_angle_deg=150)
        self.assertAlmostEqual(report.reverberant.actual_fsm_db, report.free_field.actual_fsm_db, 2)

    def test_top_level_values_are_the_judged_ones(self):
        for more in ({}, ROOM):
            report = base(**more)
            data = report.to_dict()
            for name in ('pag_at_zero_fsm_db', 'pag_db', 'nag_db', 'headroom_db', 'actual_fsm_db'):
                self.assertAlmostEqual(data[name], getattr(report.judged, name), 5)


class VerdictTests(Case):
    def test_default(self):
        for actual, verdict in ((20, 'PASS'), (6.0, 'PASS'), (5.99, 'WARN'), (3.0, 'WARN'), (2.99, 'FAIL'),
                                (0, 'FAIL'), (-20, 'FAIL')):
            self.assertEqual(fm.judge_margin(actual), verdict)

    def test_larger_wanted_margin(self):
        for actual, verdict in ((10, 'PASS'), (9.99, 'WARN'), (3, 'WARN'), (2.9, 'FAIL')):
            self.assertEqual(fm.judge_margin(actual, 10), verdict)

    def test_small_wanted_margin_still_fails_below_3(self):
        for wanted in (0, 1, 2.5, 3):
            self.assertEqual([fm.judge_margin(actual, wanted) for actual in (2.99, 3.0)], ['FAIL', 'PASS'])

    def test_rounding_noise_does_not_matter(self):
        self.assertEqual(fm.judge_margin(6 - 1e-12), 'PASS')
        self.assertEqual(fm.judge_margin(3 - 1e-12), 'WARN')

    def test_never_gets_worse_with_more_margin(self):
        order = ('FAIL', 'WARN', 'PASS')
        for wanted in (0, 2, 3, 4, 6, 20):
            ranks = [order.index(fm.judge_margin(actual / 4, wanted)) for actual in range(-20, 100)]
            self.assertEqual(ranks, sorted(ranks))

    def test_report_at_the_limits(self):
        for actual, verdict in ((6, 'PASS'), (5.9, 'WARN'), (3, 'WARN'), (2.9, 'FAIL')):
            report = at_margin(actual)
            self.assertAlmostEqual(report.judged.actual_fsm_db, actual)
            self.assertEqual(report.status, verdict)

    def test_codes(self):
        for actual, code in ((8, 'FEEDBACK_MARGIN_OK'), (4, 'RINGING_RISK'), (1, 'FEEDBACK_IMMINENT')):
            report = at_margin(actual)
            self.has(report, code, report.status)

    def test_ok(self):
        self.assertEqual([at_margin(actual).ok for actual in (8, 4, 1)], [True, True, False])

    def test_status_is_the_worst_finding(self):
        for actual, dc in itertools.product((-5, 1, 4, 8), (None, .5, 3)):
            report = at_margin(actual, dc_m=dc)
            self.assertEqual(report.status, max((item.severity for item in report.findings),
                                                key=('PASS', 'WARN', 'FAIL').index))

    def test_bad_values(self):
        for value in (*NOT_NUMBERS, None):
            self.refused('actual_fsm_db:', fm.judge_margin, value)
            self.refused('fsm_db:', fm.judge_margin, 5, value)

    def test_no_reinforcement_needed(self):
        for d0 in (.8, 1.2):
            report = base(d0_m=d0)
            self.has(report, 'NO_REINFORCEMENT_NEEDED', 'PASS')
            self.assertLessEqual(report.judged.nag_db, 0)

    def test_no_reinforcement_needed_in_a_room(self):
        self.has(base(d0_m=1, dc_m=.5), 'NO_REINFORCEMENT_NEEDED', 'PASS')

    def test_reinforcement_needed(self):
        self.has(base(), 'REINFORCEMENT_NEEDED', 'PASS')

    def test_the_missing_margin_is_stated(self):
        self.assertIn('Find 2.0 dB', at_margin(4).recommendations()[0])
        self.assertIn('5.0 dB below', at_margin(1).recommendations()[0])


class OptionTests(Case):
    def test_half_ds(self):
        found = option(base(), 'move_mic_closer')
        self.assertAlmostEqual(found.gain_db, db(2))
        self.assertEqual((found.parameter, found.current, found.proposed), ('ds_m', .5, .25))

    def test_target_ds(self):
        # -20 log10(ds) = 6 needs 0.501 m
        self.assertAlmostEqual(option(at_margin(4), 'move_mic_closer').value_for_target, 0.501)

    def test_no_target_with_enough_margin(self):
        for item in at_margin(10).options:
            self.assertIsNone(item.value_for_target)

    def test_unreachable_ds(self):
        found = option(at_margin(-20, fsm_db=20), 'move_mic_closer')
        self.assertAlmostEqual(found.value_for_target, 0.1)
        found = option(audit(d0_m=5, d1_m=.1, d2_m=5, ds_m=.1), 'move_mic_closer')
        self.assertIsNone(found.value_for_target)
        self.assertIn('No practical distance', found.message)

    def test_no_closer_than_2_5_cm(self):
        self.assertIsNone(option(base(ds_m=.04), 'move_mic_closer'))
        self.assertIsNotNone(option(base(ds_m=.05), 'move_mic_closer'))

    def test_half_ds_in_a_room_brings_less(self):
        found = option(base(ds_m=1, dc_m=1), 'move_mic_closer')
        self.assertAlmostEqual(found.gain_db, db(eff(1, 1) / eff(.5, 1)))
        self.assertLess(found.gain_db, 6)

    def test_every_target_reaches_the_margin(self):
        reached = 0
        for preset, fsm in itertools.product(STATUS, (6, 10, 15)):
            report = audit(preset, fsm_db=fsm)
            for item in report.options:
                if item.value_for_target is not None:
                    reached += 1
                    again = audit(preset, fsm_db=fsm, **{item.parameter: item.value_for_target})
                    self.assertEqual(again.status, 'PASS', (preset, fsm, item))
        self.assertGreater(reached, 10)

    def test_every_gain_is_true(self):
        for preset in STATUS:
            report = audit(preset)
            for item in report.options:
                change = {item.parameter: item.proposed}
                if item.action == 'use_directional_mic':
                    change['polar_pattern'] = 'cardioid'
                again = audit(preset, **change)
                self.assertAlmostEqual(again.judged.actual_fsm_db, item.resulting_fsm_db, 6, (preset, item))
                self.assertAlmostEqual(item.resulting_fsm_db - report.judged.actual_fsm_db, item.gain_db)

    def test_mute(self):
        for nom in (2, 4, 8):
            found = option(base(nom=nom), 'mute_unused_mics')
            self.assertAlmostEqual(found.gain_db, 10 * math.log10(nom))
            self.assertEqual((found.current, found.proposed), (nom, 1))

    def test_nothing_to_mute(self):
        self.assertIsNone(option(base(), 'mute_unused_mics'))

    def test_nom_target(self):
        # 8 mics cost 9 dB; 1.5 dB short leaves 5.66 mics
        self.assertEqual(option(at_margin(4.5 + 10 * math.log10(8), nom=8), 'mute_unused_mics').value_for_target, 5)

    def test_muting_is_not_enough(self):
        self.assertIsNone(option(at_margin(0, nom=2), 'mute_unused_mics').value_for_target)

    def test_null(self):
        for name, null in (('cardioid', 180), ('supercardioid', 125.26), ('hypercardioid', 109.47), ('figure8', 90)):
            found = option(base(polar_pattern=name, speaker_angle_deg=0), 'aim_mic_null')
            self.assertAlmostEqual(found.proposed, null, 2)
            self.assertAlmostEqual(found.gain_db, 12)

    def test_supercardioid_with_the_speaker_behind(self):
        found = option(base(polar_pattern='supercardioid', speaker_angle_deg=180), 'aim_mic_null')
        self.assertAlmostEqual(found.gain_db, 12 + db(.268))

    def test_already_in_the_null(self):
        self.assertIsNone(option(base(polar_pattern='cardioid', speaker_angle_deg=175), 'aim_mic_null'))

    def test_null_brings_little_in_a_live_room(self):
        free = option(base(polar_pattern='cardioid', speaker_angle_deg=60), 'aim_mic_null')
        live = option(base(polar_pattern='cardioid', speaker_angle_deg=60, dc_m=1), 'aim_mic_null')
        self.assertLess(live.gain_db, free.gain_db / 5)

    def test_omni_gets_a_cardioid(self):
        report = base()
        self.assertIsNone(option(report, 'aim_mic_null'))
        self.assertAlmostEqual(option(report, 'use_directional_mic').gain_db, 12)

    def test_twice_d1(self):
        found = option(base(), 'move_speaker_away')
        self.assertAlmostEqual(found.gain_db, db(2))
        self.assertIsNone(found.max_gain_db)

    def test_d1_target(self):
        found = option(audit(d0_m=5, d1_m=1, d2_m=4, ds_m=.3), 'move_speaker_away')
        self.assertAlmostEqual(found.value_for_target, 2.0)     # 10^(6/20) * 4 * 0.3 / 1.2 = 1.995

    def test_d1_is_capped_by_dc(self):
        found = option(base(d1_m=1, dc_m=1), 'move_speaker_away')
        self.assertAlmostEqual(found.max_gain_db, 10 * math.log10(2))
        self.assertAlmostEqual(found.gain_db, 10 * math.log10(2 / 1.25))
        self.assertIn('critical distance of 1.00 m caps', found.message)

    def test_the_cap_is_the_limit_of_large_distances(self):
        values = {'polar_pattern': 'cardioid', 'speaker_angle_deg': 100, 'dc_m': 1.5}
        found = option(base(d1_m=1, **values), 'move_speaker_away')
        far = base(d1_m=200, **values).judged.actual_fsm_db - base(d1_m=1, **values).judged.actual_fsm_db
        self.assertAlmostEqual(found.max_gain_db, far, 2)
        self.assertLess(found.gain_db, found.max_gain_db)

    def test_unreachable_d1(self):
        found = option(audit(d0_m=5, d1_m=1, d2_m=5, ds_m=1, dc_m=1), 'move_speaker_away')
        self.assertIsNone(found.value_for_target)

    def test_d1_stays_practical(self):
        self.assertIsNone(option(base(d1_m=16), 'move_speaker_away'))

    def test_useless_distance_is_not_an_option(self):
        report = base(d1_m=10, dc_m=.5)
        self.assertIsNone(option(report, 'move_speaker_away'))
        self.assertIn('brings at most 0.0 dB more', report.findings[2].message)

    def test_less_reverberation(self):
        values = {'d0_m': 7, 'd1_m': 5, 'd2_m': 2, 'ds_m': .5, 'room_volume_m3': 150, 'rt60_s': 2}
        found = option(audit(**values), 'reduce_rt60')
        self.assertEqual((found.parameter, found.current, found.proposed), ('rt60_s', 2, 1))
        self.assertGreater(found.gain_db, 1)

    def test_less_reverberation_with_a_stated_dc(self):
        found = option(audit(d0_m=7, d1_m=5, d2_m=2, ds_m=.5, dc_m=.7), 'reduce_rt60')
        self.assertEqual(found.parameter, 'dc_m')
        self.assertAlmostEqual(found.proposed, .7 * math.sqrt(2))

    def test_rt60_only_beyond_dc(self):
        self.assertIsNone(option(base(dc_m=5), 'reduce_rt60'))
        self.assertIsNone(option(base(), 'reduce_rt60'))

    def test_rt60_stays_practical(self):
        self.assertIsNone(option(audit(d0_m=7, d1_m=5, d2_m=2, ds_m=.5, room_volume_m3=50, rt60_s=.3), 'reduce_rt60'))

    def test_largest_gain_first(self):
        for preset in STATUS:
            gains = [round(item.gain_db, 5) for item in audit(preset).options]
            self.assertEqual(gains, sorted(gains, reverse=True))

    def test_every_option_helps(self):
        for d1, d2, dc in itertools.product((.3, 2, 12), (1, 6), (None, .5, 2)):
            for item in base(d1_m=d1, d2_m=d2, dc_m=dc, nom=2).options:
                self.assertGreaterEqual(item.gain_db, .05)

    def test_recommendations(self):
        self.assertEqual(at_margin(8).recommendations(), ())
        report = at_margin(1)
        self.assertEqual(len(report.recommendations()), 1 + len(report.options))
        self.assertIn('muted', report.recommendations()[0])


class FilterTests(Case):
    NOTCH = {'freq_hz': 2500.0, 'q': 12.0, 'gain_db': -4.0}

    def built(self, *notches, **values):
        return fm.camilladsp_filters(notches, **values)

    def unsafe(self, filters, start='filters'):
        return self.refused(start, fm.assert_cut_only, filters, code='unsafe_filter')

    def changed(self, name, **parameters):
        filters = self.built(self.NOTCH)
        filters[name]['parameters'].update(parameters)
        return filters

    def test_default(self):
        self.assertEqual(self.built(), {
            'feedback_hpf': {'type': 'BiquadCombo',
                             'parameters': {'type': 'ButterworthHighpass', 'freq': 100.0, 'order': 4}},
            'feedback_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -6.0, 'soft_clip': False}}})

    def test_notch(self):
        self.assertEqual(self.built(self.NOTCH)['feedback_notch_1'], {
            'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 2500.0, 'q': 12.0, 'gain': -4.0}})

    def test_notch_defaults(self):
        values = self.built({'freq_hz': 800})['feedback_notch_1']['parameters']
        self.assertEqual((values['q'], values['gain']), (14, -6))

    def test_notch_object(self):
        self.assertEqual(self.built(fm.Notch(2500.0, 12.0, -4.0)), self.built(self.NOTCH))

    def test_the_limiter_is_last(self):
        self.assertEqual(list(self.built(self.NOTCH)), ['feedback_hpf', 'feedback_notch_1', 'feedback_limiter'])

    def test_linkwitz_riley(self):
        values = self.built(hpf_type='linkwitz_riley', hpf_order=2, hpf_hz=80)['feedback_hpf']['parameters']
        self.assertEqual(values, {'type': 'LinkwitzRileyHighpass', 'freq': 80.0, 'order': 2})

    def test_highpass_bounds(self):
        for value in (80, 120):
            self.built(hpf_hz=value)
        for value in (79.9, 120.1, *NOT_NUMBERS):
            self.refused('hpf_hz:', self.built, hpf_hz=value)

    def test_highpass_order(self):
        for value in (1, 3, 6, 8, 4.0, True, '4', None, [4]):
            self.refused('hpf_order:', self.built, hpf_order=value)

    def test_highpass_type(self):
        for value in (*NOT_NAMES, None, 'bessel'):
            self.refused('hpf_type:', self.built, hpf_type=value)

    def test_limiter_bounds(self):
        for value in (-12, -0.1):
            self.built(limiter_dbfs=value)
        for value in (-12.1, -0.09, 0, 3, *NOT_NUMBERS):
            self.refused('limiter_dbfs:', self.built, limiter_dbfs=value)

    def test_boost_is_refused(self):
        for value in (.001, 3, *NOT_NUMBERS, None):
            self.refused('notches[0]: gain_db', self.built, {**self.NOTCH, 'gain_db': value}, code='unsafe_filter')

    def test_zero_gain_is_no_boost(self):
        self.assertEqual(self.built({**self.NOTCH, 'gain_db': 0})['feedback_notch_1']['parameters']['gain'], 0)

    def test_notch_q(self):
        for value in (10, 16):
            self.built({**self.NOTCH, 'q': value})
        for value in (9.9, 16.1, 0, -10, *NOT_NUMBERS):
            self.refused('notches[0]: q', self.built, {**self.NOTCH, 'q': value})

    def test_notch_frequency(self):
        for value in (99, 12001, 0, -100, *NOT_NUMBERS, None):
            self.refused('notches[0]: freq_hz', self.built, {**self.NOTCH, 'freq_hz': value})

    def test_the_bad_notch_is_named(self):
        self.refused('notches[1]:', self.built, self.NOTCH, {'freq_hz': 1})

    def test_five_notches_are_the_most(self):
        notches = [{'freq_hz': 500 * number} for number in range(1, 7)]
        self.assertEqual(len(self.built(*notches[:5])), 7)
        self.refused('notches:', self.built, *notches, code='unsafe_filter')

    def test_stacked_notches(self):
        self.refused('notches:', self.built, self.NOTCH, self.NOTCH)

    def test_notch_without_a_frequency(self):
        self.refused('notches[0]:', self.built, {'q': 12}, code='missing_field')

    def test_notch_with_unknown_fields(self):
        self.refused('notches[0]:', self.built, {**self.NOTCH, 'boost': 3}, code='unknown_field')

    def test_notches_of_a_wrong_type(self):
        for value in ('2500', 2500, {'freq_hz': 2500}, None):
            self.refused('notches:', fm.camilladsp_filters, value)
        for value in (2500, '2500', None, [2500]):
            self.refused('notches[0]:', self.built, value)

    def test_assert_returns_the_filters(self):
        filters = self.built(self.NOTCH)
        self.assertIs(fm.assert_cut_only(filters), filters)

    def test_assert_does_not_change_them(self):
        filters = self.built(self.NOTCH)
        before = copy.deepcopy(filters)
        fm.assert_cut_only(filters)
        self.assertEqual(filters, before)

    def test_assert_refuses_a_boost(self):
        for value in (.1, 6, NAN, INF, True, '-3', None):
            self.unsafe(self.changed('feedback_notch_1', gain=value), 'filters[feedback_notch_1]: gain_db')

    def test_assert_refuses_a_wide_notch(self):
        self.unsafe(self.changed('feedback_notch_1', q=2))

    def test_assert_refuses_a_bad_frequency(self):
        self.unsafe(self.changed('feedback_notch_1', freq=20))

    def test_assert_refuses_other_biquads(self):
        for kind in ('Highshelf', 'Lowshelf', 'Notch', None, []):
            self.unsafe(self.changed('feedback_notch_1', type=kind))

    def test_assert_refuses_a_bad_highpass(self):
        for change in ({'freq': 60}, {'freq': 200}, {'freq': NAN}, {'order': 3}, {'order': True}, {'order': 4.0},
                       {'type': 'ButterworthLowpass'}, {'type': []}, {'gain': 3}):
            self.unsafe(self.changed('feedback_hpf', **change), 'filters[feedback_hpf]')

    def test_assert_refuses_a_bad_limiter(self):
        for change in ({'clip_limit': 0}, {'clip_limit': -13}, {'clip_limit': NAN}, {'clip_limit': '-1'},
                       {'soft_clip': 1}, {'gain': 1}):
            self.unsafe(self.changed('feedback_limiter', **change), 'filters[feedback_limiter]')

    def test_assert_needs_the_limiter(self):
        filters = self.built()
        del filters['feedback_limiter']
        self.unsafe(filters)
        self.unsafe({})

    def test_assert_allows_one_limiter_and_highpass(self):
        filters = self.built()
        for name in filters:
            self.unsafe({**filters, 'more': filters[name]})

    def test_assert_counts_notches(self):
        filters = self.built(*({'freq_hz': 500 * number} for number in range(1, 6)))
        more = copy.deepcopy(filters['feedback_notch_1'])
        more['parameters']['freq'] = 3100
        self.unsafe({**filters, 'more': more})

    def test_assert_refuses_other_filters(self):
        for entry in ({'type': 'Gain', 'parameters': {'gain': -3}}, {'type': []}, {}, None, 'Limiter', [],
                      {'type': 'Biquad'}, {'type': 'Biquad', 'parameters': None}):
            self.unsafe({**self.built(), 'x': entry}, 'filters[x]')

    def test_assert_refuses_other_types(self):
        for value in (None, [], 'x', 1):
            self.unsafe(value)

    def test_report_has_the_filters(self):
        report = base(notches=[self.NOTCH], hpf_hz=90, limiter_dbfs=-3)
        self.assertEqual(report.to_dict()['eq']['camilladsp_filters'],
                         self.built(self.NOTCH, hpf_hz=90, limiter_dbfs=-3))

    def test_no_notch_is_made_up(self):
        for preset in STATUS:
            self.assertEqual(set(audit(preset).to_dict()['eq']['camilladsp_filters']),
                             {'feedback_hpf', 'feedback_limiter'})

    def test_filters_do_not_change_the_margin(self):
        self.assertEqual(base(notches=[self.NOTCH]).judged, base().judged)

    def test_notch_warning(self):
        text = ' '.join(base().to_dict()['eq']['warnings'])
        self.assertIn('cannot replace geometry', text)
        self.assertIn('destroy the tone', text)

    def test_many_notches_warn_more(self):
        notches = [{'freq_hz': 500 * number} for number in range(1, 5)]
        self.assertNotIn('are many', base(notches=notches[:3]).to_dict()['eq']['warnings'][0])
        self.assertIn('4 notches are many', base(notches=notches).to_dict()['eq']['warnings'][0])


class ValidationTests(Case):
    """More tests are added by _add_validation_tests."""

    def test_unknown_argument(self):
        self.refused('d3_m:', base, d3_m=1, code='unknown_field')

    def test_nothing_given(self):
        self.refused('d0_m:', audit, code='missing_field')

    def test_none_is_not_given(self):
        self.assertEqual(base(ead_m=None, nom=None, dc_m=None), base())

    def test_setup_refuses_none_for_a_default(self):
        for name in ('ead_m', 'fsm_db', 'limiter_dbfs', 'hpf_hz'):
            self.refused(f'{name}:', fm.FeedbackSetup, **BASE, **{name: None})

    def test_bad_nom(self):
        for value in (0, -1, 1.0, 1.5, True, False, '1', NAN, INF, [1], 129):
            self.refused('nom:', base, nom=value)

    def test_bad_names(self):
        for name in ('polar_pattern', 'hpf_type'):
            for value in NOT_NAMES:
                self.refused(f'{name}:', base, **{name: value})

    def test_bad_speaker(self):
        for value in NOT_NAMES:
            self.refused('speaker:', base, room_volume_m3=90, rt60_s=1, speaker=value)

    def test_bad_preset(self):
        for value in NOT_NAMES:
            self.refused('preset:', audit, value)

    def test_integers_become_floats(self):
        self.assertIs(type(base(d0_m=8).setup.d0_m), float)

    def test_error_payload(self):
        error = self.refused('nom:', base, nom=0)
        self.assertEqual(fm.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_missing_angle_counts_as_the_front(self):
        report = base(polar_pattern='cardioid')
        self.assertEqual(report.microphone.free_field_rejection_db, 0)
        self.assertIn('speaker_angle_deg:', ' '.join(report.not_judged))

    def test_omni_needs_no_angle(self):
        self.assertNotIn('speaker_angle_deg:', ' '.join(base().not_judged))

    def test_default_pattern_is_omni(self):
        self.assertEqual(base().setup.polar_pattern, 'omni')

    def test_impossible_geometry_is_pointed_out(self):
        self.assertIn('geometry: d0_m', ' '.join(base(d0_m=50).not_judged))
        self.assertNotIn('geometry:', ' '.join(base().not_judged))

    def test_extremes_can_be_judged(self):
        low, high = fm.LIMITS['d0_m'][:2]
        for d0, d1, d2, dc in itertools.product((low, high), (low, high), (low, high), (None, .001, 1000)):
            for ds in fm.LIMITS['ds_m'][:2]:
                report = audit(d0_m=d0, d1_m=d1, d2_m=d2, ds_m=ds, dc_m=dc, nom=128)
                json.dumps(report.to_dict(), allow_nan=False)


class ReviewTests(Case):
    """One or more tests for each finding of the self-review."""

    LIVE = {'d0_m': 7, 'd1_m': 5, 'd2_m': 2, 'ds_m': .5}

    def test_talker_diffuse_loss(self):
        for name, ds in itertools.product(A, (.05, .5, 5)):
            wanted = 10 * math.log10((ds ** -2 + DC ** -2) / (ds ** -2 + REE[name] * DC ** -2))
            self.assertAlmostEqual(fm.talker_diffuse_loss_db(name, ds, DC), wanted)
            self.assertEqual(fm.talker_diffuse_loss_db(name, ds), 0)
        self.assertEqual(fm.talker_diffuse_loss_db('omni', 5, DC), 0)

    def test_talker_diffuse_loss_refuses_bad_values(self):
        self.refused('polar_pattern:', fm.talker_diffuse_loss_db, 'shotgun', 1)
        self.refused('ds_m:', fm.talker_diffuse_loss_db, 'omni', NAN)
        self.refused('dc_m:', fm.talker_diffuse_loss_db, 'omni', 1, INF)

    def test_margin_is_the_ratio_of_the_picked_up_energies(self):
        # Worked out from the four paths themselves instead of from PAG and NAG.
        for name, angle, ds in itertools.product(A, (0, 90, 180), (.1, 1, 4)):
            pickup = max(10 ** -1.2, fm.polar_response(name, angle) ** 2)
            talker, loop = ds ** -2 + REE[name] * DC ** -2, pickup / 16 + REE[name] * DC ** -2
            wanted = 10 * math.log10(talker * eff(5) ** -2 / (2 * loop * eff(1.2) ** -2))
            report = base(**ROOM, ds_m=ds, nom=2, polar_pattern=name, speaker_angle_deg=angle)
            self.assertAlmostEqual(report.judged.actual_fsm_db, wanted)

    def test_a_cardioid_gains_nothing_if_all_sound_is_diffuse(self):
        values = {'d0_m': 50, 'd1_m': 50, 'd2_m': 50, 'ds_m': 50, 'dc_m': .1}
        omni, cardioid = (audit(**values, polar_pattern=name) for name in ('omni', 'cardioid'))
        self.assertAlmostEqual(omni.judged.actual_fsm_db, cardioid.judged.actual_fsm_db, 3)

    def test_ds_target_of_a_directional_microphone_in_a_room(self):
        values = {**self.LIVE, 'polar_pattern': 'cardioid', 'dc_m': .6, 'fsm_db': 12}
        target = option(audit(**values), 'move_mic_closer').value_for_target
        self.assertEqual(audit(**{**values, 'ds_m': target}).status, 'PASS')
        self.assertEqual(audit(**{**values, 'ds_m': target + .002}).status, 'WARN')

    def test_unused_distance_is_still_checked(self):
        for value in NOT_NUMBERS:
            self.refused('d1_m:', fm.effective_rejection_db, 'cardioid', 180, value)
        self.assertAlmostEqual(fm.effective_rejection_db('cardioid', 180, 2), 12)

    def test_printed_margin_never_looks_like_the_limit_it_misses(self):
        for actual, shown in ((5.97, '5.9'), (2.97, '2.9'), (6, '6.0'), (3, '3.0'), (-.02, '-0.1')):
            report = at_margin(actual)
            self.assertIn(f'margin is {shown} dB', report.findings[0].message)
            self.assertIn(f'actual FSM {shown} dB', fm._report_text(report.to_dict()))

    def test_no_minus_zero_in_the_text(self):
        for report in (at_margin(5.98), base(d0_m=1.198), at_margin(-.01), at_margin(5.99, dc_m=1000)):
            self.assertNotRegex(fm._report_text(report.to_dict()), r'-0\.0\b')

    def test_no_pa_needed_is_recommended(self):
        report = audit(d0_m=1, d1_m=1, d2_m=2, ds_m=.8)
        self.assertEqual(report.status, 'FAIL')
        self.assertIn('Leave the PA off for this listener.', report.recommendations())
        self.assertIn('no reinforcement is needed', report.findings[0].message)
        self.assertNotIn('level that is needed', report.findings[0].message)

    def test_null_target(self):
        found = option(audit('karaoke-close-to-speaker-fail'), 'aim_mic_null')
        self.assertEqual(found.value_for_target, 180)
        self.assertIn('alone reaches', found.message)
        found = option(audit('karaoke-close-to-speaker-fail', fsm_db=15), 'aim_mic_null')
        self.assertIsNone(found.value_for_target)
        self.assertIn('does not reach', found.message)

    def test_directional_target(self):
        self.assertEqual(option(at_margin(4), 'use_directional_mic').value_for_target, 180)
        self.assertIsNone(option(at_margin(-10), 'use_directional_mic').value_for_target)

    def test_rt60_target(self):
        values = {**self.LIVE, 'room_volume_m3': 150, 'rt60_s': 2}
        for name, short in itertools.product(A, (.3, 1, 1.5)):
            actual = audit(**values, polar_pattern=name).judged.actual_fsm_db
            wanted = {**values, 'polar_pattern': name, 'fsm_db': actual + short}
            target = option(audit(**wanted), 'reduce_rt60').value_for_target
            self.assertLess(target, 2)
            self.assertEqual(audit(**{**wanted, 'rt60_s': target}).status, 'PASS')
            self.assertEqual(audit(**{**wanted, 'rt60_s': target + .02}).status, 'WARN')

    def test_dc_target(self):
        actual = audit(**self.LIVE, dc_m=.7).judged.actual_fsm_db
        found = option(audit(**self.LIVE, dc_m=.7, fsm_db=actual + 1), 'reduce_rt60')
        self.assertGreater(found.value_for_target, .7)      # None would be judged as the free field
        self.assertEqual(audit(**self.LIVE, dc_m=found.value_for_target, fsm_db=actual + 1).status, 'PASS')

    def test_unreachable_rt60(self):
        for room in ({'room_volume_m3': 150, 'rt60_s': 2}, {'dc_m': .7}):
            found = option(audit(**self.LIVE, **room, fsm_db=20), 'reduce_rt60')
            self.assertIsNone(found.value_for_target)
            self.assertIn('No practical RT60', found.message)

    def test_reason_for_a_higher_margin(self):
        for values, reason in (({'d1_m': .5, 'd2_m': 8}, 'carries to the farthest listener'),
                               ({'d1_m': 4, 'd2_m': 4, 'ds_m': .3, 'polar_pattern': 'cardioid'}, 'rejects more'),
                               ({'d1_m': 5, 'd2_m': 5, 'ds_m': 4}, 'reverberation of the talker')):
            report = base(**values, dc_m=1)
            self.has(report, 'ROOM_RAISES_MARGIN', 'PASS')
            self.assertIn(reason, report.findings[2].message)

    def test_a_room_without_an_effect_raises_nothing(self):
        self.has(base(dc_m=1000), 'ROOM_KEEPS_MARGIN', 'PASS')

    def test_notches_side_by_side_are_refused(self):
        near = [{'freq_hz': 1000, 'gain_db': -12}, {'freq_hz': 1049, 'gain_db': -12}]
        for notches in (near, near[::-1]):
            self.refused('notches:', fm.camilladsp_filters, notches, code='unsafe_filter')
        filters = fm.camilladsp_filters([{'freq_hz': 1000}, {'freq_hz': 1050}])
        filters['feedback_notch_2']['parameters']['freq'] = 1001.0
        self.refused('filters:', fm.assert_cut_only, filters, code='unsafe_filter')


def _add_validation_tests():
    def make(name, extra):
        def refuses_what_is_no_number(self):
            for value in NOT_NUMBERS:
                self.refused(f'{name}:', base, **{**extra, name: value})

        def has_inclusive_bounds(self):
            low, high, _ = fm.LIMITS[name]
            for value in (low, high):
                self.assertEqual(getattr(base(**{**extra, name: value}).setup, name), value)
            for value in (low - 1e-6, high + 1e-6 * high + 1e-6, -1e9, 1e9):
                self.refused(f'{name}:', base, **{**extra, name: value})
        return refuses_what_is_no_number, has_inclusive_bounds

    rooms = {'room_volume_m3': ROOM, 'rt60_s': ROOM, 'speaker_q': ROOM,
             **{name: {'room_l_m': 6, 'room_w_m': 6, 'room_h_m': 6, 'rt60_s': 1}
                for name in ('room_l_m', 'room_w_m', 'room_h_m')}}
    for name in ('d0_m', 'd1_m', 'd2_m', 'ds_m', 'ead_m', 'fsm_db', 'speaker_angle_deg', 'dc_m', 'hpf_hz',
                 'limiter_dbfs', *rooms):
        for test in make(name, rooms.get(name, {})):
            setattr(ValidationTests, f'test_{name}_{test.__name__}', test)

    def required(name):
        def is_required(self):
            self.refused(f'{name}:', base, **{name: None}, code='missing_field')

        def refuses_zero_and_less(self):
            for value in (0, 0.0, -0.0, -1, -5.5):
                self.refused(f'{name}:', base, **{name: value})
        return is_required, refuses_zero_and_less

    for name in BASE:
        for test in required(name):
            setattr(ValidationTests, f'test_{name}_{test.__name__}', test)


class PresetTests(Case):
    """More tests are added by _add_preset_tests."""

    def test_names(self):
        self.assertEqual(set(fm.list_presets()), set(STATUS))

    def test_names_end_with_the_status(self):
        for name, status in STATUS.items():
            self.assertTrue(name.endswith('-' + status.lower()))

    def test_list_is_a_copy(self):
        fm.list_presets()['band-four-open-mics-warn']['nom'] = 9
        self.assertEqual(fm.PRESETS['band-four-open-mics-warn']['nom'], 4)

    def test_podium_is_reverberant_limited(self):
        report = audit('podium-mic-live-garage-warn')
        self.assertTrue(report.room.reverberant_limited)
        self.assertEqual(report.free_field.verdict, 'PASS')
        self.assertIsNotNone(option(report, 'reduce_rt60'))

    def test_band_has_four_microphones(self):
        report = audit('band-four-open-mics-warn')
        self.assertEqual(report.options[0].action, 'mute_unused_mics')
        self.assertEqual(audit('band-four-open-mics-warn', nom=1).status, 'PASS')

    def test_omni_is_free_field(self):
        self.assertIsNone(audit('omni-mic-behind-speaker-fail').room)

    def test_supercardioid_is_in_its_null(self):
        self.assertAlmostEqual(audit('treated-rehearsal-supercardioid-pass').microphone.free_field_rejection_db, 12)

    def test_a_stated_value_replaces_the_one_of_the_preset(self):
        self.assertEqual(audit('omni-mic-behind-speaker-fail', ds_m=.05).status, 'PASS')

    def test_none_keeps_the_value_of_the_preset(self):
        self.assertEqual(audit('band-four-open-mics-warn', nom=None), audit('band-four-open-mics-warn'))

    def test_dc_replaces_the_room(self):
        report = audit('band-four-open-mics-warn', dc_m=2)
        self.assertEqual((report.setup.rt60_s, report.room.critical_distance_m), (None, 2))

    def test_volume_replaces_the_sizes(self):
        self.assertEqual(audit('band-four-open-mics-warn', room_volume_m3=50).room.volume_m3, 50)

    def test_sizes_replace_the_volume(self):
        report = audit('podium-mic-live-garage-warn', room_l_m=5, room_w_m=4, room_h_m=3)
        self.assertAlmostEqual(report.room.volume_m3, 60)

    def test_q_replaces_the_type(self):
        self.assertEqual(audit('podium-mic-live-garage-warn', speaker_q=9).room.speaker_q, 9)


def _add_preset_tests():
    def make(name, status):
        def has_its_status(self):
            report = audit(name)
            self.assertEqual((report.status, report.ok, report.preset), (status, status != 'FAIL', name))

        def survives_json(self):
            report = audit(name).to_dict()
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

        def inputs_give_the_same_report(self):
            first = audit(name, notches=[{'freq_hz': 900}])
            again = audit(**json.loads(json.dumps(first.to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(first, preset=None), again)

        def is_possible_geometry(self):
            self.assertNotIn('geometry:', ' '.join(audit(name).not_judged))
            self.assertTrue(fm.PRESETS[name]['description'])
        return has_its_status, survives_json, inputs_give_the_same_report, is_possible_geometry

    for name, status in STATUS.items():
        for test in make(name, status):
            setattr(PresetTests, f"test_{name.replace('-', '_')}_{test.__name__}", test)


class ReportTests(Case):
    def test_keys(self):
        for values in ({}, ROOM):
            self.assertEqual(set(base(**values).to_dict()), REPORT_KEYS)

    def test_nothing_is_applied(self):
        report = base().to_dict()
        self.assertEqual((report['applied'], report['live_sound_changed'], report['kind']),
                         (False, False, 'feedback_margin'))

    def test_both_budgets(self):
        report = base(**ROOM).to_dict()
        self.assertEqual(set(report['free_field']), set(report['reverberant']))

    def test_warnings_and_violations(self):
        for actual, wanted in ((8, (0, 0)), (4, (1, 0)), (1, (0, 1))):
            report = at_margin(actual).to_dict()
            self.assertEqual((len(report['warnings']), len(report['violations'])), wanted)

    def test_everything_is_frozen(self):
        report = base(**ROOM, notches=[{'freq_hz': 900}])
        for item in (report, report.setup, report.microphone, report.room, report.free_field, report.reverberant,
                     report.options[0], report.findings[0], report.setup.notches[0]):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, dataclasses.fields(item)[0].name, None)

    def test_every_part_has_a_plain_dict(self):
        report = base(**ROOM, notches=[{'freq_hz': 900}])
        for item in (report, report.setup, report.microphone, report.room, report.free_field, report.reverberant,
                     report.options[0], report.findings[0], report.setup.notches[0]):
            data = item.to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)

    def test_same_values_same_report(self):
        self.assertEqual(base(**ROOM).to_dict(), base(**ROOM).to_dict())

    def test_microphone(self):
        item = base(polar_pattern='cardioid', speaker_angle_deg=180).microphone
        self.assertAlmostEqual(item.ideal_rejection_db, 60)
        self.assertEqual((item.free_field_rejection_db, item.null_angle_deg), (12, 180))


class CommandLineTests(Case):
    ARGS = ('--d0-m', '8', '--d1-m', '4', '--d2-m', '5', '--ds-m', '0.5')

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = fm.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def module(self, *argv):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.feedback_margin_advisor', *argv], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def closed_pipe(self, *args):
        """(exit status, stderr) if nobody reads stdout any more, as after "| head"."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.feedback_margin_advisor', *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=writer, stderr=subprocess.PIPE, text=True, timeout=120)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_exit_status_of_every_preset(self):
        for name, status in STATUS.items():
            code, out, err = self.run_main('--preset', name)
            self.assertEqual((code, err), (1 if status == 'FAIL' else 0, ''))
            self.assertTrue(out.startswith(f'Gain before feedback: {status}\n'))

    def test_json_is_the_report(self):
        for name in STATUS:
            self.assertEqual(json.loads(self.run_main('--preset', name, '--json')[1]), audit(name).to_dict())

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), fm.list_presets())

    def test_overrides(self):
        code, out, _ = self.run_main('--preset', 'omni-mic-behind-speaker-fail', '--ds-m', '0.05', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['status'], report['inputs']['ds_m']), (0, 'PASS', .05))

    def test_every_field_has_an_option(self):
        common = {**BASE, 'ead_m': 1.5, 'nom': 3, 'fsm_db': 7.0, 'polar_pattern': 'figure8', 'speaker_angle_deg': 80.0,
                  'hpf_hz': 90.0, 'hpf_order': 2, 'hpf_type': 'linkwitz_riley', 'limiter_dbfs': -4.0}
        sizes = {'room_l_m': 6.0, 'room_w_m': 5.0, 'room_h_m': 3.0, 'rt60_s': 1.0, 'speaker': 'horn_pa'}
        seen = {'notches'}
        for room in (ROOM, sizes, {'dc_m': 1.5}):
            wanted = {**common, **room}
            seen |= set(wanted)
            argv = [part for name, value in wanted.items() for part in ('--' + name.replace('_', '-'), str(value))]
            inputs = json.loads(self.run_main(*argv, '--json')[1])['inputs']
            self.assertEqual({name: value for name, value in inputs.items() if value not in (None, [])}, wanted)
        self.assertEqual(seen, {field.name for field in dataclasses.fields(fm.FeedbackSetup)})

    def test_notches(self):
        out = self.run_main(*self.ARGS, '--notch', '2500', '--notch', '800:12', '--notch', '400:10:-3', '--json')[1]
        self.assertEqual(json.loads(out)['inputs']['notches'], [
            {'freq_hz': 2500, 'q': 14, 'gain_db': -6}, {'freq_hz': 800, 'q': 12, 'gain_db': -6},
            {'freq_hz': 400, 'q': 10, 'gain_db': -3}])

    def test_bad_notches(self):
        for value in ('x', '', '2500:14:-3:1', '2500:', '2500:14:+3', '50', 'nan', '2500:2'):
            self.assertIn('notch', self.bad(*self.ARGS, '--notch', value))

    def test_too_many_notches(self):
        argv = [part for number in range(1, 7) for part in ('--notch', str(500 * number))]
        self.assertIn('notches: at most 5', self.bad(*self.ARGS, *argv))

    def test_text_shows_all_parts(self):
        out = self.run_main('--preset', 'podium-mic-live-garage-warn', '--notch', '2500')[1]
        for part in ('Distances', 'Microphone', 'Free field', 'Critical distance', 'With the room', 'PAG', 'NAG',
                     'actual FSM', 'Hpf', 'Notch 1', 'Limiter', 'Checks:', 'Recommendations:', 'Equalizer:',
                     'Assumptions:', 'Read-only'):
            self.assertIn(part, out)

    def test_text_without_a_room(self):
        out = self.run_main(*self.ARGS)[1]
        self.assertNotIn('With the room', out)
        self.assertIn('Not judged:', out)

    def test_nothing_given(self):
        self.assertIn('d0_m: is required', self.bad())

    def test_unknown_preset(self):
        self.assertIn('preset:', self.bad('--preset', 'unknown'))

    def test_unknown_pattern(self):
        self.assertIn('polar_pattern:', self.bad(*self.ARGS, '--polar-pattern', 'shotgun'))

    def test_nan_and_infinity(self):
        for value in ('nan', 'inf', '1e999'):
            self.assertIn('d1_m:', self.bad(*self.ARGS, '--d1-m', value))

    def test_zero_and_negative(self):
        for value in ('0', '-1'):
            self.assertIn('ds_m:', self.bad(*self.ARGS, '--ds-m', value))

    def test_bad_nom(self):
        for value in ('0', '-2', '1.5', 'two', 'nan'):
            self.assertIn('nom', self.bad(*self.ARGS, '--nom', value))

    def test_not_a_number(self):
        self.bad(*self.ARGS, '--d1-m', 'near')

    def test_missing_value(self):
        self.bad('--d0-m')

    def test_unknown_option(self):
        self.bad(*self.ARGS, '--boost', '2')

    def test_no_abbreviations(self):
        self.bad('--d0', '1')

    def test_unsafe_limiter(self):
        self.assertIn('limiter_dbfs:', self.bad(*self.ARGS, '--limiter-dbfs', '0'))

    def test_incomplete_room(self):
        self.assertIn('rt60_s:', self.bad(*self.ARGS, '--room-volume-m3', '90'))

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main('--d0-m', '0', '--d1-m', '1', '--d2-m', '1', '--ds-m', '1', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: d0_m:'))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        for name, wanted in (('close-cardioid-workshop-pa-pass', 0), ('podium-mic-live-garage-warn', 0),
                             ('karaoke-close-to-speaker-fail', 1)):
            done = self.module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (wanted, ''))
            self.assertEqual(json.loads(done.stdout)['status'], STATUS[name])

    def test_a_closed_pipe_keeps_the_exit_status(self):
        for args, code in ((('--preset', 'close-cardioid-workshop-pa-pass'), 0),
                           (('--preset', 'karaoke-close-to-speaker-fail'), 1), (('--list-presets',), 0)):
            for more in ((), ('--json',)):
                with self.subTest(args=args, more=more):
                    self.assertEqual(self.closed_pipe(*args, *more), (code, ''))

    def test_a_closed_pipe_keeps_the_error(self):
        code, err = self.closed_pipe('--preset', 'unknown', '--json')
        self.assertEqual((code, err.count('\n')), (2, 1), err)
        self.assertTrue(err.startswith('error: preset:'))

    def test_invalid_as_a_module(self):
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_opens_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})

    def test_no_host_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', self.TEXT))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(fm).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 7)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'feedback_margin_advisor.py'"), 1)


_add_validation_tests()
_add_preset_tests()


if __name__ == '__main__':
    unittest.main()
