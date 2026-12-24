"""The hearing safety advisor: dose, levels, hearing protection, peaks, limiter, playback, audit and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here from the formulas, not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/hearing_safety_advisor.py.
"""
import ast
import contextlib
import dataclasses
import io
import itertools
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import hearing_safety_advisor as hs

MODULE = ROOT / 'garage_audio/hearing_safety_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '85', '', [85], {}, (1,), 1j, 10 ** 400, -10 ** 400)  # None is "not given"
NOT_NAMES = (0, 1, True, '', 'unknown', [], ['osha'], {}, NAN, b'osha')

# Typed in here on their own.
PRESETS = {'quiet_garage': (45, 65), 'fan_hvac': (62, 80), 'shop_vac': (82, 98), 'dust_collector': (85, 100),
           'air_compressor': (88, 106), 'drill_press': (86, 103), 'random_orbit_sander': (90, 105),
           'router': (97, 113), 'table_saw': (98, 115), 'miter_saw': (100, 118), 'planer': (101, 117),
           'impact_wrench': (102, 125), 'angle_grinder': (104, 122), 'framing_nailer': (99, 133)}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'inputs', 'segments',
               'totals', 'who', 'playback', 'checks', 'recommendations', 'warnings', 'violations', 'assumptions',
               'safety_note'}
SEGMENT_KEYS = {'label', 'duration_min', 'music_spl_dba', 'ambient_spl_dba', 'ambient_preset', 'combined_spl_dba',
                'protection', 'effective_spl_dba', 'peak_spl_db', 'peak_source', 'niosh_allowed_hours',
                'niosh_dose_pct', 'osha_pel_dose_pct', 'osha_al_dose_pct', 'who_weekly_pct'}
TOTAL_KEYS = {'duration_min', 'max_effective_spl_dba', 'max_peak_spl_db', 'niosh_dose_pct', 'niosh_twa_dba',
              'osha_pel_dose_pct', 'osha_pel_twa_dba', 'osha_al_dose_pct', 'osha_al_twa_dba'}
PLAYBACK_KEYS = {'duration_min', 'recommended_duration_min', 'play_cap_min', 'play_cap_exceeded',
                 'loudest_music_spl_dba', 'dose_without_music_pct', 'dose_100', 'dose_50'}
LIMIT_KEYS = {'target_dose_pct', 'achievable', 'exact_max_music_spl_dba', 'max_music_spl_dba', 'exact_cut_db',
              'cut_db', 'limiter', 'max_playback_min'}
LIMITER_KEYS = {'current_dbfs', 'wanted_dbfs', 'recommended_dbfs', 'sufficient', 'remaining_cut_db'}

TOOLS = {'label': 'tools', 'duration_min': 30, 'ambient_spl_dba': 94}       # half of the NIOSH hour at 94 dBA
MUSIC = {'label': 'music', 'duration_min': 180, 'music_spl_dba': 82}        # 18.75 %


def niosh(level, hours):
    return 100 * hours / 8 * 2 ** ((level - 85) / 3)


def total_db(*levels):
    return 10 * math.log10(sum(10 ** (level / 10) for level in levels))


def audit(**values):
    return hs.audit_hearing_safety(**values).to_dict()


def day(*segments, **values):
    return audit(segments=list(segments), **values)


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


def message(report, name):
    return next(item['message'] for item in report['checks'] if item['name'] == name)


def advice(report):
    return ' '.join(report['recommendations'])


def grid():
    """Reports over quiet and loud music, noise, durations, protection and limiters."""
    for music, ambient, minutes, nrr, limiter in itertools.product(
            (40, 79.97, 85, 91.3, 100, 104, 140), (None, 62, 88, 104), (0.5, 60, 240, 480), (None, 25), (-0.1, -9)):
        yield audit(music_spl_dba=music, ambient_spl_dba=ambient, duration_min=minutes, nrr=nrr, limiter_dbfs=limiter)


def plans(report):
    return [report['playback'][name] for name in ('dose_100', 'dose_50')]


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = hs.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        """The call raises the ValueError of the module, and its message starts with the parameter."""
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, hs.HearingSafetyAdvisorError)
        self.assertTrue(str(caught.exception).startswith(f'{name}:'), str(caught.exception))
        return caught.exception

    def refuses_all(self, name, function, values):
        for value in values:
            with self.subTest(value=repr(value)[:40]):
                self.refused(name, function, value)

    def close(self, value, expected, places=6):
        self.assertAlmostEqual(value, expected, places=places)


class NioshTests(Case):
    def test_85_for_8_hours(self):
        self.assertEqual(hs.niosh_dose_pct(85, 8), 100)

    def test_88_for_4_hours(self):
        self.assertEqual(hs.niosh_dose_pct(88, 4), 100)

    def test_91_for_2_hours(self):
        self.assertEqual(hs.niosh_dose_pct(91, 2), 100)

    def test_94_for_1_hour(self):
        self.assertEqual(hs.niosh_dose_pct(94, 1), 100)

    def test_100_for_15_minutes(self):
        self.assertEqual(hs.niosh_dose_pct(100, 0.25), 100)

    def test_82_for_8_hours_is_half(self):
        self.assertEqual(hs.niosh_dose_pct(82, 8), 50)

    def test_no_threshold(self):
        self.close(hs.niosh_dose_pct(70, 8), 100 / 32)

    def test_no_time_is_no_dose(self):
        for level in (0, 85, 140):
            self.assertEqual(hs.niosh_dose_pct(level, 0), 0)

    def test_very_low_levels_go_to_zero(self):
        self.assertLess(hs.niosh_dose_pct(0, 24), 1e-5)
        self.assertGreater(hs.niosh_dose_pct(0, 24), 0)
        self.assertLess(hs.niosh_dose_pct(-300, 168), 1e-30)

    def test_allowed_hours(self):
        for level, hours in ((79, 32), (82, 16), (85, 8), (88, 4), (91, 2), (94, 1), (97, 0.5), (115, 8 / 1024)):
            self.assertEqual(hs.niosh_allowed_hours(level), hours)

    def test_between_the_steps(self):
        self.close(hs.niosh_allowed_hours(86.5), 8 / math.sqrt(2))

    def test_3_db_double_the_dose(self):
        for level in (0, 60, 84.3, 120):
            self.close(hs.niosh_dose_pct(level + 3, 1) / hs.niosh_dose_pct(level, 1), 2)

    def test_dose_is_proportional_to_time(self):
        self.close(hs.niosh_dose_pct(90, 6), 3 * hs.niosh_dose_pct(90, 2))

    def test_twa(self):
        for dose, level in ((25, 79), (50, 82), (100, 85), (200, 88), (400, 91)):
            self.assertEqual(hs.niosh_twa_dba(dose), level)

    def test_twa_of_no_dose(self):
        self.assertEqual(hs.niosh_twa_dba(0), 0)

    def test_twa_is_the_level_of_an_8_hour_day(self):
        for level in (60, 85, 97.4):
            self.close(hs.niosh_twa_dba(hs.niosh_dose_pct(level, 8)), level)

    def test_level_is_validated(self):
        for function in (hs.niosh_allowed_hours, lambda value: hs.niosh_dose_pct(value, 1)):
            self.refuses_all('level_dba', function, (*NOT_NUMBERS, None, 300.1, -300.1))

    def test_hours_are_validated(self):
        self.refuses_all('hours', lambda value: hs.niosh_dose_pct(85, value), (*NOT_NUMBERS, None, -1, -1e-9, 168.1))

    def test_twa_dose_is_validated(self):
        self.refuses_all('dose_pct', hs.niosh_twa_dba, (*NOT_NUMBERS, None, -1))


class OshaPelTests(Case):
    def test_90_for_8_hours(self):
        self.assertEqual(hs.osha_pel_dose_pct(90, 8), 100)

    def test_95_for_4_hours(self):
        self.assertEqual(hs.osha_pel_dose_pct(95, 4), 100)

    def test_100_for_2_hours(self):
        self.assertEqual(hs.osha_pel_dose_pct(100, 2), 100)

    def test_table_g_16(self):
        for level, hours in ((90, 8), (95, 4), (100, 2), (105, 1), (110, 0.5), (115, 0.25)):
            self.assertEqual(hs.osha_pel_allowed_hours(level), hours)

    def test_below_the_threshold_is_nothing(self):
        for level in (0, 85, 89.9, 89.999999):
            self.assertEqual(hs.osha_pel_dose_pct(level, 24), 0)
            self.assertIsNone(hs.osha_pel_allowed_hours(level))

    def test_no_time_is_no_dose(self):
        self.assertEqual(hs.osha_pel_dose_pct(100, 0), 0)

    def test_5_db_double_the_dose(self):
        self.close(hs.osha_pel_dose_pct(98.3, 1), 2 * hs.osha_pel_dose_pct(93.3, 1))

    def test_twa(self):
        for dose, level in ((0, 0), (50, 85), (100, 90), (200, 95)):
            self.assertEqual(hs.osha_pel_twa_dba(dose), level)

    def test_validated(self):
        self.refuses_all('level_dba', hs.osha_pel_allowed_hours, (*NOT_NUMBERS, None))
        self.refuses_all('hours', lambda value: hs.osha_pel_dose_pct(80, value), (*NOT_NUMBERS, None, -1))
        self.refuses_all('dose_pct', hs.osha_pel_twa_dba, (*NOT_NUMBERS, None, -1))


