"""The all-pass and group-delay engine: filters, audit, solver, safety bounds, CamillaDSP output, command line, page.

Synthetic only: no device, sound or network. The command line runs as a subprocess in the root of the checkout.
"""
import cmath
import importlib.util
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
from garage_audio import agent_policy_engine, allpass_group_delay_engine as ap, group_delay_advisor as gda
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

PAGE = ROOT / 'docs/allpass-group-delay-engine.md'
FREQS = (15.0, 20.0, 31.5, 50.0, 80.0, 125.0, 250.0, 500.0)
SAFE = ('matched_lr4_80hz_phase_coherent', 'mismatched_lr4_main_bw2_sub_allpass_fix',
        'ported_28hz_sub_group_delay_boom_warn', 'sealed_sub_tight_group_delay_clean')
UNSAFE = ('unsafe_subsonic_below_ported_floor', 'unsafe_allpass_q_25')
MATCHED, MISMATCHED, PORTED, SEALED = SAFE
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '80', [80], {}, 10 ** 400)
CASCADES = {
    **{f'{name} {kind}': ap.crossover_sections(name, kind, 80.0)
       for name in ap.ALIGNMENTS for kind in ('lowpass', 'highpass')},
    'AP1': ap.allpass_sections(1, 80.0), 'AP2': ap.allpass_sections(2, 80.0, 0.707),
    'AP2 narrow': ap.allpass_sections(2, 80.0, 10.0),
    'sealed': ap.sealed_sections(32.0), 'ported': ap.ported_sections(28.0),
    'ported low loss': ap.ported_sections(28.0, 25.0, 0.35, 15.0, 0.7)}
CASCADES['whole path'] = CASCADES['LR4 lowpass'] + CASCADES['ported'] + CASCADES['AP2']


