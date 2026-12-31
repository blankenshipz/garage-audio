"""SPL exposure, hearing dose and listening fatigue engine. Synthetic: no audio device, network or host is used."""
import contextlib
import copy
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import listening_fatigue_hearing_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.listening_fatigue_hearing_engine'
GUIDE = ROOT / 'docs/listening-fatigue-hearing-engine.md'
ARCHIVE = ROOT / 'vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz'
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', '', [], {}, 1j)
WARNING_PRESETS = {'woodshop-dust-collector-day', 'high-spl-garage-party', 'harsh-horn-tweeter-fatigue',
                   'home-gym-hiit-session'}
UNSAFE = 'unsafe-overdose-violation'


def day(*segments, **values):
    return {'segments': list(segments), **values}


def music(level=70.0, minutes=60.0, **values):
    return {'duration_min': minutes, 'music_spl_dba': level, **values}


def noise(level=70.0, minutes=60.0, **values):
    return {'duration_min': minutes, 'ambient_spl_dba': level, **values}


def dsp(layout='stereo', **values):
    return day(music(), dsp={'layout': layout, **values})


def run(*args, stdin=''):
    """(exit code, stdout, stderr) of the command in this process."""
    out, err, old = io.StringIO(), io.StringIO(), sys.stdin
    sys.stdin = io.TextIOWrapper(io.BytesIO(stdin if isinstance(stdin, bytes) else stdin.encode()))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = engine.main(list(args))
            except SystemExit as stop:
                code = stop.code
    finally:
        sys.stdin = old
    return code, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise AssertionError(f'{name} in JSON')
    return json.loads(text, parse_constant=refuse)