class OshaActionLevelTests(Case):
    def test_85_for_8_hours(self):
        self.assertEqual(hs.osha_al_dose_pct(85, 8), 100)

    def test_90_for_4_hours(self):
        self.assertEqual(hs.osha_al_dose_pct(90, 4), 100)

    def test_the_threshold_counts(self):
        self.assertEqual(hs.osha_al_dose_pct(80, 8), 50)

    def test_below_the_threshold_is_nothing(self):
        for level in (0, 79, 79.999999):
            self.assertEqual(hs.osha_al_dose_pct(level, 24), 0)
            self.assertIsNone(hs.osha_al_allowed_hours(level))

    def test_is_double_the_pel_dose_above_90(self):
        for level in (90, 97, 110):
            self.close(hs.osha_al_dose_pct(level, 2), 2 * hs.osha_pel_dose_pct(level, 2))

    def test_twa(self):
        for dose, level in ((0, 0), (50, 80), (100, 85), (200, 90)):
            self.assertEqual(hs.osha_al_twa_dba(dose), level)

    def test_validated(self):
        self.refuses_all('level_dba', hs.osha_al_allowed_hours, (*NOT_NUMBERS, None))
        self.refuses_all('hours', lambda value: hs.osha_al_dose_pct(70, value), (*NOT_NUMBERS, None, -1))
        self.refuses_all('dose_pct', hs.osha_al_twa_dba, (*NOT_NUMBERS, None, -1))


class WhoTests(Case):
    def test_80_for_40_hours(self):
        self.assertEqual(hs.who_weekly_pct(80, 40), 100)

    def test_83_for_20_hours(self):
        self.assertEqual(hs.who_weekly_pct(83, 20), 100)

    def test_no_time_is_nothing(self):
        self.assertEqual(hs.who_weekly_pct(100, 0), 0)

    def test_validated(self):
        self.refuses_all('level_dba', lambda value: hs.who_weekly_pct(value, 1), (*NOT_NUMBERS, None))
        self.refuses_all('hours', lambda value: hs.who_weekly_pct(80, value), (*NOT_NUMBERS, None, -1))

    def test_sessions_per_week(self):
        for level, minutes, sessions in ((80, 240, 10), (83, 240, 5), (86, 120, 5), (77, 480, 10)):
            with self.subTest(level=level):
                who = audit(music_spl_dba=level, duration_min=minutes)['who']
                self.close(who['sessions_per_week'], sessions)
                self.close(who['weekly_pct'], 100 / sessions)

    def test_segments_add_up(self):
        who = day({'music_spl_dba': 80, 'duration_min': 120}, {'music_spl_dba': 83, 'duration_min': 60})['who']
        self.close(who['weekly_pct'], 10)

    def test_the_quietest_shortest_session(self):
        who = audit(music_spl_dba=0, duration_min=0.01)['who']
        self.assertEqual(who['weekly_pct'], 0)
        self.assertTrue(math.isfinite(who['sessions_per_week']))

    def test_is_never_judged(self):
        report = audit(ambient_spl_dba=79, duration_min=600)
        self.assertGreater(report['who']['weekly_pct'], 100 / 7)
        self.assertEqual(report['status'], 'pass')
        self.assertFalse([item for item in report['checks'] if 'who' in item['name']])


class CombineTests(Case):
    def test_equal_levels(self):
        self.close(hs.combine_spl_db(80, 80) - 80, 3.0103, 4)

    def test_10_db_apart(self):
        self.close(hs.combine_spl_db(80, 70) - 80, 0.4139, 4)

    def test_20_db_apart(self):
        self.close(hs.combine_spl_db(80, 60) - 80, 0.0432, 4)

    def test_one_level_is_unchanged(self):
        for level in (-20, 0, 0.1, 85.3, 140):
            self.assertEqual(hs.combine_spl_db(level), level)

    def test_ten_equal_levels(self):
        self.close(hs.combine_spl_db([70] * 10), 80)

    def test_several_sources(self):
        self.close(hs.combine_spl_db(82, 85, 78.5, 60), total_db(82, 85, 78.5, 60))

    def test_order_does_not_matter(self):
        self.assertEqual(len({hs.combine_spl_db(levels) for levels in itertools.permutations((82, 85, 78.5, 60))}), 1)

    def test_iterables(self):
        for levels in ([80, 85], (80, 85), iter((80, 85)), {80, 85}):
            self.assertEqual(hs.combine_spl_db(levels), hs.combine_spl_db(80, 85))

    def test_never_below_the_loudest(self):
        for quiet in (-300, 0, 50, 90):
            self.assertGreaterEqual(hs.combine_spl_db(90, quiet), 90)

    def test_extreme_levels(self):
        self.assertEqual(hs.combine_spl_db(300, -300), 300)
        self.close(hs.combine_spl_db(300, 300), 303.0103, 4)

    def test_none_at_all(self):
        self.refused('levels', hs.combine_spl_db)
        self.refused('levels', hs.combine_spl_db, [])

    def test_validated(self):
        self.refuses_all('levels', hs.combine_spl_db, (NAN, INF, True, None, 1j, '85', ['85'], [80, NAN], [80, True],
                                                       [[80]], 301))
        self.refuses_all('levels', lambda value: hs.combine_spl_db(80, value), (*NOT_NUMBERS, None))


class PresetTests(Case):
    def test_names_and_values(self):
        self.assertEqual({name: (item['spl_dba'], item['peak_spl_db']) for name, item in hs.list_presets().items()},
                         PRESETS)

    def test_fields(self):
        for item in hs.list_presets().values():
            self.assertEqual(set(item), {'description', 'spl_dba', 'peak_spl_db'})
            self.assertTrue(item['description'])

    def test_realistic(self):
        for name, item in hs.list_presets().items():
            with self.subTest(name=name):
                self.assertTrue(40 <= item['spl_dba'] <= 105)
                self.assertTrue(10 <= item['peak_spl_db'] - item['spl_dba'] <= 40)
                self.assertLess(item['peak_spl_db'], 140)

    def test_the_result_is_a_copy(self):
        hs.list_presets()['table_saw']['spl_dba'] = 0
        self.assertEqual(hs.list_presets()['table_saw']['spl_dba'], 98)

    def test_every_preset_can_be_judged(self):
        for name, (level, peak) in PRESETS.items():
            with self.subTest(name=name):
                item = audit(ambient_preset=name, duration_min=10)['segments'][0]
                self.assertEqual((item['ambient_spl_dba'], item['peak_spl_db'], item['peak_source'],
                                  item['ambient_preset']), (level, peak, 'ambient_preset', name))
                self.close(item['niosh_dose_pct'], niosh(level, 1 / 6))

    def test_a_stated_peak_wins(self):
        item = audit(ambient_preset='framing_nailer', duration_min=1, peak_spl_db=120)['segments'][0]
        self.assertEqual((item['peak_spl_db'], item['peak_source']), (120, 'stated'))

    def test_the_music_is_added(self):
        item = audit(ambient_preset='shop_vac', music_spl_dba=82, duration_min=10)['segments'][0]
        self.close(item['combined_spl_dba'], total_db(82, 82))

    def test_not_with_an_ambient_level(self):
        error = self.refused('ambient_preset', audit, ambient_preset='router', ambient_spl_dba=80, duration_min=1)
        self.assertEqual(error.code, 'conflict')

    def test_validated(self):
        self.refuses_all('ambient_preset', lambda value: audit(ambient_preset=value, duration_min=1),
                         (*NOT_NAMES, 'Table_Saw'))


