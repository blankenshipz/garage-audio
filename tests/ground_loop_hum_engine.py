"""Ground-loop hum engine. Offline, standard library only."""
import ast
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import ground_loop_hum_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = ROOT / 'garage_audio' / 'ground_loop_hum_engine.py'
DOC = ROOT / 'docs' / 'ground-loop-hum-engine.md'
COMMAND = 'python3 -m garage_audio.ground_loop_hum_engine'
QUIET, LOOP = 'quiet_balanced_xlr_star_ground', 'unbalanced_rca_60hz_ground_loop_warn'
LONG, RIPPLE = 'long_rca_emi_temp_notch_applied', 'psu_120hz_rectifier_ripple_50hz_eu_alt'
SAFE = (QUIET, LOOP, LONG, RIPPLE)
UNSAFE = ('unsafe_ac_ground_lift_cheater_plug', 'unsafe_invalid_mains_hz', 'unsafe_ported_subsonic_too_low')
NOT_NUMBERS = (True, False, math.nan, math.inf, -math.inf, '1', [1], {}, 10 ** 400, 1j)
# 1 mV, 0.1 mV and 1 uV, with a gain of 10 into 8 ohm, at 10 m.
BASE = {'cable_type': 'unbalanced_rca', 'cable_length_m': 3.0, 'same_ac_outlet_branch': True,
        'hum_fundamental_dbv': -60.0, 'hum_2nd_harmonic_dbv': -80.0, 'hum_3rd_harmonic_dbv': -120.0,
        'amp_voltage_gain_db': 20.0, 'speaker_z_ohm': 8.0, 'speaker_sensitivity_db_1w1m': 90.0,
        'listening_distance_m': 10.0}


def analyze(**changes):
    return engine.analyze_hum(**{**BASE, **changes})