def read_yaml(text):
    """The block YAML that the engine writes, read independently of its writer."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line and not line.startswith(('#', '---'))]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            result = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                result.append(item)
            return result, at
        result = {}
        while at < len(lines) and lines[at][0] == indent:
            key, _, value = lines[at][1].partition(':')
            at += 1
            if value:
                result[key] = json.loads(value)
            else:
                result[key], at = block(at, lines[at][0])
        return result, at

    result, end = block(0, 0)
    assert end == len(lines), lines[end]
    return result


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(engine.FatigueEngineError) as caught:
            function(*args, **kwargs)
        self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        self.assertNotIn('\n', caught.exception.message)
        return caught.exception


class DoseTests(Case):
    def test_niosh_allowed_hours(self):
        for level, hours in ((79, 32), (82, 16), (85, 8), (88, 4), (91, 2), (94, 1), (97, 0.5), (100, 0.25),
                             (103, 0.125), (106, 0.0625)):
            with self.subTest(level=level):
                self.assertEqual(engine.niosh_allowed_hours(level), hours)
                self.assertEqual(engine.niosh_dose_pct(level, 60), 100 / hours)

    def test_osha_pel_allowed_hours(self):
        for level, hours in ((90, 8), (95, 4), (100, 2), (105, 1), (110, 0.5), (115, 0.25)):
            with self.subTest(level=level):
                self.assertEqual(engine.osha_pel_allowed_hours(level), hours)
                self.assertEqual(engine.osha_pel_dose_pct(level, 60), 100 / hours)

    def test_osha_action_level_allowed_hours(self):
        for level, hours in ((80, 16), (85, 8), (90, 4), (95, 2), (100, 1), (105, 0.5)):
            with self.subTest(level=level):
                self.assertEqual(engine.osha_al_allowed_hours(level), hours)
                self.assertEqual(engine.osha_al_dose_pct(level, 60), 100 / hours)

    def test_a_full_shift_at_the_criterion_is_100_percent(self):
        for function, level in ((engine.niosh_dose_pct, 85), (engine.osha_pel_dose_pct, 90),
                                (engine.osha_al_dose_pct, 85)):
            with self.subTest(function=function.__name__):
                self.assertEqual(function(level, 480), 100)

    def test_osha_thresholds(self):
        for level in (0, 60, 79.99, 80, 85, 89.99, 90, 95):
            with self.subTest(level=level):
                self.assertEqual(engine.osha_pel_allowed_hours(level) is None, level < 90)
                self.assertEqual(engine.osha_al_allowed_hours(level) is None, level < 80)
                self.assertEqual(engine.osha_pel_dose_pct(level, 60) == 0, level < 90)
                self.assertEqual(engine.osha_al_dose_pct(level, 60) == 0, level < 80)

    def test_formulas_between_the_steps(self):
        for step in range(90, 111):
            level = step + 0.37
            with self.subTest(level=level):
                self.assertAlmostEqual(engine.niosh_dose_pct(level, 7), 100 * 7 / 480 * 2 ** ((level - 85) / 3), 8)
                self.assertAlmostEqual(engine.osha_pel_dose_pct(level, 7), 100 * 7 / 480 * 2 ** ((level - 90) / 5), 8)
                self.assertAlmostEqual(engine.osha_al_dose_pct(level, 7), 100 * 7 / 480 * 2 ** ((level - 85) / 5), 8)

    def test_an_exchange_doubles_the_dose(self):
        for function, exchange in ((engine.niosh_dose_pct, 3), (engine.osha_pel_dose_pct, 5),
                                   (engine.osha_al_dose_pct, 5)):
            for level in (90, 93.3, 101):
                with self.subTest(function=function.__name__, level=level):
                    self.assertAlmostEqual(function(level + exchange, 30), 2 * function(level, 30), 9)

    def test_energy_sum(self):
        for levels, wanted in (((80, 80), 83.0103), ((90,), 90), ((90, None), 90), ((70, 60), 70.4139),
                               ((0, 0), 3.0103), ((80,) * 10, 90)):
            with self.subTest(levels=levels):
                self.assertAlmostEqual(engine.combine_spl_dba(*levels), wanted, 4)
        self.refused('level_dba:', engine.combine_spl_dba, None)

    def test_invalid_numbers(self):
        for function in (engine.niosh_dose_pct, engine.osha_pel_dose_pct, engine.osha_al_dose_pct):
            for value in (*NOT_NUMBERS, None, -1, 161, 10 ** 400):
                with self.subTest(function=function.__name__, level=str(value)[:9]):
                    self.refused('level_dba:', function, value, 60)
            for value in (*NOT_NUMBERS, None, -0.01, 1440.01):
                with self.subTest(function=function.__name__, minutes=str(value)):
                    self.refused('duration_min:', function, 85, value)


class LimitTests(Case):
    """The hard limits, exactly on them and just outside, in the function and through a whole profile."""

    def test_boundaries(self):
        table = (
            ('limiter_dbfs', (-12.0, -0.1, -6), (-12.01, -0.09, 0, 1), lambda v: dsp(limiter_dbfs=v)),
            ('gain_db', (0.0, -0.01, -24), (0.01, 3, -24.01),
             lambda v: dsp(peq=[{'freq_hz': 3000, 'gain_db': v}])),
            ('sweep_dbfs', (-12.0, -30), (-11.99, 0), lambda v: dsp(sweep_dbfs=v)),
            ('identify_dbfs', (-20.0, -40), (-19.99, -12), lambda v: dsp(identify_dbfs=v)),
            ('tweeter_hpf_hz', (800, 800.0, 2500), (799.9, 0, -800, 10001), lambda v: dsp('biamp', tweeter_hpf_hz=v)),
            ('sub_delay_ms', (0, 20, 7.5), (-0.01, 20.01), lambda v: dsp('2.1', sub_delay_ms=v)),
            ('music_duration_min', (0, 240, 240.0), (-0.01, 240.01, 1000), lambda v: day(music(minutes=v))),
            ('duration_min', (0, 1440), (-0.01, 1440.01), lambda v: day(noise(minutes=v))))
        for name, good, bad, profile in table:
            for value in good:
                with self.subTest(name=name, good=value):
                    self.assertEqual(engine.check_number(name, value), value)
                    engine.validate_profile(profile(value))
            for value in (*bad, *NOT_NUMBERS):
                with self.subTest(name=name, bad=str(value)):
                    self.refused(name, engine.check_number, name, value)
                    error = self.refused('', engine.validate_profile, profile(value))
                    self.assertIn(name.replace('music_', '') + ':', error.message)

    def test_shelves_never_boost(self):
        for kind in engine.PEQ_TYPES:
            for gain in (0.01, 1, 12):
                with self.subTest(kind=kind, gain=gain):
                    self.refused('dsp.peq[0].gain_db:', engine.dsp_config,
                                 dsp(peq=[{'type': kind, 'freq_hz': 500, 'gain_db': gain}]))
        self.refused('eq[1].gain_db:', engine.assert_cut_only, [{'gain_db': 0}, {'gain_db': 0.01}])
        self.assertEqual(engine.assert_cut_only([]), [])

    def test_every_number_of_a_profile_is_checked(self):
        for name in ('measured_dba', 'measured_dbc', 'crest_factor_db', 'peak_dbfs', 'rms_dbfs',
                     'harshness_excess_db', 'target_dba', 'target_slope_db_per_oct'):
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)):
                    self.refused(f'{name}:', engine.analyze, day(music(), **{name: value}))

    def test_every_level_of_a_segment_is_checked(self):
        for name in ('music_spl_dba', 'ambient_spl_dba'):
            for value in (*NOT_NUMBERS, -1, 140.1):
                with self.subTest(name=name, value=str(value)):
                    self.refused(f'segments[0].{name}:', engine.budget, day({'duration_min': 5, name: value}))

    def test_music_of_the_day_is_capped(self):
        engine.budget(day(music(minutes=120), music(minutes=120), noise(minutes=1200)))
        self.refused('segments:', engine.budget, day(music(minutes=120), music(minutes=120.01)))
        self.refused('segments:', engine.budget, day(music(minutes=240), noise(minutes=1200.01)))

    def test_the_caps_have_no_slack(self):
        for minutes in (240 + 1e-9, 240.0000001, math.nextafter(240, 300)):
            with self.subTest(minutes=minutes):
                self.refused('segments[0].duration_min:', engine.budget, day(music(minutes=minutes)))
        for extra in (1e-9, 5e-10, 1e-13, 1e-300, 5e-324):
            with self.subTest(extra=extra):
                self.refused('segments: all music', engine.budget, day(music(minutes=240), music(minutes=extra)))
                self.refused('segments: the day', engine.budget, day(noise(minutes=1440), noise(minutes=extra)))
        # Decimal durations add up as they are written, without a rounding error of floats.
        engine.budget(day(*[music(minutes=2.4)] * 100))
        engine.budget(day(music(minutes=100.1), music(minutes=99.7), music(minutes=40.2)))

    def test_a_shelf_with_a_high_q_is_refused(self):
        for kind in ('Lowshelf', 'Highshelf'):
            for q in (0.7072, 0.71, 1, 10):
                with self.subTest(kind=kind, q=q):
                    self.refused('dsp.peq[0].q:', engine.analyze,
                                 dsp(peq=[{'type': kind, 'freq_hz': 500, 'q': q, 'gain_db': -6}]))
            for q in (0.1, 0.5, 0.7071):
                for gain in (0, -0.1, -24):
                    with self.subTest(kind=kind, q=q, gain=gain):
                        peq = [{'type': kind, 'freq_hz': freq, 'q': q, 'gain_db': gain} for freq in (10, 500, 20000)]
                        self.assertEqual(engine.dsp_config(dsp(peq=peq))['lint'],
                                         {'verdict': 'pass', 'warnings': 0, 'options': {'speaker_mode': 'stereo'}})
        engine.dsp_config(dsp(peq=[{'freq_hz': 500, 'q': 10, 'gain_db': -24}]))

    def test_structure(self):
        for start, profile in (
                ('profile:', []), ('profile:', None), ('segments:', {}), ('segments:', day()),
                ('segments:', {'segments': {}}), ('segments:', day(*[noise(minutes=1)] * 101)),
                ('segments[0]:', day(3)), ('segments[0]:', day({'duration_min': 5})),
                ('segments[0].duration_min:', day({'music_spl_dba': 70})), ('profile: unknown', day(music(), boost=3)),
                ('segments[0]: unknown', day(music(gain=3))), ('segments[0].label:', day(music(label=''))),
                ('segments[0].label:', day(music(label='a\nb'))), ('segments[0].label:', day(music(label='\ud800'))),
                ('label:', day(music(), label='x' * 81)), ('label:', day(music(), label=7)),
                ('segments[0].ambient_preset:', day(noise(ambient_preset='router'))),
                ('segments[0].ambient_preset:', day({'duration_min': 5, 'ambient_preset': 'rocket'})),
                ('segments[0].ambient_preset:', day({'duration_min': 5, 'ambient_preset': ['router']})),
                ('measured_dbc:', day(music(), measured_dba=70)), ('measured_dba:', day(music(), measured_dbc=70)),
                ('rms_dbfs:', day(music(), peak_dbfs=-1)), ('peak_dbfs:', day(music(), peak_dbfs=-9, rms_dbfs=-3)),
                ('crest_factor_db:', day(music(), crest_factor_db=9, peak_dbfs=-1, rms_dbfs=-9)),
                ('harshness_excess_db:', day(music(), harshness_excess_db=1, spectrum=[]))):
            with self.subTest(start=start, profile=ascii(profile)[:80]):
                self.refused(start, engine.analyze, profile)

    def test_structure_of_the_dsp(self):
        for start, value in (
                ('dsp:', []), ('dsp: unknown', {'boost': 1}), ('dsp.layout:', {'layout': 'quad'}),
                ('dsp.layout:', {'layout': 2.1}), ('dsp.sample_rate_hz:', {'sample_rate_hz': 48000.0}),
                ('dsp.sample_rate_hz:', {'sample_rate_hz': True}), ('dsp.sample_rate_hz:', {'sample_rate_hz': 8000}),
                ('dsp.tweeter_hpf_hz:', {'tweeter_hpf_hz': 2000}), ('dsp.sub_delay_ms:', {'sub_delay_ms': 2}),
                ('dsp.peq:', {'peq': {}}), ('dsp.peq:', {'peq': [{}] * 17}), ('dsp.peq[0].freq_hz:', {'peq': [{}]}),
                ('dsp.peq[0].freq_hz:', {'peq': [{'freq_hz': 20001, 'gain_db': -1}]}),
                ('dsp.peq[0].type:', {'peq': [{'type': 'Notch', 'freq_hz': 100, 'gain_db': -1}]}),
                ('dsp.peq[0].q:', {'peq': [{'freq_hz': 100, 'gain_db': -1, 'q': 0}]})):
            with self.subTest(start=start, value=str(value)[:80]):
                self.refused(start, engine.dsp_config, day(music(), dsp=value))


class BudgetTests(Case):
    def test_segments_add_up(self):
        found = engine.budget(day(noise(85, 120), noise(91, 30), noise(95, 24), music(88, 60)))['budget']
        self.assertAlmostEqual(found['niosh_dose_pct'], 25 + 25 + engine.niosh_dose_pct(95, 24) + 25, 5)
        self.assertAlmostEqual(found['osha_pel_dose_pct'], engine.osha_pel_dose_pct(91, 30) + 10, 5)
        for name in ('niosh_dose_pct', 'osha_pel_dose_pct', 'osha_al_dose_pct'):
            self.assertAlmostEqual(found[name], sum(item[name] for item in found['segments']), 4)
        self.assertEqual((found['total_min'], found['music_min'], found['music_cap_left_min']), (234, 60, 180))

    def test_music_and_ambient_are_added_as_energy(self):
        for level, ambient in ((80, 80), (85, 75), (70, 90)):
            with self.subTest(level=level, ambient=ambient):
                item = engine.budget(day(music(level, 60, ambient_spl_dba=ambient)))['budget']['segments'][0]
                wanted = 10 * math.log10(10 ** (level / 10) + 10 ** (ambient / 10))
                self.assertAlmostEqual(item['total_spl_dba'], wanted, 5)
                self.assertAlmostEqual(item['niosh_dose_pct'], engine.niosh_dose_pct(wanted, 60), 5)

    def test_splitting_a_segment_changes_nothing(self):
        whole = engine.budget(day(music(87, 200)))['budget']
        parts = engine.budget(day(*[music(87, 50)] * 4))['budget']
        for name in ('niosh_dose_pct', 'osha_al_dose_pct', 'max_music_dba', 'remaining_music', 'niosh_twa_dba'):
            with self.subTest(name=name):
                self.assertEqual(whole[name], parts[name])

    def test_ambient_presets(self):
        self.assertGreaterEqual(len(engine.AMBIENT_PRESETS), 8)
        for name, level in engine.AMBIENT_PRESETS.items():
            with self.subTest(name=name):
                item = engine.budget(day({'duration_min': 1, 'ambient_preset': name}))['budget']['segments'][0]
                self.assertEqual((item['ambient_spl_dba'], item['total_spl_dba']), (level, level))

    def test_twa(self):
        for level in (70, 85, 94):
            with self.subTest(level=level):
                self.assertEqual(engine.budget(day(noise(level, 480)))['budget']['niosh_twa_dba'], level)
        self.assertEqual(engine.budget(day(noise(80, 0)))['budget']['niosh_twa_dba'], 0)

    def test_verdict_at_the_limits(self):
        for level, minutes, verdict in ((85, 480, 'FAIL'), (85, 479.9, 'WARN'), (85, 240, 'WARN'),
                                        (85, 239.9, 'PASS'), (85.1, 1, 'WARN'), (100, 1, 'WARN'),
                                        (100.1, 1, 'FAIL'), (100, 15, 'FAIL'), (0, 1440, 'PASS'), (110, 0, 'PASS')):
            with self.subTest(level=level, minutes=minutes):
                self.assertEqual(engine.budget(day(noise(level, minutes)))['verdict'], verdict)

    def test_remaining_music_is_safe_and_the_longest(self):
        for before in (0, 60, 240, 400, 479):
            for target in (70, 80, 85, 88, 94, 100):
                with self.subTest(before=before, target=target):
                    segments = engine.validate_profile(day(noise(85, before)))['segments']
                    for limit in (100, 50):
                        found = engine.remaining_music_min(segments, target, limit)

                        def dose(minutes):
                            return before / 4.8 + engine.niosh_dose_pct(target, minutes)
                        self.assertTrue(0 <= found <= 240)
                        if before / 4.8 < limit:
                            self.assertLess(dose(found), limit)
                        else:
                            self.assertEqual(found, 0)
                        if found < 240:
                            self.assertGreaterEqual(dose(found + 0.1), limit - 1e-5)

    def test_remaining_music_respects_the_caps(self):
        for profile, wanted in ((day(music(50, 240)), 0), (day(music(50, 100)), 140), (day(noise(50, 1400)), 40),
                                (day(noise(50, 10)), 240), (day(music(50, 200), noise(50, 1230)), 10)):
            with self.subTest(wanted=wanted):
                left = engine.budget({**profile, 'target_dba': 60})['budget']['remaining_music']
                self.assertEqual(left, {'target_dba': 60, 'dose_100_min': wanted, 'dose_50_min': wanted})

    def test_added_music_is_accepted_and_below_the_caps(self):
        for minutes in (0.05, 139.95, 140.00000001, 139.99999999, 239.9, 239.99999999, 240):
            for other in (0, 1199.96, 1200):
                with self.subTest(minutes=minutes, other=other):
                    segments = [music(50, minutes), noise(40, other)]
                    found = engine.budget(day(*segments, target_dba=60))['budget']
                    left = found['remaining_music']['dose_100_min']
                    self.assertLessEqual(math.fsum((minutes, left)), 240)
                    again = engine.budget(day(*segments, music(60, left)))      # refused above a cap
                    self.assertLess(again['budget']['niosh_dose_pct'], 100)

    def test_no_level_is_advised_without_time_for_music(self):
        found = engine.budget(day(noise(40, 1440)))['budget']
        self.assertEqual(found['max_music_dba'], {'dose_100': None, 'dose_50': None})
        self.assertEqual(found['remaining_music'], {'target_dba': 80, 'dose_100_min': 0, 'dose_50_min': 0})

    def test_a_failed_day_always_has_advice(self):
        for profile in (day(noise(85, 480)), day(noise(82, 1000)), day(music(95, 240)), day(noise(99, 60), music())):
            with self.subTest(profile=profile):
                found = engine.budget(profile)
                self.assertEqual(found['verdict'], 'FAIL')
                self.assertTrue(found['recommendations'])

    def test_highest_music_level_is_safe_and_the_highest(self):
        for minutes in (1, 15, 60, 120, 240):
            for ambient in (None, 60, 80, 84):
                for tool in (0, 100, 230):
                    with self.subTest(minutes=minutes, ambient=ambient, tool=tool):
                        segments = engine.validate_profile(
                            day(music(70, minutes, ambient_spl_dba=ambient), noise(85, tool)))['segments']
                        for limit in (100, 50):
                            found = engine.max_safe_music_dba(segments, limit)

                            def usable(level):
                                ear = engine.combine_spl_dba(level, ambient)
                                return (engine.niosh_dose_pct(ear, minutes) + tool / 4.8 < limit - 1e-6
                                        and ear <= 100)
                            if found is None:
                                self.assertFalse(usable(0.0))
                            else:
                                self.assertTrue(usable(found))
                                self.assertFalse(usable(round(found + 0.1, 1)))

    def test_highest_music_level_known_values(self):
        for profile, wanted in ((day(music(70, 240)), 87.9), (day(music(70, 120)), 90.9), (day(music(70, 1)), 100),
                                (day(noise(40, 10)), 87.9), (day(noise(85, 480)), None),
                                (day(music(70, 1, ambient_spl_dba=101)), None)):
            with self.subTest(profile=profile):
                self.assertEqual(engine.budget(profile)['budget']['max_music_dba']['dose_100'], wanted)

    def test_volume_change_is_a_sufficient_cut(self):
        for levels in ((92, 84), (104, 80), (99, 99), (110, 60), (70, 60)):
            with self.subTest(levels=levels):
                profile = day(music(levels[0], 60), music(levels[1], 120), noise(85, 60))
                cut = engine.budget(profile)['budget']['music_volume_change_db']
                self.assertLessEqual(cut, 0)

                def verdict(change):
                    return engine.budget(day(music(levels[0] + change, 60), music(levels[1] + change, 120),
                                             noise(85, 60)))['verdict']
                self.assertNotEqual(verdict(cut), 'FAIL')
                if cut < 0:
                    self.assertEqual(verdict(cut + 0.1), 'FAIL')

    def test_volume_change_without_a_solution_or_music(self):
        for profile, wanted in ((day(noise(100, 60)), 0), (day(noise(100, 60), music()), None),
                                (day(music(70, 5, ambient_spl_dba=101)), None), (day(noise(), music(120, 0)), 0)):
            with self.subTest(wanted=wanted):
                self.assertEqual(engine.budget(profile)['budget']['music_volume_change_db'], wanted)


class DiagnosticTests(Case):
    def test_bass_ratio(self):
        for ratio, name, status in ((-3, 'balanced', 'PASS'), (0, 'balanced', 'PASS'), (4.99, 'balanced', 'PASS'),
                                    (5, 'moderate_bass', 'PASS'), (9.99, 'moderate_bass', 'PASS'),
                                    (10, 'heavy_sub_bass', 'WARN'), (15, 'heavy_sub_bass', 'WARN'),
                                    (15.01, 'excessive_sub_bass', 'FAIL'), (30, 'excessive_sub_bass', 'FAIL')):
            with self.subTest(ratio=ratio):
                found = engine.bass_ratio(80, 80 + ratio)
                self.assertEqual((found['value'], found['class'], found['status']), (ratio, name, status))
        self.refused('measured_dbc:', engine.bass_ratio, 80, 76.99)

    def test_harshness(self):
        for excess, name, status, score in ((-10, 'smooth', 'PASS', 0), (0, 'smooth', 'PASS', 0),
                                            (2.99, 'smooth', 'PASS', 49.8), (3, 'forward', 'WARN', 50),
                                            (5.99, 'forward', 'WARN', 99.8), (6, 'harsh', 'FAIL', 100),
                                            (20, 'harsh', 'FAIL', 100)):
            with self.subTest(excess=excess):
                found = engine.harshness(excess)
                self.assertEqual((found['class'], found['status'], found['score']), (name, status, score))

    def test_crest_factor(self):
        for value, name, status in ((20, 'dynamic', 'PASS'), (12, 'dynamic', 'PASS'), (11.99, 'moderate', 'PASS'),
                                    (8, 'moderate', 'PASS'), (7.99, 'compressed', 'WARN'), (6, 'compressed', 'WARN'),
                                    (5.99, 'heavily_compressed', 'WARN'), (3, 'heavily_compressed', 'WARN'),
                                    (2.99, 'clipped', 'FAIL'), (0, 'clipped', 'FAIL')):
            with self.subTest(value=value):
                self.assertEqual((engine.crest_factor(value)['class'], engine.crest_factor(value)['status']),
                                 (name, status))
        self.assertAlmostEqual(engine.crest_factor_db(-0.1, -8.4), 8.3)

    def test_scores_rise_with_the_risk(self):
        for name, values in (('bass', [engine.bass_ratio(70, 70 + x / 2)['score'] for x in range(50)]),
                             ('harsh', [engine.harshness(x / 5)['score'] for x in range(-10, 50)]),
                             ('crest', [engine.crest_factor(x / 2)['score'] for x in range(40, -1, -1)]),
                             ('spl', [engine.spl_risk(x)['score'] for x in range(140)])):
            with self.subTest(name=name):
                self.assertEqual(values, sorted(values))
                self.assertEqual((values[0], values[-1]), (0, 100))

    def test_level_and_heat(self):
        for level, name, status in ((75, 'low', 'PASS'), (75.1, 'moderate', 'PASS'), (85, 'moderate', 'PASS'),
                                    (85.1, 'high', 'WARN'), (100, 'high', 'WARN'), (100.1, 'extreme', 'FAIL')):
            with self.subTest(level=level):
                self.assertEqual((engine.spl_risk(level)['class'], engine.spl_risk(level)['status']), (name, status))
        for level, crest, status in ((99.9, None, 'PASS'), (100, None, 'WARN'), (95, 8, 'PASS'), (95, 7.9, 'WARN'),
                                     (94.9, 3, 'PASS'), (100, 20, 'WARN')):
            with self.subTest(level=level, crest=crest):
                self.assertEqual(engine.driver_heat(level, crest)['status'], status)

    def test_spectrum_relative_to_the_slope(self):
        for slope in (0, -0.5, -1, -3):
            for excess in (-4, 0, 2.5, 7):
                with self.subTest(slope=slope, excess=excess):
                    points = [{'freq_hz': freq, 'level_db': 70 + slope * math.log2(freq / 1000)
                               + (excess if 2000 <= freq <= 5000 else 0)}
                              for freq in (100, 200, 400, 800, 1999, 2000, 3000, 5000, 5001, 8000, 10000, 15000)]
                    found = engine.spectral_harshness(points, slope)
                    self.assertAlmostEqual(found['excess_db'], excess, 5)
                    self.assertAlmostEqual(found['peak_excess_db'], excess, 5)

    def test_spectrum_peak_and_offset(self):
        def points(offset):
            return [{'freq_hz': freq, 'level_db': level + offset}
                    for freq, level in ((500, 0), (1000, 0), (2500, 1), (4000, 5), (8000, 0))]
        for offset in (-60, 0, 90):
            with self.subTest(offset=offset):
                self.assertEqual(engine.spectral_harshness(points(offset), 0),
                                 {'excess_db': 3, 'peak_excess_db': 5, 'peak_freq_hz': 4000})

    def test_spectrum_refusals(self):
        def points(*freqs):
            return [{'freq_hz': freq, 'level_db': 0} for freq in freqs]
        for start, value in (('spectrum:', []), ('spectrum:', 'abc'), ('spectrum: needs a', points(300, 600, 900)),
                             ('spectrum: needs 2', points(300, 2500, 3000)), ('spectrum[1].f', points(300, 300, 3000)),
                             ('spectrum[2].f', points(300, 600, 500)), ('spectrum[0]:', [1, 2, 3]),
                             ('spectrum[0].l', [{'freq_hz': 300}] * 3), ('spectrum[0].f', points(0, 300, 3000)),
                             ('spectrum[1].f', points(300, math.nan, 3000)), ('spectrum:', points(*range(20, 1045)))):
            with self.subTest(start=start):
                self.refused(start, engine.spectral_harshness, value)

    def test_verdict_is_the_worst_check(self):
        for values, verdict in (({}, 'PASS'), ({'harshness_excess_db': 3}, 'WARN'),
                                ({'harshness_excess_db': 6}, 'FAIL'),
                                ({'crest_factor_db': 7}, 'WARN'), ({'crest_factor_db': 2}, 'FAIL'),
                                ({'measured_dba': 60, 'measured_dbc': 72}, 'WARN'),
                                ({'measured_dba': 60, 'measured_dbc': 76}, 'FAIL'),
                                ({'crest_factor_db': 7, 'harshness_excess_db': 9}, 'FAIL')):
            with self.subTest(values=values):
                found = engine.analyze(day(music(), **values))
                self.assertEqual(found['verdict'], verdict)
                self.assertEqual(found['verdict'], engine.worst(item['status'] for item in found['checks'].values()))

    def test_missing_data_is_skipped(self):
        checks = engine.analyze(day(noise()))['checks']
        for name in ('bass_ratio', 'harshness', 'crest_factor', 'driver_heat'):
            with self.subTest(name=name):
                self.assertEqual((checks[name]['status'], checks[name]['value']), ('SKIPPED', None))

    def test_compare(self):
        quiet, loud = day(music(60)), day(music(99))
        for before, after, result, verdict in ((quiet, loud, 'riskier', 'FAIL'), (loud, quiet, 'safer', 'PASS'),
                                               (quiet, quiet, 'same', 'PASS')):
            with self.subTest(result=result):
                found = engine.compare(before, after)
                self.assertEqual((found['result'], found['verdict']), (result, verdict))
                self.assertEqual(found['metrics']['spl']['change'],
                                 after['segments'][0]['music_spl_dba'] - before['segments'][0]['music_spl_dba'])
                self.assertIsNone(found['metrics']['harshness']['change'])


class ConfigTests(Case):
    """Profiles of every layout, linted and checked by the real CamillaDSP."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        binary = shutil.which('camilladsp') or os.environ.get('GARAGE_AUDIO_TEST_CAMILLADSP')
        if not binary and ARCHIVE.is_file():
            with tarfile.open(ARCHIVE) as archive:
                binary = Path(cls.folder.name) / 'camilladsp'
                binary.write_bytes(archive.extractfile('camilladsp').read())
            binary.chmod(0o755)
        cls.binary = binary and str(binary)

    @staticmethod
    def profiles():
        yield from engine.PRESETS.items()
        cuts = [{'type': kind, 'freq_hz': freq, 'q': 0.7, 'gain_db': -6}
                for kind, freq in (('Lowshelf', 90), ('Peaking', 3000), ('Highshelf', 9000))]
        for rate in engine.SAMPLE_RATES:
            for layout, values in (('stereo', {}), ('2.1', {'sub_delay_ms': 20, 'sub_lpf_hz': 100}),
                                   ('biamp', {'tweeter_hpf_hz': 800})):
                yield f'{layout}-{rate}', dsp(layout, sample_rate_hz=rate, limiter_dbfs=-0.1, peq=cuts, **values)

    def test_linter(self):
        for name, profile in self.profiles():
            with self.subTest(name=name):
                found = engine.dsp_config(profile)
                config, layout = found['config'], found['layout']
                options = {'tweeter_channels': [0, 1]} if layout == 'biamp' else {}
                lint = lint_dsp_config(config, speaker_mode=layout, **options)
                self.assertEqual((lint['verdict'], lint['warnings'], lint['violations']), ('pass', [], []))

    def test_yaml_is_the_configuration(self):
        for name, profile in self.profiles():
            with self.subTest(name=name):
                found = engine.dsp_config(profile)
                self.assertEqual(read_yaml(found['yaml']), found['config'])

    def test_protection_in_every_configuration(self):
        for name, profile in self.profiles():
            with self.subTest(name=name):
                config = engine.dsp_config(profile)['config']
                for item in config['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                    if item['type'] == 'Limiter':
                        self.assertTrue(-12 <= item['parameters']['clip_limit'] <= -0.1)
                    if item['type'] == 'Delay':
                        self.assertTrue(0 <= item['parameters']['delay'] <= 20)
                limited = set()
                for step in config['pipeline']:
                    if step['type'] == 'Filter' and step['names'][-1] == 'output_limiter':
                        limited.update(step['channels'])
                self.assertEqual(limited, set(range(config['devices']['playback']['channels'])))
                if 'tweeter_left' in config.get('mixers', {}).get('outputs', {}).get('labels', ()):
                    tweeter = config['filters']['tweeter_highpass']['parameters']
                    self.assertEqual(tweeter['type'], 'LinkwitzRileyHighpass')
                    self.assertGreaterEqual(tweeter['freq'], 800)
                    self.assertIn({'type': 'Filter', 'channels': [0, 1],
                                   'names': ['tweeter_highpass', 'output_limiter']}, config['pipeline'])

    def test_camilladsp_accepts_every_configuration(self):
        if not self.binary:
            self.skipTest('CamillaDSP is not available')
        version = subprocess.run([self.binary, '--version'], capture_output=True, text=True, timeout=30)
        self.assertIn('4.1.3', version.stdout)
        for name, profile in self.profiles():
            with self.subTest(name=name):
                path = Path(self.folder.name) / 'config.yml'
                path.write_text(engine.dsp_config(profile)['yaml'], encoding='utf-8')
                done = subprocess.run([self.binary, '--check', str(path)], capture_output=True, text=True, timeout=30)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn('Config is valid', done.stdout + done.stderr)

    def test_limiter_follows_the_volume_inside_its_limits(self):
        for level, stated, cut, limiter in ((70, -1, 0, -1), (93, -1, -5.1, -6.1), (120, -0.1, -32.1, -12)):
            with self.subTest(level=level):
                found = engine.analyze(day(music(level, 240), dsp={'limiter_dbfs': stated}))['protection']
                self.assertEqual((found['volume_change_db'], found['limiter_dbfs']), (cut, limiter))

    def test_the_limiter_is_never_above_the_stated_one(self):
        for stated in (-0.1, -0.1049, -1.004, -1.005, -3.333, -11.999, -12):
            for level in (60, 95):
                with self.subTest(stated=stated, level=level):
                    found = engine.analyze(day(music(level, 240), dsp={'limiter_dbfs': stated}))['protection']
                    self.assertLessEqual(found['limiter_dbfs'], stated)
                    self.assertTrue(-12 <= found['limiter_dbfs'] <= -0.1)
                    if level == 60:
                        self.assertGreater(found['limiter_dbfs'], stated - 0.011)

    def test_yaml_numbers_have_no_exponent(self):
        peq = [{'freq_hz': 100, 'gain_db': -1e-7}, {'freq_hz': 99, 'gain_db': -0.0}]
        profile = dsp('2.1', sub_delay_ms=1e-5, peq=peq)
        found = engine.dsp_config(profile)
        self.assertIn('delay: 0.00001\n', found['yaml'])
        self.assertIn('gain: -0.0000001\n', found['yaml'])
        self.assertNotRegex(found['yaml'], r'\d[eE][-+]?\d|: -0\.0\n')
        self.assertEqual(read_yaml(found['yaml']), found['config'])
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                self.refused('yaml:', engine.to_yaml, {'gain': value})

    def test_yaml_quotes_texts(self):
        for text in ('no', '1e3', 'a: b', '# c', "it's", '"', '\\', '- x', 'a\nb', '~', ''):
            with self.subTest(text=text):
                line = engine.to_yaml({'device': text})
                self.assertNotIn('\n', line)
                self.assertEqual(json.loads(line.removeprefix('device: ')), text)

    def test_relief_is_only_a_cut_where_it_is_needed(self):
        for values, kinds in (({}, []), ({'harshness_excess_db': 2.9}, []), ({'harshness_excess_db': 4}, ['Peaking']),
                              ({'harshness_excess_db': 40}, ['Peaking']),
                              ({'measured_dba': 60, 'measured_dbc': 70}, ['Lowshelf']),
                              ({'measured_dba': 60, 'measured_dbc': 99}, ['Lowshelf']), ({'crest_factor_db': 5}, [])):
            with self.subTest(values=values):
                found = engine.analyze(day(music(), **values))['protection']['relief_eq']
                self.assertEqual([item['type'] for item in found], kinds)
                self.assertTrue(all(-6 <= item['gain_db'] < 0 for item in found))

    def test_no_configuration_for_a_day_without_a_safe_level(self):
        error = self.refused('segments:', engine.dsp_config, day(music(), noise(100, 60)))
        self.assertEqual(error.code, 'no_safe_level')


class InputTests(Case):
    def test_refusals(self):
        deep = '[' * 33 + ']' * 33
        for name, data in (('empty', b''), ('text', b'hello'), ('nan', b'{"a": NaN}'), ('inf', b'[-Infinity]'),
                           ('duplicate', b'{"a": 1, "a": 2}'), ('nested duplicate', b'[{"a": 1, "a": 2}]'),
                           ('not utf-8', b'"\xff"'), ('deep', deep.encode()), ('very deep', b'[' * 900_000),
                           ('deep objects', b'{"a":' * 33), ('large', b' ' * (engine.MAX_INPUT_BYTES + 1)),
                           ('long number', b'1' * 5000), ('cut off', b'{"a": "')):
            with self.subTest(name=name):
                self.assertEqual(self.refused('input:', engine.parse_json, data).code, 'invalid_input')
                code, out, err = run('analyze', '--input', '-', stdin=data)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))

    def test_accepted(self):
        for data, wanted in ((b'[' * 32 + b']' * 32, None), (b'"[[[[\\"]]]]{{"', '[[[["]]]]{{'),
                             (b'[' + b'[],' * 100 + b'[]]', [[]] * 101),
                             (b'1' + b' ' * (engine.MAX_INPUT_BYTES - 1), 1)):
            with self.subTest(data=data[:20]):
                found = engine.parse_json(data)
                if wanted is not None:
                    self.assertEqual(found, wanted)

    def test_values_from_json(self):
        for text in ('1e999', '-1', 'true', '"70"', '[]', '{}', '1' + '0' * 400):
            with self.subTest(text=text[:10]):
                data = '{"segments": [{"duration_min": 5, "music_spl_dba": %s}]}' % text
                code, out, err = run('analyze', '--input', '-', stdin=data)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: segments[0].music_spl_dba: '), err)

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'day.json'
            path.write_text(json.dumps(engine.PRESETS['late-night-low-level']), encoding='utf-8')
            before = path.read_bytes()
            for action in ('analyze', 'budget', 'dsp-config'):
                with self.subTest(action=action):
                    self.assertEqual(run(action, '--input', str(path)), run(action, '--preset', 'late-night-low-level'))
            self.assertEqual((path.read_bytes(), os.listdir(folder)), (before, ['day.json']))
            for name in (folder, str(Path(folder) / 'missing'), 'a\0b'):
                with self.subTest(name=ascii(name)[-9:]):
                    code, out, err = run('budget', '--input', name)
                    self.assertEqual((code, out), (2, ''))
                    self.assertTrue(err.startswith('error: input: cannot be read ('), err)
                    self.assertNotIn(folder, err)