class DeratingTests(Case):
    def test_osha(self):
        for nrr, attenuation in ((8, 0.5), (22, 7.5), (25, 9), (33, 13), (40, 16.5)):
            self.assertEqual(hs.derate_nrr(nrr), attenuation)

    def test_osha_up_to_7_is_nothing(self):
        for nrr in (0, 3, 6.99, 7):
            self.assertEqual(hs.derate_nrr(nrr), 0)

    def test_osha_is_the_default(self):
        self.assertEqual(hs.derate_nrr(29), hs.derate_nrr(29, 'osha'))

    def test_osha_does_not_depend_on_the_type(self):
        for kind in (None, 'earmuff', 'formable_earplug', 'premolded_earplug'):
            self.assertEqual(hs.derate_nrr(27, 'osha', kind), 10)

    def test_niosh_earmuff_loses_25_percent(self):
        self.close(hs.derate_nrr(28, 'niosh', 'earmuff'), 21)

    def test_niosh_formable_earplug_loses_50_percent(self):
        self.close(hs.derate_nrr(28, 'niosh', 'formable_earplug'), 14)

    def test_niosh_premolded_earplug_loses_70_percent(self):
        self.close(hs.derate_nrr(28, 'niosh', 'premolded_earplug'), 8.4)

    def test_niosh_has_no_offset(self):
        self.close(hs.derate_nrr(4, 'niosh', 'earmuff'), 3)
        self.assertEqual(hs.derate_nrr(0, 'niosh', 'earmuff'), 0)

    def test_niosh_needs_the_type(self):
        self.assertEqual(self.refused('hpd_type', hs.derate_nrr, 28, 'niosh').code, 'missing_field')

    def test_dual_osha_is_the_better_one_and_5_db(self):
        self.assertEqual(hs.derate_nrr(25, 'osha', 'dual', 33), 18)
        self.assertEqual(hs.derate_nrr(33, 'osha', 'dual', 25), 18)

    def test_dual_niosh_is_the_better_one_and_5_db(self):
        self.close(hs.derate_nrr(24, 'niosh', 'dual', 32), 23)      # 18 and 16
        self.close(hs.derate_nrr(20, 'niosh', 'dual', 33), 21.5)    # 15 and 16.5

    def test_dual_without_the_rating_of_the_earplug(self):
        self.assertEqual(hs.derate_nrr(25, 'osha', 'dual'), 14)
        self.close(hs.derate_nrr(24, 'niosh', 'dual'), 23)

    def test_dual_of_nothing_is_nothing(self):
        self.assertEqual(hs.derate_nrr(7, 'osha', 'dual', 5), 0)
        self.assertEqual(hs.derate_nrr(0, 'niosh', 'dual', 0), 0)

    def test_dual_with_a_useless_earmuff(self):
        self.assertEqual(hs.derate_nrr(5, 'osha', 'dual', 27), 15)

    def test_earplug_rating_is_only_for_dual(self):
        for kind in (None, 'earmuff', 'formable_earplug'):
            self.assertEqual(self.refused('nrr_earplug', hs.derate_nrr, 25, 'osha', kind, 30).code, 'conflict')

    def test_never_more_than_the_ratings(self):
        for nrr, plug in itertools.product(range(12, 41, 4), repeat=2):
            for derating in ('osha', 'niosh'):
                self.assertLess(hs.derate_nrr(nrr, derating, 'dual', plug), nrr + plug)

    def test_nrr_is_validated(self):
        self.refuses_all('nrr', hs.derate_nrr, (*NOT_NUMBERS, None, -0.1, 40.1))

    def test_earplug_nrr_is_validated(self):
        self.refuses_all('nrr_earplug', lambda value: hs.derate_nrr(20, 'osha', 'dual', value),
                         (*NOT_NUMBERS, -0.1, 40.1))

    def test_names_are_validated(self):
        self.refuses_all('derating', lambda value: hs.derate_nrr(20, value), (*NOT_NAMES, None, 'OSHA'))
        self.refuses_all('hpd_type', lambda value: hs.derate_nrr(20, 'osha', value), (*NOT_NAMES, 'Earmuff'))


class ProtectionTests(Case):
    def test_level_at_the_ear(self):
        item = audit(ambient_spl_dba=100, duration_min=60, nrr=25)['segments'][0]
        self.assertEqual((item['combined_spl_dba'], item['effective_spl_dba']), (100, 91))
        self.close(item['niosh_dose_pct'], 50)

    def test_never_below_0(self):
        for level in (0, 5, 16.5):
            report = audit(music_spl_dba=level, duration_min=60, nrr=40)
            self.assertEqual(report['segments'][0]['effective_spl_dba'], 0)

    def test_a_low_rating_changes_nothing(self):
        plain, covered = (audit(ambient_spl_dba=95, duration_min=60, nrr=nrr) for nrr in (None, 7))
        self.assertEqual(plain['totals'], covered['totals'])

    def test_covers_music_too(self):
        item = audit(music_spl_dba=90, ambient_spl_dba=90, duration_min=60, nrr=27)['segments'][0]
        self.close(item['effective_spl_dba'], total_db(90, 90) - 10)

    def test_in_the_report(self):
        item = audit(ambient_spl_dba=100, duration_min=60, nrr=25, hpd_type='dual', nrr_earplug=33,
                     derating='osha')['segments'][0]
        self.assertEqual(item['protection'], {'nrr': 25, 'hpd_type': 'dual', 'derating': 'osha', 'nrr_earplug': 33,
                                              'attenuation_db': 18})

    def test_none_in_the_report(self):
        self.assertIsNone(audit(ambient_spl_dba=100, duration_min=60)['segments'][0]['protection'])

    def test_the_rest_needs_the_nrr(self):
        for values in ({'hpd_type': 'earmuff'}, {'derating': 'osha'}, {'nrr_earplug': 30}):
            self.assertEqual(self.refused('nrr', audit, music_spl_dba=80, duration_min=1, **values).code,
                             'missing_field')

    def test_object_is_validated(self):
        self.refuses_all('nrr', hs.HearingProtection, (*NOT_NUMBERS, None, -1, 41))
        self.refused('hpd_type', hs.HearingProtection, 20, 'x')
        self.refused('derating', hs.HearingProtection, 20, 'earmuff', 'x')
        self.refused('nrr_earplug', hs.HearingProtection, 20, 'dual', 'osha', NAN)

    def test_object_is_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            hs.HearingProtection(20).nrr = 30

    def test_can_turn_a_fail_into_a_pass(self):
        self.assertEqual(audit(ambient_preset='table_saw', duration_min=120)['status'], 'fail')
        self.assertEqual(audit(ambient_preset='table_saw', duration_min=120, nrr=27)['status'], 'warn')
        self.assertEqual(audit(ambient_preset='table_saw', duration_min=120, nrr=33)['status'], 'pass')