def run(*arguments):
    """(exit status, stdout, stderr) of the command line, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = engine.main(list(arguments))
    return status, out.getvalue(), err.getvalue()


def process(*arguments):
    return subprocess.run([sys.executable, '-m', 'garage_audio.ground_loop_hum_engine', *arguments], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


class Physics(unittest.TestCase):
    def test_harmonic_voltages(self):
        result = analyze()
        for name, volts in (('v_1', 1e-3), ('v_2', 1e-4), ('v_3', 1e-6)):
            self.assertAlmostEqual(result[name], volts, delta=volts * 1e-12)

    def test_hum_input_by_hand(self):       # 1 mV * sqrt(1 + 0.01 + 0.000001)
        self.assertAlmostEqual(analyze()['v_hum_in'], 1.00498805963e-3, places=12)

    def test_speaker_voltage_by_hand(self):
        self.assertAlmostEqual(analyze()['v_hum_spk'], 1.00498805963e-2, places=11)

    def test_power_by_hand(self):           # 1.010001e-4 V^2 / 8 ohm
        self.assertAlmostEqual(analyze()['p_hum_w'], 1.26250125e-5, places=15)

    def test_spl_at_one_metre_by_hand(self):
        self.assertAlmostEqual(analyze()['hum_spl_1m'], 41.01232, places=4)

    def test_spl_at_the_listener_by_hand(self):
        self.assertAlmostEqual(analyze()['hum_spl_db'], 21.01232, places=4)

    def test_equal_harmonics_add_as_power(self):
        result = analyze(hum_2nd_harmonic_dbv=-60.0, hum_3rd_harmonic_dbv=-60.0)
        self.assertAlmostEqual(result['v_hum_in'], 1.7320508e-3, places=9)

    def test_no_gain_closer_than_one_metre(self):
        result = analyze(listening_distance_m=0.5)
        self.assertEqual(result['hum_spl_db'], result['hum_spl_1m'])

    def test_double_distance_is_six_db(self):
        near, far = (analyze(listening_distance_m=value)['hum_spl_db'] for value in (2.0, 4.0))
        self.assertAlmostEqual(near - far, 6.0206, places=4)

    def test_half_impedance_is_three_db(self):
        self.assertAlmostEqual(analyze(speaker_z_ohm=4.0)['hum_spl_db'] - analyze()['hum_spl_db'], 3.0103, places=4)

    def test_gain_and_sensitivity_add_directly(self):
        louder = analyze(amp_voltage_gain_db=25.0, speaker_sensitivity_db_1w1m=93.0)
        self.assertAlmostEqual(louder['hum_spl_db'] - analyze()['hum_spl_db'], 8.0, places=9)


class Mains(unittest.TestCase):
    def test_60_hz(self):
        self.assertEqual(analyze(mains_hz=60)['harmonic_frequencies_hz'], [60, 120, 180])

    def test_50_hz(self):
        self.assertEqual(analyze(mains_hz=50)['harmonic_frequencies_hz'], [50, 100, 150])

    def test_default_is_60(self):
        self.assertEqual(analyze()['inputs']['mains_hz'], 60)

    def test_float_is_accepted(self):
        self.assertEqual(analyze(mains_hz=50.0)['harmonic_frequencies_hz'], [50, 100, 150])

    def test_level_does_not_depend_on_mains(self):
        self.assertEqual(analyze(mains_hz=50)['hum_spl_db'], analyze(mains_hz=60)['hum_spl_db'])

    def test_other_frequencies_are_refused(self):
        for value in (0, 49.9, 55, 59, 61, 100, 120, 400, -60):
            with self.subTest(value), self.assertRaisesRegex(engine.GroundLoopHumSafetyError, '^mains_hz'):
                analyze(mains_hz=value)


class RootCause(unittest.TestCase):
    def cause(self, **changes):
        return analyze(**changes)['root_cause']

    def test_ground_loop(self):
        result = analyze(same_ac_outlet_branch=False)
        self.assertEqual(result['root_cause'], 'GROUND_LOOP_SEPARATE_BRANCHES')
        self.assertIn('GROUND_LOOP_DETECTED', result['flags'])

    def test_ground_loop_threshold(self):
        low = {'same_ac_outlet_branch': False, 'hum_2nd_harmonic_dbv': -90.0}
        self.assertEqual(self.cause(hum_fundamental_dbv=-75.0, **low), 'GROUND_LOOP_SEPARATE_BRANCHES')
        self.assertNotEqual(self.cause(hum_fundamental_dbv=-75.01, **low), 'GROUND_LOOP_SEPARATE_BRANCHES')

    def test_other_cables_are_no_ground_loop(self):
        for cable in ('balanced_trs_xlr', 'transformer_isolated'):
            self.assertNotEqual(self.cause(same_ac_outlet_branch=False, cable_type=cable),
                                'GROUND_LOOP_SEPARATE_BRANCHES')

    def test_ripple(self):
        result = analyze(hum_2nd_harmonic_dbv=-50.0)
        self.assertEqual(result['root_cause'], 'PSU_RECTIFIER_RIPPLE')
        self.assertIn('PSU_RECTIFIER_RIPPLE_DETECTED', result['flags'])

    def test_ripple_threshold(self):
        self.assertEqual(self.cause(hum_2nd_harmonic_dbv=-54.0), 'PSU_RECTIFIER_RIPPLE')
        self.assertNotEqual(self.cause(hum_2nd_harmonic_dbv=-54.01), 'PSU_RECTIFIER_RIPPLE')

    def test_ripple_threshold_in_binary_fractions(self):
        self.assertLess(-60.1 - -66.1, 6.0)
        self.assertEqual(self.cause(hum_fundamental_dbv=-66.1, hum_2nd_harmonic_dbv=-60.1), 'PSU_RECTIFIER_RIPPLE')

    def test_ripple_wins_over_ground_loop(self):
        self.assertEqual(self.cause(same_ac_outlet_branch=False, hum_2nd_harmonic_dbv=-50.0), 'PSU_RECTIFIER_RIPPLE')

    def test_ripple_wins_over_cable_and_quiet(self):
        self.assertEqual(self.cause(cable_length_m=10.0, hum_2nd_harmonic_dbv=-50.0), 'PSU_RECTIFIER_RIPPLE')
        quiet = analyze(hum_fundamental_dbv=-120.0, hum_2nd_harmonic_dbv=-110.0)
        self.assertEqual(quiet['root_cause'], 'PSU_RECTIFIER_RIPPLE')
        self.assertIn('HUM_FLOOR_QUIET', quiet['flags'])

    def test_cable_emi(self):
        result = analyze(cable_length_m=5.0, listening_distance_m=2.0)
        self.assertEqual(result['root_cause'], 'UNBALANCED_LONG_CABLE_EMI')
        self.assertIn('UNBALANCED_EMI_DETECTED', result['flags'])

    def test_cable_emi_conditions(self):
        self.assertEqual(self.cause(cable_length_m=4.99, listening_distance_m=2.0), 'NO_DOMINANT_CAUSE')
        self.assertEqual(self.cause(cable_length_m=5.0), 'NO_DOMINANT_CAUSE')         # 21 dB SPL is not audible

    def test_quiet(self):
        result = analyze(cable_type='balanced_trs_xlr', listening_distance_m=15.0)
        self.assertLess(result['hum_spl_db'], 20.0)
        self.assertEqual(result['root_cause'], 'QUIET_BALANCED_INTERCONNECT')

    def test_fallback_between_quiet_and_audible(self):
        result = analyze(cable_type='balanced_trs_xlr')
        self.assertEqual(result['root_cause'], 'NO_DOMINANT_CAUSE')
        self.assertIn('HUM_FLOOR_QUIET', result['flags'])

    def test_exactly_one_level_flag_and_always_the_earth(self):
        for sensitivity in range(75, 116, 5):
            flags = analyze(speaker_sensitivity_db_1w1m=sensitivity)['flags']
            self.assertEqual(('HUM_FLOOR_QUIET' in flags) + ('AUDIBLE_MAINS_HUM_WARN' in flags), 1)
            self.assertIn('AC_SAFETY_GROUND_PRESERVED_VERIFIED', flags)


class Notches(unittest.TestCase):
    def test_off_by_default(self):
        result = engine.analyze_hum(LOOP)
        self.assertEqual(result['notches'], [])
        self.assertNotIn('TEMP_CUT_ONLY_NOTCH_APPLIED', result['flags'])

    def test_none_when_quiet(self):
        result = analyze(emit_temp_dsp_notch=True)
        self.assertEqual(result['notches'], [])
        self.assertNotIn('TEMP_CUT_ONLY_NOTCH_APPLIED', result['flags'])

    def test_frequencies(self):
        for mains, expected in ((50, [50, 100, 150]), (60, [60, 120, 180])):
            result = engine.analyze_hum(LONG, mains_hz=mains)
            self.assertEqual([item['freq_hz'] for item in result['notches']], expected)
            self.assertIn('TEMP_CUT_ONLY_NOTCH_APPLIED', result['flags'])

    def test_cut_only_and_narrow(self):
        for level in (-60.0, -40.0, -10.0):
            for item in engine.analyze_hum(LONG, hum_fundamental_dbv=level)['notches']:
                self.assertLess(item['gain_db'], 0.0)
                self.assertTrue(10.0 <= item['q'] <= 20.0)
                self.assertEqual(item['q'], 12.0)

    def test_level_is_reported_without_the_notch(self):
        self.assertEqual(engine.analyze_hum(LONG)['hum_spl_db'],
                         engine.analyze_hum(LONG, emit_temp_dsp_notch=False)['hum_spl_db'])

    def test_note_says_what_a_notch_cannot_do(self):
        self.assertIn('cannot remove hum that enters after', engine.analyze_hum(LONG)['safety']['notch_note'])


class Remediation(unittest.TestCase):
    def test_physical_first_and_notch_last(self):
        for preset in SAFE:
            items = engine.analyze_hum(preset)['remediation']
            self.assertEqual([item['priority'] for item in items], list(range(1, len(items) + 1)))
            kinds = [item['kind'] for item in items]
            notches = preset == LONG
            self.assertEqual(kinds, ['physical'] * (len(items) - notches) + ['temporary_dsp'] * notches)

    def test_notch_is_called_temporary(self):
        text = engine.analyze_hum(LONG)['remediation'][-1]['action']
        self.assertIn('temporary diagnostic only', text)

    def test_never_defeats_the_earth(self):
        for preset in SAFE:
            for cable in engine.CABLE_TYPES:
                for item in engine.analyze_hum(preset, cable_type=cable)['remediation']:
                    self.assertNotRegex(item['action'], r'(?i)lift|cheater|3-to-2|two-prong|defeat|remove the earth'
                                                        r'|disconnect')

    def test_unbalanced_fixes(self):
        text = ' '.join(item['action'] for item in engine.analyze_hum(LOOP)['remediation'])
        for part in ('Star-ground', 'GFCI', 'balanced TRS/XLR', '40-60 dB', '1:1', 'perpendicular', 'Shorten'):
            self.assertIn(part, text)

    def test_ripple_starts_with_the_supply(self):
        first = engine.analyze_hum(RIPPLE)['remediation'][0]
        self.assertEqual(first['id'], 'psu')
        self.assertIn('100 Hz', first['action'])
        self.assertIn('120 Hz', engine.analyze_hum(RIPPLE, mains_hz=60)['remediation'][0]['action'])

    def test_supply_is_only_for_ripple(self):
        self.assertNotIn('psu', [item['id'] for item in engine.analyze_hum(LOOP)['remediation']])

    def test_no_unbalanced_advice_for_a_balanced_cable(self):
        items = {item['id']: item['action'] for item in engine.analyze_hum(QUIET)['remediation']}
        self.assertNotIn('shorten', items)
        self.assertTrue(items['balanced'].startswith('Keep'))


class Refusals(unittest.TestCase):
    def refused(self, name, value, error=engine.GroundLoopHumSafetyError, **others):
        with self.subTest(name=name, value=repr(value)[:40]), self.assertRaisesRegex(error, f'^{name}: '):
            analyze(**{name: value}, **others)

    def test_ground_lift(self):
        self.refused('allow_ground_lift_cheater_plug', True)
        with self.assertRaisesRegex(engine.GroundLoopHumSafetyError, 'lethal shock hazard'):
            analyze(allow_ground_lift_cheater_plug=True)

    def test_ground_lift_is_refused_before_anything_else(self):
        with self.assertRaisesRegex(engine.GroundLoopHumSafetyError, '^allow_ground_lift'):
            engine.analyze_hum(allow_ground_lift_cheater_plug=True)

    def test_positive_boost(self):
        self.refused('allow_positive_eq_boost', True)

    def test_false_is_accepted(self):
        self.assertTrue(analyze(allow_ground_lift_cheater_plug=False, allow_positive_eq_boost=False)['ok'])

    def test_cable_length_hard_limits(self):
        for value in (0, 0.0, -1, 100.1, 1000):
            self.refused('cable_length_m', value)

    def test_cable_length_outside_the_model(self):
        for value in (0.1, 0.29, 30.1, 100.0):
            self.refused('cable_length_m', value, engine.GroundLoopHumError)

    def test_cable_length_edges(self):
        for value in (0.3, 30.0, 30):
            self.assertEqual(analyze(cable_length_m=value)['inputs']['cable_length_m'], value)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused('limiter_db', value)
        for value in (-12, -0.1):
            config = analyze(limiter_db=value)['camilladsp_config']
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], value)

    def test_every_number_out_of_range(self):
        for name, (low, high, _) in engine.LIMITS.items():
            others = {'enclosure_type': 'ported'} if name == 'fb_hz' else {}
            for value in (low - 0.01, high + 0.01):
                self.refused(name, value, engine.GroundLoopHumError, **others)

    def test_every_number_at_its_limits(self):
        for name, (low, high, _) in engine.LIMITS.items():
            others = {'enclosure_type': 'ported'} if name == 'fb_hz' else {}
            for value in (low, high):
                with self.subTest(name=name, value=value):
                    self.assertEqual(analyze(**{name: value}, **others)['inputs'][name], value)

    def test_not_numbers(self):
        for name in (*engine.LIMITS, 'mains_hz'):
            for value in NOT_NUMBERS:
                self.refused(name, value, engine.GroundLoopHumError)

    def test_not_bools(self):
        for name in engine.FLAGS:
            for value in (0, 1, 'true', None, []):
                self.refused(name, value, engine.GroundLoopHumError)

    def test_unknown_choices(self):
        for name in ('cable_type', 'enclosure_type'):
            for value in ('', 'optical', 'SEALED', True, 1, []):
                self.refused(name, value, engine.GroundLoopHumError)

    def test_missing_inputs(self):
        for name in engine.REQUIRED:
            with self.subTest(name), self.assertRaisesRegex(engine.GroundLoopHumError, f'^{name}: is required'):
                engine.analyze_hum(**{key: value for key, value in BASE.items() if key != name})

    def test_none_does_not_stand_for_a_default(self):
        for name in ('mains_hz', 'limiter_db', 'speaker_z_ohm'):
            self.refused(name, None, engine.GroundLoopHumError)

    def test_unknown_input_and_preset(self):
        self.refused('volume', 1, engine.GroundLoopHumError)
        for name in ('nothing', 1, []):
            with self.assertRaisesRegex(engine.GroundLoopHumError, '^preset'):
                engine.analyze_hum(name)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(engine.GroundLoopHumSafetyError):
                engine.analyze_hum(name)


class Subsonic(unittest.TestCase):
    def ported(self, fb, hpf=None):
        return analyze(enclosure_type='ported', fb_hz=fb, subsonic_hpf_hz=hpf)

    def test_floor(self):
        for fb, floor in ((20.0, 18.0), (24.0, 18.0), (32.0, 24.0), (40.0, 30.0)):
            self.assertEqual(engine.subsonic_floor_hz(fb), floor)

    def test_boundary_is_accepted(self):
        for fb, floor in ((20.0, 18.0), (24.0, 18.0), (40.0, 30.0), (100.0, 75.0)):
            self.assertEqual(self.ported(fb, floor)['inputs']['subsonic_hpf_hz'], floor)

    def test_below_the_boundary_is_refused(self):
        for fb, hpf in ((20.0, 17.99), (40.0, 29.99), (100.0, 74.9)):
            with self.subTest(fb), self.assertRaisesRegex(engine.GroundLoopHumSafetyError, '^subsonic_hpf_hz'):
                self.ported(fb, hpf)

    def test_default_is_the_floor(self):
        self.assertEqual(self.ported(40.0)['inputs']['subsonic_hpf_hz'], 30.0)

    def test_ported_needs_the_tuning(self):
        with self.assertRaisesRegex(engine.GroundLoopHumError, '^fb_hz: is required'):
            self.ported(None)

    def test_tuning_without_ported_is_refused(self):
        for enclosure in (None, 'sealed'):
            with self.assertRaisesRegex(engine.GroundLoopHumError, '^fb_hz'):
                analyze(enclosure_type=enclosure, fb_hz=40.0)

    def test_sealed_default(self):
        self.assertGreaterEqual(analyze(enclosure_type='sealed')['inputs']['subsonic_hpf_hz'], 18.0)


class Configuration(unittest.TestCase):
    def test_linter_is_clean(self):
        for preset in SAFE:
            result = engine.analyze_hum(preset)
            tuning = result['inputs']['fb_hz']
            options = {'ported_sub_channels': [0, 1], 'port_tuning_hz': tuning} if tuning else {}
            lint = lint_dsp_config(result['camilladsp_config'], **options)
            with self.subTest(preset):
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_every_combination_is_clean(self):       # analyze_hum refuses a configuration with a finding
        for mains in engine.MAINS_HZ:
            for tuning in (10.0, 24.0, 40.0, 66.0, 100.0):
                for hpf in (None, 120.0):
                    safety = engine.analyze_hum(LONG, mains_hz=mains, fb_hz=tuning, subsonic_hpf_hz=hpf)['safety']
                    self.assertEqual((safety['lint_violations'], safety['lint_warnings']), (0, 0))

    def test_order_and_gains(self):
        for preset in SAFE:
            config = engine.build_camilladsp_config(preset)
            step, = config['pipeline']
            self.assertEqual(step['names'][0], 'subsonic_highpass')
            self.assertEqual(step['names'][-1], 'output_limiter')
            self.assertEqual(step['channels'], [0, 1])
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)

    def test_response_never_boosts(self):
        response = analyze_chain_response(engine.build_camilladsp_config(LONG), frequencies_hz=[30, 60, 90, 120, 180, 1000])
        levels = re.findall(r'"magnitude_db": \[([^\]]*)\]', json.dumps(response))
        values = [float(value) for row in levels for value in row.split(',')]
        self.assertTrue(values)
        self.assertLessEqual(max(values), 0.001)
        self.assertLess(min(values), -11.9)

    def test_yaml(self):
        text = engine.analyze_hum(LONG)['camilladsp_yaml']
        names = re.search(r'names: \[(.*)\]', text)[1].split(', ')
        self.assertEqual(names, ['subsonic_highpass', 'temp_notch_60hz', 'temp_notch_120hz', 'temp_notch_180hz',
                                 'output_limiter'])
        gains = [float(value) for value in re.findall(r'^ +gain: (.*)$', text, re.M)]
        self.assertEqual(gains, [-12.0] * 3)
        self.assertEqual(re.findall(r'^ +q: (.*)$', text, re.M), ['12.0'] * 3)
        self.assertEqual(re.findall(r'^ +clip_limit: (.*)$', text, re.M), ['-1.0'])
        self.assertLess(text.index('subsonic_highpass:'), text.index('temp_notch_60hz:'))
        self.assertEqual(re.findall(r'device: (.*)', text), ['"hw:CAPTURE_PLACEHOLDER"', '"hw:PLAYBACK_PLACEHOLDER"'])

    def test_render_yaml(self):
        self.assertEqual(engine.render_yaml(engine.build_camilladsp_config(LONG), 40.0),
                         engine.analyze_hum(LONG)['camilladsp_yaml'])

    def test_a_changed_configuration_is_refused(self):
        def change(name, key, value):
            config = copy.deepcopy(engine.build_camilladsp_config(LONG))
            config['filters'][name]['parameters'][key] = value
            return config

        reordered = copy.deepcopy(engine.build_camilladsp_config(LONG))
        reordered['pipeline'][0]['names'].reverse()
        for config in (change('temp_notch_60hz', 'gain', 0.1), change('temp_notch_60hz', 'q', 9.9),
                       change('temp_notch_60hz', 'q', 20.1), change('output_limiter', 'clip_limit', 0.0),
                       change('temp_notch_60hz', 'gain', math.nan), reordered, {}, None, {'filters': {}}):
            with self.assertRaises(engine.GroundLoopHumError):
                engine.render_yaml(config)

    def test_render_yaml_checks_the_port(self):
        with self.assertRaises(engine.GroundLoopHumSafetyError):
            engine.render_yaml(engine.build_camilladsp_config(QUIET), 60.0)


class Presets(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)
        self.assertEqual([item['name'] for item in engine.list_presets() if item['safe']], list(SAFE))

    def test_outcomes(self):
        for preset, cause, flag in (
                (QUIET, 'QUIET_BALANCED_INTERCONNECT', 'HUM_FLOOR_QUIET'),
                (LOOP, 'GROUND_LOOP_SEPARATE_BRANCHES', 'AUDIBLE_MAINS_HUM_WARN'),
                (LONG, 'UNBALANCED_LONG_CABLE_EMI', 'TEMP_CUT_ONLY_NOTCH_APPLIED'),
                (RIPPLE, 'PSU_RECTIFIER_RIPPLE', 'PSU_RECTIFIER_RIPPLE_DETECTED')):
            result = engine.analyze_hum(preset)
            with self.subTest(preset):
                self.assertEqual(result['root_cause'], cause)
                self.assertIn(flag, result['flags'])

    def test_a_result_does_not_change_the_preset(self):
        before = copy.deepcopy(engine.PRESETS)
        engine.analyze_hum(QUIET)['inputs']['mains_hz'] = 1
        self.assertEqual(engine.PRESETS, before)


class CommandLine(unittest.TestCase):
    CUSTOM = ('--cable-type', 'unbalanced_rca', '--cable-length', '3', '--separate-branches', '--hum-fundamental',
              '-60', '--hum-2nd', '-75', '--hum-3rd', '-72', '--sensitivity', '90')

    def test_ground_lift_exits_2(self):
        for arguments in (('--preset', UNSAFE[0]), ('--allow-ground-lift-cheater-plug',),
                          ('--preset', QUIET, '--allow-ground-lift-cheater-plug')):
            done = process(*arguments)
            with self.subTest(arguments):
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('lethal shock hazard', done.stderr)
                self.assertNotIn('Traceback', done.stderr)

    def test_unsafe_presets_exit_2(self):
        for preset in UNSAFE:
            for output in ((), ('--emit-yaml',)):
                status, out, err = run('--preset', preset, *output)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('REFUSED: '))

    def test_refusal_as_json(self):
        status, out, _ = run('--preset', UNSAFE[0], '--json')
        self.assertEqual(status, 2)
        self.assertEqual((json.loads(out)['ok'], json.loads(out)['error']['code']), (False, 'unsafe'))

    def test_other_refusals_exit_2(self):
        for extra in (('--allow-positive-eq-boost',), ('--mains-hz', '55'), ('--cable-length', '0'),
                      ('--cable-length', '101'), ('--limiter', '0'), ('--distance', 'nan'), ('--amp-gain', 'inf'),
                      ('--enclosure', 'ported', '--fb', '40', '--subsonic-hpf', '20'), ('--cable-type', 'optical'),
                      ('--mains-hz', 'x'), ('--nothing',), ('--same-branch', '--separate-branches')):
            with self.subTest(extra):
                self.assertEqual(run('--preset', QUIET, *extra)[0], 2)

    def test_default_is_every_safe_preset(self):
        done = process()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(re.findall(r'^Setup: +(\w+):', done.stdout, re.M), list(SAFE))

    def test_json(self):
        status, out, err = run('--json')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual([item['preset'] for item in json.loads(out)['results']], list(SAFE))
        status, out, _ = run('--preset', LONG, '--json')
        self.assertEqual((status, json.loads(out)), (0, engine.analyze_hum(LONG)))

    def test_json_has_every_field(self):
        result = json.loads(run('--preset', LOOP, '--json')[1])
        for name in ('inputs', 'harmonic_frequencies_hz', 'v_1', 'v_2', 'v_3', 'v_hum_in', 'v_hum_spk', 'p_hum_w',
                     'hum_spl_1m', 'hum_spl_db', 'root_cause', 'remediation', 'notches', 'flags', 'safety'):
            self.assertIn(name, result)

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(SAFE + UNSAFE)))
        self.assertEqual(json.loads(run('--list-presets', '--json')[1])['presets'], engine.list_presets())

    def test_emit_yaml(self):
        for preset in SAFE:
            status, out, err = run('--preset', preset, '--emit-yaml')
            self.assertEqual((status, out, err), (0, engine.analyze_hum(preset)['camilladsp_yaml'], ''))

    def test_emit_yaml_needs_one_setup(self):
        status, out, err = run('--emit-yaml')
        self.assertEqual((status, out), (2, ''))
        self.assertIn('--emit-yaml', err)

    def test_every_input_flag(self):
        status, out, err = run(*self.CUSTOM, '--json', '--mains-hz', '50', '--amp-gain', '26', '--speaker-z', '4',
                               '--distance', '3', '--temp-notch', '--limiter', '-3', '--enclosure', 'ported', '--fb',
                               '40', '--subsonic-hpf', '32')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(json.loads(out)['inputs'], {
            'cable_type': 'unbalanced_rca', 'cable_length_m': 3, 'same_ac_outlet_branch': False,
            'hum_fundamental_dbv': -60, 'hum_2nd_harmonic_dbv': -75, 'hum_3rd_harmonic_dbv': -72,
            'speaker_sensitivity_db_1w1m': 90, 'mains_hz': 50, 'amp_voltage_gain_db': 26, 'speaker_z_ohm': 4,
            'listening_distance_m': 3, 'emit_temp_dsp_notch': True, 'limiter_db': -3, 'enclosure_type': 'ported',
            'fb_hz': 40, 'subsonic_hpf_hz': 32, 'allow_ground_lift_cheater_plug': False,
            'allow_positive_eq_boost': False})

    def test_flags_replace_preset_values(self):
        out = run('--preset', LOOP, '--same-branch', '--json')[1]
        self.assertIs(json.loads(out)['inputs']['same_ac_outlet_branch'], True)

    def test_incomplete_inputs(self):
        status, _, err = run('--cable-type', 'unbalanced_rca')
        self.assertEqual(status, 2)
        self.assertIn('is required', err)

    def test_help(self):
        self.assertEqual(run('--help')[0], 0)


class Repository(unittest.TestCase):
    def test_registered(self):
        path = str(ROOT / 'scripts' / 'run-synthetic-tests')
        spec = importlib.util.spec_from_file_location(
            'run_synthetic_tests', path, loader=importlib.machinery.SourceFileLoader('run_synthetic_tests', path))
        runner = importlib.util.module_from_spec(spec)
        before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(runner)
        finally:
            sys.dont_write_bytecode = before
        self.assertIn('ground_loop_hum_engine.py', runner.TESTS)

    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertTrue({item.name for item in node.names} <= sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertIn(node.module, ('__future__', 'dsp_linter'))

    def test_examples_in_the_guide_are_real_output(self):
        blocks = re.findall(r'```console\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for block in blocks:
            command, expected = block.split('\n', 1)
            self.assertTrue(command.startswith(f'$ {COMMAND}'))
            _, out, err = run(*shlex.split(command.removeprefix(f'$ {COMMAND}')))
            with self.subTest(command):
                self.assertEqual(out + err, expected)

    def test_guide_names_every_preset_cause_and_flag(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*engine.PRESETS, *engine.ROOT_CAUSES, *engine.CAUSE_FLAGS.values(), 'HUM_FLOOR_QUIET',
                     'AUDIBLE_MAINS_HUM_WARN', 'TEMP_CUT_ONLY_NOTCH_APPLIED', 'AC_SAFETY_GROUND_PRESERVED_VERIFIED'):
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