def run(*arguments):
    done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.allpass_group_delay_engine', *arguments],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def yaml_reader():
    """The small YAML reader of the crossover designer tests."""
    path = ROOT / 'tests/crossover_designer_engine.py'
    spec = importlib.util.spec_from_file_location('crossover_designer_engine_tests', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse_yaml


def level(sections, freq):
    return 20 * math.log10(abs(ap.transfer(sections, freq)))


def emitted_phase_diff(setup, freq):
    """Subwoofer minus mains from the digital filters of the emitted configuration, by dsp_linter."""
    chain = analyze_chain_response(ap.to_camilladsp_config(setup), sample_rate_hz=setup.sample_rate_hz,
                                   frequencies_hz=[freq])
    phases = [channel['phase_deg'][0] if isinstance(channel['phase_deg'], (list, tuple)) else channel['phase_deg']
              for channel in chain['channels']]
    return ap.wrap_deg(phases[2] - phases[0])


class Case(unittest.TestCase):
    def refused(self, needle, kind=ap.AllpassEngineError, **fields):
        with self.assertRaises(kind) as caught:
            ap.make_setup(**{'crossover_hz': 80.0, **fields})
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIn(needle, str(caught.exception))
        return caught.exception

    def cli_refused(self, needle, *arguments):
        status, out, err = run(*arguments)
        self.assertEqual((status, out), (2, ''))
        self.assertIn(needle, err)
        self.assertNotIn('Traceback', err)


class FilterTests(Case):
    def test_first_order_allpass_is_flat(self):
        for corner in (20.0, 80.0, 400.0):
            for freq in FREQS:
                self.assertAlmostEqual(abs(ap.transfer(ap.allpass_sections(1, corner), freq)), 1.0, places=14)

    def test_second_order_allpass_is_flat(self):
        for q in (0.1, 0.5, 0.707, 2.0, 10.0):
            for freq in FREQS:
                self.assertAlmostEqual(abs(ap.transfer(ap.allpass_sections(2, 80.0, q), freq)), 1.0, places=14)

    def test_allpass_reports_exactly_zero_db(self):
        for name in ('AP1', 'AP2', 'AP2 narrow'):
            self.assertEqual({ap.response(CASCADES[name], freq).magnitude_db for freq in FREQS}, {0.0})

    def test_allpass_phase_at_its_frequency(self):
        self.assertAlmostEqual(ap.response(CASCADES['AP1'], 80.0).phase_deg, -90.0)
        self.assertAlmostEqual(ap.response(CASCADES['AP2'], 80.0).phase_deg, -180.0)

    def test_allpass_phase_range(self):
        for name, end in (('AP1', -180.0), ('AP2', -360.0)):
            self.assertAlmostEqual(ap.response(CASCADES[name], 1e-4).phase_deg, 0.0, places=2)
            self.assertAlmostEqual(ap.response(CASCADES[name], 1e8).phase_deg, end, places=2)

    def test_allpass_group_delay_closed_form(self):
        """AP1: 2 / omega0 at DC. AP2: 4 Q / omega0 at its frequency."""
        omega = 2 * math.pi * 80
        self.assertAlmostEqual(ap.response(CASCADES['AP1'], 1e-6).gd_ms, 2000 / omega)
        self.assertAlmostEqual(ap.response(ap.allpass_sections(2, 80.0, 2.0), 80.0).gd_ms, 8000 / omega)

    def test_corner_levels(self):
        for name in ap.ALIGNMENTS:
            wanted = -6.0206 if name.startswith('LR') else -3.0103
            for kind in ('lowpass', 'highpass'):
                self.assertAlmostEqual(ap.response(CASCADES[f'{name} {kind}'], 80.0).magnitude_db, wanted, places=4)

    def test_slopes(self):
        for name, order in (('BW1', 1), ('BW2', 2), ('BW4', 4), ('LR2', 2), ('LR4', 4), ('BES2', 2)):
            sections = CASCADES[f'{name} lowpass']
            self.assertAlmostEqual(level(sections, 8000.0) - level(sections, 80000.0), 20 * order, delta=0.05)

    def test_magnitude_is_that_of_the_transfer_function(self):
        for name, sections in CASCADES.items():
            for freq in FREQS:
                with self.subTest(name, freq=freq):
                    self.assertAlmostEqual(ap.response(sections, freq).magnitude_db, level(sections, freq), places=9)

    def test_phase_is_that_of_the_transfer_function(self):
        for name, sections in CASCADES.items():
            for freq in FREQS:
                with self.subTest(name, freq=freq):
                    angle = math.degrees(cmath.phase(ap.transfer(sections, freq)))
                    self.assertAlmostEqual(ap.wrap_deg(ap.response(sections, freq).phase_deg - angle), 0.0, places=8)

    def test_phase_is_unwrapped_and_falls(self):
        for name, sections in CASCADES.items():
            phases = [ap.response(sections, freq).phase_deg for freq in ap.frequency_grid(steps_per_octave=48)]
            with self.subTest(name):
                steps = [before - after for before, after in zip(phases, phases[1:])]
                self.assertGreater(min(steps), 0)
                self.assertLess(max(steps), 90)

    def test_group_delay_is_positive(self):
        for name, sections in CASCADES.items():
            for freq in ap.frequency_grid():
                with self.subTest(name, freq=freq):
                    self.assertGreater(ap.response(sections, freq).gd_ms, 0)

    def test_group_delay_is_the_derivative_of_the_phase(self):
        for name, sections in CASCADES.items():
            for freq in FREQS:
                step = freq * 1e-5
                fall = ap.response(sections, freq - step).phase_deg - ap.response(sections, freq + step).phase_deg
                with self.subTest(name, freq=freq):
                    self.assertAlmostEqual(ap.response(sections, freq).gd_ms, 1000 * fall / 360 / (2 * step), places=4)

    def test_group_delay_cycles(self):
        item = ap.response(CASCADES['ported'], 40.0)
        self.assertAlmostEqual(item.gd_cycles, item.gd_ms / 1000 * 40.0)

    def test_linkwitz_riley_4_is_in_phase_everywhere(self):
        for freq in FREQS:
            low, high = (ap.response(CASCADES[f'LR4 {kind}'], freq).phase_deg for kind in ('lowpass', 'highpass'))
            self.assertAlmostEqual(ap.wrap_deg(low - high), 0.0, places=9)

    def test_linkwitz_riley_4_sums_flat(self):
        for freq in FREQS:
            total = ap.transfer(CASCADES['LR4 lowpass'], freq) + ap.transfer(CASCADES['LR4 highpass'], freq)
            self.assertAlmostEqual(abs(total), 1.0, places=12)

    def test_agrees_with_the_digital_biquads(self):
        """The bilinear filters of group_delay_advisor differ only by the warping."""
        for name in ('BW2', 'BW4', 'LR2', 'LR4'):
            for freq in (20.0, 80.0, 250.0):
                digital = gda.cascade_response(gda.crossover_biquads(name, 'lowpass', 80.0), freq)
                self.assertAlmostEqual(ap.response(CASCADES[f'{name} lowpass'], freq).gd_ms, digital.group_delay_ms,
                                       delta=0.02)

    def test_ported_box_is_a_fourth_order_highpass(self):
        sections = CASCADES['ported']
        self.assertAlmostEqual(level(sections, 0.2) - level(sections, 0.02), 80.0, delta=0.1)
        self.assertAlmostEqual(level(sections, 5000.0), 0.0, places=3)

    def test_transfer_functions_refuse_bad_values(self):
        for value in (0, -1.0, *NOT_NUMBERS):
            for call in (lambda: ap.response(CASCADES['AP1'], value), lambda: ap.allpass_sections(1, value),
                         lambda: ap.crossover_sections('LR4', 'lowpass', value), lambda: ap.ported_sections(value),
                         lambda: ap.sealed_sections(value)):
                with self.assertRaises(ap.AllpassEngineError):
                    call()

    def test_unknown_alignment_and_order(self):
        for call in (lambda: ap.crossover_sections('LR6', 'lowpass', 80.0),
                     lambda: ap.crossover_sections('LR4', 'bandpass', 80.0),
                     lambda: ap.allpass_sections(3, 80.0, 1.0), lambda: ap.allpass_sections(1, 80.0, 1.0)):
            with self.assertRaises(ap.AllpassEngineError):
                call()

    def test_grid_covers_the_band(self):
        grid = ap.frequency_grid()
        self.assertEqual((grid[0], grid[-1]), (15.0, 500.0))
        self.assertEqual(list(grid), sorted(set(grid)))

    def test_wrap(self):
        self.assertEqual([ap.wrap_deg(value) for value in (0, 270, -270, 180, -180, 540)], [0, -90, 90, 180, 180, 180])


class AuditTests(Case):
    def test_thresholds(self):
        for freq, cycles in ((15, 1.5), (100, 1.5), (math.sqrt(2) * 100, 1.25), (200, 1.0), (500, 1.0)):
            self.assertAlmostEqual(ap.audibility_threshold_cycles(freq), cycles)

    def test_matched_preset(self):
        report = ap.preset_report(MATCHED)
        self.assertEqual((report['flags'], report['before']['phase_diff_deg']), ([ap.CLEAN], 0.0))
        self.assertEqual((report['allpass'], report['allpass_source']), (None, 'not_needed'))

    def test_mismatched_preset(self):
        report = ap.preset_report(MISMATCHED)
        self.assertEqual((report['flags'], report['aligned_flags']), ([ap.MISMATCH], [ap.CLEAN]))
        self.assertAlmostEqual(report['before']['phase_diff_deg'], 90.0, places=3)

    def test_ported_preset_booms(self):
        report = ap.preset_report(PORTED)
        self.assertIn(ap.BOOM, report['flags'])
        self.assertGreater(report['before']['peak_gd_cycles'], 1.5)
        self.assertTrue(25 <= report['before']['peak_freq_hz'] <= 35)

    def test_allpass_does_not_hide_the_boom(self):
        report = ap.preset_report(PORTED)
        self.assertEqual(report['aligned_flags'], [ap.BOOM])
        self.assertGreater(report['aligned']['peak_gd_cycles'], report['before']['peak_gd_cycles'])
        self.assertIn('cannot remove group delay', ' '.join(report['recommendations']))

    def test_sealed_preset(self):
        report = ap.preset_report(SEALED)
        self.assertEqual((report['flags'], report['aligned_flags']), ([ap.CLEAN], [ap.CLEAN]))
        self.assertLess(report['before']['peak_gd_cycles'], 1.0)

    def test_presets_raise_the_listed_flags(self):
        for item in ap.list_presets():
            if item['safe']:
                self.assertEqual(ap.preset_report(item['name'])['flags'], item['expected_flags'])

    def test_mismatch_limit_is_exclusive(self):
        """The sealed box shifts the phase; its resonance sweeps the difference across 60 degrees."""
        for corner in range(20, 79, 2):
            result = ap.audit(ap.make_setup(crossover_hz=80.0, sealed_fc_hz=float(corner)))
            self.assertEqual(ap.MISMATCH in result['flags'], abs(result['phase_diff_deg']) > 60.0)
            self.assertEqual(ap.CLEAN in result['flags'], len(result['flags']) == 1 and ap.MISMATCH not in
                             result['flags'] and ap.BOOM not in result['flags'])

    def test_inverted_polarity_turns_by_180(self):
        plain, turned = (ap.phase_difference_deg(ap.make_setup(crossover_hz=80.0, sub_alignment='LR2',
                                                               main_alignment='LR2', invert_sub=value), 80.0)
                         for value in (False, True))
        self.assertAlmostEqual(plain, 180.0)
        self.assertAlmostEqual(turned, 0.0)

    def test_summation_loss(self):
        setup = ap.make_setup(crossover_hz=80.0)
        self.assertAlmostEqual(ap.summation_loss_db(setup, 80.0), 0.0)
        turned = ap.make_setup(crossover_hz=80.0, invert_sub=True)
        self.assertLess(ap.summation_loss_db(turned, 80.0), -100)

    def test_response_table(self):
        table = ap.preset_report(PORTED)['response']
        self.assertEqual((table[0]['freq_hz'], table[-1]['freq_hz']), (15.0, 500.0))
        self.assertIn(80.0, [row['freq_hz'] for row in table])
        for row in table:
            for path in ap.PATHS:
                self.assertEqual(set(row[path]), {'magnitude_db', 'phase_deg', 'gd_ms', 'gd_cycles'})
                self.assertGreater(row[path]['gd_ms'], 0)

    def test_report_applies_nothing(self):
        report = ap.preset_report(MATCHED)
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))


