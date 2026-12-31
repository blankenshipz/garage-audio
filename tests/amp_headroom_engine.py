"""The amplifier headroom engine: physics, diagnostics, limiter sizing, hard limits, YAML, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Expected values are worked
out here again from the formulas and not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/amp_headroom_engine.py.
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
import random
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
from garage_audio import amp_headroom_engine as ah
from garage_audio import audio_config
from garage_audio.dsp_linter import lint_dsp_config

MODULE = ROOT / 'garage_audio/amp_headroom_engine.py'
GUIDE = ROOT / 'docs/amp-headroom-engine.md'
NAN, INF = math.nan, math.inf
CODES = ('AMP_CLIPPING_RISK', 'PSU_CURRENT_STARVED', 'IMPEDANCE_TOO_LOW', 'SPEAKER_OVERPOWER_RISK',
         'TWEETER_CLIPPING_HAZARD')
GENRES = {'electronic_bass_8db': 8, 'rock_pop_10db': 10, 'podcast_speech_12db': 12, 'jazz_acoustic_14db': 14,
          'classical_movie_18db': 18}
# Status, and the severity of the five codes in their order.
PRESETS = {
    'crown_xls1502_garage_mains': ('PASS', 'PASS PASS PASS PASS PASS'),
    'tpa3255_48v_workshop_bookshelf': ('PASS', 'PASS PASS PASS PASS PASS'),
    'tpa3255_24v_starved_4ohm_fail': ('FAIL', 'FAIL FAIL PASS PASS FAIL'),
    'overpowered_amp_small_monitor_limiter': ('WARN', 'PASS PASS PASS WARN PASS'),
    'ported_15in_sub_bridged_amp': ('WARN', 'PASS PASS PASS WARN PASS'),
    'low_impedance_dip_fail': ('FAIL', 'PASS PASS FAIL PASS PASS'),
    'underpowered_clipping_tweeter_fail': ('FAIL', 'FAIL PASS PASS PASS FAIL'),
    'nearfield_studio_safe': ('PASS', 'PASS PASS PASS PASS PASS')}
EMITTABLE = [name for name, (status, _) in PRESETS.items() if status != 'FAIL']
REFUSED = [name for name in PRESETS if name not in EMITTABLE]
LIMITER_OK = [name for name in PRESETS if name != 'low_impedance_dip_fail']

# 100 W at 8 ohm and 200 W at 4 ohm (28.28 V), gain 20 dB: 2 V from the DAC ask for 20 V, which are 50 W.
BASE = {
    'amplifier': {'rated_watts_8ohm': 100, 'rated_watts_4ohm': 200, 'voltage_gain_db': 20},
    'speaker': {'sensitivity_db': 90, 'z_nom_ohm': 8, 'z_min_ohm': 6, 'rms_watts': 100, 'peak_watts': 400,
                'speaker_count': 1},
    'listening': {'target_spl_db': 90, 'listening_distance_m': 1}}
BRICK = {'psu_volts': 48, 'psu_amps': 10}


def data(**changes):
    """BASE with changes as section__field=value; ... removes a field."""
    found = copy.deepcopy(BASE)
    for key, value in changes.items():
        section, name = key.split('__')
        if value is ...:
            del found[section][name]
        else:
            found.setdefault(section, dict(BRICK) if section == 'psu' else {})[name] = value
    return found


def system(**changes):
    return ah.load_system(data(**changes))


def analyze(**changes):
    return ah.analyze_headroom(system(**changes))


def severity(report, code):
    found = [item.severity for item in report.findings if item.code == code]
    return found[0] if found else None


def parse_yaml(text):
    """The block YAML that the module writes: nested keys, one list of objects and flow lists of scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def scalar(text):
        if text.startswith('['):
            return [scalar(part.strip()) for part in text[1:-1].split(',')]
        if text in ('true', 'false'):
            return text == 'true'
        if re.fullmatch(r'-?\d+', text):
            return int(text)
        return float(text) if re.fullmatch(r'-?\d+\.\d+', text) else text

    def block(at, indent):
        if lines[at][1].startswith('- '):
            found = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                value, at = block(at, indent + 2)
                found.append(value)
            return found, at
        found = {}
        while at < len(lines) and lines[at][0] == indent:
            key, _, rest = lines[at][1].partition(':')
            if key in found:
                raise AssertionError(f'{key} twice')
            if rest:
                found[key], at = scalar(rest.strip()), at + 1
            else:
                found[key], at = block(at + 1, lines[at + 1][0])
        return found, at

    value, end = block(0, 0)
    if end != len(lines):
        raise AssertionError(f'cannot read line {lines[end]}')
    return value


def add(case, name, function, *args):
    """One more test method, so that every case is counted and named on its own."""
    name = 'test_' + re.sub(r'\W+', '_', str(name)).strip('_')
    if hasattr(case, name):
        raise AssertionError(f'{name} exists already')
    setattr(case, name, lambda self: function(self, *args))


class Case(unittest.TestCase):
    def near(self, found, wanted, places=6):
        self.assertAlmostEqual(found, wanted, places=places)

    def refused(self, start, function, *args, **values):
        with self.assertRaises(ah.AmpHeadroomError) as caught:
            function(*args, **values)
        self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        self.assertNotIsInstance(caught.exception, ah.UnsafeConfigError)
        return caught.exception