class SegmentTests(Case):
    def test_doses_add_up(self):
        report = day(TOOLS, MUSIC)
        self.assertEqual([item['niosh_dose_pct'] for item in report['segments']], [50, 18.75])
        self.assertEqual(report['totals']['niosh_dose_pct'], 68.75)
        self.close(report['totals']['niosh_twa_dba'], 85 + 3 * math.log2(0.6875))

    def test_osha_doses_add_up(self):
        totals = day({'ambient_spl_dba': 95, 'duration_min': 120}, {'ambient_spl_dba': 85, 'duration_min': 240},
                     {'ambient_spl_dba': 79, 'duration_min': 600})['totals']
        self.close(totals['osha_pel_dose_pct'], 50)
        self.close(totals['osha_pel_twa_dba'], 85)
        self.close(totals['osha_al_dose_pct'], 150)
        self.close(totals['osha_al_twa_dba'], 85 + 5 * math.log2(1.5))

    def test_tools_reduce_the_music_budget(self):
        alone, after = (day(*parts)['playback']['dose_100'] for parts in ((MUSIC,), (TOOLS, MUSIC)))
        self.close(alone['exact_max_music_spl_dba'], 85 + 3 * math.log2(8 / 3), 5)
        self.close(after['exact_max_music_spl_dba'], alone['exact_max_music_spl_dba'] - 3, 5)

    def test_tools_exhaust_the_budget(self):
        report = day({**TOOLS, 'duration_min': 60}, MUSIC)
        self.assertEqual(report['playback']['dose_without_music_pct'], 100)
        for plan in plans(report):
            self.assertEqual((plan['achievable'], plan['max_music_spl_dba'], plan['cut_db'], plan['limiter'],
                              plan['max_playback_min']), (False, None, None, None, 0))
        self.assertIn('No volume cut brings the day below 100 %', advice(report))
        self.assertIn('do not drown it out', advice(report))

    def test_tools_exhaust_only_the_careful_budget(self):
        report = day(TOOLS, MUSIC)
        self.assertEqual([plan['achievable'] for plan in plans(report)], [True, False])
        self.assertIn('No volume cut brings the day below 50 %', advice(report))

    def test_mixed_protection(self):
        report = day({**TOOLS, 'nrr': 25}, {**TOOLS, 'label': 'bare', 'duration_min': 15}, MUSIC)
        self.assertEqual([item['effective_spl_dba'] for item in report['segments']], [85, 94, 82])
        self.close(report['totals']['niosh_dose_pct'], 6.25 + 25 + 18.75)

    def test_protection_for_the_tools_gives_the_budget_back(self):
        bare, covered = (day({**TOOLS, 'nrr': nrr}, MUSIC)['playback']['dose_100']['max_music_spl_dba']
                         for nrr in (None, 33))
        self.assertGreater(covered, bare)

    def test_the_order_does_not_change_the_dose(self):
        self.assertEqual(day(TOOLS, MUSIC)['totals'], day(MUSIC, TOOLS)['totals'])

    def test_splitting_changes_nothing(self):
        whole = day(MUSIC)
        parts = day({**MUSIC, 'duration_min': 60}, {**MUSIC, 'duration_min': 120})
        self.assertEqual((whole['totals'], whole['playback']), (parts['totals'], parts['playback']))

    def test_one_segment_is_a_session(self):
        self.assertEqual(day({'label': 'session', 'music_spl_dba': 88, 'duration_min': 90}),
                         audit(music_spl_dba=88, duration_min=90))

    def test_objects_and_dicts(self):
        self.assertEqual(day(hs.make_segment(**TOOLS), MUSIC), day(TOOLS, MUSIC))

    def test_default_labels(self):
        report = day(*({'music_spl_dba': 60, 'duration_min': 1, 'label': label} for label in (None, 'b', None)))
        self.assertEqual([item['label'] for item in report['segments']], ['segment 1', 'b', 'segment 3'])

    def test_highest_level_and_peak(self):
        totals = day({**TOOLS, 'peak_spl_db': 120}, {**MUSIC, 'peak_spl_db': 131}, MUSIC)['totals']
        self.assertEqual((totals['max_effective_spl_dba'], totals['max_peak_spl_db'], totals['duration_min']),
                         (94, 131, 390))

    def test_quiet_and_loud_music_move_together(self):
        report = day({'music_spl_dba': 95, 'duration_min': 60}, {'music_spl_dba': 92, 'duration_min': 120})
        self.close(report['playback']['dose_100']['exact_cut_db'], -3 * math.log2(niosh(95, 1) * 2 / 100), 5)

    def test_a_full_day_fits(self):
        report = day(*[{'ambient_spl_dba': 60, 'duration_min': 14.4}] * 100)
        self.assertEqual((report['totals']['duration_min'], report['status']), (1440, 'pass'))

    def test_more_than_a_day(self):
        self.refused('segments', day, {'ambient_spl_dba': 60, 'duration_min': 1440}, MUSIC)

    def test_number_of_segments(self):
        self.refused('segments', day)
        self.refused('segments', day, *[{'ambient_spl_dba': 60, 'duration_min': 1}] * 101)

    def test_must_be_a_list(self):
        for value in ('x', 5, {}, True, iter([MUSIC]), hs.make_segment(**MUSIC)):
            self.refused('segments', audit, segments=value)

    def test_items_are_validated(self):
        for value in ('x', 5, None, [], True):
            self.refused('segments[1]', day, MUSIC, value)

    def test_unknown_fields(self):
        for key in ('spl', 'duration', 5):
            self.assertEqual(self.refused('segments[0]', day, {**MUSIC, key: 1}).code, 'unknown_field')

    def test_errors_name_the_segment(self):
        error = self.refused('segments[1].music_spl_dba', day, TOOLS, {**MUSIC, 'music_spl_dba': NAN})
        self.assertEqual(hs.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})
        self.refused('segments[0].duration_min', day, {'music_spl_dba': 80})

    def test_not_with_a_session(self):
        for name, value in (('music_spl_dba', 80), ('duration_min', 5), ('nrr', 20), ('label', 'x')):
            self.assertEqual(self.refused(name, day, MUSIC, **{name: value}).code, 'conflict')

    def test_the_input_is_not_changed(self):
        values = [dict(TOOLS), dict(MUSIC)]
        audit(segments=values)
        self.assertEqual(values, [TOOLS, MUSIC])


class LimiterTests(Case):
    def test_follows_the_cut(self):
        self.assertEqual(hs.plan_limiter(-1, -4.5), {
            'current_dbfs': -1, 'wanted_dbfs': -5.5, 'recommended_dbfs': -5.5, 'sufficient': True,
            'remaining_cut_db': 0})

    def test_no_cut(self):
        self.assertEqual(hs.plan_limiter(-3, 0)['recommended_dbfs'], -3)

    def test_exactly_on_the_floor(self):
        plan = hs.plan_limiter(-1, -11)
        self.assertEqual((plan['recommended_dbfs'], plan['sufficient'], plan['remaining_cut_db']), (-12, True, 0))

    def test_past_the_floor(self):
        plan = hs.plan_limiter(-1, -11.1)
        self.assertEqual((plan['recommended_dbfs'], plan['sufficient'], plan['remaining_cut_db']), (-12, False, -0.1))

    def test_both_ends_are_valid(self):
        self.assertEqual(hs.plan_limiter(-0.1, 0)['recommended_dbfs'], -0.1)
        self.assertEqual(hs.plan_limiter(-12, -3)['remaining_cut_db'], -3)

    def test_always_in_bounds_and_never_higher(self):
        for current, cut in itertools.product((-12, -7.3, -1, -0.1), (0, -0.05, -3, -11.9, -300)):
            plan = hs.plan_limiter(current, cut)
            self.assertTrue(-12 <= plan['recommended_dbfs'] <= -0.1)
            self.assertLessEqual(plan['recommended_dbfs'], current)
            self.close(plan['recommended_dbfs'] + plan['remaining_cut_db'], current + cut)

    def test_ceiling_is_validated(self):
        self.refuses_all('limiter_dbfs', lambda value: hs.plan_limiter(value, 0),
                         (*NOT_NUMBERS, None, 0, -0.09, -12.01, 3))

    def test_clamp(self):
        for value, expected in ((0, -0.1), (6, -0.1), (-0.1, -0.1), (-5, -5), (-12, -12), (-12.1, -12), (-90, -12)):
            self.assertEqual(hs.clamp_limiter(value), expected)

    def test_clamp_is_validated(self):
        self.refuses_all('limiter_dbfs', hs.clamp_limiter, (*NOT_NUMBERS, None))

    def test_cut_only(self):
        for cut in (0, -0.1, -40, -300):
            self.assertEqual(hs.assert_cut_only(cut), cut)

    def test_a_boost_is_refused(self):
        for cut in (1e-12, 0.1, 6):
            self.assertEqual(self.refused('cut_db', hs.assert_cut_only, cut).code, 'unsafe_gain')
            self.refused('cut_db', hs.plan_limiter, -1, cut)

    def test_cut_is_validated(self):
        self.refuses_all('cut_db', hs.assert_cut_only, (*NOT_NUMBERS, None, -301))

    def test_no_negative_zero(self):
        self.assertEqual(math.copysign(1, hs.assert_cut_only(-0.0)), 1)
        self.assertEqual(math.copysign(1, hs.plan_limiter(-1, -0.0)['remaining_cut_db']), 1)

    def test_equal_to_the_bounds_of_the_device(self):
        text = (ROOT / 'garage_audio/audio_device.py').read_text(encoding='utf-8')
        values = [ast.literal_eval(node.value) for node in ast.parse(text).body if isinstance(node, ast.Assign)
                  and any(getattr(target, 'id', '') == 'LIMITER_DB' for target in node.targets)]
        self.assertEqual([tuple(value) for value in values], [(hs.LIMITER_MIN_DBFS, hs.LIMITER_MAX_DBFS)])