class SolverTests(Case):
    def test_every_pair_of_slopes_is_solved(self):
        for main in ap.ALIGNMENTS:
            for sub in ap.ALIGNMENTS:
                for invert in (False, True):
                    setup = ap.make_setup(crossover_hz=80.0, main_alignment=main, sub_alignment=sub, invert_sub=invert)
                    before = abs(ap.phase_difference_deg(setup, 80.0))
                    found = ap.solve_allpass(setup)
                    with self.subTest(main=main, sub=sub, invert=invert):
                        if before <= 15:
                            self.assertIsNone(found)
                            continue
                        after = abs(ap.phase_difference_deg(setup, 80.0, found))
                        self.assertLessEqual(after, 15)
                        self.assertLess(after, before)

    def test_leading_path_is_delayed(self):
        for fields, path in (({'sub_alignment': 'BW2'}, 'sub'),
                             ({'sub_alignment': 'BW2', 'invert_sub': True}, 'main')):
            setup = ap.make_setup(crossover_hz=80.0, **fields)
            self.assertEqual(ap.solve_allpass(setup).path, path)

    def test_magnitude_stays(self):
        setup = ap.make_setup(**ap.preset_fields(MISMATCHED))
        found = ap.solve_allpass(setup)
        for freq in ap.frequency_grid():
            plain = ap.response(setup.sections('sub'), freq).magnitude_db
            self.assertEqual(ap.response(setup.sections('sub') + found.sections('sub'), freq).magnitude_db, plain)

    def test_sum_gets_louder_to_the_ideal(self):
        report = ap.preset_report(MISMATCHED)
        self.assertLess(report['before']['summation_loss_db'], -2.5)
        self.assertGreater(report['aligned']['summation_loss_db'], -0.01)

    def test_better_around_the_crossover_too(self):
        setup = ap.make_setup(**ap.preset_fields(MISMATCHED))
        found = ap.solve_allpass(setup)
        for freq in (60.0, 70.0, 90.0, 110.0):
            self.assertLess(abs(ap.phase_difference_deg(setup, freq, found)), abs(ap.phase_difference_deg(setup, freq)))

    def test_deterministic(self):
        setup = ap.make_setup(**ap.preset_fields(PORTED))
        self.assertEqual(ap.solve_allpass(setup), ap.solve_allpass(setup))

    def test_order_can_be_fixed(self):
        for order in (1, 2):
            setup = ap.make_setup(crossover_hz=80.0, sub_alignment='BW2', allpass_order=order)
            found = ap.solve_allpass(setup)
            self.assertEqual(found.order, order)
            self.assertLessEqual(abs(ap.phase_difference_deg(setup, 80.0, found)), 15)

    def test_q_can_be_fixed(self):
        found = ap.solve_allpass(ap.make_setup(crossover_hz=80.0, sub_alignment='BW2', allpass_q=1.0))
        self.assertEqual((found.order, found.q), (2, 1.0))

    def test_first_order_cannot_turn_by_180(self):
        report = ap.analyze(crossover_hz=80.0, invert_sub=True, allpass_order=1)
        self.assertEqual((report['allpass_source'], report['allpass']), ('not_found', None))
        self.assertIn('polarity', ' '.join(report['recommendations']))

    def test_stated_allpass_is_used(self):
        report = ap.analyze(crossover_hz=80.0, sub_alignment='BW2', allpass_freq_hz=80.0)
        self.assertEqual((report['allpass_source'], report['allpass']['order']), ('stated', 1))
        self.assertAlmostEqual(report['aligned']['phase_diff_deg'], 0.0, places=3)

    def test_stated_allpass_that_misses(self):
        report = ap.analyze(crossover_hz=80.0, sub_alignment='BW2', allpass_freq_hz=20.0, allpass_q=5.0)
        self.assertIn(ap.MISMATCH, report['aligned_flags'])
        self.assertIn('leaves more than 15 degrees', ' '.join(report['recommendations']))