class PresetTests(Case):
    def test_required_presets(self):
        for name in ('morning-workshop-background', 'woodshop-dust-collector-day', 'high-spl-garage-party',
                     'harsh-horn-tweeter-fatigue', 'home-gym-hiit-session', 'driveway-open-door-session',
                     'late-night-low-level', UNSAFE):
            with self.subTest(name=name):
                self.assertIn(name, engine.PRESETS)

    def test_verdicts(self):
        for name, profile in engine.PRESETS.items():
            with self.subTest(name=name):
                before = copy.deepcopy(profile)
                wanted = 'FAIL' if name == UNSAFE else 'WARN' if name in WARNING_PRESETS else 'PASS'
                self.assertEqual(engine.analyze(profile)['verdict'], wanted)
                self.assertEqual(profile, before)

    def test_a_preset_is_a_copy(self):
        engine.get_preset(UNSAFE)['segments'].clear()
        self.assertTrue(engine.PRESETS[UNSAFE]['segments'])


class CommandTests(Case):
    def test_presets_in_every_command(self):
        for name in engine.PRESETS:
            for action in ('analyze', 'budget', 'dsp-config', 'presets'):
                with self.subTest(name=name, action=action):
                    wanted = 1 if name == UNSAFE and action in ('analyze', 'budget') else 0
                    code, out, err = run(action, '--preset', name)
                    self.assertEqual((code, err), (wanted, ''))
                    self.assertTrue(out.endswith('\n'))
                    self.assertEqual(run(action, '--preset', name)[1], out)
                    code, out, err = run(action, '--preset', name, '--json')
                    self.assertEqual((code, err), (wanted, ''))
                    found = strict_json(out)
                    self.assertEqual((found['action'], found['read_only'], found['schema_version']), (action, True, 1))

    def test_all(self):
        for action, code, key in (('analyze', 1, 'reports'), ('budget', 1, 'reports'), ('dsp-config', 0, 'reports'),
                                  ('compare', 1, 'rows'), ('presets', 0, 'presets')):
            with self.subTest(action=action):
                found = run(action, '--all', '--json')
                self.assertEqual((found[0], found[2]), (code, ''))
                self.assertEqual(len(strict_json(found[1])[key]), len(engine.PRESETS))
                text = run(action, '--all')
                self.assertEqual(text[0], code)
                self.assertTrue(all(name in text[1] for name in engine.PRESETS))

    def test_listing(self):
        found = strict_json(run('presets', '--json')[1])
        self.assertNotIn('profile', found['presets'][0])
        self.assertEqual(strict_json(run('presets', '--all', '--json')[1])['presets'][0]['profile'],
                         next(iter(engine.PRESETS.values())))

    def test_thresholds(self):
        self.assertEqual(run('thresholds')[0], 0)
        found = strict_json(run('thresholds', '--json')[1])
        for name, value in (('limiter_min_dbfs', -12), ('limiter_max_dbfs', -0.1), ('eq_gain_max_db', 0),
                            ('sweep_max_dbfs', -12), ('identify_max_dbfs', -20), ('tweeter_hpf_min_hz', 800),
                            ('sub_delay_min_ms', 0), ('sub_delay_max_ms', 20), ('playback_max_min', 240),
                            ('shelf_q_max', 0.7071)):
            with self.subTest(name=name):
                self.assertEqual(found['safety'][name], value)

    def test_compare(self):
        quiet = 'late-night-low-level'
        for pair, code, result in (((quiet, UNSAFE), 1, 'riskier'), ((UNSAFE, quiet), 0, 'safer')):
            with self.subTest(pair=pair):
                found = run('compare', '--preset', pair[0], '--preset', pair[1], '--json')
                self.assertEqual((found[0], strict_json(found[1])['result']), (code, result))
                both = json.dumps({'before': engine.PRESETS[pair[0]], 'after': engine.PRESETS[pair[1]]})
                self.assertEqual(run('compare', '--input', '-', '--json', stdin=both), found)
                self.assertIn(f'Result: {result}', run('compare', '--input', '-', stdin=both)[1])

    def test_options_make_a_day(self):
        wanted = engine.analyze(day(music(82, 90, ambient_spl_dba=60, label='session'), crest_factor_db=9))
        found = run('analyze', '--music-spl-dba', '82', '--ambient-spl-dba', '60', '--duration-min', '90',
                    '--crest-factor-db', '9', '--json')
        self.assertEqual((found[0], strict_json(found[1])), (0, wanted))
        found = run('budget', '--segment', 'saw,duration_min=5,ambient_preset=table_saw', '--segment',
                    'duration_min=60,music_spl_dba=75', '--target-dba', '70', '--json')
        wanted = engine.budget(day({'label': 'saw', 'duration_min': 5, 'ambient_preset': 'table_saw'},
                                   music(75), target_dba=70))
        self.assertEqual((found[0], strict_json(found[1])), (0, wanted))

    def test_dsp_options(self):
        found = run('dsp-config', '--preset', 'biamp-critical-listening', '--tweeter-hpf-hz', '800', '--limiter-dbfs',
                    '-12', '--peq', 'Highshelf:9000:0.7:-2', '--sample-rate-hz', '96000', '--json')
        self.assertEqual(found[0], 0, found[2])
        config = strict_json(found[1])['config']
        self.assertEqual((config['devices']['samplerate'], config['filters']['tweeter_highpass']['parameters']['freq'],
                          config['filters']['output_limiter']['parameters']['clip_limit'],
                          config['filters']['peq_1']['parameters']['gain']), (96000, 800, -12, -2))

    def test_usage_errors(self):
        for args in ((), ('dance',), ('analyze', '--volume', '11'), ('analyze', '--duration-min', 'long'),
                     ('compare',), ('compare', '--all', '--preset', UNSAFE), ('analyze', '--preset'),
                     ('analyze', '--all', '--input', '-'), ('thresholds', '--all'), ('analyze', '--segment', 'a,b'),
                     ('analyze', '--segment', 'a,duration_min=x'), ('analyze', '--segment', 'a,label=b'),
                     ('dsp-config', '--peq', '3000:-3'), ('dsp-config', '--peq', 'Peaking:a:b:c'),
                     ('dsp-config', '--sample-rate-hz', '48000.5')):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))
                self.assertTrue(err.startswith('error: '))
                self.assertNotIn('usage', err)

    def test_invalid_values(self):
        night = ('--preset', 'late-night-low-level')
        for name, args in (
                ('preset', ('analyze', '--preset', 'nope')), ('preset', ('presets', '--preset', 'nope')),
                ('preset', ('compare', *night)), ('preset', ('compare', *night, '--preset', 'nope')),
                ('segments', ('analyze',)), ('dsp.limiter_dbfs', ('analyze', *night, '--limiter-dbfs', '0')),
                ('dsp.limiter_dbfs', ('dsp-config', *night, '--limiter-dbfs', 'nan')),
                ('dsp.sweep_dbfs', ('dsp-config', *night, '--sweep-dbfs', '-11.99')),
                ('dsp.identify_dbfs', ('dsp-config', *night, '--identify-dbfs', '-19.99')),
                ('dsp.peq[0].gain_db', ('dsp-config', *night, '--peq', 'Peaking:3000:1:0.01')),
                ('dsp.tweeter_hpf_hz', ('dsp-config', *night, '--layout', 'biamp', '--tweeter-hpf-hz', '799.9')),
                ('dsp.sub_delay_ms', ('dsp-config', *night, '--layout', '2.1', '--sub-delay-ms', '20.01')),
                ('duration_min', ('budget', *night, '--duration-min', '5')),
                ('segments[0].duration_min', ('budget', '--music-spl-dba', '70', '--duration-min', '240.01')),
                ('segments[0].duration_min', ('budget', '--music-spl-dba', '70', '--duration-min', '-1')),
                ('segments[0].music_spl_dba', ('budget', '--music-spl-dba', 'inf', '--duration-min', '5')),
                ('segments[0]', ('budget', '--segment', 'a,duration_min=5,boost=1')),
                ('target_dba', ('budget', '--all', '--target-dba', '70'))):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))
                self.assertTrue(err.startswith(f'error: {name}: '), err)
                code, out, err = run(*args, '--json')
                self.assertEqual((code, err), (2, ''))
                self.assertTrue(strict_json(out)['error']['message'].startswith(f'{name}: '))

    def test_help(self):
        for args in ((), ('analyze',), ('budget',), ('compare',), ('dsp-config',), ('presets',), ('thresholds',)):
            with self.subTest(args=args):
                code, out, err = run(*args, '--help')
                self.assertEqual((code, err), (0, ''))
                self.assertIn('usage: python3 -m ' + MODULE, out)