class PlaybackTests(Case):
    def test_highest_music_for_4_hours(self):
        report = audit(music_spl_dba=95, duration_min=240)
        full, half = plans(report)
        self.close(full['exact_max_music_spl_dba'], 88)
        self.close(half['exact_max_music_spl_dba'], 85)
        self.assertEqual((full['max_music_spl_dba'], half['max_music_spl_dba']), (87.9, 84.9))

    def test_cuts_for_4_hours(self):
        full, half = plans(audit(music_spl_dba=95, duration_min=240))
        self.assertEqual((full['cut_db'], half['cut_db']), (-7.1, -10.1))
        self.close(full['exact_cut_db'], -7)
        self.assertEqual((full['limiter']['recommended_dbfs'], half['limiter']['recommended_dbfs']), (-8.1, -11.1))

    def test_no_cut_when_it_is_quiet(self):
        report = audit(music_spl_dba=70, duration_min=120)
        for plan in plans(report):
            self.assertEqual((plan['cut_db'], plan['exact_cut_db'], plan['limiter']['recommended_dbfs'],
                              plan['max_playback_min']), (0, 0, -1, 120))

    def test_never_a_boost(self):
        for report in grid():
            for plan in plans(report):
                if plan['achievable']:
                    self.assertLessEqual(plan['cut_db'], 0)
                    self.assertLessEqual(plan['exact_cut_db'], 0)

    def test_limiter_always_in_bounds_and_never_higher(self):
        for report in grid():
            for plan in plans(report):
                if plan['achievable']:
                    self.assertTrue(-12 <= plan['limiter']['recommended_dbfs'] <= -0.1)
                    self.assertLessEqual(plan['limiter']['recommended_dbfs'], report['inputs']['limiter_dbfs'])

    def test_the_cut_is_enough(self):
        for music, ambient, nrr in itertools.product((86, 91.37, 104, 120), (None, 80), (None, 25)):
            with self.subTest(music=music, ambient=ambient, nrr=nrr):
                values = {'ambient_spl_dba': ambient, 'duration_min': 240, 'nrr': nrr}
                for plan in plans(audit(music_spl_dba=music, **values)):
                    after = audit(music_spl_dba=music + plan['cut_db'], **values)
                    self.assertLess(after['totals']['niosh_dose_pct'], plan['target_dose_pct'])
                    self.assertLessEqual(after['totals']['max_effective_spl_dba'], 100)

    def test_the_cut_is_not_much_too_deep(self):
        for music in (86, 91.37, 104):
            plan = plans(audit(music_spl_dba=music, duration_min=240))[1]
            self.assertGreaterEqual(niosh(music + plan['cut_db'] + 0.21, 4), 50)

    def test_the_level_limit_for_short_sessions(self):
        plan = plans(audit(music_spl_dba=104, duration_min=1))[0]
        self.assertEqual((plan['max_music_spl_dba'], plan['cut_db'], plan['max_playback_min']), (100, -4, 0))

    def test_ambient_noise_takes_a_part(self):
        plan = plans(audit(music_spl_dba=95, ambient_spl_dba=85, duration_min=240))[0]
        self.close(plan['exact_max_music_spl_dba'], 10 * math.log10(10 ** 8.8 - 10 ** 8.5), 5)

    def test_protection_allows_more(self):
        plan = plans(audit(music_spl_dba=99, duration_min=240, nrr=27))[0]
        self.close(plan['exact_max_music_spl_dba'], 98)

    def test_longest_play(self):
        full, half = plans(audit(music_spl_dba=94, duration_min=240))
        self.assertEqual((full['max_playback_min'], half['max_playback_min']), (59, 29))

    def test_all_of_it_fits(self):
        self.assertEqual(plans(audit(music_spl_dba=94, duration_min=29.5))[1]['max_playback_min'], 29.5)

    def test_noise_goes_on_without_music(self):
        report = audit(music_spl_dba=94, ambient_spl_dba=85, duration_min=240)
        self.assertEqual(report['playback']['dose_without_music_pct'], 50)
        minutes = report['playback']['dose_100']['max_playback_min']

        def dose(played):
            return niosh(total_db(94, 85), played / 60) + niosh(85, 4 - played / 60)
        self.assertLess(dose(minutes), 100)
        self.assertGreaterEqual(dose(minutes + 1), 100)

    def test_cap_boundary(self):
        for minutes, exceeded, status in ((239.9, False, 'pass'), (240, False, 'pass'), (240.01, True, 'warn'),
                                          (300, True, 'warn')):
            with self.subTest(minutes=minutes):
                report = audit(music_spl_dba=70, duration_min=minutes)
                self.assertEqual((report['playback']['play_cap_exceeded'], check(report, 'play_cap'),
                                  report['status']), (exceeded, status, status))

    def test_nothing_recommends_more_than_the_cap(self):
        for minutes in (10, 240, 241, 1440):
            for level in (40, 80, 95):
                playback = audit(music_spl_dba=level, duration_min=minutes)['playback']
                self.assertEqual(playback['recommended_duration_min'], min(minutes, 240))
                for name in ('dose_100', 'dose_50'):
                    self.assertLessEqual(playback[name]['max_playback_min'], 240)

    def test_the_cap_is_for_all_music_together(self):
        report = day({**MUSIC, 'music_spl_dba': 60}, {**MUSIC, 'music_spl_dba': 60, 'duration_min': 61})
        self.assertEqual((report['playback']['duration_min'], check(report, 'play_cap')), (241, 'warn'))

    def test_noise_does_not_count_for_the_cap(self):
        report = day({'ambient_spl_dba': 60, 'duration_min': 600}, {**MUSIC, 'music_spl_dba': 60})
        self.assertEqual(check(report, 'play_cap'), 'pass')

    def test_no_music_no_playback(self):
        report = audit(ambient_spl_dba=95, duration_min=300)
        self.assertIsNone(report['playback'])
        self.assertNotIn('play_cap', [item['name'] for item in report['checks']])
        self.assertNotIn('volume', advice(report))

    def test_loudest_music(self):
        report = day(MUSIC, {**MUSIC, 'music_spl_dba': 70, 'duration_min': 10}, TOOLS)
        self.assertEqual(report['playback']['loudest_music_spl_dba'], 82)


class PeakTests(Case):
    def peak(self, value):
        return audit(music_spl_dba=60, duration_min=10, peak_spl_db=value)

    def test_pass(self):
        for value in (0, 100, 129.9, 129.999999):
            self.assertEqual((check(self.peak(value), 'peak'), self.peak(value)['status']), ('pass', 'pass'))

    def test_warn(self):
        for value in (130, 135, 139.9, 139.999999):
            self.assertEqual((check(self.peak(value), 'peak'), self.peak(value)['status']), ('warn', 'warn'))

    def test_fail(self):
        for value in (140, 140.1, 194):
            self.assertEqual((check(self.peak(value), 'peak'), self.peak(value)['status']), ('fail', 'fail'))

    def test_the_text_is_on_the_same_side(self):
        self.assertIn('129.99 dB, well below', message(self.peak(129.99), 'peak'))
        self.assertIn('139.99 dB, close to', message(self.peak(139.99), 'peak'))
        self.assertIn('140.0 dB, at or above', message(self.peak(140), 'peak'))

    def test_no_credit_for_protection(self):
        self.assertEqual(check(audit(ambient_spl_dba=80, duration_min=1, peak_spl_db=141, nrr=33), 'peak'), 'fail')

    def test_not_given(self):
        report = audit(music_spl_dba=80, duration_min=1)
        self.assertEqual(check(report, 'peak'), 'pass')
        self.assertIn('not judged', message(report, 'peak'))
        self.assertIsNone(report['totals']['max_peak_spl_db'])
        self.assertIsNone(report['segments'][0]['peak_source'])

    def test_a_preset_does_not_know_the_peaks_of_the_music(self):
        report = audit(music_spl_dba=95, ambient_preset='quiet_garage', duration_min=1)
        self.assertIn('The peaks of the music were not given', message(report, 'peak'))
        for values in ({'peak_spl_db': 110}, {'music_spl_dba': None}):
            report = audit(**{'music_spl_dba': 95, 'ambient_preset': 'quiet_garage', 'duration_min': 1, **values})
            self.assertNotIn('were not given', message(report, 'peak'))

    def test_the_nailer_warns(self):
        report = audit(ambient_preset='framing_nailer', duration_min=1)
        self.assertEqual((check(report, 'peak'), report['ok']), ('warn', True))
        self.assertIn('Reduce the impulses', advice(report))

    def test_advice_names_only_the_segment(self):
        report = day({**TOOLS, 'peak_spl_db': 145}, MUSIC)
        self.assertTrue(report['recommendations'][0].startswith('Avoid the impulses during: tools.'))

    def test_validated(self):
        self.refuses_all('peak_spl_db', self.peak, (*NOT_NUMBERS, -0.1, 194.1))