class SafetyTests(Case):
    def test_crossover_out_of_bounds(self):
        for value in (0, -80.0, 24000.0, 30000.0):
            self.refused('crossover_hz', ap.AllpassSafetyError, crossover_hz=value)

    def test_crossover_is_required(self):
        with self.assertRaises(ap.AllpassEngineError):
            ap.make_setup()

    def test_sample_rates(self):
        for rate in (44100, 48000, 88200, 96000, 176400, 192000):
            self.assertEqual(ap.make_setup(crossover_hz=80.0, sample_rate_hz=rate).sample_rate_hz, rate)
        for rate in (0, -48000, 8000, 22050, 47999, 384000):
            self.refused('sample_rate_hz', ap.AllpassSafetyError, sample_rate_hz=rate)

    def test_allpass_q(self):
        for value in (0, -0.5, 10.01, 25.0):
            self.refused('allpass_q', ap.AllpassSafetyError, allpass_q=value)
            with self.assertRaises(ap.AllpassSafetyError):
                ap.allpass_sections(2, 80.0, value)
        ap.make_setup(crossover_hz=80.0, allpass_q=10.0)

    def test_subsonic_floor(self):
        self.assertEqual([ap.subsonic_floor_hz(fb) for fb in (20.0, 24.0, 28.0, 40.0)], [18.0, 18.0, 21.0, 30.0])
        for tuning, floor in ((20.0, 18.0), (28.0, 21.0), (40.0, 30.0)):
            ap.make_setup(crossover_hz=80.0, ported_fb_hz=tuning, subsonic_hz=floor)
            error = self.refused('below the floor', ap.AllpassSafetyError, ported_fb_hz=tuning,
                                 subsonic_hz=floor - 0.01)
            self.assertEqual(error.code, 'subsonic_below_ported_floor')

    def test_between_the_two_ratios_is_refused(self):
        """0.72 * Fb would pass a floor of 0.7 * Fb, but not the stricter one enforced here."""
        self.refused('below the floor', ported_fb_hz=40.0, subsonic_hz=28.8)

    def test_floor_is_that_of_the_policy_engine(self):
        self.assertEqual((ap.SUBSONIC_MIN_HZ, ap.SUBSONIC_RATIO),
                         (agent_policy_engine.SUBSONIC_MIN_HZ, agent_policy_engine.SUBSONIC_RATIO))

    def test_ported_needs_a_subsonic_highpass(self):
        self.assertEqual(self.refused('needs a subsonic', ported_fb_hz=28.0).code, 'subsonic_missing')

    def test_port_tuning(self):
        for value in (0, -28.0):
            self.refused('ported_fb_hz', ap.AllpassSafetyError, ported_fb_hz=value, subsonic_hz=24.0)

    def test_boost_flag(self):
        self.refused('allow_positive_gain_boost', ap.AllpassSafetyError, allow_positive_gain_boost=True)

    def test_positive_gain(self):
        for value in (0.01, 3.0):
            self.refused('gain_db', ap.AllpassSafetyError, gain_db=value)
        self.assertEqual(ap.make_setup(crossover_hz=80.0, gain_db=-3.0).gain_db, -3.0)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0.0, 1.0):
            self.refused('limiter_dbfs', ap.AllpassSafetyError, limiter_dbfs=value)
        for value in (-12.0, -0.1):
            self.assertEqual(ap.make_setup(crossover_hz=80.0, limiter_dbfs=value).limiter_dbfs, value)

    def test_not_numbers(self):
        for name in ('crossover_hz', 'sample_rate_hz', 'subsonic_hz', 'sealed_fc_hz', 'sealed_qtc', 'ported_fb_hz',
                     'ported_fs_hz', 'ported_qts', 'ported_ql', 'ported_compliance_ratio', 'allpass_freq_hz',
                     'allpass_q', 'gain_db', 'limiter_dbfs'):
            for value in NOT_NUMBERS:
                with self.subTest(name, value=str(value)[:9]):
                    self.refused(name, **{name: value})

    def test_flags_must_be_bools(self):
        for name in ('invert_sub', 'allow_positive_gain_boost'):
            for value in (1, 0, 'yes', None):
                self.refused(name, **{name: value})

    def test_contradictions(self):
        self.refused('sealed or ported', sealed_fc_hz=32.0, ported_fb_hz=28.0, subsonic_hz=24.0)
        self.refused('below crossover_hz', subsonic_hz=80.0)
        self.refused('no Q', allpass_order=1, allpass_q=1.0)
        self.refused('needs allpass_freq_hz', allpass_path='sub')
        self.refused('ported_fs_hz', ported_fs_hz=25.0)

    def test_unknown_field_and_preset(self):
        self.refused('unknown field', volume=11)
        for name in ('nope', None, 1, []):
            with self.assertRaises(ap.AllpassEngineError):
                ap.preset_report(name)

    def test_unsafe_presets_raise(self):
        for name in UNSAFE:
            with self.assertRaises(ap.AllpassSafetyError):
                ap.preset_report(name)


