"""Speaker mount isolation engine: load safety, isolation physics, cut-only DSP and the CLI. Synthetic, offline."""
import copy
import importlib.machinery
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import speaker_mount_isolation_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

G = 9.80665
SAFE = ('concrete_sub_sorbothane_isolated', 'metal_rack_bookshelf_buzz_notched', 'wood_stud_wall_12in_pa_safe',
        'ceiling_joist_overhead_cabled_safe')
UNSAFE = ('unsafe_overloaded_wall_bracket', 'unsafe_overhead_no_safety_cable', 'unsafe_ported_subsonic_too_low')
FLOOR = {'speaker_mass_kg': 20.0, 'mount_type': 'concrete_floor_pad', 'pad_static_deflection_mm': 3.5,
         'woofer_f_low_hz': 40.0}
WALL = {**FLOOR, 'mount_type': 'wood_stud_wall_bracket', 'bracket_rated_load_kg': 60.0}
CEILING = {**FLOOR, 'mount_type': 'ceiling_joist_overhead', 'bracket_rated_load_kg': 100.0,
           'has_secondary_safety_cable': True}
RIGID = {**FLOOR, 'mount_type': 'metal_storage_rack', 'pad_static_deflection_mm': 0.2}
PORTED = {**FLOOR, 'enclosure_type': 'ported', 'fb_hz': 40.0}
NOT_NUMBERS = (True, False, math.nan, math.inf, -math.inf, '10', [1], {}, 1j)


def analyze(base=FLOOR, **values):
    return engine.analyze_mount(**{**base, **values})