class JudgementTests(Case):
    def test_pass(self):
        report = audit(music_spl_dba=75, ambient_preset='fan_hvac', duration_min=180, peak_spl_db=95)
        self.assertEqual((report['status'], report['ok'], report['warnings'], report['violations']),
                         ('pass', True, [], []))

    def test_dose_boundary_100(self):
        self.assertEqual(check(audit(ambient_spl_dba=85, duration_min=480), 'niosh_dose'), 'fail')
        self.assertEqual(check(audit(ambient_spl_dba=85, duration_min=479.9), 'niosh_dose'), 'warn')

    def test_dose_boundary_50(self):
        self.assertEqual(check(audit(ambient_spl_dba=85, duration_min=240), 'niosh_dose'), 'warn')
        self.assertEqual(check(audit(ambient_spl_dba=85, duration_min=239.9), 'niosh_dose'), 'pass')

    def test_many_parts_reach_the_boundary(self):
        report = day(*[{'ambient_spl_dba': 85, 'duration_min': 4.8}] * 100)
        self.assertEqual((report['totals']['niosh_dose_pct'], check(report, 'niosh_dose')), (100, 'fail'))

    def test_level_boundary_85(self):
        for level, status in ((84.9, 'pass'), (85, 'pass'), (85.01, 'warn')):
            report = audit(ambient_spl_dba=level, duration_min=1)
            self.assertEqual((check(report, 'sustained_level'), report['status']), (status, status))

    def test_level_boundary_100(self):
        for level, status in ((99.9, 'warn'), (100, 'warn'), (100.01, 'fail')):
            report = audit(ambient_spl_dba=level, duration_min=1)
            self.assertEqual((check(report, 'sustained_level'), report['status']), (status, status))

    def test_level_boundary_is_at_the_ear(self):
        self.assertEqual(check(audit(ambient_spl_dba=109, duration_min=1, nrr=25), 'sustained_level'), 'warn')
        self.assertEqual(check(audit(ambient_spl_dba=109.1, duration_min=1, nrr=25), 'sustained_level'), 'fail')

    def test_pel_boundary_90(self):
        for level, dose, status in ((89.99, 0, 'pass'), (90, 100, 'fail')):
            report = audit(ambient_spl_dba=level, duration_min=480)
            self.assertEqual((report['totals']['osha_pel_dose_pct'], check(report, 'osha_pel')), (dose, status))

    def test_pel_just_below_100(self):
        self.assertEqual(check(audit(ambient_spl_dba=90, duration_min=479.9), 'osha_pel'), 'pass')

    def test_action_level_boundary(self):
        for minutes, status in ((479.9, 'pass'), (480, 'warn')):
            self.assertEqual(check(audit(ambient_spl_dba=85, duration_min=minutes), 'osha_action_level'), status)

    def test_action_level_never_fails(self):
        self.assertEqual(check(audit(ambient_spl_dba=140, duration_min=1440), 'osha_action_level'), 'warn')

    def test_texts_are_on_the_same_side(self):
        for minutes in (479.99, 239.99):
            text = message(audit(ambient_spl_dba=85, duration_min=minutes), 'niosh_dose')
            self.assertNotRegex(text, r'\b(50|100)\.0 %')
        self.assertIn('85.01 dBA', message(audit(ambient_spl_dba=85.01, duration_min=1), 'sustained_level'))
        self.assertIn('100.01 dBA', message(audit(ambient_spl_dba=100.01, duration_min=1), 'sustained_level'))

    def test_the_worst_check_decides(self):
        for report in grid():
            statuses = {item['status'] for item in report['checks']}
            worst = next(name for name in ('fail', 'warn', 'pass') if name in statuses)
            self.assertEqual((report['status'], report['ok']), (worst, worst != 'fail'))

    def test_messages_by_level(self):
        for report in grid():
            for key, status in (('warnings', 'warn'), ('violations', 'fail')):
                self.assertEqual(report[key], [item['message'] for item in report['checks']
                                               if item['status'] == status])

    def test_louder_is_never_better(self):
        order = ('pass', 'warn', 'fail')
        for minutes in (1, 60, 240):
            found = [order.index(audit(music_spl_dba=level, duration_min=minutes)['status'])
                     for level in range(60, 120)]
            self.assertEqual(found, sorted(found))

    def test_longer_is_never_better(self):
        doses = [audit(music_spl_dba=88, duration_min=minutes)['totals']['niosh_dose_pct']
                 for minutes in range(10, 480, 10)]
        self.assertEqual(doses, sorted(set(doses)))


class RecommendationTests(Case):
    def test_pass_keeps_the_volume(self):
        text = advice(audit(music_spl_dba=75, duration_min=60))
        self.assertEqual(text, 'Keep the volume where it is. Unused dose is no reason to turn it up.')

    def test_quiet_noise_needs_nothing(self):
        self.assertEqual(advice(audit(ambient_spl_dba=60, duration_min=60)), 'Nothing has to change for this day.')

    def test_cut_volume_and_limiter(self):
        text = advice(audit(music_spl_dba=95, duration_min=240))
        for part in ('down by at least 7.1 dB, to 87.9 dBA', 'below 100 %', 'careful target of 50 % it takes 10.1 dB',
                     'stop the music after 47 min instead', 'from -1 to -8.1 dBFS'):
            self.assertIn(part, text)

    def test_warn_aims_at_50(self):
        text = advice(audit(music_spl_dba=86, duration_min=240))
        self.assertIn('down by at least 1.1 dB, to 84.9 dBA', text)
        self.assertIn('below 50 %', text)

    def test_cut_past_the_limiter_floor(self):
        report = audit(music_spl_dba=100, duration_min=240, limiter_dbfs=-6)
        plan = report['playback']['dose_100']
        self.assertEqual((plan['cut_db'], plan['limiter']['recommended_dbfs'], plan['limiter']['remaining_cut_db']),
                         (-12.1, -12, -6.1))
        self.assertFalse(plan['limiter']['sufficient'])
        self.assertIn('its floor is -12 dBFS. Take at least 6.1 dB of the cut at the amplifier', advice(report))

    def test_no_word_on_the_floor_if_it_fits(self):
        self.assertNotIn('floor', advice(audit(music_spl_dba=95, duration_min=240)))

    def test_limiter_already_on_the_floor(self):
        text = advice(audit(music_spl_dba=95, duration_min=240, limiter_dbfs=-12))
        self.assertNotIn('lower the limiter', text)
        self.assertIn('floor is -12 dBFS', text)

    def test_play_cap(self):
        self.assertIn('Stop playback after 240 min', advice(audit(music_spl_dba=70, duration_min=241)))
        self.assertNotIn('Stop playback', advice(audit(music_spl_dba=70, duration_min=240)))

    def test_cut_and_play_cap(self):
        self.assertIn('at the loudest and stop after 240 min.', advice(audit(music_spl_dba=95, duration_min=300)))

    def test_short_loud_music(self):
        self.assertIn('For long listening keep music and noise together at or below 85 dBA',
                      advice(audit(music_spl_dba=90, duration_min=5)))

    def test_protection_for_bare_ears(self):
        text = advice(day(TOOLS, MUSIC))
        self.assertIn('Wear hearing protection during: tools.', text)
        self.assertNotIn('protection still leaves', text)

    def test_better_protection(self):
        text = advice(day({**TOOLS, 'ambient_spl_dba': 104, 'nrr': 20}, MUSIC))
        self.assertIn('protection still leaves more than 85 dBA during: tools.', text)
        self.assertNotIn('Wear hearing protection during', text)

    def test_names_are_given_once(self):
        self.assertIn('during: tools.', advice(day(TOOLS, TOOLS)))

    def test_never_louder(self):
        for report in grid():
            text = advice(report).replace('no reason to turn it up', '')
            self.assertNotRegex(text.lower(), r'turn (it |the \w+ )?up|\bboost|\braise|louder|\+\d')

    def test_no_contradictions(self):
        for report in grid():
            text = advice(report)
            with self.subTest(segment=report['segments'][0], text=text):
                self.assertTrue(text)
                self.assertEqual('Keep the volume where it is' in text, report['status'] == 'pass')
                if report['status'] == 'pass':
                    self.assertEqual(len(report['recommendations']), 1)
                self.assertFalse('Turn the volume' in text and 'No volume cut' in text)

    def test_every_problem_gets_advice(self):
        for level, minutes, peak in itertools.product((60, 90, 105), (1, 480), (None, 135, 150)):
            report = audit(ambient_spl_dba=level, duration_min=minutes, peak_spl_db=peak)
            self.assertTrue(report['recommendations'], report['checks'])