class ConfigTests(Case):
    def test_linter_finds_nothing_on_safe_presets(self):
        for name in SAFE:
            setup = ap.make_setup(**ap.preset_fields(name))
            ported = {'ported_sub_channels': [2], 'port_tuning_hz': 28.0} if name == PORTED else {}
            result = lint_dsp_config(ap.to_camilladsp_config(setup), speaker_mode='2.1', **ported)
            with self.subTest(name):
                self.assertEqual((result['verdict'], result['violations'], result['warnings']), ('pass', [], []))

    def test_linter_finds_nothing_on_other_setups(self):
        for rate in ap.SAMPLE_RATES_HZ:
            for main in ap.ALIGNMENTS:
                for sub in ap.ALIGNMENTS:
                    ap.to_camilladsp_config(ap.make_setup(crossover_hz=90.0, main_alignment=main, sub_alignment=sub,
                                                          sample_rate_hz=rate, gain_db=-2.0))

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = ap.to_camilladsp_config(ap.make_setup(**ap.preset_fields(name)))
            self.assertEqual(config['pipeline'][-1],
                             {'type': 'Filter', 'channels': [0, 1, 2], 'names': ['safety_limiter']})
            self.assertTrue(-12.0 <= config['filters']['safety_limiter']['parameters']['clip_limit'] <= -0.1)

    def test_no_positive_gain_anywhere(self):
        for name in SAFE:
            text = ap.to_yaml(ap.make_setup(**ap.preset_fields(name)))
            gains = [float(value) for value in re.findall(r'gain: (\S+)', text)]
            self.assertTrue(gains)
            self.assertLessEqual(max(gains), 0.0)

    def test_yaml_reads_back(self):
        parse = yaml_reader()
        for name in SAFE:
            setup = ap.make_setup(**ap.preset_fields(name))
            self.assertEqual(parse(ap.to_yaml(setup)), ap.to_camilladsp_config(setup))

    def test_emitted_filters_are_in_phase(self):
        """The digital filters, as dsp_linter evaluates them, close the gap that the analog model has closed."""
        for fields in ({'sub_alignment': 'BW2'}, {'main_alignment': 'BW2'}, {'main_alignment': 'BES2'},
                       {'sub_alignment': 'BW2', 'invert_sub': True}, {'sub_alignment': 'BW1'}):
            setup = ap.make_setup(crossover_hz=80.0, **fields)
            with self.subTest(fields):
                self.assertAlmostEqual(emitted_phase_diff(setup, 80.0), 0.0, delta=0.5)

    def test_allpass_in_the_config(self):
        for name, kind in ((MISMATCHED, 'Allpass'), (SEALED, 'AllpassFO')):
            config = ap.to_camilladsp_config(ap.make_setup(**ap.preset_fields(name)))
            self.assertEqual(config['filters']['sub_allpass']['parameters']['type'], kind)
        config = ap.to_camilladsp_config(ap.make_setup(**ap.preset_fields(MATCHED)))
        self.assertNotIn('sub_allpass', config['filters'])

    def test_config_that_cannot_run_is_refused(self):
        """The Bessel section would lie above half the sample rate."""
        with self.assertRaises(ap.AllpassEngineError):
            ap.to_yaml(ap.make_setup(crossover_hz=20000.0, main_alignment='BES2', sub_alignment='BES2'))