# ---- physics -------------------------------------------------------------------------------------
class AcousticsTests(Case):
    def test_two_volts_are_two_watts_at_4_ohm(self):
        self.near(ah.sensitivity_1w(90, 4, '2.83v_1m'), 90 - 3.0103, 4)

    def test_boundaries(self):
        self.assertEqual(ah.BOUNDARY_GAIN_DB,
                         {'free_space': 0.0, 'half_space_wall': 3.0, 'quarter_space_corner': 6.0})

    def test_everything_adds_up(self):
        found = ah.level_of_one_watt(system(
            speaker__sensitivity_db=87, speaker__sensitivity_ref='2.83v_1m', speaker__z_nom_ohm=4,
            speaker__z_min_ohm=3.2, speaker__speaker_count=2, speaker__boundary_gain='quarter_space_corner',
            listening__listening_distance_m=4))
        self.near(found, 87 - 3.0103 + 3.0103 + 6 - 12.0412, 4)

    def test_more_distance_is_never_louder(self):
        levels = [ah.distance_gain_db(value) for value in (0.1, 0.5, 1, 2, 5, 20, 100)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_genres(self):
        self.assertEqual(ah.GENRE_CREST_DB, GENRES)


def _sensitivity(self, ohm, level):
    self.near(ah.sensitivity_1w(level, ohm, '2.83v_1m'), level + 10 * math.log10(ohm / 8))
    self.assertEqual(ah.sensitivity_1w(level, ohm, '1w_1m'), level)


def _distance(self, distance):
    self.near(ah.distance_gain_db(distance), -20 * math.log10(distance))
    near, far = (ah.level_of_one_watt(system(listening__listening_distance_m=value)) for value in (1, distance))
    self.near(far - near, -20 * math.log10(distance))


def _summation(self, count):
    self.near(ah.summation_gain_db(count), 10 * math.log10(count))
    self.near(ah.summation_gain_db(count, 'coherent'), 20 * math.log10(count))


def _boundary(self, name, gain):
    self.near(ah.level_of_one_watt(system(speaker__boundary_gain=name)), 90 + gain)
    free, near = (analyze(speaker__boundary_gain=item).selected.headroom_db for item in ('free_space', name))
    self.near(near - free, gain)


for _ohm, _level in itertools.product((2, 4, 6, 8, 16), (84, 97.5)):
    add(AcousticsTests, f'sensitivity_{_ohm}_ohm_{_level}', _sensitivity, _ohm, _level)
for _value in (0.1, 0.5, 1, 1.5, 2, 3, 4, 10, 100):
    add(AcousticsTests, f'distance_{_value}', _distance, _value)
for _value in (1, 2, 3, 4, 8, 32):
    add(AcousticsTests, f'summation_{_value}', _summation, _value)
for _name, _value in (('free_space', 0), ('half_space_wall', 3), ('quarter_space_corner', 6)):
    add(AcousticsTests, f'boundary_{_name}', _boundary, _name, _value)


class AmplifierTests(Case):
    def volts(self, ohm, burst=False, psu=None, **values):
        amplifier = ah.Amplifier(**{'rated_watts_8ohm': 100.0, 'rated_watts_4ohm': 200.0, **values})
        return ah.output_volts(amplifier, ohm, psu, burst)

    def test_no_more_current_than_at_8_ohm_without_a_4_ohm_rating(self):
        volts, limit = self.volts(4, rated_watts_4ohm=None)
        self.near(volts ** 2 / 4, 50)
        self.assertEqual(limit, 'amp_current')

    def test_an_explicit_rail_lowers_the_output(self):
        self.assertEqual(self.volts(8, v_rms_max=20), (20, 'amp_rail'))

    def test_a_high_rail_helps_peaks_only(self):
        self.near(self.volts(16, v_rms_max=40)[0], math.sqrt(800))
        self.near(self.volts(16, True, v_rms_max=40)[0], 40)

    def test_burst_rating(self):
        self.near(self.volts(8, peak_watts_8ohm=150)[0] ** 2 / 8, 100)
        self.near(self.volts(8, True, peak_watts_8ohm=150)[0] ** 2 / 8, 150)

    def test_burst_rating_at_4_ohm(self):
        self.near(self.volts(4, True, peak_watts_8ohm=200, peak_watts_4ohm=300)[0] ** 2 / 4, 300)

    def test_burst_without_a_rating_is_the_continuous_one(self):
        for ohm in (2, 3, 4, 6, 8, 16):
            self.assertEqual(self.volts(ohm, True), self.volts(ohm))

    def test_voltage_never_falls_with_the_impedance(self):
        psu = ah.Psu(psu_volts=48, psu_amps=5)
        for supply in (None, psu):
            volts = [self.volts(ohm, psu=supply)[0] for ohm in (1, 2, 3, 4, 6, 8, 16, 32)]
            self.assertEqual(volts, sorted(volts))

    def test_impedance_must_be_positive(self):
        for value in (0, -4, NAN, INF, True, '8'):
            self.refused('ohm:', self.volts, value)

    def test_gain_from_the_sensitivity(self):
        amplifier = ah.Amplifier(rated_watts_8ohm=300.0, v_rms_sens=1.4)
        self.near(1.4 * 10 ** (amplifier.gain_db / 20), math.sqrt(300 * 8))

    def test_an_unknown_gain_is_taken_as_high(self):
        self.assertEqual(ah.Amplifier(rated_watts_8ohm=300.0).gain_db, 32)


def _rated_load(self, watts_8, watts_4, ohm):
    amplifier = ah.Amplifier(rated_watts_8ohm=watts_8, rated_watts_4ohm=watts_4)
    wanted = min(8 * watts_8 / ohm, max(watts_4 / 4, watts_8 / 8) * ohm)
    self.near(ah.output_volts(amplifier, ohm)[0] ** 2 / ohm, wanted)


for (_eight, _four), _ohm in itertools.product(((100, 200), (100, 150), (300, 525), (15, 20)), (2, 3, 4, 6, 8, 16)):
    add(AmplifierTests, f'{_eight}_{_four}_W_into_{_ohm}_ohm', _rated_load, _eight, _four, _ohm)


class PowerSupplyTests(Case):
    def test_default_efficiency_and_channels(self):
        psu = ah.Psu(psu_volts=24, psu_amps=5)
        self.near(psu.watts_per_channel, 52.8)

    def test_bridge_tied_load(self):
        self.near(ah.Psu(psu_volts=48, psu_amps=10).bus_v_rms, 30.547, 3)

    def test_half_bridge_has_half_the_voltage(self):
        full, half = (ah.Psu(psu_volts=48, psu_amps=10, output_stage=name).bus_v_rms
                      for name in ('btl', 'half_bridge'))
        self.near(half, full / 2)

    def test_current(self):
        report = analyze(psu__psu_volts=24, psu__psu_amps=5)
        self.near(report.power.psu_i_rms_max, math.sqrt(52.8 / 6))
        self.near(report.power.psu_w_per_channel, 52.8)

    def test_no_supply_gives_no_values(self):
        power = analyze().power
        self.assertEqual((power.psu_w_per_channel, power.psu_bus_v_rms, power.psu_i_rms_max), (None, None, None))

    def test_a_large_supply_changes_nothing(self):
        without, large = analyze().power, analyze(psu__psu_volts=100, psu__psu_amps=100).power
        self.assertEqual((without.continuous_w, without.peak_w), (large.continuous_w, large.peak_w))

    def test_peaks_get_no_credit_from_capacitors(self):
        power = analyze(psu__psu_volts=48, psu__psu_amps=1, amplifier__peak_watts_8ohm=150).power
        self.assertEqual((power.peak_w, power.peak_limited_by), (power.continuous_w, 'psu_power'))

    def test_limits_have_names(self):
        for volts, amps, name in ((24, 50, 'psu_voltage'), (60, 1, 'psu_power'), (60, 50, 'amp_rail')):
            self.assertEqual(analyze(psu__psu_volts=volts, psu__psu_amps=amps).power.continuous_limited_by, name)


def _supply(self, volts, amps, channels, ohm):
    psu = ah.Psu(psu_volts=volts, psu_amps=amps, channels_driven=channels, psu_efficiency=0.9)
    amplifier = ah.Amplifier(rated_watts_8ohm=5000, rated_watts_4ohm=10000)
    wanted = min((0.9 * volts) ** 2 / 2 / ohm, volts * amps * 0.9 / channels)
    self.near(ah.output_volts(amplifier, ohm, psu)[0] ** 2 / ohm, wanted)


for _args in itertools.product((24, 36, 48), (5, 10), (1, 2), (4, 8)):
    add(PowerSupplyTests, '{}V_{}A_{}ch_{}ohm'.format(*_args), _supply, *_args)


class HeadroomTests(Case):
    def test_known_case(self):
        found = analyze(listening__target_spl_db=100).selected     # 10 W average, 100 W for the peaks
        self.near(found.required_continuous_w, 10)
        self.near(found.required_peak_w, 100)
        self.near(found.headroom_db, 0)
        self.near(found.achievable_continuous_spl_db, 100)
        self.near(found.achievable_peak_spl_db, 110)

    def test_headroom_is_what_is_left_to_the_target(self):
        for item in analyze(listening__target_spl_db=93).genres:
            self.near(item.headroom_db, item.achievable_continuous_spl_db - 93)

    def test_speaker_heat_limits(self):
        found = analyze(speaker__rms_watts=5, speaker__peak_watts=400).selected
        self.assertEqual(found.limited_by, 'speaker_thermal')
        self.near(found.achievable_continuous_spl_db, 90 + 10 * math.log10(5))

    def test_speaker_peaks_limit(self):
        found = analyze(speaker__rms_watts=20, speaker__peak_watts=20).selected
        self.assertEqual(found.limited_by, 'speaker_peak')
        self.near(found.achievable_peak_spl_db, 90 + 10 * math.log10(20))

    def test_supply_limits(self):
        for volts, amps, name in ((24, 5, 'psu_voltage'), (48, 2, 'psu_power')):
            self.assertEqual(analyze(psu__psu_volts=volts, psu__psu_amps=amps).selected.limited_by, name)

    def test_a_long_burst_does_not_raise_the_average(self):
        found = ah.genre_headroom(system(amplifier__peak_watts_8ohm=10000, amplifier__peak_watts_4ohm=20000,
                                         speaker__rms_watts=5000, speaker__peak_watts=20000), 'electronic_bass_8db')
        self.assertEqual(found.limited_by, 'amp_continuous')
        self.near(found.achievable_continuous_spl_db, 110)

    def test_more_crest_never_gives_more_headroom(self):
        found = [item.headroom_db for item in analyze().genres]
        self.assertEqual(found, sorted(found, reverse=True))

    def test_the_selected_genre_is_in_the_list(self):
        report = analyze(listening__genre='classical_movie_18db')
        self.assertEqual(report.selected, report.genres[-1])
        self.assertEqual([item.genre for item in report.genres], list(GENRES))

    def test_one_decibel_is_one_decibel(self):
        low, high = (analyze(listening__target_spl_db=value).selected for value in (90, 91))
        self.near(low.headroom_db - high.headroom_db, 1)
        self.near(high.required_continuous_w / low.required_continuous_w, 10 ** 0.1)

    def test_unknown_genre(self):
        self.refused('genre:', ah.genre_headroom, system(), 'polka')


def _genre(self, name, crest, target):
    found = ah.genre_headroom(system(listening__target_spl_db=target), name)
    average = 10 ** ((target - 90) / 10)
    self.near(found.required_continuous_w / average, 1)
    self.near(found.required_peak_w / (average * 10 ** (crest / 10)), 1)
    self.near(found.headroom_db, 90 + 20 - crest - target)          # 100 W for the peaks
    self.assertEqual(found.limited_by, 'amp_rail')


for (_name, _crest), _target in itertools.product(GENRES.items(), (75, 85, 95, 105)):
    add(HeadroomTests, f'{_name}_at_{_target}', _genre, _name, _crest, _target)


# ---- diagnostics ---------------------------------------------------------------------------------
class DiagnosticTests(Case):
    def test_all_five_codes_are_always_there(self):
        for report in (analyze(), analyze(listening__target_spl_db=130)):
            self.assertEqual(tuple(item.code for item in report.findings)[:5], CODES)
        self.assertEqual(ah.DIAGNOSTIC_CODES, CODES)

    def test_a_good_system_has_nothing_else(self):
        report = analyze()
        self.assertEqual((report.status, len(report.findings)), ('PASS', 5))

    def test_every_problem_has_a_remedy(self):
        for name in PRESETS:
            for item in ah.analyze_headroom(ah.preset_system(name)).findings:
                self.assertEqual(bool(item.remediation), item.severity != 'PASS', item)

    def test_same_input_gives_the_same_report(self):
        self.assertEqual(analyze().to_dict(), analyze().to_dict())

    def test_supply_message_tells_the_powers(self):
        text = next(item.message for item in analyze(psu__psu_volts=24, psu__psu_amps=5).findings
                    if item.code == 'PSU_CURRENT_STARVED')
        self.assertIn('38.9 of 133.3 W into 6 ohm (psu_voltage)', text)

    def test_starved_but_loud_enough_warns(self):
        report = analyze(psu__psu_volts=24, psu__psu_amps=5, listening__target_spl_db=80)
        self.assertEqual((severity(report, CODES[1]), report.ok), ('WARN', True))

    def test_starved_and_too_quiet_fails(self):
        report = analyze(psu__psu_volts=24, psu__psu_amps=5, listening__target_spl_db=99)
        self.assertEqual((severity(report, CODES[0]), severity(report, CODES[1])), ('FAIL', 'FAIL'))
        self.assertEqual(severity(analyze(listening__target_spl_db=99), CODES[0]), 'PASS')

    def test_impedance_fails_at_any_level(self):
        report = analyze(speaker__z_min_ohm=3, listening__target_spl_db=40)
        self.assertEqual((severity(report, CODES[2]), report.status), ('FAIL', 'FAIL'))

    def test_overpower_that_no_limiter_can_hold(self):
        report = analyze(amplifier__rated_watts_8ohm=5000, amplifier__rated_watts_4ohm=10000,
                         amplifier__voltage_gain_db=46, speaker__rms_watts=5, listening__target_spl_db=80)
        self.assertFalse(report.limiter.achievable)
        self.assertEqual((severity(report, CODES[3]), severity(report, 'LIMITER_CANNOT_PROTECT')), ('FAIL', 'FAIL'))

    def test_overpower_above_the_peak_rating_too(self):
        report = analyze(speaker__rms_watts=10, speaker__peak_watts=20)
        self.assertEqual(severity(report, CODES[3]), 'WARN')
        self.assertLessEqual(report.limiter.max_speaker_w, 10)

    def test_a_quiet_dac_cannot_overpower(self):
        self.assertEqual(severity(analyze(speaker__rms_watts=20, dsp__dac_v_rms=1), CODES[3]), 'PASS')
        self.assertEqual(severity(analyze(speaker__rms_watts=20, dsp__dac_v_rms=2), CODES[3]), 'WARN')

    def test_target_above_the_speaker(self):
        report = analyze(speaker__rms_watts=5, speaker__peak_watts=400, listening__target_spl_db=98)
        self.assertEqual((severity(report, 'TARGET_EXCEEDS_SPEAKER'), severity(report, CODES[0])), ('FAIL', 'PASS'))

    def test_target_that_the_safe_settings_do_not_reach(self):
        report = analyze(listening__target_spl_db=97.5)
        self.assertEqual((severity(report, 'TARGET_LIMITED_BY_SETTINGS'), report.status), ('WARN', 'WARN'))
        self.assertIsNone(severity(analyze(listening__target_spl_db=95.9), 'TARGET_LIMITED_BY_SETTINGS'))


def _clipping(self, target, crossover):
    """The peaks of rock at 90 dB/W need 100 W for 100 dB."""
    report = analyze(listening__target_spl_db=target, speaker__crossover_type=crossover, speaker__rms_watts=2000,
                     speaker__peak_watts=8000)
    self.assertEqual(severity(report, 'AMP_CLIPPING_RISK'), 'FAIL' if target > 100 else 'PASS')
    hazard = crossover == 'passive' and target >= 103
    self.assertEqual(severity(report, 'TWEETER_CLIPPING_HAZARD'), 'FAIL' if hazard else 'PASS')
    self.assertEqual(report.ok, target <= 100)


def _impedance(self, lowest, rated):
    report = analyze(speaker__z_nom_ohm=16, speaker__z_min_ohm=lowest, amplifier__z_amp_min_ohm=rated)
    self.assertEqual(severity(report, 'IMPEDANCE_TOO_LOW'), 'FAIL' if lowest < rated else 'PASS')


def _overpower(self, rating):
    """Full scale is 50 W here."""
    report = analyze(speaker__rms_watts=rating, listening__target_spl_db=70)
    self.assertEqual(severity(report, 'SPEAKER_OVERPOWER_RISK'), 'WARN' if rating < 50 else 'PASS')
    self.assertTrue(report.ok)


def _starved(self, volts, amps):
    report = analyze(psu__psu_volts=volts, psu__psu_amps=amps, listening__target_spl_db=70)
    enough = 0.9 * volts / math.sqrt(2) >= math.sqrt(800) * 0.995 and volts * amps * 0.44 >= 800 / 6 * 0.99
    self.assertEqual(severity(report, 'PSU_CURRENT_STARVED'), 'PASS' if enough else 'WARN')


for _target, _name in itertools.product((60, 99, 100, 101, 102.9, 103, 110), ('passive', 'active', 'subwoofer')):
    add(DiagnosticTests, f'clipping_{_target}_{_name}', _clipping, _target, _name)
for _args in itertools.product((1.5, 2, 3.9, 4, 6), (2, 4, 8)):
    add(DiagnosticTests, 'impedance_{}_on_{}'.format(*_args), _impedance, *_args)
for _value in (10, 30, 49.9, 50.1, 80, 300):
    add(DiagnosticTests, f'overpower_{_value}', _overpower, _value)
for _args in itertools.product((24, 36, 48, 60), (2, 5, 10)):
    add(DiagnosticTests, 'supply_{}V_{}A'.format(*_args), _starved, *_args)


# ---- limiter -------------------------------------------------------------------------------------
class LimiterTests(Case):
    def test_the_stricter_ceiling_wins(self):
        for rating, name in ((10, 'speaker'), (1000, 'amplifier')):
            found = analyze(speaker__rms_watts=rating, speaker__peak_watts=2000).limiter
            self.assertEqual(found.stricter, name)
            self.assertEqual(found.system_ceiling_dbfs, min(found.amp_clip_ceiling_dbfs, found.speaker_ceiling_dbfs))

    def test_a_ceiling_above_full_scale_needs_no_trim(self):
        found = analyze(speaker__rms_watts=1000, speaker__peak_watts=2000).limiter
        self.assertGreater(found.system_ceiling_dbfs, 0)
        self.assertEqual((found.exact_trim_db, found.preamp_trim_db, found.limiter_dbfs), (0, 0, -1))

    def test_below_12_db_the_trim_holds_the_level(self):
        self.assertEqual(ah.limiter_settings(-15.02), (-15.1, -12.0, True))

    def test_24_db_is_the_end(self):
        self.assertEqual(ah.limiter_settings(-24), (-24.0, -12.0, True))
        self.assertEqual(ah.limiter_settings(-24.01), (-24.0, -12.0, False))

    def test_wanted_settings_are_never_made_louder(self):
        self.assertEqual(ah.limiter_settings(5, -6, -3), (-6, -3, True))
        self.assertEqual(ah.limiter_settings(-4, -6, -3), (-6, -4, True))
        self.assertEqual(ah.limiter_settings(-4, -1, -8), (-4, -8, True))

    def test_a_wanted_limiter_below_the_range_moves_to_the_trim(self):
        self.assertEqual(ah.limiter_settings(5, 0, -18), (-18, -12, True))
        self.assertEqual(ah.limiter_settings(5, 0, -30), (-24, -12, False))

    def test_unsafe_wishes_do_not_get_through(self):
        for trim, limiter in itertools.product((0, 6, 1e308), (-0.05, 0, 6, 1e308)):
            self.assertEqual(ah.limiter_settings(5, trim, limiter), (0, -0.1, True))

    def test_extreme_numbers(self):
        self.assertEqual(ah.limiter_settings(-1e308, -1e308, -1e308), (-24, -12, False))

    def test_assumed_gain_is_stated(self):
        self.assertTrue(analyze(amplifier__voltage_gain_db=...).limiter.amp_gain_assumed)
        self.assertFalse(analyze().limiter.amp_gain_assumed)
        self.assertFalse(analyze(amplifier__voltage_gain_db=..., amplifier__v_rms_sens=1).limiter.amp_gain_assumed)

    def test_the_supply_lowers_the_clipping_point(self):
        found = analyze(psu__psu_volts=24, psu__psu_amps=50).limiter
        self.near(found.amp_clip_ceiling_dbfs, 20 * math.log10(24 * 0.9 / math.sqrt(2) / 20))

    def test_a_peak_rating_never_raises_the_speaker_ceiling(self):
        found = [analyze(speaker__peak_watts=value).limiter.speaker_ceiling_dbfs for value in (100, 400, 1000)]
        self.assertEqual(len(set(found)), 1)

    def test_report_of_the_limiter_alone(self):
        found = ah.limiter_report(system(listening__target_spl_db=130))
        self.assertEqual((found['status'], found['kind']), ('PASS', 'amp_headroom_limiter'))
        self.assertEqual(ah.limiter_report(system(speaker__z_min_ohm=2))['status'], 'FAIL')
        self.assertEqual(ah.limiter_report(system(dsp__preamp_trim_db=1))['status'], 'FAIL')

    def test_what_cannot_be_protected_fails(self):
        found = ah.limiter_report(system(amplifier__voltage_gain_db=60, dsp__dac_v_rms=30))
        self.assertEqual((found['ok'], found['limiter']['achievable']), (False, False))


def _dac_and_gain(self, dac, gain, rating):
    """Neither the amplifier clips (28.28 V) nor the speaker gets more than its rating."""
    found = analyze(dsp__dac_v_rms=dac, amplifier__voltage_gain_db=gain, speaker__rms_watts=rating,
                    speaker__peak_watts=1000).limiter
    full = dac * 10 ** (gain / 20)
    clip, safe = 20 * math.log10(math.sqrt(800) / full), 20 * math.log10(math.sqrt(8 * rating) / full)
    self.near(found.amp_clip_ceiling_dbfs, clip)
    self.near(found.speaker_ceiling_dbfs, safe)
    exact = min(0, clip, safe)
    self.near(found.exact_trim_db, exact)
    self.assertEqual(found.achievable, exact >= -24)
    self.assertTrue(-24 <= found.preamp_trim_db <= 0 and -12 <= found.limiter_dbfs <= -0.1)
    if found.achievable:
        self.assertTrue(exact - 0.1 - 1e-6 <= found.preamp_trim_db <= exact + 1e-6)
        volts = full * 10 ** (min(found.preamp_trim_db, found.limiter_dbfs) / 20)
        self.assertLessEqual(volts, math.sqrt(800) + 1e-6)
        self.assertLessEqual(volts ** 2 / 8, rating + 1e-6)


def _input_sensitivity(self, dac, sens):
    found = analyze(dsp__dac_v_rms=dac, amplifier__voltage_gain_db=..., amplifier__v_rms_sens=sens,
                    speaker__rms_watts=1000, speaker__peak_watts=2000).limiter
    self.near(found.amp_clip_ceiling_dbfs, 20 * math.log10(sens / dac))
    self.near(found.exact_trim_db, min(0, 20 * math.log10(sens / dac)))


def _settings_stay_in_bounds(self, ceiling):
    for trim, limiter in itertools.product((-24, -7.77, 0, 3), (-40, -12, -3.33, -0.1, 2)):
        found = ah.limiter_settings(ceiling, trim, limiter)
        self.assertTrue(-24 <= found[0] <= 0 and -12 <= found[1] <= -0.1, found)
        if found[2]:
            self.assertLessEqual(min(found[:2]), min(ceiling, trim, limiter) + 1e-6)


for _args in itertools.product((1.0, 2.0, 4.0), (20, 26, 32, 40), (25, 100, 400)):
    add(LimiterTests, 'dac_{}_gain_{}_speaker_{}'.format(*_args), _dac_and_gain, *_args)
for _args in itertools.product((1.0, 2.0, 4.0), (0.775, 1.0, 1.4, 2.0)):
    add(LimiterTests, 'dac_{}_sensitivity_{}'.format(*_args), _input_sensitivity, *_args)
for _value in (-30, -24, -23.96, -12.04, -12, -11.96, -6.6, -0.14, -0.1, -0.04, 0, 12):
    add(LimiterTests, f'bounds_{"minus" if _value < 0 else "plus"}_{abs(_value)}', _settings_stay_in_bounds, _value)


# ---- hard limits ---------------------------------------------------------------------------------
class HardLimitTests(Case):
    def test_they_are_those_of_the_runtime(self):
        self.assertEqual((ah.MIN_TRIM_DB, ah.MAX_GAIN_DB), audio_config.ALIGNMENT_LIMITS['trim_db'])
        self.assertEqual((0, ah.MAX_DELAY_MS), audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual((ah.MIN_LIMITER_DBFS, ah.MAX_LIMITER_DBFS, ah.PLAY_CAP_MIN), (-12, -0.1, 240))

    def test_every_boost_in_the_equalizer_is_named(self):
        report = analyze(dsp__eq_gains_db=[-3, 0.5, 0, 2])
        texts = [item.message for item in report.findings if item.code == 'POSITIVE_GAIN']
        self.assertEqual([text.split(' ')[0] for text in texts], ['dsp.eq_gains_db[1]', 'dsp.eq_gains_db[3]'])

    def test_the_writer_refuses_what_is_out_of_bounds(self):
        for label, args in (('trim_db', (0.01, -1)), ('trim_db', (-24.1, -1)), ('limiter_dbfs', (0, -0.09)),
                            ('limiter_dbfs', (0, 0)), ('limiter_dbfs', (0, -12.01)), ('delay_ms', (0, -1, -0.1)),
                            ('delay_ms', (0, -1, 20.1)), ('trim_db', (NAN, -1)), ('limiter_dbfs', (0, True))):
            self.refused(label, ah.camilladsp_config, *args)

    def test_several_violations_are_all_reported(self):
        report = analyze(dsp__preamp_trim_db=1, dsp__limiter_dbfs=0, dsp__delay_ms=21, dsp__play_minutes=241)
        self.assertEqual([item.code for item in report.findings[5:]],
                         ['POSITIVE_GAIN', 'LIMITER_TOO_HIGH', 'DELAY_OUT_OF_RANGE', 'PLAY_CAP_EXCEEDED'])


    def test_a_refused_value_is_shown_exactly(self):
        """Not as "20 ms, use 0 to 20 ms"."""
        report = analyze(dsp__limiter_dbfs=-0.0999999999, dsp__delay_ms=20.0000001, dsp__play_minutes=240.0000001)
        texts = ' '.join(item.message for item in report.findings[5:])
        for text in ('-0.0999999999 dBFS', '20.0000001 ms', '240.0000001,'):
            self.assertIn(text, texts)

    def test_the_next_float_beyond_every_limit(self):
        for name, limit, away, code in (
                ('preamp_trim_db', 0.0, INF, 'POSITIVE_GAIN'), ('limiter_dbfs', -0.1, INF, 'LIMITER_TOO_HIGH'),
                ('limiter_dbfs', -12.0, -INF, 'LIMITER_TOO_LOW'), ('delay_ms', 0.0, -INF, 'DELAY_OUT_OF_RANGE'),
                ('delay_ms', 20.0, INF, 'DELAY_OUT_OF_RANGE'), ('play_minutes', 240.0, INF, 'PLAY_CAP_EXCEEDED')):
            with self.subTest(name=name, limit=limit):
                self.assertIsNone(severity(analyze(**{f'dsp__{name}': limit}), code))
                self.assertIsNotNone(severity(analyze(**{f'dsp__{name}': math.nextafter(limit, away)}), code))

    def test_a_limiter_below_the_range_is_clamped_and_never_louder(self):
        found = analyze(dsp__limiter_dbfs=-12.001).limiter
        self.assertEqual((found.preamp_trim_db, found.limiter_dbfs), (-12.1, -12.0))

    def test_no_negative_zero_anywhere(self):
        minus = system(dsp__preamp_trim_db=-0.0, dsp__delay_ms=-0.0, dsp__eq_gains_db=[-0.0],
                       amplifier__voltage_gain_db=-0.0)
        self.assertTrue(ah.analyze_headroom(minus).ok)
        for text in (json.dumps(ah.analyze_headroom(minus).to_dict()), json.dumps(minus.to_dict()),
                     ah.emit_camilladsp_yaml(minus), ah.render_yaml(ah.camilladsp_config(-0.0, -1, -0.0))):
            self.assertNotRegex(text, r'-0(\.0+)?(?![.\d])')


def _setting(self, name, value, code, wanted):
    changed = system(**{f'dsp__{name}': value})
    report = ah.analyze_headroom(changed)
    self.assertEqual(severity(report, code), wanted if wanted != 'PASS' else None)
    self.assertEqual(report.ok, wanted != 'FAIL')
    self.assertEqual(ah.limiter_report(changed)['ok'], wanted != 'FAIL')
    if wanted == 'FAIL':
        with self.assertRaises(ah.UnsafeConfigError):
            ah.emit_camilladsp_yaml(changed)
    else:
        ah.emit_camilladsp_yaml(changed)


_SETTINGS = [
    *(('preamp_trim_db', value, 'POSITIVE_GAIN', 'FAIL') for value in (1e-6, 0.001, 0.1, 3, 24, 1e300)),
    *(('preamp_trim_db', value, 'POSITIVE_GAIN', 'PASS') for value in (-24, -6.5, -0.1, 0)),
    *(('eq_gains_db', [value], 'POSITIVE_GAIN', 'FAIL') for value in (1e-6, 0.001, 0.5, 12)),
    *(('eq_gains_db', value, 'POSITIVE_GAIN', 'PASS') for value in ([], [0], [-3, -60])),
    *(('limiter_dbfs', value, 'LIMITER_TOO_HIGH', 'FAIL') for value in (-0.0999, -0.099, -0.05, 0, 0.1, 6)),
    *(('limiter_dbfs', value, 'LIMITER_TOO_HIGH', 'PASS') for value in (-0.1, -1, -11.99, -12)),
    *(('limiter_dbfs', value, 'LIMITER_TOO_LOW', 'WARN') for value in (-12.001, -13, -24)),
    *(('limiter_dbfs', value, 'LIMITER_CANNOT_PROTECT', 'FAIL') for value in (-24.1, -60, -1e308)),
    *(('delay_ms', value, 'DELAY_OUT_OF_RANGE', 'FAIL') for value in (-1e-6, -0.001, -5, 20.0001, 20.001, 100, 1e300)),
    *(('delay_ms', value, 'DELAY_OUT_OF_RANGE', 'PASS') for value in (0, 0.01, 7.25, 20)),
    *(('play_minutes', value, 'PLAY_CAP_EXCEEDED', 'FAIL') for value in (240.001, 241, 480, 1e300)),
    *(('play_minutes', value, 'PLAY_CAP_EXCEEDED', 'PASS') for value in (0.5, 60, 240))]
for _index, (_name, _value, _code, _wanted) in enumerate(_SETTINGS):
    add(HardLimitTests, f'{_index:02}_{_name}_{_wanted}', _setting, _name, _value, _code, _wanted)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_missing_sections(self):
        for name in ('amplifier', 'speaker', 'listening'):
            found = data()
            del found[name]
            self.assertEqual(self.refused(name, ah.load_system, found).code, 'missing_field')

    def test_missing_fields(self):
        for key in ('amplifier__rated_watts_8ohm', 'speaker__sensitivity_db', 'speaker__z_nom_ohm',
                    'speaker__rms_watts', 'listening__target_spl_db'):
            self.assertEqual(self.refused(key.replace('__', '.'), system, **{key: ...}).code, 'missing_field')
        self.refused('psu.psu_amps', ah.load_system, {**BASE, 'psu': {'psu_volts': 48}})

    def test_unknown_names(self):
        self.refused('input: unknown section', ah.load_system, {**BASE, 'cable': {}})
        self.refused('speaker: unknown field', system, speaker__colour='black')

    def test_sections_must_be_objects(self):
        for name, value in itertools.product(('amplifier', 'psu', 'speaker', 'listening', 'dsp'), ([], 'x', 1, None)):
            self.refused(name, ah.load_system, {**BASE, name: value})

    def test_input_must_be_an_object(self):
        for value in ([], 'x', 1, None, True):
            self.refused('input:', ah.load_system, value)

    def test_null_is_no_value(self):
        self.refused('amplifier.v_rms_max: must not be null', system, amplifier__v_rms_max=None)
        self.refused('name:', ah.load_system, {**BASE, 'name': None})

    def test_names(self):
        for value in ('', 'x' * 81, 'a\nb', '\x1b[31m', 7, [], '\ud800'):
            self.refused('name:', ah.load_system, {**BASE, 'name': value})
        self.assertEqual(ah.load_system({**BASE, 'name': 'Bench'}).name, 'Bench')

    def test_minimum_impedance_above_the_nominal_one(self):
        self.refused('speaker.z_min_ohm:', system, speaker__z_min_ohm=9)

    def test_peak_below_continuous(self):
        self.refused('speaker.peak_watts:', system, speaker__peak_watts=50)
        self.refused('amplifier.peak_watts_8ohm:', system, amplifier__peak_watts_8ohm=50)
        self.refused('amplifier.peak_watts_4ohm:', system, amplifier__rated_watts_4ohm=...,
                     amplifier__peak_watts_4ohm=50)

    def test_gain_and_sensitivity_together(self):
        self.refused('amplifier.v_rms_sens:', system, amplifier__v_rms_sens=1)

    def test_defaults(self):
        speaker = system(speaker__z_min_ohm=..., speaker__peak_watts=...).speaker
        self.assertEqual((speaker.z_min_ohm, speaker.peak_watts), (6.4, 200))

    def test_too_many_equalizer_gains(self):
        self.refused('dsp.eq_gains_db:', system, dsp__eq_gains_db=[-1] * 65)
        system(dsp__eq_gains_db=[-1] * 64)

    def test_equalizer_gains_that_are_no_numbers(self):
        for value in (NAN, INF, True, '0', None, [0]):
            self.refused('dsp.eq_gains_db[1]:', system, dsp__eq_gains_db=[-1, value])
        for value in ('x', -1, {}, True):
            self.refused('dsp.eq_gains_db:', system, dsp__eq_gains_db=value)

    def test_the_input_is_not_changed(self):
        found = data(dsp__eq_gains_db=[-1])
        before = copy.deepcopy(found)
        ah.analyze_headroom(ah.load_system(found)).to_dict()
        self.assertEqual(found, before)

    def test_round_trip(self):
        for name in PRESETS:
            wanted = ah.preset_system(name)
            self.assertEqual(ah.load_system(json.loads(json.dumps(wanted.to_dict()))), wanted)

    def test_the_parts_check_themselves(self):
        self.refused('psu.psu_volts:', ah.Psu, psu_volts=NAN, psu_amps=5)
        self.refused('amplifier:', ah.System, amplifier={}, speaker=system().speaker, listening=system().listening)

    def test_functions_check_their_arguments(self):
        for value in (0, -1, NAN, INF, True, '1', None):
            self.refused('listening_distance_m:', ah.distance_gain_db, value)
        for value in (0, 33, 1.0, True, '2'):
            self.refused('speaker_count:', ah.summation_gain_db, value)
        self.refused('summation:', ah.summation_gain_db, 2, 'loud')
        self.refused('sensitivity_ref:', ah.sensitivity_1w, 90, 8, '1v')
        self.refused('system_ceiling_dbfs:', ah.limiter_settings, NAN)


_NO_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '8', 'list': [8],
               'object': {'a': 8}, 'huge': 10 ** 400}
_NUMBER_FIELDS = [
    'amplifier__rated_watts_8ohm', 'amplifier__rated_watts_4ohm', 'amplifier__peak_watts_8ohm',
    'amplifier__peak_watts_4ohm', 'amplifier__v_rms_max', 'amplifier__z_amp_min_ohm', 'amplifier__v_rms_sens',
    'amplifier__voltage_gain_db', 'psu__psu_volts', 'psu__psu_amps', 'psu__psu_efficiency', 'psu__channels_driven',
    'speaker__sensitivity_db', 'speaker__z_nom_ohm', 'speaker__z_min_ohm', 'speaker__rms_watts',
    'speaker__peak_watts', 'speaker__speaker_count', 'listening__target_spl_db', 'listening__listening_distance_m',
    'dsp__dac_v_rms', 'dsp__preamp_trim_db', 'dsp__limiter_dbfs', 'dsp__delay_ms', 'dsp__play_minutes']
_CHOICE_FIELDS = ['amplifier__topology', 'psu__output_stage', 'speaker__sensitivity_ref', 'speaker__crossover_type',
                  'speaker__summation', 'speaker__boundary_gain', 'listening__genre']


def _no_number(self, field):
    for name, value in _NO_NUMBERS.items():
        with self.subTest(value=name):
            self.refused(field.replace('__', '.') + ':', system, **{field: value})


def _not_positive(self, field):
    for value in (0, -1, -8.0):
        self.refused(field.replace('__', '.') + ':', system, **{field: value})


def _no_choice(self, field):
    for value in ('', 'unknown', 'BTL', ' passive', 1, True, None, [], {}):
        self.refused(field.replace('__', '.') + ':', system, **{field: value})


for _name in _NUMBER_FIELDS:
    add(ValidationTests, f'no_number_{_name}', _no_number, _name)
    if _name not in ('amplifier__voltage_gain_db', 'dsp__preamp_trim_db', 'dsp__limiter_dbfs', 'dsp__delay_ms'):
        add(ValidationTests, f'not_positive_{_name}', _not_positive, _name)
for _name in _CHOICE_FIELDS:
    add(ValidationTests, f'choice_{_name}', _no_choice, _name)


class JsonTests(Case):
    def bad(self, text, word=''):
        error = self.refused('input:', ah.parse_json, text if isinstance(text, bytes) else text.encode())
        self.assertEqual(error.code, 'invalid_json')
        self.assertIn(word, error.message)

    def test_depth_limit_is_exact(self):
        self.assertIsInstance(ah.parse_json(b'[' * 32 + b']' * 32), list)
        self.bad('[' * 33 + ']' * 33, '32 levels')

    def test_very_deep(self):
        for text in ('[' * 100000 + ']' * 100000, '{"a":' * 40000 + '1' + '}' * 40000, '[' * 200000):
            self.bad(text, '32 levels')

    def test_brackets_in_strings_do_not_count(self):
        self.assertEqual(ah.parse_json(json.dumps('[' * 100 + '"\\' + '{' * 100).encode()),
                         '[' * 100 + '"\\' + '{' * 100)

    def test_siblings_are_not_deep(self):
        self.assertEqual(len(ah.parse_json(b'[' + b','.join([b'[]'] * 1000) + b']')), 1000)

    def test_size_limit_is_exact(self):
        text = b'"' + b'x' * (256 * 1024 - 2) + b'"'
        self.assertEqual(len(ah.parse_json(text)), 256 * 1024 - 2)
        self.bad(text + b' ', 'larger')

    def test_size_is_checked_first(self):
        self.bad(b'[' * (256 * 1024 + 1), 'larger')

    def test_constants(self):
        for name in ('NaN', 'Infinity', '-Infinity'):
            self.bad(f'{{"a": {name}}}', name)

    def test_a_number_that_overflows(self):
        found = ah.parse_json(json.dumps(data()).replace('"rms_watts": 100', '"rms_watts": 1e999').encode())
        self.refused('speaker.rms_watts:', ah.load_system, found)

    def test_a_number_with_too_many_digits(self):
        self.bad('1' * 100000)

    def test_twice_the_same_key(self):
        self.bad('{"a": 1, "a": 2}', 'twice')

    def test_not_json(self):
        for text in ('', '{', '{"a" 1}', "{'a': 1}", '1 2', ']'):
            self.bad(text, 'not valid')

    def test_not_utf8(self):
        self.bad(b'"\xff"', 'UTF-8')
        self.bad(json.dumps(data()).encode('utf-16'))


# ---- YAML ----------------------------------------------------------------------------------------
class YamlTests(Case):
    def check(self, text, trim, limiter, delay=0):
        config = parse_yaml(text)
        report = lint_dsp_config(config)
        self.assertEqual((report['verdict'], report['safe']), ('pass', True), report)
        self.assertEqual(report['sample_rate_source'], 'config')
        self.assertEqual([item['limiter_ceiling_db'] for item in report['channels']], [limiter] * 2)
        self.assertEqual([item['delay_ms'] for item in report['channels']], [delay] * 2)
        for item in report['channels']:
            self.near(item['peak_gain_db'], trim, 3)
        return config

    def test_shape(self):
        config = parse_yaml(ah.emit_camilladsp_yaml(system()))
        self.assertEqual(list(config), ['devices', 'filters', 'pipeline'])
        self.assertEqual(config['pipeline'], [{'type': 'Filter', 'channels': [0, 1],
                                               'names': ['headroom_trim', 'headroom_limiter']}])
        self.assertEqual(config['filters']['headroom_limiter'],
                         {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}})

    def test_text_and_data_agree(self):
        for args in ((-3.1, -2), (0, -0.1, 20), (-24, -12, 0.0001)):
            config = ah.camilladsp_config(*args)
            self.assertEqual(parse_yaml(ah.render_yaml(config)), config)

    def test_values_are_rounded_down(self):
        filters = ah.camilladsp_config(-3.11, -2.01)['filters']
        self.assertEqual(filters['headroom_trim']['parameters']['gain'], -3.2)
        self.assertEqual(filters['headroom_limiter']['parameters']['clip_limit'], -2.1)

    def test_a_delay_comes_before_the_limiter(self):
        text = ah.emit_camilladsp_yaml(system(dsp__delay_ms=7.25))
        self.check(text, 0, -1, 7.25)
        self.assertEqual(parse_yaml(text)['pipeline'][0]['names'][-1], 'headroom_limiter')

    def test_no_exponents(self):
        self.assertNotRegex(ah.render_yaml(ah.camilladsp_config(0, -1, 0.00001)), r'\de-?\d')

    def test_a_failed_analysis_gives_no_configuration(self):
        with self.assertRaisesRegex(ah.UnsafeConfigError, 'AMP_CLIPPING_RISK'):
            ah.emit_camilladsp_yaml(system(listening__target_spl_db=120))

    def test_a_verdict_of_the_linter_stops_it(self):
        with mock.patch.object(ah, 'lint_dsp_config', return_value={'verdict': 'warn'}):
            with self.assertRaisesRegex(ah.UnsafeConfigError, 'linter'):
                ah.emit_camilladsp_yaml(system())

    def test_the_name_is_not_in_the_text(self):
        self.assertNotIn('Private', ah.emit_camilladsp_yaml(ah.load_system({**BASE, 'name': 'Private bench'})))


    def test_random_systems_never_get_an_unsafe_configuration(self):
        """Whatever the system: within the hard limits, and neither clipping nor above the speaker rating."""
        dice = random.Random(216)
        written = 0
        for _ in range(400):
            ohm, watts = dice.uniform(2, 16), 10 ** dice.uniform(1, 3)
            made = system(
                amplifier__rated_watts_8ohm=10 ** dice.uniform(0.5, 3.5), amplifier__rated_watts_4ohm=...,
                amplifier__voltage_gain_db=dice.uniform(10, 45), amplifier__z_amp_min_ohm=1,
                speaker__z_nom_ohm=ohm, speaker__z_min_ohm=dice.uniform(0.6, 1) * ohm, speaker__rms_watts=watts,
                speaker__peak_watts=watts * 4, listening__target_spl_db=60, dsp__dac_v_rms=dice.uniform(0.3, 10),
                dsp__limiter_dbfs=dice.uniform(-20, -0.1), dsp__preamp_trim_db=dice.uniform(-24, 0),
                dsp__delay_ms=dice.uniform(0, 20))
            try:
                config = parse_yaml(ah.emit_camilladsp_yaml(made))
            except ah.UnsafeConfigError:
                continue
            written += 1
            self.assertEqual(lint_dsp_config(config)['verdict'], 'pass')
            trim = config['filters']['headroom_trim']['parameters']['gain']
            ceiling = config['filters']['headroom_limiter']['parameters']['clip_limit']
            self.assertTrue(-24 <= trim <= 0 and -12 <= ceiling <= -0.1, (trim, ceiling))
            volts = ah.full_scale_volts(made) * 10 ** (min(trim, ceiling) / 20)
            self.assertLessEqual(volts, ah.available_power(made).v_rms_peak * (1 + 1e-6))
            self.assertLessEqual(volts ** 2 / ohm, watts * (1 + 1e-6))
        self.assertGreater(written, 100)


