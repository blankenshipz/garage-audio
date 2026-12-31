"""Tests of the garage door state engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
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
from garage_audio import garage_door_state_engine as door
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.garage_door_state_engine'
DOC = ROOT / 'docs' / 'garage-door-state-engine.md'
RATTLE, BBQ, CRACKED, WORKSHOP = SAFE = (
    'two_car_closed_uninsulated_steel_rattle', 'two_car_fully_open_driveway_bbq',
    'two_car_cracked_ventilation_helmholtz', 'one_car_closed_insulated_workshop')
UNSAFE = ('unsafe_boost_bass_when_open', 'unsafe_crack_exceeds_door_height')
GARAGE = {'length_m': 6.5, 'width_m': 6.0, 'height_m': 2.7, 'door_width_m': 4.9, 'door_height_m': 2.1,
          'door_state': 'closed', 'door_construction': 'insulated_steel'}
VOLUME, SURFACE, DOOR_AREA = 105.3, 145.5, 10.29


def garage(**changes):
    return {**GARAGE, **changes}


def analyze(**changes):
    return door.analyze(garage(**changes))


def acoustics(**changes):
    return door.acoustics(door.parse_request(garage(**changes)))


def cracked(height=0.6, **changes):
    return garage(door_state='cracked', crack_height_m=height, **changes)


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = door.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def levels(report, channel, freqs):
    """The level of one output of the emitted YAML in dB."""
    result = analyze_chain_response(parse_emitted_yaml(report['yaml']), frequencies_hz=sorted(freqs))
    return result['channels'][channel]['magnitude_db']


class GeometryTests(unittest.TestCase):
    def test_volume_and_surface(self):
        found = acoustics()
        self.assertAlmostEqual(found['room_volume_m3'], VOLUME)
        self.assertAlmostEqual(found['total_surface_area_m2'], SURFACE)

    def test_closed_has_no_open_area(self):
        found = acoustics()
        self.assertEqual((found['open_area_m2'], found['open_area_fraction']), (0, 0))

    def test_cracked_area(self):
        found = door.acoustics(door.parse_request(cracked(0.6)))
        self.assertAlmostEqual(found['open_area_m2'], 4.9 * 0.6)
        self.assertAlmostEqual(found['open_area_fraction'], 4.9 * 0.6 / SURFACE)

    def test_open_area(self):
        self.assertAlmostEqual(acoustics(door_state='open')['open_area_m2'], DOOR_AREA)

    def test_door_count_multiplies_the_area(self):
        for state, height in (('open', 2.1), ('cracked', 0.5)):
            found = acoustics(door_state=state, crack_height_m=0.5, door_width_m=2.4, door_count=2)
            self.assertAlmostEqual(found['open_area_m2'], 2 * 2.4 * height)

    def test_crack_height_is_not_used_when_closed_or_open(self):
        for state in ('closed', 'open'):
            self.assertEqual(acoustics(door_state=state, crack_height_m=0.5), acoustics(door_state=state))


class ReverberationTests(unittest.TestCase):
    def test_closed_sabine_formula(self):
        absorption = 0.1 * SURFACE + (0.08 - 0.1) * DOOR_AREA
        found = acoustics()
        self.assertAlmostEqual(found['closed_absorption_m2'], absorption)
        self.assertAlmostEqual(found['closed_rt60_s'], 0.161 * VOLUME / absorption)
        self.assertEqual(found['rt60_s'], found['closed_rt60_s'])

    def test_open_sabine_formula(self):
        absorption = 0.1 * SURFACE + (0.08 - 0.1) * DOOR_AREA - 0.08 * DOOR_AREA + DOOR_AREA
        self.assertAlmostEqual(acoustics(door_state='open')['rt60_s'], 0.161 * VOLUME / absorption)

    def test_rt60_drops_when_the_door_opens_for_every_construction(self):
        for construction in door.DOOR_ABSORPTION:
            found = acoustics(door_state='open', door_construction=construction)
            self.assertLess(found['rt60_s'], found['closed_rt60_s'])

    def test_rt60_falls_with_the_gap(self):
        times = [door.acoustics(door.parse_request(cracked(height)))['rt60_s'] for height in (0.1, 0.5, 1.0, 2.0)]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertGreater(acoustics()['rt60_s'], times[0])
        self.assertLess(acoustics(door_state='open')['rt60_s'], times[-1])

    def test_open_rt60_does_not_depend_on_the_door_that_is_out_of_the_way(self):
        times = {round(acoustics(door_state='open', door_construction=name)['rt60_s'], 9)
                 for name in door.DOOR_ABSORPTION}
        self.assertEqual(len(times), 1)

    def test_constructions_are_ordered(self):
        alpha = door.DOOR_ABSORPTION
        self.assertLess(alpha['uninsulated_steel'], alpha['insulated_steel'])
        self.assertLess(alpha['insulated_steel'], alpha['wood_carriage'])
        self.assertGreater(acoustics(door_construction='uninsulated_steel')['rt60_s'],
                           acoustics(door_construction='wood_carriage')['rt60_s'])

    def test_schroeder_formula(self):
        found = acoustics(door_state='open')
        self.assertAlmostEqual(found['schroeder_hz'], 2000 * math.sqrt(found['rt60_s'] / VOLUME))
        self.assertAlmostEqual(found['closed_schroeder_hz'], 2000 * math.sqrt(found['closed_rt60_s'] / VOLUME))
        self.assertLess(found['schroeder_hz'], found['closed_schroeder_hz'])


class PressureZoneTests(unittest.TestCase):
    def test_lowest_mode_uses_the_longest_dimension(self):
        self.assertAlmostEqual(acoustics()['f_mode_1_hz'], 343 / 13)
        self.assertAlmostEqual(acoustics(width_m=8.0)['f_mode_1_hz'], 343 / 16)
        self.assertAlmostEqual(acoustics(speed_of_sound_mps=350.0)['f_mode_1_hz'], 350 / 13)

    def test_closed_is_the_baseline(self):
        value = acoustics()['cabin_gain_delta_db']
        self.assertEqual((value, math.copysign(1, value)), (0.0, 1.0))

    def test_open_two_car_door_loses_6_to_10_db(self):
        value = acoustics(door_state='open')['cabin_gain_delta_db']
        self.assertAlmostEqual(value, -110 * DOOR_AREA / SURFACE)
        self.assertTrue(-10 <= value <= -6)

    def test_cracked_is_between(self):
        value = door.acoustics(door.parse_request(cracked()))['cabin_gain_delta_db']
        self.assertTrue(acoustics(door_state='open')['cabin_gain_delta_db'] < value < 0)

    def test_never_positive_and_capped(self):
        for share in (0, 0.001, 0.05, 0.0909, 0.1, 0.5, 1):
            self.assertTrue(-10 <= door.cabin_gain_delta_db(share) <= 0)
        self.assertEqual(door.cabin_gain_delta_db(0.5), -10)


class SlotTests(unittest.TestCase):
    def test_formula(self):
        slot = door.acoustics(door.parse_request(cracked(0.6)))['helmholtz_slot']
        area = 4.9 * 0.6
        depth = 0.04 + 0.85 * math.sqrt(area / math.pi)
        self.assertAlmostEqual(slot['effective_depth_m'], depth)
        self.assertAlmostEqual(slot['f_slot_hz'], 343 / (2 * math.pi) * math.sqrt(area / (VOLUME * depth)))

    def test_preset_value(self):
        area, volume = 4.9 * 1.2, 5.4 * 5.2 * 2.2
        expected = 343 / (2 * math.pi) * math.sqrt(area / (volume * (0.04 + 0.85 * math.sqrt(area / math.pi))))
        slot = door.analyze(CRACKED)['acoustics']['helmholtz_slot']
        self.assertAlmostEqual(slot['f_slot_hz'], expected, places=3)
        self.assertTrue(15 <= expected <= 120)

    def test_only_a_cracked_door_has_a_slot(self):
        for state in ('closed', 'open'):
            self.assertIsNone(acoustics(door_state=state)['helmholtz_slot'])

    def test_resonance_rises_with_the_gap_and_falls_with_the_volume(self):
        self.assertLess(door.helmholtz_slot_hz(1, 100)[0], door.helmholtz_slot_hz(3, 100)[0])
        self.assertLess(door.helmholtz_slot_hz(1, 100)[0], door.helmholtz_slot_hz(1, 50)[0])

    def test_no_flag_below_the_subwoofer_band(self):
        report = door.analyze(cracked(0.6))
        self.assertLess(report['acoustics']['helmholtz_slot']['f_slot_hz'], 15)
        self.assertFalse(report['acoustics']['helmholtz_slot']['in_sub_band'])
        self.assertNotIn(door.SLOT_FLAG, report['flags'])

    def test_flag_follows_the_band(self):
        for height in (0.3, 0.6, 0.9, 1.2, 1.5):
            report = door.analyze({**door.preset_request(CRACKED), 'crack_height_m': height})
            inside = 15 <= report['acoustics']['helmholtz_slot']['f_slot_hz'] <= 120
            self.assertEqual(door.SLOT_FLAG in report['flags'], inside)


class RattleTests(unittest.TestCase):
    def test_flag_advice_and_trim(self):
        report = analyze(door_construction='uninsulated_steel')
        self.assertIn(door.RATTLE_FLAG, report['flags'])
        words = ' '.join(report['advice']).lower()
        for word in ('hinge', 'weatherstrip', 'damping pads'):
            self.assertIn(word, words)
        trim = next(item for item in report['profiles']['closed']['filters'] if item['name'] == 'panel_rattle_cut')
        self.assertEqual((trim['type'], trim['gain_db']), ('Peaking', -2.0))
        self.assertTrue(60 <= trim['freq_hz'] <= 80)

    def test_threshold_is_82_db(self):
        for level, expected in ((81.9, False), (82.0, True), (82, True), (100.0, True)):
            report = analyze(door_construction='uninsulated_steel', target_spl_db=level)
            self.assertEqual(door.RATTLE_FLAG in report['flags'], expected, level)
            self.assertEqual('panel_rattle_cut' in report['yaml'], expected, level)

    def test_other_constructions_do_not_rattle(self):
        for construction in ('insulated_steel', 'wood_carriage', 'aluminum_glass'):
            self.assertNotIn(door.RATTLE_FLAG, analyze(door_construction=construction, target_spl_db=100)['flags'])

    def test_only_a_closed_door_is_flagged(self):
        report = analyze(door_construction='uninsulated_steel', door_state='open')
        self.assertNotIn(door.RATTLE_FLAG, report['flags'])
        self.assertEqual(report['profiles']['open']['filters'], [])
        self.assertEqual(report['profiles']['closed']['rattle_cut_db'], -2.0)


class ProfileTests(unittest.TestCase):
    def test_closed_cuts(self):
        profile = analyze()['profiles']['closed']
        modal, glare = profile['filters']
        self.assertEqual((modal['type'], modal['gain_db']), ('Peaking', -5.0))
        self.assertAlmostEqual(modal['freq_hz'], 343 / 13, places=2)
        self.assertEqual((glare['type'], glare['gain_db'], glare['q']), ('Highshelf', -3.0, 0.7071))

    def test_open_releases_every_cut(self):
        report = analyze(door_state='open')
        self.assertEqual(report['profiles']['open']['filters'], [])
        self.assertEqual(report['release'], {'modal_db': 5.0, 'glare_db': 3.0})
        for name in ('modal_boom_cut', 'glare_shelf', 'panel_rattle_cut'):
            self.assertNotIn(name, report['yaml'])

    def test_response_of_the_emitted_open_and_closed_profiles(self):
        mode = 343 / 13
        shut, opened = analyze(), analyze(door_state='open')
        for channel, freq, cut in ((2, mode, 5.0), (0, 18000.0, 3.0)):
            self.assertAlmostEqual(levels(opened, channel, [freq])[0] - levels(shut, channel, [freq])[0], cut, delta=0.1)

    def test_open_passband_is_flat(self):
        report = analyze(door_state='open')
        for level in levels(report, 0, [1000, 4000, 10000]):
            self.assertAlmostEqual(level, 0.0, delta=0.05)

    def test_no_output_is_ever_above_0_db(self):
        freqs = [10 * 2 ** (step / 6) for step in range(65)]
        for name in SAFE:
            report = door.analyze(name)
            for channel in range(3):
                self.assertLessEqual(max(levels(report, channel, freqs)), 0.01)

    def test_cracked_releases_in_proportion_to_the_area(self):
        profile = door.analyze(cracked(1.05))['profiles']['cracked']
        self.assertEqual((profile['released_share'], profile['modal_cut_db'], profile['glare_cut_db']), (0.5, -2.5, -1.5))

    def test_cracked_is_between_closed_and_open(self):
        for height in (0.01, 0.3, 1.2, 2.09):
            profiles = door.analyze(cracked(height))['profiles']
            self.assertEqual(list(profiles), ['closed', 'cracked', 'open'])
            values = [profiles[key]['modal_cut_db'] for key in profiles]
            self.assertEqual(values, sorted(values))
            self.assertLessEqual(values[-1], 0)

    def test_verified_flag_only_when_open(self):
        for state in door.DOOR_STATES:
            flags = analyze(door_state=state, crack_height_m=0.5)['flags']
            self.assertEqual(door.NO_BOOST_FLAG in flags, state == 'open')

    def test_no_positive_gain_in_any_profile(self):
        for name in SAFE:
            for profile in door.analyze(name)['profiles'].values():
                self.assertEqual(profile['bass_boost_db'], 0)
                self.assertTrue(all(item['gain_db'] < 0 for item in profile['filters']))

    def test_protection_is_the_same_in_every_state(self):
        for profile in door.analyze(cracked(enclosure_type='ported', fb_hz=40, limiter_db=-3))['profiles'].values():
            self.assertEqual((profile['sub_hpf_hz'], profile['limiter_db']), (30.0, -3.0))

    def test_overrides(self):
        report = analyze(modal_cut_db=-8, glare_cut_db=0, shelf_q=0.5)
        self.assertEqual([item['gain_db'] for item in report['profiles']['closed']['filters']], [-8.0])


class SubsonicTests(unittest.TestCase):
    def test_floor(self):
        self.assertEqual(door.subsonic_floor_hz('sealed'), 18)
        for fb, floor in ((20, 18), (24, 18), (32, 24), (40, 30)):
            self.assertEqual(door.subsonic_floor_hz('ported', fb), floor)

    def test_default_is_the_floor_in_the_yaml(self):
        for fb in (20, 24, 32, 33.33, 40, 80):
            config = parse_emitted_yaml(analyze(enclosure_type='ported', fb_hz=fb, door_state='open')['yaml'])
            self.assertGreaterEqual(config['filters']['sub_subsonic']['parameters']['freq'], max(18.0, 0.75 * fb))

    def test_boundary_of_a_ported_box(self):
        self.assertTrue(analyze(enclosure_type='ported', fb_hz=40, sub_hpf_hz=30)['ok'])
        self.assert_refused(enclosure_type='ported', fb_hz=40, sub_hpf_hz=29.99)

    def test_boundary_of_a_sealed_box(self):
        self.assertTrue(analyze(sub_hpf_hz=18)['ok'])
        self.assert_refused(sub_hpf_hz=17.99)

    def test_low_tuning_keeps_18_hz(self):
        self.assert_refused(enclosure_type='ported', fb_hz=20, sub_hpf_hz=17)

    def assert_refused(self, **changes):
        with self.assertRaises(door.GarageDoorStateError):
            analyze(**changes)


class RefusalTests(unittest.TestCase):
    def refused(self, code=None, **changes):
        with self.assertRaises(door.GarageDoorStateError) as caught:
            analyze(**changes)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_boost_is_refused_in_every_state(self):
        for state in door.DOOR_STATES:
            self.refused('boost_refused', door_state=state, crack_height_m=0.5, boost_bass_when_open=True)

    def test_boost_must_be_a_bool(self):
        for value in (1, 0, 'false', None):
            self.refused(boost_bass_when_open=value)

    def test_positive_gains(self):
        for field in ('modal_cut_db', 'glare_cut_db', 'rattle_cut_db'):
            self.refused('positive_gain_refused', **{field: 0.01})
            self.assertTrue(analyze(**{field: 0.0})['ok'])

    def test_shelf_q(self):
        self.assertTrue(analyze(shelf_q=0.7071)['ok'])
        self.refused(shelf_q=0.7072)

    def test_unknown_choices(self):
        for field in ('door_state', 'door_construction', 'enclosure_type'):
            for value in ('ajar', '', 1, [], 'Closed'):
                self.refused('unknown_choice', **{field: value})

    def test_crack_height(self):
        for value in (None, 2.1, 2.4):
            self.refused('crack_height', door_state='cracked', crack_height_m=value)
        for value in (0, -0.3):
            self.refused('out_of_range', door_state='cracked', crack_height_m=value)
        self.assertTrue(analyze(door_state='cracked', crack_height_m=2.099)['ok'])

    def test_door_width(self):
        self.assertTrue(analyze(door_width_m=6.5)['ok'])
        self.refused('door_does_not_fit', door_width_m=6.51)

    def test_doors_together(self):
        self.assertTrue(analyze(door_width_m=3.25, door_count=2)['ok'])
        self.refused('door_does_not_fit', door_width_m=3.26, door_count=2)

    def test_door_height(self):
        self.assertTrue(analyze(door_height_m=2.7)['ok'])
        self.refused('door_does_not_fit', door_height_m=2.71)

    def test_door_count(self):
        for value in (0, -1, 1.0, True, 9, '1'):
            self.refused('out_of_range', door_count=value)

    def test_limiter(self):
        for value in (-12.0, -12, -0.1):
            self.assertTrue(analyze(limiter_db=value)['ok'])
        for value in (-12.01, -0.09, 0, 1):
            self.refused('out_of_range', limiter_db=value)

    def test_port_tuning(self):
        self.refused('missing_port_tuning', enclosure_type='ported')
        self.refused(fb_hz=30)
        self.refused(enclosure_type='ported', fb_hz=0)

    def test_dimensions(self):
        for field in ('length_m', 'width_m', 'height_m', 'door_width_m', 'door_height_m'):
            for value in (0, -1):
                self.refused('out_of_range', **{field: value})

    def test_values_that_are_no_finite_number(self):
        for field in door.LIMITS:
            for value in (math.nan, math.inf, -math.inf, '5', True, [1], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(**{field: value})

    def test_missing_and_unknown_fields(self):
        for field in door.REQUIRED:
            self.refused(**{field: None})
        self.refused(boost=3)
        for value in (None, [], 5):
            with self.assertRaises(door.GarageDoorStateError):
                door.analyze(value)

    def test_unknown_preset(self):
        with self.assertRaises(door.GarageDoorStateError) as caught:
            door.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class YamlTests(unittest.TestCase):
    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            fb = door.preset_request(name).get('fb_hz')
            ported = {'ported_sub_channels': [2], 'port_tuning_hz': fb} if fb else {}
            with self.subTest(name):
                report = lint_dsp_config(parse_emitted_yaml(door.emit_camilladsp_yaml(name)), speaker_mode='2.1', **ported)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_every_output_ends_with_the_limiter(self):
        for name in SAFE:
            config = parse_emitted_yaml(door.emit_camilladsp_yaml(name))
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps], [[0], [1], [2]])
            self.assertTrue(all(step['names'][-1] == 'limiter' for step in steps))
            self.assertTrue(-12 <= config['filters']['limiter']['parameters']['clip_limit'] <= -0.1)

    def test_audit_finds_a_changed_configuration(self):
        clean = door.build_camilladsp_config(door.synthesize_profile(door.parse_request(garage()), 'closed'))
        self.assertEqual(door.audit_config(clean)[1], [])

        def boost(config):
            config['filters']['modal_boom_cut']['parameters']['gain'] = 3.0

        def steep(config):
            config['filters']['glare_shelf']['parameters']['q'] = 0.9

        def low(config):
            config['filters']['sub_subsonic']['parameters']['freq'] = 17.0

        def loud(config):
            config['filters']['limiter']['parameters']['clip_limit'] = 0.0

        def bare(config):
            config['pipeline'][-1]['names'].remove('limiter')

        for change in (boost, steep, low, loud, bare):
            config = copy.deepcopy(clean)
            change(config)
            self.assertTrue(door.audit_config(config)[1], change.__name__)

    def test_grid_of_garages_lints_clean(self):
        for length in (4.0, 9.0, 20.0):
            for state in door.DOOR_STATES:
                for box in ({}, {'enclosure_type': 'ported', 'fb_hz': 25}, {'enclosure_type': 'ported', 'fb_hz': 80}):
                    report = analyze(length_m=length, door_state=state, crack_height_m=0.4, modal_cut_db=-12, **box)
                    self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(door.PRESETS), SAFE + UNSAFE)

    def test_flags(self):
        for name, flags in ((RATTLE, [door.RATTLE_FLAG]), (BBQ, [door.NO_BOOST_FLAG]), (CRACKED, [door.SLOT_FLAG]),
                            (WORKSHOP, [])):
            self.assertEqual(door.analyze(name)['flags'], flags)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(door.GarageDoorStateError):
                door.analyze(name)

    def test_request_is_a_copy_and_input_is_not_changed(self):
        door.preset_request(RATTLE)['door_state'] = 'open'
        self.assertEqual(door.preset_request(RATTLE)['door_state'], 'closed')
        value = garage()
        door.analyze(value)
        self.assertEqual(value, GARAGE)


class CommandLineTests(unittest.TestCase):
    def test_json(self):
        code, out, err = cli('--preset', RATTLE, '--json')
        self.assertEqual((code, err, json.loads(out)), (0, '', door.analyze(RATTLE)))
        self.assertFalse(json.loads(out)['applied'])

    def test_emit_yaml(self):
        code, out, err = cli('--preset', BBQ, '--emit-yaml')
        self.assertEqual((code, out, err), (0, door.emit_camilladsp_yaml(BBQ), ''))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(SAFE + UNSAFE)))
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual(tuple(item['name'] for item in found if item['refused']), UNSAFE)

    def test_unsafe_presets_exit_2_without_a_traceback(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, r'\Aerror: .+\n\Z')

    def test_refusal_as_json(self):
        code, out, err = run_main('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, json.loads(out)['error']['code']), (2, 'boost_refused'))
        self.assertTrue(err.startswith('error: '))

    def test_unknown_preset_and_usage_errors(self):
        for args in ((), ('--json',), ('--preset', 'nope'), ('--nope',), ('--length-m', 'x'), ('--length-m', 'nan'),
                     ('--preset', RATTLE, '--json', '--emit-yaml'), ('--preset', RATTLE, '--list-presets')):
            code, out, err = run_main(*args)
            self.assertEqual(code, 2, args)
            self.assertTrue(err)

    def test_direct_inputs(self):
        args = [part for key, value in GARAGE.items() for part in ('--' + key.replace('_', '-'), str(value))]
        code, out, _ = run_main(*args, '--json')
        self.assertEqual((code, json.loads(out)), (0, door.analyze(garage())))

    def test_flags_change_a_preset(self):
        code, out, _ = run_main('--preset', RATTLE, '--door-state', 'open', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['flags'], report['name']), (0, [door.NO_BOOST_FLAG], RATTLE + ' (changed)'))

    def test_unsafe_flags_exit_2(self):
        for extra in (('--boost-bass-when-open',), ('--limiter-db', '0'), ('--sub-hpf-hz', '17'), ('--shelf-q', '0.8'),
                      ('--modal-cut-db', '1'), ('--fb-hz', 'inf'), ('--door-state', 'ajar'), ('--door-count', '2')):
            self.assertEqual(run_main('--preset', RATTLE, *extra)[0], 2, extra)

    def test_output_is_deterministic(self):
        for name in SAFE:
            self.assertEqual(run_main('--preset', name), run_main('--preset', name))


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('garage_door_state_engine.py', tests)
        self.assertEqual(tests.count('garage_door_state_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(door.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_guide(self):
        text = DOC.read_text(encoding='utf-8')
        self.assertNotIn('discussions', text.lower())
        for flag in (door.RATTLE_FLAG, door.SLOT_FLAG, door.NO_BOOST_FLAG):
            self.assertIn(flag, text)

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