class ReviewTests(Case):
    """One test for each finding of the review, and for the edges that it looked at."""

    def test_twa_of_the_smallest_dose(self):
        for function in (hs.niosh_twa_dba, hs.osha_pel_twa_dba, hs.osha_al_twa_dba):
            for dose in (5e-324, 1e-300, 1e-30, 1e-9):
                self.assertEqual(function(dose), 0)

    def test_twa_never_falls_with_the_dose(self):
        found = [hs.niosh_twa_dba(dose) for dose in (0, 1e-12, 1e-6, 1e-3, 1, 50, 100, 1e6, 1e100)]
        self.assertEqual(found, sorted(found))

    def test_very_quiet_days(self):
        for level, minutes in itertools.product((0, 20), (0.01, 480, 1440)):
            with self.subTest(level=level, minutes=minutes):
                report = audit(music_spl_dba=level, duration_min=minutes)
                self.assertLess(report['totals']['niosh_dose_pct'], 1e-3)
                self.assertTrue(0 <= report['totals']['niosh_twa_dba'] <= level + 5)
                self.assertEqual(report['status'], 'warn' if minutes > 240 else 'pass')

    def test_a_segment_without_time(self):
        for minutes in (0, -0.0):
            self.refused('segments[1].duration_min', day, MUSIC, {**TOOLS, 'duration_min': minutes})
            self.refused('duration_min', hs.NoiseSegment, minutes, music_spl_dba=80)

    def test_gain_is_validated(self):
        for segment in (hs.make_segment(**MUSIC), hs.make_segment(**TOOLS)):
            self.refuses_all('gain_db', segment.ear_dba, (*NOT_NUMBERS, None, 140.1, -140.1))
            self.refuses_all('gain_db', segment.combined_dba, (*NOT_NUMBERS, None))

    def test_rounding_never_raises_the_limiter(self):
        for current in (-5.0000004, -0.1000004, -11.9999996):
            for cut in (0, -1e-9):
                plan = hs.plan_limiter(current, cut)
                self.assertLessEqual(plan['recommended_dbfs'], current)
                self.assertLessEqual(plan['wanted_dbfs'], current)

    def test_the_cap_text_is_on_the_same_side(self):
        report = audit(music_spl_dba=60, duration_min=240.0001)
        self.assertEqual(check(report, 'play_cap'), 'warn')
        self.assertIn('240.0001 min of playback is over', message(report, 'play_cap'))

    def test_the_printed_dose_is_on_the_same_side(self):
        out = run('--ambient-spl', '85', '--duration', '479.99')[1]
        self.assertTrue(out.startswith('Hearing safety: WARN'))
        self.assertNotIn('100.0 %', out)
        self.assertNotIn('100.0 %', run('--ambient-spl', '90', '--duration', '479.99')[1].split('OSHA PEL dose')[1]
                         .splitlines()[0])

    def test_no_label_is_the_default(self):
        self.assertEqual(hs.make_segment(duration_min=5, music_spl_dba=80, label=None).label, 'session')

    def test_no_playback_if_the_tools_are_too_much(self):
        for minutes in (180, 300):
            report = day({**TOOLS, 'duration_min': 61}, {**MUSIC, 'duration_min': minutes})
            with self.subTest(minutes=minutes):
                self.assertEqual(report['playback']['recommended_duration_min'], 0)
                self.assertIn('Leave the music off until then, and never play for more than 240 min.', advice(report))
                for part in ('Stop playback', 'Turn the volume', 'instead', 'Keep the volume'):
                    self.assertNotIn(part, advice(report))

    def test_noise_above_100_dba_is_named_as_the_reason(self):
        report = audit(music_spl_dba=120, ambient_spl_dba=104, duration_min=1)
        self.assertLess(report['playback']['dose_without_music_pct'], 50)
        self.assertGreater(report['totals']['niosh_dose_pct'], 100)
        self.assertNotIn('below 100 %', advice(report))
        self.assertIn('No volume cut brings the level at the ear down to 100 dBA', advice(report))

    def test_dual_protection_is_not_told_to_use_dual_protection(self):
        for kind, told in (('dual', False), ('earmuff', True)):
            text = advice(audit(ambient_spl_dba=115, duration_min=5, nrr=25, hpd_type=kind))
            self.assertIn('protection still leaves', text)
            self.assertEqual('wear earplugs under earmuffs' in text, told)

    def test_low_ratings(self):
        for nrr, osha, muff, formable, premolded in ((0, 0, 0, 0, 0), (5, 0, 3.75, 2.5, 1.5), (7, 0, 5.25, 3.5, 2.1)):
            self.assertEqual(hs.derate_nrr(nrr), osha)
            for kind, expected in (('earmuff', muff), ('formable_earplug', formable), ('premolded_earplug', premolded)):
                self.close(hs.derate_nrr(nrr, 'niosh', kind), expected)
            for plug in (0, 5, 7):
                self.assertEqual(hs.derate_nrr(nrr, 'osha', 'dual', plug), 0)
        self.close(hs.derate_nrr(5, 'niosh', 'dual', 7), 8.75)

    def test_values_of_the_command_line_as_json_errors(self):
        for argv in (('--segment', 'music=abc,duration=5'), ('--segment', 'music=80,duration=0'),
                     ('--segment', 'music=80,duration=5', '--peak', '120'), ('--music-spl', 'nan', '--duration', '5')):
            with self.subTest(argv=argv):
                code, out, err = run(*argv, '--json')
                self.assertEqual((code, err), (2, f"error: {json.loads(out)['message']}\n"))
        code, out, err = run('--music-spl', 'abc', '--json')        # refused by argparse, before any JSON
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))


class InputTests(Case):
    def test_music_level(self):
        self.refuses_all('music_spl_dba', lambda value: audit(music_spl_dba=value, duration_min=1),
                         (*NOT_NUMBERS, -0.1, 140.1))

    def test_ambient_level(self):
        self.refuses_all('ambient_spl_dba', lambda value: audit(ambient_spl_dba=value, duration_min=1),
                         (*NOT_NUMBERS, -0.1, 140.1))

    def test_duration(self):
        self.refuses_all('duration_min', lambda value: audit(music_spl_dba=80, duration_min=value),
                         (*NOT_NUMBERS, 0, -0.0, -1, 0.009, 1440.1))

    def test_nrr(self):
        self.refuses_all('nrr', lambda value: audit(music_spl_dba=80, duration_min=1, nrr=value),
                         (*NOT_NUMBERS, -0.1, 40.1))

    def test_limiter(self):
        self.refuses_all('limiter_dbfs', lambda value: audit(music_spl_dba=80, duration_min=1, limiter_dbfs=value),
                         (*NOT_NUMBERS, None, 0, -0.05, -12.1, 1))

    def test_names(self):
        for name in ('hpd_type', 'derating'):
            self.refuses_all(name, lambda value: audit(music_spl_dba=80, duration_min=1, nrr=20, **{name: value}),
                             NOT_NAMES)

    def test_label(self):
        self.refuses_all('label', lambda value: audit(music_spl_dba=80, duration_min=1, label=value),
                         ('', '  ', 5, True, 'a\nb', '\x1b[31m', 'x' * 81, b'x'))

    def test_limits_are_inclusive(self):
        for values in ({'music_spl_dba': 0}, {'music_spl_dba': 140}, {'ambient_spl_dba': 0}, {'ambient_spl_dba': 140},
                       {'duration_min': 0.01}, {'duration_min': 1440}, {'peak_spl_db': 0}, {'peak_spl_db': 194},
                       {'nrr': 0}, {'nrr': 40}, {'limiter_dbfs': -12}, {'limiter_dbfs': -0.1}, {'label': 'x' * 80}):
            with self.subTest(values=values):
                self.assertIn('status', audit(**{'music_spl_dba': 80, 'duration_min': 1, **values}))

    def test_a_level_is_required(self):
        self.assertEqual(self.refused('music_spl_dba', audit, duration_min=5).code, 'missing_field')

    def test_a_duration_is_required(self):
        self.assertEqual(self.refused('duration_min', audit, music_spl_dba=80).code, 'missing_field')

    def test_unknown_arguments(self):
        self.assertEqual(self.refused('spl', audit, spl=80).code, 'unknown_field')

    def test_none_is_not_given(self):
        self.assertEqual(audit(music_spl_dba=80, duration_min=5, nrr=None, label=None, segments=None),
                         audit(music_spl_dba=80, duration_min=5))

    def test_segment_objects_are_validated(self):
        self.refused('duration_min', hs.NoiseSegment, None, music_spl_dba=80)
        self.refused('music_spl_dba', hs.NoiseSegment, 5)
        self.refused('protection', hs.NoiseSegment, 5, music_spl_dba=80, protection=20)


class ReportTests(Case):
    def test_keys(self):
        report = day(TOOLS, MUSIC)
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual(set(report['totals']), TOTAL_KEYS)
        self.assertEqual(set(report['who']), {'weekly_pct', 'sessions_per_week'})
        self.assertEqual(set(report['playback']), PLAYBACK_KEYS)
        for item in report['segments']:
            self.assertEqual(set(item), SEGMENT_KEYS)
        for item in report['checks']:
            self.assertEqual(set(item), {'name', 'status', 'message'})

    def test_keys_of_the_plans(self):
        for plan in plans(day(MUSIC)):
            self.assertEqual(set(plan), LIMIT_KEYS)
            self.assertEqual(set(plan['limiter']), LIMITER_KEYS)

    def test_read_only(self):
        report = day(MUSIC)
        self.assertEqual((report['schema_version'], report['kind'], report['applied'], report['live_sound_changed']),
                         (1, 'hearing_safety_audit', False, False))
        self.assertIn('Read-only', report['safety_note'])

    def test_strict_json_everywhere(self):
        for report in grid():
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_checks(self):
        self.assertEqual([item['name'] for item in day(MUSIC)['checks']],
                         ['niosh_dose', 'osha_pel', 'osha_action_level', 'sustained_level', 'peak', 'play_cap'])

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            hs.audit_hearing_safety(**MUSIC).status = 'pass'

    def test_the_dict_is_a_copy(self):
        report = hs.audit_hearing_safety(**MUSIC)
        first = report.to_dict()
        first['totals']['niosh_dose_pct'] = first['playback']['dose_100']['cut_db'] = 5
        self.assertEqual(report.to_dict(), day(MUSIC))

    def test_ok(self):
        self.assertTrue(hs.audit_hearing_safety(**MUSIC).ok)
        self.assertFalse(hs.audit_hearing_safety(ambient_spl_dba=101, duration_min=1).ok)


class ParseSegmentTests(Case):
    def test_every_key(self):
        self.assertEqual(hs.parse_segment('label=saw,duration=30,music=80,ambient=94,preset=router,peak=120,nrr=25,'
                                          'hpd=dual,derating=niosh,earplug_nrr=33'), {
            'label': 'saw', 'duration_min': 30, 'music_spl_dba': 80, 'ambient_spl_dba': 94, 'ambient_preset': 'router',
            'peak_spl_db': 120, 'nrr': 25, 'hpd_type': 'dual', 'derating': 'niosh', 'nrr_earplug': 33})

    def test_spaces(self):
        self.assertEqual(hs.parse_segment(' label = big saw , duration = 5 '),
                         {'label': 'big saw', 'duration_min': 5})

    def test_a_label_with_an_equals_sign(self):
        self.assertEqual(hs.parse_segment('label=a=b'), {'label': 'a=b'})

    def test_malformed(self):
        for text in ('', ',', 'duration', 'duration=5,', '=5', 'volume=5', 'Duration=5', 'duration=', 'duration=x',
                     'nrr=1,nrr=2', 'music=80;duration=5', None, 5, b'duration=5'):
            with self.subTest(text=text):
                self.refused('segment', hs.parse_segment, text)