def _yaml_values(self, trim, limiter):
    self.check(ah.render_yaml(ah.camilladsp_config(trim, limiter)), trim, limiter)


def _yaml_preset(self, name):
    text, sizing = ah.emit_camilladsp_yaml(ah.preset_system(name)), ah.size_limiter(ah.preset_system(name))
    self.check(text, sizing.preamp_trim_db, sizing.limiter_dbfs)
    self.assertNotRegex(text, r'\d+\.\d+\.\d+\.\d+|hw:|/dev/|/home/|([0-9a-f]{2}:){5}')


def _yaml_refused(self, name):
    with self.assertRaises(ah.UnsafeConfigError):
        ah.emit_camilladsp_yaml(ah.preset_system(name))
    # The settings themselves would still be a clean configuration.
    sizing = ah.size_limiter(ah.preset_system(name))
    self.check(ah.render_yaml(ah.camilladsp_config(sizing.preamp_trim_db, sizing.limiter_dbfs)),
               sizing.preamp_trim_db, sizing.limiter_dbfs)


for _args in itertools.product((-24.0, -6.5, 0.0), (-12.0, -3.3, -0.1)):
    add(YamlTests, 'trim_{}_limiter_{}'.format(*map(abs, _args)), _yaml_values, *_args)
for _name in EMITTABLE:
    add(YamlTests, f'preset_{_name}', _yaml_preset, _name)