class ProcessTests(Case):
    """The command as its own process, with its real stdout."""

    @staticmethod
    def start(args, **options):
        return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, stdin=subprocess.DEVNULL, timeout=60,
                              **options)

    def test_closed_pipe_keeps_the_exit_code(self):
        for args, code in ((('analyze', '--preset', 'late-night-low-level'), 0), (('analyze', '--preset', UNSAFE), 1),
                           (('analyze', '--preset', UNSAFE, '--json'), 1), (('dsp-config', '--all', '--json'), 0),
                           (('analyze', '--all', '--json'), 1), (('budget', '--all'), 1), (('compare', '--all'), 1),
                           (('presets', '--all'), 0), (('thresholds',), 0), (('--help',), 0),
                           (('analyze', '--preset', 'nope', '--json'), 2),
                           (('budget', '--music-spl-dba', '70', '--duration-min', '241', '--json'), 2)):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)            # nobody reads, from the start
                try:
                    done = self.start(args, stdout=writer, stderr=subprocess.PIPE)
                finally:
                    os.close(writer)
                self.assertEqual((done.returncode, done.stderr), (code, b''))

    def test_closed_pipe_with_an_error_on_stderr(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.start(('analyze', '--preset', 'nope'), stdout=writer, stderr=subprocess.PIPE)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr.count(b'\n')), (2, 1))
        self.assertTrue(done.stderr.startswith(b'error: preset: '))

    def test_broken_stderr_keeps_the_exit_code(self):
        for args, code in ((('analyze', '--preset', 'nope'), 2), (('dance',), 2), ((), 2), (('thresholds',), 0),
                           (('analyze', '--preset', 'nope', '--json'), 2), (('budget', '--preset', UNSAFE), 1)):
            for both in (False, True):
                with self.subTest(args=args, both=both):
                    reader, writer = os.pipe()
                    os.close(reader)
                    try:
                        done = self.start(args, stdout=writer if both else subprocess.PIPE, stderr=writer)
                    finally:
                        os.close(writer)
                    self.assertEqual(done.returncode, code)
                    if not both and '--json' not in args and code == 2:
                        self.assertEqual(done.stdout, b'')

    @unittest.skipUnless(os.name == 'posix', 'needs a POSIX shell')
    def test_streams_closed_before_the_start(self):
        for args, code in ((('analyze', '--preset', 'nope'), 2), (('dance',), 2), (('--help',), 0),
                           (('thresholds',), 0), (('compare', '--help'), 0), (('presets',), 0),
                           (('compare', '--all'), 1),
                           (('dsp-config', '--preset', UNSAFE), 0), (('analyze', '--preset', UNSAFE, '--json'), 1),
                           (('budget', '--input', '-'), 2)):
            for close in ('>&-', '2>&-', '<&- >&-'):
                with self.subTest(args=args, close=close):
                    done = subprocess.run(['sh', '-c', f'exec "$@" {close}', 'sh', sys.executable, '-m', MODULE, *args],
                                          cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
                    self.assertEqual(done.returncode, code)
                    self.assertNotIn(b'Traceback', done.stderr)
                    if close != '2>&-':
                        self.assertEqual((done.stdout, done.stderr.count(b'\n')), (b'', int(code == 2)))
                    elif code == 2:
                        self.assertEqual(done.stdout, b'')      # the message does not move to stdout

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX signals')
    def test_interrupt_is_silent(self):
        code = (f'import os, signal, sys; from {MODULE.rpartition(".")[0]} import {MODULE.rpartition(".")[2]} as e; '
                'e.read_input = lambda path: os.kill(os.getpid(), signal.SIGINT) or signal.pause(); '
                "sys.exit(e.main(['budget', '--input', '-']))")
        done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=60, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (130, b'', b''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk_is_reported(self):
        for args in (('thresholds',), ('analyze', '--preset', 'nope', '--json')):
            with self.subTest(args=args), open('/dev/full', 'wb') as full:
                done = self.start(args, stdout=full, stderr=subprocess.PIPE)
                self.assertEqual((done.returncode, done.stderr), (2, b'error: output: cannot be written\n'))

    def test_ascii_terminal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'day.json'
            path.write_text(json.dumps(day(music(label='Gar\u00e4ge \u266b'))), encoding='utf-8')
            done = self.start(('budget', '--input', str(path)), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
        self.assertEqual((done.returncode, done.stderr), (0, b''))
        self.assertIn(b'Gar\\xe4ge \\u266b', done.stdout)


class GuideTests(Case):
    """Every output in the guide is what its command prints."""
    WANTED = {'presets': 0, 'thresholds': 0, 'analyze --preset morning-workshop-background': 0,
              'budget --preset woodshop-dust-collector-day': 0, 'budget --input my-day.json': 0,
              'analyze --preset home-gym-hiit-session': 0, 'analyze --preset high-spl-garage-party': 0,
              'compare --preset high-spl-garage-party --preset late-night-low-level': 0,
              'dsp-config --preset harsh-horn-tweeter-fatigue': 0,
              'analyze --preset late-night-low-level --limiter-dbfs 0 --json': 2}

    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')
        cls.examples = dict(re.findall(rf'^```sh\npython3 -m {re.escape(MODULE)} ([^\n]*)\n```\n\n'
                                       r'```(?:text|yaml|json)\n(.*?)^```$', cls.text, re.M | re.S))

    def test_outputs_are_verbatim(self):
        self.assertEqual(set(self.examples), set(self.WANTED))
        with tempfile.TemporaryDirectory() as folder:
            own = re.search(r'`my-day\.json`:\n\n```json\n(.*?)^```$', self.text, re.M | re.S)[1]
            (Path(folder) / 'my-day.json').write_text(own, encoding='utf-8')
            for command, output in self.examples.items():
                with self.subTest(command=command):
                    done = subprocess.run([sys.executable, '-m', MODULE, *shlex.split(command)], cwd=folder, timeout=60,
                                          env={**os.environ, 'PYTHONPATH': str(ROOT)}, capture_output=True)
                    self.assertEqual((done.returncode, done.stderr), (self.WANTED[command], b''))
                    self.assertEqual(done.stdout.decode(), output)

    def test_other_commands_run(self):
        commands = re.findall(rf'^python3 -m {re.escape(MODULE)} ([a-z][^\n]*)$', self.text, re.M)
        self.assertGreater(len(commands), len(self.examples))
        for command in commands:
            if command not in self.examples:
                with self.subTest(command=command):
                    code, out, err = run(*shlex.split(command.partition(' > ')[0]))
                    self.assertEqual((code, err), (0, ''))
                    self.assertTrue(out)

    def test_table_of_allowed_minutes(self):
        rows = re.findall(r'^\| (\d+) dBA \| (\S+) \| (not counted|\S+) \| (\S+) \|$', self.text, re.M)
        self.assertGreaterEqual(len(rows), 10)
        for level, *cells in rows:
            with self.subTest(level=level):
                level = int(level)
                self.assertEqual(cells, [f'{480 / 2 ** ((level - 85) / 3):.1f}',
                                         f'{480 / 2 ** ((level - 90) / 5):.1f}' if level >= 90 else 'not counted',
                                         f'{480 / 2 ** ((level - 85) / 5):.1f}'])

    def test_every_option_and_error_code_is_there(self):
        for action in ('analyze', 'budget', 'compare', 'dsp-config', 'presets', 'thresholds'):
            self.assertIn(f'| `{action}` |', self.text)
            for option in re.findall(r'--[a-z][a-z-]+', run(action, '--help')[1]):
                with self.subTest(action=action, option=option):
                    self.assertIn(option, self.text)
        source = Path(engine.__file__).read_text(encoding='utf-8')
        for code in ('invalid_argument', *re.findall(r"FatigueEngineError\([^)]*?'([a-z]+_[a-z_]+)'\)", source)):
            with self.subTest(code=code):
                self.assertIn(f'`{code}`', self.text)


if __name__ == '__main__':
    unittest.main()