class CommandLineTests(Case):
    ARGS = ('--music-spl', '80', '--duration', '60')

    def error(self, *argv):
        """The single line on stderr of a call that ends with 2 and prints nothing else."""
        code, out, err = run(*argv)
        self.assertEqual((code, out), (2, ''), argv)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err

    def module(self, *argv):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.hearing_safety_advisor', *argv], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def test_pass_is_0(self):
        code, out, err = run(*self.ARGS)
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(out.startswith('Hearing safety: PASS\n'))

    def test_warn_is_0(self):
        code, out, _ = run('--music-spl', '86', '--duration', '240')
        self.assertEqual((code, out.splitlines()[0]), (0, 'Hearing safety: WARN'))

    def test_fail_is_1(self):
        code, out, err = run('--music-spl', '95', '--duration', '240')
        self.assertEqual((code, out.splitlines()[0], err), (1, 'Hearing safety: FAIL', ''))

    def test_json(self):
        code, out, err = run(*self.ARGS, '--json')
        self.assertEqual((code, json.loads(out), err), (0, audit(music_spl_dba=80, duration_min=60), ''))

    def test_json_of_a_fail(self):
        code, out, _ = run('--ambient-spl', '101', '--duration', '1', '--json')
        self.assertEqual((code, json.loads(out)['status']), (1, 'fail'))

    def test_json_has_no_nan(self):
        def refuse(name):
            raise AssertionError(name)
        json.loads(run(*self.ARGS, '--json')[1], parse_constant=refuse)

    def test_every_option(self):
        out = run('--music-spl', '80', '--ambient-spl', '94', '--duration', '60', '--peak', '120', '--nrr', '25',
                  '--nrr-earplug', '33', '--hpd-type', 'dual', '--derating', 'niosh', '--limiter', '-3', '--json')[1]
        self.assertEqual(json.loads(out), audit(
            music_spl_dba=80, ambient_spl_dba=94, duration_min=60, peak_spl_db=120, nrr=25, nrr_earplug=33,
            hpd_type='dual', derating='niosh', limiter_dbfs=-3))

    def test_ambient_preset(self):
        out = run('--ambient-preset', 'router', '--duration', '5', '--json')[1]
        self.assertEqual(json.loads(out), audit(ambient_preset='router', duration_min=5))

    def test_a_stated_peak_wins_over_the_preset(self):
        out = run('--ambient-preset', 'framing_nailer', '--duration', '5', '--peak', '141', '--json')[1]
        self.assertEqual(json.loads(out)['totals']['max_peak_spl_db'], 141)

    def test_segments(self):
        code, out, _ = run('--segment', 'label=tools,duration=30,ambient=94', '--segment',
                           'label=music,duration=180,music=82', '--limiter', '-2', '--json')
        self.assertEqual((code, json.loads(out)), (0, day(TOOLS, MUSIC, limiter_dbfs=-2)))

    def test_segments_and_a_session_are_refused(self):
        for argv in (('--music-spl', '80'), ('--duration', '5'), ('--ambient-preset', 'router'), ('--nrr', '20')):
            self.assertIn('cannot be given together with segments',
                          self.error('--segment', 'duration=5,music=80', *argv))

    def test_the_last_of_a_repeated_option_counts(self):
        out = run(*self.ARGS, '--music-spl', '70', '--json')[1]
        self.assertEqual(json.loads(out)['segments'][0]['music_spl_dba'], 70)

    def test_invalid_segments(self):
        for text, name in (('duration=5', 'segments[0].music_spl_dba'), ('music=80', 'segments[0].duration_min'),
                           ('music=nan,duration=5', 'segments[0].music_spl_dba'),
                           ('music=80,duration=-5', 'segments[0].duration_min'),
                           ('preset=x,duration=5', 'segments[0].ambient_preset'), ('x', 'segment'), ('', 'segment')):
            with self.subTest(text=text):
                self.assertTrue(self.error('--segment', text).startswith(f'error: {name}:'))

    def test_invalid_values(self):
        for name, *argv in (('music_spl_dba', '--music-spl', 'nan'), ('music_spl_dba', '--music-spl', 'inf'),
                            ('music_spl_dba', '--music-spl', '141'), ('ambient_spl_dba', '--ambient-spl', '-1'),
                            ('duration_min', '--duration', '0'), ('duration_min', '--duration', '-5'),
                            ('peak_spl_db', '--peak', '195'), ('nrr', '--nrr', '41'), ('nrr', '--hpd-type', 'earmuff'),
                            ('limiter_dbfs', '--limiter', '0'), ('limiter_dbfs', '--limiter', '-12.5'),
                            ('hpd_type', '--nrr', '20', '--hpd-type', 'x'),
                            ('hpd_type', '--nrr', '20', '--derating', 'niosh'),
                            ('derating', '--nrr', '20', '--derating', 'x'),
                            ('nrr_earplug', '--nrr', '20', '--nrr-earplug', '20'),
                            ('ambient_preset', '--ambient-preset', 'x')):
            with self.subTest(argv=argv):
                self.assertTrue(self.error(*self.ARGS, *argv).startswith(f'error: {name}:'))

    def test_invalid_values_as_json(self):
        code, out, err = run('--music-spl', '200', '--duration', '5', '--json')
        payload = json.loads(out)
        self.assertEqual((code, set(payload), payload['code']), (2, {'code', 'message'}, 'invalid_argument'))
        self.assertEqual(err, f"error: {payload['message']}\n")

    def test_missing_values(self):
        for argv in ((), self.ARGS[:2], self.ARGS[2:]):
            self.assertIn('is required', self.error(*argv))

    def test_wrong_arguments(self):
        for argv in (('--music-spl', 'abc'), ('--unknown',), ('--dur', '5'), ('extra',), ('--nrr',),
                     ('--limiter', '-inf'), ('two\nlines',)):
            with self.subTest(argv=argv):
                self.error(*self.ARGS, *argv)

    def test_list_presets(self):
        code, out, err = run('--list-presets')
        self.assertEqual((code, err, len(out.splitlines())), (0, '', len(PRESETS) + 1))
        for name, (level, peak) in PRESETS.items():
            self.assertRegex(out, rf'(?m)^  {name} +{level} dBA, peak +{peak} dB  \S')

    def test_list_presets_as_json(self):
        code, out, _ = run('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, hs.list_presets()))

    def test_text(self):
        out = run('--segment', 'label=tools,duration=30,ambient=94', '--segment',
                  'label=music,duration=180,music=82')[1]
        for part in ('tools: 30 min, 94.0 dBA, 94.0 dBA at the ear, NIOSH dose 50.0 %', 'NIOSH dose         68.8 %',
                     'OSHA PEL dose', 'OSHA action level', 'WHO week', 'Playback           180 min, at most 240 min',
                     'Music below 100 %', 'not possible', '[warn] niosh_dose', 'Recommendations:', 'Assumptions:',
                     'Read-only'):
            self.assertIn(part, out)

    def test_text_without_music(self):
        self.assertNotIn('Playback', run('--ambient-spl', '70', '--duration', '60')[1])

    def test_help(self):
        code, out, _ = run('--help')
        self.assertEqual(code, 0)
        for part in ('Exit status', '--segment', '--list-presets', '--nrr-earplug', *hs.SEGMENT_KEYS):
            self.assertIn(part, out)

    def test_as_a_module(self):
        done = self.module(*self.ARGS, '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout), done.stderr),
                         (0, audit(music_spl_dba=80, duration_min=60), ''))

    def test_exit_status_as_a_module(self):
        self.assertEqual(self.module('--ambient-spl', '101', '--duration', '1').returncode, 1)
        done = self.module('--ambient-preset', 'unknown', '--duration', '1')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: ambient_preset:'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_imports(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(names, {'argparse', 'dataclasses', 'json', 'math', 'sys'})
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertFalse([node for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)])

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

    def test_the_docstring_has_the_formulas(self):
        text = ' '.join(hs.__doc__.split())
        for part in ('T_max = 8 / 2^((L - 85) / 3)', 'T_max = 8 / 2^((L - 90) / 5)', 'T_max = 8 / 2^((L - 85) / 5)',
                     '85 + 3 log2(dose / 100)', '80 dBA for 40 hours a week', 'max(0, (NRR - 7) / 2)',
                     '240 min', '-12.0 to -0.1 dBFS'):
            self.assertIn(part, text)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'hearing_safety_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