class CommandTests(Case):
    def test_safe_presets(self):
        for name in SAFE:
            status, out, err = run('--preset', name)
            self.assertEqual((status, err), (0, ''))
            self.assertIn('dsp_linter: PASS, 0 violations, 0 warnings', out)

    def test_json(self):
        for name in SAFE:
            status, out, _ = run('--preset', name, '--json')
            self.assertEqual((status, json.loads(out)), (0, ap.preset_report(name)))

    def test_emit_yaml(self):
        for name in SAFE:
            status, out, _ = run('--preset', name, '--emit-yaml')
            self.assertEqual((status, out), (0, ap.to_yaml(ap.make_setup(**ap.preset_fields(name)))))

    def test_json_with_yaml(self):
        report = json.loads(run('--preset', MISMATCHED, '--json', '--emit-yaml')[1])
        self.assertIn('sub_allpass:', report['camilladsp_yaml'])

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line for line in out.splitlines() if not line.startswith(' ')], [*SAFE, *UNSAFE])

    def test_list_presets_json(self):
        listed = json.loads(run('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in listed if not item['safe']], list(UNSAFE))

    def test_unsafe_presets(self):
        for name, needle in zip(UNSAFE, ('below the floor of 21 Hz', 'allpass_q')):
            for extra in ((), ('--emit-yaml',)):
                self.cli_refused(needle, '--preset', name, *extra)

    def test_refusal_as_json(self):
        status, out, _ = run('--preset', UNSAFE[0], '--json')
        result = json.loads(out)
        self.assertEqual((status, result['ok'], result['error']['code']), (2, False, 'subsonic_below_ported_floor'))

    def test_unknown_preset(self):
        self.cli_refused('preset: must be one of', '--preset', 'nope')

    def test_argument_errors(self):
        self.cli_refused('unrecognized', '--nope')
        self.cli_refused('invalid float', '--crossover-hz', 'eighty')
        self.cli_refused('invalid choice', '--crossover-hz', '80', '--sub-alignment', 'LR6')

    def test_nothing_to_do(self):
        self.cli_refused('nothing to do')

    def test_cli_ported_subsonic_floor(self):
        self.cli_refused('below the floor of 30 Hz', '--crossover-hz', '80', '--ported-fb-hz', '40',
                         '--subsonic-hz', '28.8')

    def test_cli_crossover_and_rate(self):
        for arguments in (('0',), ('-80',), ('24000',), ('nan',), ('inf',)):
            self.cli_refused('crossover_hz', '--crossover-hz=' + arguments[0])
        self.cli_refused('sample_rate_hz', '--crossover-hz', '80', '--sample-rate-hz', '32000')

    def test_cli_other_bounds(self):
        for name, value in (('allpass-q', '0'), ('allpass-q', '10.5'), ('ported-fb-hz', '0'), ('gain-db', '0.5'),
                            ('limiter-dbfs', '0'), ('limiter-dbfs', '-13')):
            self.cli_refused(name.replace('-', '_'), '--crossover-hz', '80', f'--{name}={value}')
        self.cli_refused('allow_positive_gain_boost', '--crossover-hz', '80', '--allow-positive-gain-boost')

    def test_options_replace_values_of_a_preset(self):
        report = json.loads(run('--preset', MATCHED, '--crossover-hz', '100', '--json')[1])
        self.assertEqual(report['setup']['crossover_hz'], 100.0)


class RepositoryTests(Case):
    def test_registered_last(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        tests = re.search(r'^TESTS = \((.*?)^\)', text, re.M | re.S).group(1)
        names = re.findall(r"^    '([^']+)',$", tests, re.M)
        self.assertEqual(names.count('allpass_group_delay_engine.py'), 1)
        # Later engines append behind this one.
        self.assertGreater(names.index('allpass_group_delay_engine.py'), names.index('bass_trap_advisor.py'))
        at = names.index('group_delay_advisor.py')
        self.assertEqual(names[at:at + 3], ['group_delay_advisor.py', 'thermal_compression_advisor.py',
                                            'port_velocity_advisor.py'])

    def test_examples_of_the_page(self):
        """Every command of the page prints what is shown below it; ``...`` stands for lines left out."""
        blocks = re.findall(r'```text\n\$ (python3 -m garage_audio\.allpass_group_delay_engine.*?)\n(.*?)```',
                            PAGE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, shown in blocks:
            _, out, err = run(*shlex.split(command)[3:])
            for part in shown.split('...\n'):
                with self.subTest(command):
                    self.assertIn(part, out + err)


if __name__ == '__main__':
    unittest.main()