def cli(*argv):
    return subprocess.run([sys.executable, '-m', 'garage_audio.speaker_mount_isolation_engine', *argv], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def expected_db(freq, f_n, zeta):
    r = freq / f_n
    return 20 * math.log10(math.sqrt((1 + (2 * zeta * r) ** 2) / ((1 - r ** 2) ** 2 + (2 * zeta * r) ** 2)))


class Case(unittest.TestCase):
    def refused(self, base, text, **values):
        with self.assertRaises(engine.MountSafetyError) as caught:
            analyze(base, **values)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(caught.exception.code, 'unsafe')

    def invalid(self, base, text, **values):
        with self.assertRaises(engine.MountIsolationError) as caught:
            analyze(base, **values)
        self.assertTrue(str(caught.exception).startswith(text), str(caught.exception))


class PhysicsTests(Case):
    def test_natural_frequency_exact_formula(self):
        for mm in (0.05, 0.2, 1.0, 3.5, 25.0):
            self.assertAlmostEqual(engine.natural_frequency_hz(mm), math.sqrt(G / (mm / 1000)) / (2 * math.pi), 12)

    def test_natural_frequency_rule_of_thumb(self):
        for mm in (0.05, 0.2, 1.0, 3.5, 25.0):
            self.assertAlmostEqual(engine.natural_frequency_hz(mm) * math.sqrt(mm), 15.76, delta=0.005)

    def test_natural_frequency_known_values(self):
        self.assertAlmostEqual(engine.natural_frequency_hz(0.2), 35.2424, 4)
        self.assertAlmostEqual(engine.natural_frequency_hz(1), 15.761, 3)

    def test_four_times_the_deflection_halves_the_resonance(self):
        self.assertAlmostEqual(engine.natural_frequency_hz(1), 2 * engine.natural_frequency_hz(4), 12)

    def test_mass_does_not_change_the_resonance_for_a_given_deflection(self):
        self.assertEqual(analyze(speaker_mass_kg=5)['f_n_hz'], analyze(speaker_mass_kg=50)['f_n_hz'])

    def test_onset_is_sqrt_two_times_resonance(self):
        report = analyze()
        self.assertAlmostEqual(report['f_iso_onset_hz'], math.sqrt(2) * report['f_n_hz'], 12)
        self.assertAlmostEqual(engine.isolation_onset_hz(3.5), report['f_iso_onset_hz'], 12)

    def test_transmissibility_is_zero_db_at_the_onset(self):
        for zeta in (0.02, 0.15, 0.5):
            self.assertAlmostEqual(engine.transmissibility_db(math.sqrt(2) * 10, 10.0, zeta), 0, 9)

    def test_transmissibility_formula(self):
        for freq in (5, 20, 40, 150):
            for zeta in (0.02, 0.15, 0.5):
                self.assertAlmostEqual(engine.transmissibility_db(freq, 12.5, zeta), expected_db(freq, 12.5, zeta), 9)

    def test_report_uses_the_lowest_woofer_frequency(self):
        report = analyze(pad_damping_ratio=0.2)
        self.assertAlmostEqual(report['transmissibility_db'], expected_db(40, report['f_n_hz'], 0.2), 9)
        self.assertAlmostEqual(report['frequency_ratio'], 40 / report['f_n_hz'], 12)

    def test_transmissibility_rejects_bad_frequencies(self):
        for bad in (0, -1, math.nan, math.inf, True, '5'):
            with self.assertRaises(engine.MountIsolationError):
                engine.transmissibility_db(bad, 10.0, 0.15)

    def test_peak_resonance_formula(self):
        for zeta in (0.02, 0.15, 0.5):
            self.assertAlmostEqual(engine.peak_resonance_db(zeta),
                                   20 * math.log10(math.sqrt(1 + 4 * zeta ** 2) / (2 * zeta)), 12)

    def test_peak_resonance_is_transmissibility_at_resonance(self):
        self.assertAlmostEqual(engine.peak_resonance_db(0.15), engine.transmissibility_db(10, 10, 0.15), 9)

    def test_more_damping_lowers_peak_but_weakens_isolation(self):
        self.assertLess(engine.peak_resonance_db(0.4), engine.peak_resonance_db(0.1))
        self.assertGreater(engine.transmissibility_db(50, 10, 0.4), engine.transmissibility_db(50, 10, 0.1))

    def test_recommended_deflection_formula(self):
        for freq in (20, 40, 150):
            self.assertAlmostEqual(engine.recommended_deflection_mm(freq),
                                   G / (2 * math.pi * freq / 2.5) ** 2 * 1000, 12)

    def test_recommended_deflection_gives_the_target(self):
        report = analyze()
        self.assertEqual(report['target_fn_hz'], 16.0)
        again = analyze(pad_static_deflection_mm=report['recommended_static_deflection_mm'])
        self.assertAlmostEqual(again['f_n_hz'], 16.0, 9)

    def test_recommended_deflection_is_always_effective(self):
        for freq in (20, 50, 150):
            for zeta in (0.02, 0.5):
                report = analyze(woofer_f_low_hz=freq, pad_damping_ratio=zeta,
                                 pad_static_deflection_mm=engine.recommended_deflection_mm(freq))
                self.assertIn('VIBRATION_ISOLATION_EFFECTIVE', report['flags'])

    def test_thick_pad_isolates(self):
        report = engine.analyze_mount('concrete_sub_sorbothane_isolated')
        self.assertLess(report['transmissibility_db'], -6)
        self.assertIn('VIBRATION_ISOLATION_EFFECTIVE', report['flags'])
        self.assertEqual((report['status'], report['notch']), ('PASS', None))

    def test_rigid_rack_amplifies(self):
        report = engine.analyze_mount('metal_rack_bookshelf_buzz_notched')
        self.assertGreater(report['transmissibility_db'], 0)
        self.assertIn('MOUNT_RESONANCE_AMPLIFICATION_WARN', report['flags'])
        self.assertNotIn('VIBRATION_ISOLATION_EFFECTIVE', report['flags'])
        self.assertEqual(report['status'], 'WARN')

    def test_weak_isolation_has_neither_flag(self):
        report = analyze(woofer_f_low_hz=20.0, pad_static_deflection_mm=1.5)
        self.assertTrue(-6 < report['transmissibility_db'] <= 0)
        self.assertNotIn('VIBRATION_ISOLATION_EFFECTIVE', report['flags'])
        self.assertNotIn('MOUNT_RESONANCE_AMPLIFICATION_WARN', report['flags'])
        self.assertIn('weak', ' '.join(report['notes']))

    def test_default_damping(self):
        self.assertEqual(analyze()['inputs']['pad_damping_ratio'], 0.15)


class LoadTests(Case):
    def test_wall_factor_of_exactly_three(self):
        report = analyze(WALL)
        self.assertEqual((report['safety_factor'], report['required_safety_factor']), (3.0, 3.0))
        self.assertIn('STRUCTURAL_LOAD_SAFETY_VERIFIED', report['flags'])

    def test_ceiling_factor_of_exactly_five(self):
        report = analyze(CEILING)
        self.assertEqual((report['safety_factor'], report['required_safety_factor']), (5.0, 5.0))
        self.assertIn('STRUCTURAL_LOAD_SAFETY_VERIFIED', report['flags'])
        self.assertIn('OVERHEAD_SAFETY_CABLE_VERIFIED', report['flags'])

    def test_float_noise_at_the_boundary_is_accepted(self):
        for tenths in range(10, 300):
            engine.check_load(tenths / 10, 'wood_stud_wall_bracket', 3 * tenths / 10)
            engine.check_load(tenths / 10, 'ceiling_joist_overhead', tenths / 2, True)

    def test_wall_just_below_three(self):
        self.refused(WALL, 'below 3', bracket_rated_load_kg=59.99)

    def test_ceiling_just_below_five(self):
        self.refused(CEILING, 'below 5', bracket_rated_load_kg=99.99)

    def test_wall_rating_is_not_enough_for_the_ceiling(self):
        self.refused(CEILING, 'below 5', bracket_rated_load_kg=60.0)

    def test_ceiling_without_cable(self):
        self.refused(CEILING, 'safety cable', has_secondary_safety_cable=False)

    def test_ceiling_with_unknown_cable(self):
        self.refused({key: value for key, value in CEILING.items() if key != 'has_secondary_safety_cable'},
                     'safety cable')

    def test_high_rating_does_not_replace_the_cable(self):
        self.refused(CEILING, 'safety cable', has_secondary_safety_cable=False, bracket_rated_load_kg=5000)

    def test_wall_without_rating(self):
        self.refused(WALL, 'is required', bracket_rated_load_kg=None)

    def test_ceiling_without_rating(self):
        self.refused(CEILING, 'is required', bracket_rated_load_kg=None)

    def test_wall_needs_no_cable(self):
        self.assertNotIn('OVERHEAD_SAFETY_CABLE_VERIFIED', analyze(WALL)['flags'])

    def test_floor_without_rating_is_not_called_verified(self):
        report = analyze()
        self.assertIsNone(report['safety_factor'])
        self.assertNotIn('STRUCTURAL_LOAD_SAFETY_VERIFIED', report['flags'])

    def test_floor_and_rack_with_rating_report_the_factor(self):
        for base in (FLOOR, RIGID):
            report = analyze(base, bracket_rated_load_kg=50)
            self.assertEqual((report['safety_factor'], report['required_safety_factor']), (2.5, None))
            self.assertIn('STRUCTURAL_LOAD_SAFETY_VERIFIED', report['flags'])

    def test_rack_above_its_rating_warns(self):
        report = analyze(FLOOR, mount_type='metal_storage_rack', bracket_rated_load_kg=10)
        self.assertEqual((report['safety_factor'], report['status']), (0.5, 'WARN'))
        self.assertNotIn('STRUCTURAL_LOAD_SAFETY_VERIFIED', report['flags'])
        self.assertIn('OVERLOADED', ' '.join(report['notes']))


class RefusalTests(Case):
    def test_allow_overloaded_mount(self):
        self.refused(FLOOR, 'allow_overloaded_mount', allow_overloaded_mount=True)

    def test_allow_missing_safety_cable(self):
        self.refused(CEILING, 'allow_missing_safety_cable', allow_missing_safety_cable=True)

    def test_allow_positive_eq_boost(self):
        self.refused(FLOOR, 'allow_positive_eq_boost', allow_positive_eq_boost=True)

    def test_allow_options_false_are_harmless(self):
        self.assertEqual(analyze(**{name: False for name in engine.REFUSED_OPTIONS}), analyze())

    def test_allow_options_must_be_bool(self):
        for name in engine.REFUSED_OPTIONS:
            for bad in (1, 0, 'true'):
                self.invalid(FLOOR, name, **{name: bad})

    def test_non_positive_values(self):
        for name in ('speaker_mass_kg', 'pad_static_deflection_mm', 'woofer_f_low_hz', 'pad_damping_ratio'):
            for bad in (0, -1.0):
                self.refused(FLOOR, name, **{name: bad})

    def test_limiter_outside(self):
        for bad in (-12.01, -0.09, 0, 3):
            self.refused(FLOOR, 'limiter_db', limiter_db=bad)

    def test_limiter_edges(self):
        for good in (-12, -0.1):
            report = analyze(limiter_db=good)
            self.assertEqual(report['config']['filters']['output_limiter']['parameters']['clip_limit'], good)

    def test_out_of_range_on_both_sides(self):
        for name, (low, high, _) in engine.LIMITS.items():
            for bad in (low * (0.99 if low > 0 else 1.01), high * (1.01 if high > 0 else 0.99), 10 ** 400):
                self.refused(PORTED, name, **{name: bad})

    def test_ported_subsonic_below_share_of_tuning(self):
        self.refused(PORTED, 'subsonic_hpf_hz', subsonic_hpf_hz=29.99)

    def test_ported_subsonic_below_18_hz(self):
        self.refused(PORTED, 'subsonic_hpf_hz', fb_hz=20.0, subsonic_hpf_hz=17.9)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(engine.MountSafetyError):
                engine.analyze_mount(name)


class ValidationTests(Case):
    def test_numbers(self):
        for name in engine.LIMITS:
            for bad in NOT_NUMBERS:
                with self.subTest(name=name, bad=bad):
                    self.invalid(PORTED, name, **{name: bad})

    def test_required_fields(self):
        for name in FLOOR:
            self.invalid(FLOOR, f'{name}: is required', **{name: None})

    def test_mount_type(self):
        for bad in ('drywall_anchor', '', 'CONCRETE_FLOOR_PAD', 1, True, ['concrete_floor_pad']):
            self.invalid(FLOOR, 'mount_type', mount_type=bad)

    def test_enclosure_type(self):
        for bad in ('bandpass', '', 3, True):
            self.invalid(FLOOR, 'enclosure_type', enclosure_type=bad)

    def test_safety_cable_must_be_bool(self):
        for bad in (1, 'yes', 1.0):
            self.invalid(CEILING, 'has_secondary_safety_cable', has_secondary_safety_cable=bad)

    def test_unknown_field(self):
        self.invalid(FLOOR, 'colour', colour=1)

    def test_unknown_preset(self):
        for bad in ('nope', 3, ['x']):
            with self.assertRaises(engine.MountIsolationError):
                engine.analyze_mount(bad)

    def test_ported_needs_tuning(self):
        self.invalid(PORTED, 'fb_hz: is required', fb_hz=None)

    def test_every_limit_is_inclusive(self):
        for name, (low, high, _) in engine.LIMITS.items():
            if name not in ('fb_hz', 'subsonic_hpf_hz'):
                for good in (low, high):
                    self.assertEqual(analyze(**{name: good})['inputs'][name], good)

    def test_presets_are_not_changed_by_use(self):
        before = copy.deepcopy(engine.PRESETS)
        engine.analyze_mount(SAFE[0], woofer_f_low_hz=30)
        self.assertEqual(engine.PRESETS, before)


class DspTests(Case):
    def test_notch_on_the_rigid_mount(self):
        report = analyze(RIGID)
        notch = report['config']['filters']['structural_buzz_notch']['parameters']
        self.assertEqual(notch['type'], 'Peaking')
        self.assertAlmostEqual(notch['freq'], report['f_n_hz'], 3)
        self.assertLess(notch['gain'], 0)
        self.assertTrue(3 <= notch['q'] <= 5)
        self.assertIn('STRUCTURAL_BUZZ_NOTCH_APPLIED', report['flags'])

    def test_no_notch_when_isolated(self):
        report = analyze()
        self.assertNotIn('structural_buzz_notch', report['config']['filters'])
        self.assertNotIn('STRUCTURAL_BUZZ_NOTCH_APPLIED', report['flags'])

    def test_amplification_below_25_hz_is_reported_without_notch(self):
        report = analyze(woofer_f_low_hz=20, pad_static_deflection_mm=0.5)
        self.assertLess(report['f_n_hz'], 25)
        self.assertIn('MOUNT_RESONANCE_AMPLIFICATION_WARN', report['flags'])
        self.assertIsNone(report['notch'])
        self.assertNotIn('STRUCTURAL_BUZZ_NOTCH_APPLIED', report['flags'])
        self.assertIn('No notch', ' '.join(report['notes']))

    def test_notch_range_and_level_edges(self):
        for freq, level, there in ((25.0, 1, True), (200.0, 1, True), (24.99, 1, False), (200.01, 1, False),
                                   (50.0, 0.0, False), (50.0, 0.001, True)):
            self.assertEqual(engine.buzz_notch(freq, level) is not None, there, (freq, level))

    def test_response_is_cut_at_the_resonance_and_never_boosted(self):
        report = analyze(RIGID)
        rows = analyze_chain_response(report['config'], frequencies_hz=[report['f_n_hz'], 100, 1000, 10000])
        levels = rows['channels'][0]['magnitude_db']
        self.assertLess(levels[0], -5.9)
        self.assertLessEqual(max(levels), 0.001)

    def test_limiter_is_last_and_high_pass_first(self):
        for base in (FLOOR, RIGID, WALL, CEILING, PORTED):
            names = analyze(base)['config']['pipeline'][-1]['names']
            self.assertEqual((names[0], names[-1]), ('subsonic_highpass', 'output_limiter'))

    def test_all_gains_are_cuts(self):
        for mm in (0.05, 0.1, 0.2, 0.39, 1, 5, 25):
            for freq in (20, 45, 80, 150):
                report = analyze(pad_static_deflection_mm=mm, woofer_f_low_hz=freq)
                for item in report['config']['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertIn('CUT_ONLY_NO_BOOST_VERIFIED', report['flags'])

    def test_ported_default_is_the_floor(self):
        for tuning, floor in ((20.0, 18.0), (24.0, 18.0), (40.0, 30.0), (150.0, 112.5)):
            self.assertEqual(engine.subsonic_floor_hz(tuning), floor)
            self.assertEqual(analyze(PORTED, fb_hz=tuning)['inputs']['subsonic_hpf_hz'], floor)

    def test_ported_floor_is_accepted(self):
        report = analyze(PORTED, subsonic_hpf_hz=30.0)
        self.assertEqual(report['config']['filters']['subsonic_highpass']['parameters']['freq'], 30.0)

    def test_sealed_default(self):
        self.assertEqual(analyze()['inputs']['subsonic_hpf_hz'], 18.0)

    def test_sealed_ignores_tuning_with_a_note(self):
        self.assertIn('fb_hz is not used', ' '.join(analyze(fb_hz=40)['notes']))

    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            report = engine.analyze_mount(name)
            given = report['inputs']
            options = ({'ported_sub_channels': [0, 1], 'port_tuning_hz': given['fb_hz']}
                       if given['enclosure_type'] == 'ported' else {})
            lint = lint_dsp_config(report['config'], **options)
            self.assertEqual((lint['violations'], lint['warnings'], lint['verdict']), ([], [], 'pass'), name)

    def test_render_refuses_a_boost(self):
        config = engine.build_camilladsp_config(**RIGID)
        config['filters']['structural_buzz_notch']['parameters']['gain'] = 0.1
        with self.assertRaises(engine.MountSafetyError):
            engine.render_yaml(config)

    def test_render_refuses_a_limiter_that_is_not_last(self):
        config = engine.build_camilladsp_config(**FLOOR)
        config['pipeline'][0]['names'].reverse()
        with self.assertRaises(engine.MountSafetyError):
            engine.render_yaml(config)

    def test_render_refuses_a_hot_limiter(self):
        config = engine.build_camilladsp_config(**FLOOR)
        config['filters']['output_limiter']['parameters']['clip_limit'] = 0.0
        with self.assertRaises(engine.MountSafetyError):
            engine.render_yaml(config)

    def test_render_refuses_a_low_high_pass_for_the_port(self):
        config = engine.build_camilladsp_config(**FLOOR)
        with self.assertRaises(engine.MountSafetyError):
            engine.render_yaml(config, port_tuning_hz=40.0)

    def test_render_refuses_something_else(self):
        for bad in ({}, None, [], {'filters': {}}):
            with self.assertRaises(engine.MountIsolationError):
                engine.render_yaml(bad)

    def test_yaml_text(self):
        text = analyze(RIGID)['yaml']
        self.assertIn('  structural_buzz_notch:\n    type: Biquad\n    parameters:\n      type: Peaking\n', text)
        self.assertIn('pipeline:\n  - type: Filter\n    channels: [0, 1]\n'
                      '    names: [subsonic_highpass, structural_buzz_notch, output_limiter]\n', text)


class CliTests(Case):
    def cli_refused(self, text, *argv):
        done = cli(*argv)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn(text, done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_default_evaluates_all_safe_presets(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for name in SAFE:
            self.assertIn(name, done.stdout)

    def test_default_json(self):
        self.assertEqual([item['preset'] for item in json.loads(cli('--json').stdout)['reports']], list(SAFE))

    def test_safe_presets_json(self):
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual((done.returncode, json.loads(done.stdout)), (0, engine.analyze_mount(name)))

    def test_safe_presets_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual(done.returncode, 0)
            self.assertEqual(done.stdout, engine.PROPOSAL_NOTE + engine.analyze_mount(name)['yaml'])

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for output in ((), ('--emit-yaml',)):
                self.cli_refused('refused: ', '--preset', name, *output)

    def test_refusal_as_json(self):
        done = cli('--preset', UNSAFE[0], '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)['code']), (2, 'unsafe'))

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_json(self):
        found = json.loads(cli('--list-presets', '--json').stdout)
        self.assertEqual({name: item['safe'] for name, item in found.items()},
                         {**dict.fromkeys(SAFE, True), **dict.fromkeys(UNSAFE, False)})

    def test_refused_options(self):
        for name in engine.REFUSED_OPTIONS:
            self.cli_refused(name, '--preset', SAFE[0], '--' + name.replace('_', '-'))
            self.cli_refused(name, '--' + name.replace('_', '-'))

    def test_overload_and_missing_cable(self):
        self.cli_refused('below 3', '--preset', SAFE[2], '--bracket-rated-load-kg', '53')
        self.cli_refused('below 5', '--preset', SAFE[3], '--bracket-rated-load-kg', '49')
        self.cli_refused('safety cable', '--preset', SAFE[3], '--no-has-secondary-safety-cable')

    def test_missing_rating(self):
        self.cli_refused('bracket_rated_load_kg: is required', '--preset', SAFE[0], '--mount-type',
                         'wood_stud_wall_bracket')

    def test_bad_numbers(self):
        for option, value in (('--limiter-db', '0'), ('--limiter-db', '-13'), ('--speaker-mass-kg', '0'),
                              ('--pad-static-deflection-mm', '-1'), ('--woofer-f-low-hz', 'nan')):
            self.cli_refused(option[2:].replace('-', '_'), '--preset', SAFE[0], f'{option}={value}')

    def test_ported_subsonic(self):
        self.cli_refused('subsonic_hpf_hz', '--preset', SAFE[2], '--subsonic-hpf-hz', '37')

    def test_individual_inputs(self):
        done = cli('--speaker-mass-kg', '10', '--mount-type', 'ceiling_joist_overhead', '--bracket-rated-load-kg', '50',
                   '--has-secondary-safety-cable', '--pad-static-deflection-mm', '4', '--pad-damping-ratio', '0.1',
                   '--woofer-f-low-hz', '60', '--limiter-db=-6', '--enclosure-type', 'ported', '--fb-hz', '60', '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report['safety_factor'], report['inputs']['subsonic_hpf_hz']), (5.0, 45.0))

    def test_yaml_needs_a_mount(self):
        self.cli_refused('--emit-yaml', '--emit-yaml')

    def test_wrong_arguments(self):
        self.cli_refused('not allowed with', '--json', '--emit-yaml')
        self.cli_refused('invalid float', '--speaker-mass-kg', 'heavy')
        self.cli_refused('--list-presets', '--list-presets', '--preset', SAFE[0])


class RepositoryTests(unittest.TestCase):
    def test_registered_in_the_synthetic_runner(self):
        path = str(ROOT / 'scripts' / 'run-synthetic-tests')
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', path)
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = before
        self.assertIn('speaker_mount_isolation_engine.py', module.TESTS)

    def test_preset_names(self):
        self.assertEqual((engine.SAFE_PRESETS, tuple(engine.PRESETS)), (SAFE, SAFE + UNSAFE))

    def test_guide_shows_the_real_output(self):
        guide = (ROOT / 'docs' / 'speaker-mount-isolation-engine.md').read_text(encoding='utf-8')
        for argv in (('--preset', SAFE[1]), ('--preset', SAFE[1], '--emit-yaml'), ('--list-presets',)):
            self.assertIn(cli(*argv).stdout, guide)
        self.assertIn(cli('--preset', UNSAFE[0]).stderr, guide)


if __name__ == '__main__':
    unittest.main()