for _name in REFUSED:
    add(YamlTests, f'refused_{_name}', _yaml_refused, _name)


# ---- presets and command line --------------------------------------------------------------------
class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(ah.PRESETS), list(PRESETS))

    def test_the_list_is_a_copy(self):
        ah.list_presets()['nearfield_studio_safe']['speaker']['rms_watts'] = 1
        self.assertEqual(ah.PRESETS['nearfield_studio_safe']['speaker']['rms_watts'], 100)

    def test_unknown(self):
        for value in ('', 'x', None, 1, []):
            self.refused('preset:', ah.preset_system, value)


def _preset_verdict(self, name):
    status, severities = PRESETS[name]
    report = ah.analyze_headroom(ah.preset_system(name))
    self.assertEqual((report.status, [item.severity for item in report.findings[:5]]), (status, severities.split()))
    self.assertEqual(report.ok, not name.endswith('_fail'))


def _preset_sizing(self, name):
    """The settings hold the amplifier and the speaker, from the volts and not from the report."""
    preset = ah.preset_system(name)
    found = ah.size_limiter(preset)
    volts = found.full_scale_v_rms * 10 ** (min(found.preamp_trim_db, found.limiter_dbfs) / 20)
    self.assertTrue(found.achievable)
    self.assertLessEqual(volts, ah.output_volts(preset.amplifier, preset.speaker.z_min_ohm, preset.psu, True)[0])
    self.assertLessEqual(volts ** 2 / preset.speaker.z_nom_ohm, preset.speaker.rms_watts)


def _preset_json(self, name):
    report = ah.analyze_headroom(ah.preset_system(name)).to_dict()
    self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
    self.assertEqual((report['applied'], report['live_sound_changed'], report['name']), (False, False, name))


class CommandLineTests(Case):
    @staticmethod
    def run_main(*argv, stdin=b''):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(stdin))):
            try:
                code = ah.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv, code=2, **options):
        found, out, err = self.run_main(*argv, **options)
        self.assertEqual((found, out, err.count('\n')), (code, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    @staticmethod
    def module(*argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.amp_headroom_engine', *argv], cwd=ROOT,
                              timeout=60, stderr=subprocess.PIPE, **options)

    def closed(self, *argv, **options):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.module(*argv, stdout=writer, **options)
        finally:
            os.close(writer)
        return done.returncode, done.stderr.decode()

    def folder(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        return Path(holder.name)

    def file(self, content):
        path = self.folder() / 'system.json'
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return str(path)

    def test_all(self):
        for command, title, fails in (('analyze', 'Amplifier headroom: ', 3), ('size-limiter', 'Safe limiter: ', 1)):
            code, out, err = self.run_main(command, '--all')
            self.assertEqual((code, out.count(title), err), (1, 8, ''))
            self.assertEqual(len(re.findall(r'(?m)^  FAIL  \w+$', out)), fails)

    def test_all_json(self):
        for command, kind in (('analyze', 'amp_headroom_analysis_set'), ('size-limiter', 'amp_headroom_limiter_set')):
            code, out, _ = self.run_main(command, '--all', '--json')
            found = json.loads(out)
            self.assertEqual((code, found['kind'], found['ok'], found['status']), (1, kind, False, 'FAIL'))
            self.assertEqual([item['name'] for item in found['reports']], list(PRESETS))

    def test_presets(self):
        code, out, _ = self.run_main('presets')
        self.assertEqual(code, 0)
        for name in PRESETS:
            self.assertIn(name, out)

    def test_presets_json(self):
        code, out, _ = self.run_main('presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, ah.list_presets()))

    def test_file_and_standard_input_agree(self):
        text = json.dumps(BASE).encode()
        for command in (('analyze',), ('analyze', '--json'), ('size-limiter', '--json'), ('emit-yaml',)):
            first = self.run_main(*command, '--input', self.file(BASE))
            self.assertEqual(first, self.run_main(*command, '--input', '-', stdin=text))
            self.assertEqual((first[0], first[2]), (0, ''))

    def test_invalid_input_in_every_command(self):
        cases = ((b'{', 'not valid JSON'), (b'[' * 100000, 'nested deeper'), (b' ' * (256 * 1024 + 1), 'larger'),
                 (json.dumps(data(speaker__rms_watts=NAN)).encode(), 'NaN'),
                 (json.dumps(data(speaker__rms_watts=True)).encode(), 'speaker.rms_watts'),
                 (json.dumps(data(speaker__z_nom_ohm=-8)).encode(), 'speaker.z_nom_ohm'))
        for command, (content, word) in itertools.product(('analyze', 'size-limiter', 'emit-yaml'), cases):
            self.assertIn(word, self.bad(command, '--input', self.file(content)))
            self.assertIn(word, self.bad(command, '--input', '-', stdin=content))

    def test_an_error_as_json(self):
        code, out, err = self.run_main('analyze', '--preset', 'x', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))

    def test_hard_limits_end_with_1(self):
        for change in ({'dsp__preamp_trim_db': 0.5}, {'dsp__eq_gains_db': [3]}, {'dsp__limiter_dbfs': 0},
                       {'dsp__delay_ms': -1}, {'dsp__delay_ms': 20.5}, {'dsp__play_minutes': 241}):
            path = self.file(data(**change))
            for command in ('analyze', 'size-limiter'):
                self.assertEqual(self.run_main(command, '--input', path)[0], 1, change)
            self.bad('emit-yaml', '--input', path, code=1)

    def test_an_invalid_value_wins_over_a_hard_limit(self):
        self.bad('analyze', '--input', self.file(data(dsp__preamp_trim_db=3, speaker__rms_watts='x')))

    def test_files_that_cannot_be_read(self):
        folder = self.folder()
        for path in (folder, folder / 'missing', 'a\0b'):
            self.bad('analyze', '--input', str(path))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_a_named_pipe_does_not_hang(self):
        path = self.folder() / 'pipe'
        os.mkfifo(path)
        self.assertIn('regular', self.bad('analyze', '--input', str(path)))

    def test_no_standard_input(self):
        err = io.StringIO()
        with mock.patch.object(ah.sys, 'stdin', None), contextlib.redirect_stderr(err):
            self.assertEqual(ah.main(['analyze', '--input', '-']), 2)

    def test_wrong_arguments(self):
        for argv in ((), ('x',), ('analyze',), ('analyze', '--all', '--preset', 'nearfield_studio_safe'),
                     ('emit-yaml', '--all'), ('size-limiter',), ('presets', '--all'), ('analyze', '--pre', 'x'),
                     ('emit-yaml', '--preset', 'nearfield_studio_safe', '--json')):
            self.bad(*argv)

    def test_help(self):
        for argv in (('--help',), ('analyze', '--help'), ('size-limiter', '--help'), ('emit-yaml', '--help'),
                     ('presets', '--help')):
            code, out, err = self.run_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('usage:', out)

    def test_output_file(self):
        path = self.folder() / 'new.yml'
        argv = ('emit-yaml', '--preset', 'nearfield_studio_safe')
        self.assertEqual(self.run_main(*argv, '--output', str(path)), (0, '', ''))
        self.assertEqual(path.read_text(encoding='utf-8'), self.run_main(*argv)[1])

    def test_an_existing_output_file_stays(self):
        path = self.folder() / 'live.yml'
        path.write_text('mine', encoding='utf-8')
        self.assertIn('output:', self.bad('emit-yaml', '--preset', 'nearfield_studio_safe', '--output', str(path)))
        self.assertEqual(path.read_text(encoding='utf-8'), 'mine')

    def test_output_that_cannot_be_written(self):
        for path in (self.folder() / 'no' / 'x.yml', 'a\0b'):
            self.bad('emit-yaml', '--preset', 'nearfield_studio_safe', '--output', str(path))

    def test_a_refused_configuration_leaves_no_file(self):
        path = self.folder() / 'new.yml'
        self.bad('emit-yaml', '--preset', REFUSED[0], '--output', str(path), code=1)
        self.assertFalse(path.exists())

    def test_the_reports_are_plain_ascii(self):
        for command in ('analyze', 'size-limiter'):
            self.assertTrue(self.run_main(command, '--all')[1].isascii())

    def test_as_a_module(self):
        done = self.module('size-limiter', '--input', '-', '--json', input=json.dumps(BASE).encode(),
                           stdout=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['ok']), (0, b'', True))

    def test_deep_input_as_a_module(self):
        done = self.module('analyze', '--input', '-', input=b'[' * 200000, stdout=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count(b'\n')), (2, b'', 1))
        self.assertNotIn(b'Traceback', done.stderr)

    def test_a_closed_stdout(self):
        """Python sets sys.stdout to None then."""
        for name, code in (('nearfield_studio_safe', 0), ('low_impedance_dip_fail', 1)):
            with mock.patch.object(ah.sys, 'stdout', None):
                self.assertEqual(ah.main(['analyze', '--preset', name]), code)

    def test_a_name_that_the_terminal_cannot_show(self):
        """A traceback would end with 1, which means that the analysis failed."""
        for command in ('analyze', 'size-limiter'):
            done = self.module(command, '--input', self.file({**data(), 'name': 'Zo\u00eb \u97f3'}),
                               stdout=subprocess.PIPE, env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
            self.assertEqual((done.returncode, done.stderr), (0, b''))
            self.assertIn(b'(Zo\\xeb \\u97f3)', done.stdout)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_an_error_and_no_verdict(self):
        for argv in (('presets',), ('analyze', '--preset', REFUSED[0]), ('analyze', '--all', '--json'),
                     ('size-limiter', '--all'), ('emit-yaml', '--preset', EMITTABLE[0]), ('--help',)):
            with open('/dev/full', 'wb') as full:
                done = self.module(*argv, stdout=full)
            self.assertEqual((done.returncode, done.stderr.count(b'\n')), (2, 1), (argv, done.stderr))
            self.assertTrue(done.stderr.startswith(b'error: output: '), done.stderr)

    def test_half_an_output_file_is_removed(self):
        path, real = self.folder() / 'new.yml', open

        def opened(*args, **options):
            stream = real(*args, **options)
            stream.flush = mock.Mock(side_effect=OSError(28, 'No space left on device'))
            return stream

        with mock.patch.object(ah, 'open', opened, create=True):
            self.assertIn('No space', self.bad('emit-yaml', '--preset', EMITTABLE[0], '--output', str(path)))
        self.assertFalse(path.exists())

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_a_reader_that_left_with_invalid_input(self):
        code, err = self.closed('analyze', '--input', '-', '--json', input=b'{')
        self.assertEqual((code, err), (2, 'error: input: not valid JSON\n'))

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_a_reader_that_stops_after_some_lines(self):
        """Like head -n 5: read a little and close, while more than a pipe can hold is still to come."""
        for argv, code in ((('analyze', '--all', '--json'), 1), (('analyze', '--all'), 1), (('presets',), 0)):
            with subprocess.Popen([sys.executable, '-B', '-m', 'garage_audio.amp_headroom_engine', *argv], cwd=ROOT,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                process.stdout.readline()
                process.stdout.close()
                err = process.stderr.read()
                self.assertEqual((process.wait(60), err), (code, b''), argv)

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_errors_to_a_reader_that_left(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            for argv, code in ((('analyze', '--preset', 'x'), 2), (('nothing',), 2),
                               (('emit-yaml', '--preset', REFUSED[0]), 1)):
                done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.amp_headroom_engine', *argv],
                                      cwd=ROOT, stdout=writer, stderr=writer, timeout=60)
                self.assertEqual(done.returncode, code, argv)
        finally:
            os.close(writer)


def _command_text(self, command, name):
    failed = name in REFUSED if command == 'analyze' else name not in LIMITER_OK
    code, out, err = self.run_main(command, '--preset', name)
    self.assertEqual((code, err), (int(failed), ''))
    self.assertIn(f'({name})', out.splitlines()[0])
    self.assertIn('Limiter ceiling', out)


def _command_json(self, command, name):
    failed = name in REFUSED if command == 'analyze' else name not in LIMITER_OK
    code, out, err = self.run_main(command, '--preset', name, '--json')
    found = json.loads(out)
    self.assertEqual((code, err, found['ok'], found['name']), (int(failed), '', not failed, name))
    self.assertEqual(found['limiter'], ah.size_limiter(ah.preset_system(name)).to_dict())


def _command_yaml(self, name):
    if name in REFUSED:
        self.assertIn('no configuration is written', self.bad('emit-yaml', '--preset', name, code=1))
        return
    code, out, err = self.run_main('emit-yaml', '--preset', name)
    self.assertEqual((code, out, err), (0, ah.emit_camilladsp_yaml(ah.preset_system(name)), ''))
    self.assertEqual(lint_dsp_config(parse_yaml(out))['verdict'], 'pass')


def _invalid_to_a_reader_that_left(self, command):
    """Valid but unsafe input is 1 and only emit-yaml has to say why; invalid input is 2."""
    code, err = self.closed(command, '--input', '-', input=json.dumps(data(dsp__limiter_dbfs=0)).encode())
    self.assertEqual((code, err.count('\n')), (1, 1 if command == 'emit-yaml' else 0))
    code, err = self.closed(command, '--input', '-', input=b'[' * 100000)
    self.assertEqual((code, err), (2, 'error: input: nested deeper than 32 levels\n'))


def _broken_pipe(self, argv, code):
    self.assertEqual(self.closed(*argv), (code, ''))


for _name in PRESETS:
    add(PresetTests, f'verdict_{_name}', _preset_verdict, _name)
    add(PresetTests, f'sizing_{_name}', _preset_sizing, _name)
    add(PresetTests, f'json_{_name}', _preset_json, _name)
    add(CommandLineTests, f'yaml_{_name}', _command_yaml, _name)
    for _command in ('analyze', 'size-limiter'):
        add(CommandLineTests, f'text_{_command}_{_name}', _command_text, _command, _name)
        add(CommandLineTests, f'json_{_command}_{_name}', _command_json, _command, _name)
if os.name == 'posix':
    for _argv, _code in (
            (('analyze', '--preset', 'nearfield_studio_safe'), 0), (('analyze', '--preset', REFUSED[0]), 1),
            (('analyze', '--preset', REFUSED[0], '--json'), 1), (('analyze', '--all', '--json'), 1),
            (('size-limiter', '--preset', 'nearfield_studio_safe', '--json'), 0), (('size-limiter', '--all'), 1),
            (('size-limiter', '--preset', 'low_impedance_dip_fail'), 1),
            (('emit-yaml', '--preset', 'nearfield_studio_safe'), 0), (('presets',), 0), (('presets', '--json'), 0),
            (('--help',), 0), (('analyze', '--help'), 0)):
        add(CommandLineTests, 'broken_pipe_' + '_'.join(_argv), _broken_pipe, _argv, _code)
    for _command in ('analyze', 'size-limiter', 'emit-yaml'):
        add(CommandLineTests, f'broken_pipe_bad_input_{_command}', _invalid_to_a_reader_that_left, _command)


class GuideTests(Case):
    """docs/amp-headroom-engine.md shows what the commands print."""

    TEXT = GUIDE.read_text(encoding='utf-8')

    def test_every_output_is_verbatim(self):
        shown = re.findall(r'```sh\npython3 -m garage_audio\.amp_headroom_engine ([^\n|]+); echo "exit \$\?"\n```\n\n'
                           r'```(?:text|yaml)\n(.*?)```', self.TEXT, re.S)
        self.assertGreaterEqual(len(shown), 9)
        for argv, wanted in shown:
            with self.subTest(argv=argv):
                code, out, err = CommandLineTests.run_main(*shlex.split(argv))
                self.assertEqual(f'{out}{err}exit {code}\n', wanted)

    def test_every_code_is_explained(self):
        codes = {*ah.DIAGNOSTIC_CODES, *re.findall(r"(?:add|Finding)\('([A-Z_]+)'", MODULE.read_text(encoding='utf-8'))}
        self.assertEqual(len(codes), 13)
        for code in codes:
            self.assertIn(f'| `{code}` |', self.TEXT)


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_standard_library_only(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertTrue({item.name.split('.')[0] for item in node.names} <= sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertIn((node.level, node.module.split('.')[0]),
                              {(1, 'dsp_linter'), *((0, name) for name in sys.stdlib_module_names)})

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(ah).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 9)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("    'amp_headroom_engine.py',\n"), 1)


if __name__ == '__main__':
    unittest.main()
