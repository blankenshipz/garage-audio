"""Modal decay and ringing engine. Synthetic, standard library only."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import modal_decay_ringing_engine as mdr
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.modal_decay_ringing_engine'
DOC = ROOT / 'docs/modal-decay-ringing-engine.md'
BOOM, MIXED, TRAP, TREATED = mdr.SAFE_PRESETS
UNSAFE = [name for name in mdr.PRESETS if name.startswith('unsafe_')]
Refused = mdr.ModalDecaySafetyError


def mode(freq_hz=55.0, peak=10.0, t60_ms=900.0, minimum_phase=True, **more):
    return {'freq_hz': freq_hz, 'peak_above_target_db': peak, 't60_ms': t60_ms, 'is_minimum_phase': minimum_phase, **more}


def judge(*args, options=None, **fields):
    """The result of a single mode."""
    return mdr.evaluate_modal_decay([mode(*args, **fields)], **(options or {}))['modes'][0]


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = mdr.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


class PhysicsTests(unittest.TestCase):
    def test_q_55hz_900ms(self):
        self.assertAlmostEqual(mdr.modal_q(55, 900), 11.25608, places=4)      # 155.50884 / 13.8155106

    def test_q_40hz_300ms(self):
        self.assertAlmostEqual(mdr.modal_q(40, 300), 2.72875, places=4)       # 37.699112 / 13.8155106

    def test_q_formula_over_the_range(self):
        for freq, t60 in ((15, 80), (20, 5000), (82, 420), (300, 3000)):
            with self.subTest(freq=freq, t60=t60):
                self.assertAlmostEqual(mdr.modal_q(freq, t60), math.pi * freq * t60 / 1000 / (6 * math.log(10)), places=12)

    def test_q_approximation(self):
        self.assertAlmostEqual(mdr.modal_q(1, 1000), 0.2274, places=4)

    def test_q_is_half_of_the_bandwidth_q(self):
        self.assertAlmostEqual(2 * mdr.modal_q(50, 600), math.pi * 50 * 0.6 / math.log(1000), places=12)

    def test_result_q(self):
        self.assertEqual(judge()['q_mode'], mdr.modal_q(55, 900))

    def test_decay_rate(self):
        self.assertAlmostEqual(judge()['decay_rate_db_per_s'], 66.6666667, places=6)
        self.assertEqual(mdr.decay_rate_db_per_s(300), 200)

    def test_bandwidth(self):
        self.assertAlmostEqual(judge()['modal_bandwidth_hz'], 4.88625, places=4)

    def test_bandwidth_depends_only_on_t60(self):
        self.assertAlmostEqual(mdr.modal_bandwidth_hz(40, 500), mdr.modal_bandwidth_hz(120, 500), places=12)

    def test_quarter_wave(self):
        self.assertAlmostEqual(mdr.quarter_wave_cm(45), 190.5555556, places=6)
        self.assertAlmostEqual(mdr.quarter_wave_cm(85.75), 100, places=9)

    def test_helpers_refuse_zero(self):
        for call in (lambda: mdr.modal_q(0, 300), lambda: mdr.modal_q(50, 0), lambda: mdr.quarter_wave_cm(0),
                     lambda: mdr.decay_rate_db_per_s(-1)):
            with self.assertRaises(Refused):
                call()


class ClassificationTests(unittest.TestCase):
    def test_boom(self):
        self.assertEqual(judge()['classification'], 'ONE_NOTE_BOOM_WARN')

    def test_just_above_500_is_boom(self):
        self.assertEqual(judge(t60_ms=500.001)['classification'], 'ONE_NOTE_BOOM_WARN')

    def test_500_is_moderate(self):
        self.assertEqual(judge(t60_ms=500)['classification'], 'MODERATE_RINGING')

    def test_just_above_target_is_moderate(self):
        self.assertEqual(judge(t60_ms=300.001)['classification'], 'MODERATE_RINGING')

    def test_target_is_tight(self):
        self.assertEqual(judge(t60_ms=300)['classification'], 'TIGHT_BASS')

    def test_target_moves_the_class(self):
        self.assertEqual(judge(t60_ms=300, options={'target_t60_ms': 200})['classification'], 'MODERATE_RINGING')

    def test_target_above_500_is_checked_first(self):
        result = mdr.evaluate_modal_decay([mode(t60_ms=550)], target_t60_ms=600)
        self.assertEqual(result['modes'][0]['classification'], 'TIGHT_BASS')
        self.assertIn('ONE_NOTE_BOOM_WARN', result['flags'])


class DampingTests(unittest.TestCase):
    def test_gain_is_the_negative_peak(self):
        self.assertEqual(judge(peak=7.5)['filter']['gain_db'], -7.5)

    def test_gain_stops_at_max_cut(self):
        self.assertEqual(judge(peak=20)['filter']['gain_db'], -12)

    def test_gain_with_other_max_cut(self):
        self.assertEqual(judge(peak=20, options={'max_cut_db': -4})['filter']['gain_db'], -4)

    def test_q_within_the_limits_is_kept(self):
        self.assertEqual(judge(freq_hz=40, t60_ms=500)['filter']['q'], mdr.modal_q(40, 500))

    def test_q_clamped_low(self):
        self.assertEqual(judge(freq_hz=20, t60_ms=100)['filter']['q'], 2)

    def test_q_clamped_high(self):
        self.assertEqual(judge(freq_hz=200, t60_ms=2000)['filter']['q'], 12)

    def test_threshold_of_2_db(self):
        self.assertEqual(judge(peak=2)['filter']['gain_db'], -2)
        self.assertIsNone(judge(peak=1.999)['filter'])

    def test_small_peak(self):
        for peak in (0, -0.0, 1):
            self.assertEqual(judge(peak=peak)['action'], 'NO_FILTER_SMALL_PEAK')

    def test_small_peak_that_rings_gets_advice(self):
        self.assertIn('bass traps', judge(peak=1)['recommendation'])

    def test_t60_estimate(self):
        self.assertAlmostEqual(judge(peak=6)['t60_after_ms'], 900 * 10 ** -0.1, places=9)

    def test_t60_unchanged_without_a_filter(self):
        self.assertEqual(judge(peak=-6)['t60_after_ms'], 900)

    def test_peak_after(self):
        self.assertEqual(judge(peak=10)['peak_after_db'], 0)
        self.assertEqual(judge(peak=20)['peak_after_db'], 8)

    def test_action(self):
        self.assertEqual(judge()['action'], 'MIN_PHASE_CUT_DAMPING_APPLIED')

    def test_no_boost_for_any_peak(self):
        for peak in range(-24, 25):
            for phase in (True, False):
                item = judge(peak=peak, minimum_phase=phase)['filter']
                self.assertTrue(item is None or item['gain_db'] <= 0, peak)


class NullAndTrapTests(unittest.TestCase):
    def test_null_has_no_filter(self):
        result = judge(82, -14, 420)
        self.assertEqual((result['action'], result['filter']), ('MODAL_NULL_SKIPPED_NO_BOOST', None))

    def test_slight_null(self):
        self.assertEqual(judge(peak=-0.01)['action'], 'MODAL_NULL_SKIPPED_NO_BOOST')

    def test_null_advice(self):
        self.assertIn('Move the subwoofer', judge(peak=-9)['recommendation'])

    def test_null_comes_before_phase(self):
        result = judge(peak=-9, minimum_phase=False)
        self.assertEqual((result['action'], result['trap']), ('MODAL_NULL_SKIPPED_NO_BOOST', None))

    def test_trap(self):
        result = judge(45, 7, 750, False)
        self.assertEqual((result['action'], result['filter']), ('NON_MINIMUM_PHASE_TRAP_REQUIRED', None))
        self.assertAlmostEqual(result['trap']['quarter_wave_cm'], 343 / 180 * 100, places=9)

    def test_trap_depth_is_a_tenth(self):
        trap = mdr.trap_recommendation(45)
        self.assertAlmostEqual(trap['membrane_trap_depth_cm'], trap['quarter_wave_cm'] / 10, places=9)

    def test_trap_panel_is_tuned_to_the_mode(self):
        for freq in (15, 45, 120, 300):
            trap = mdr.trap_recommendation(freq)
            product = trap['membrane_trap_depth_cm'] * trap['membrane_panel_mass_kg_m2']
            self.assertAlmostEqual(600 / math.sqrt(product), freq, places=9)

    def test_non_minimum_phase_within_target(self):
        result = judge(t60_ms=300, minimum_phase=False)
        self.assertEqual((result['filter'], result['trap']), (None, None))
        self.assertEqual(result['action'], 'NO_EQ_NON_MINIMUM_PHASE_WITHIN_TARGET')


class PresetTests(unittest.TestCase):
    def flags(self, name):
        return mdr.evaluate_preset(name)['flags']

    def test_names(self):
        self.assertEqual(len(mdr.SAFE_PRESETS), 4)
        self.assertEqual(UNSAFE, ['unsafe_boost_modal_null', 'unsafe_eq_non_minimum_phase', 'unsafe_ported_subsonic_too_low'])

    def test_boom(self):
        self.assertEqual(self.flags(BOOM), ['ONE_NOTE_BOOM_WARN', 'MIN_PHASE_CUT_DAMPING_APPLIED', 'CUT_ONLY_ZERO_BOOST_VERIFIED'])

    def test_mixed(self):
        result = mdr.evaluate_preset(MIXED)
        self.assertIn('MODAL_NULL_SKIPPED_NO_BOOST', result['flags'])
        self.assertEqual([item['freq_hz'] for item in result['filters']], [41])

    def test_trap(self):
        result = mdr.evaluate_preset(TRAP)
        self.assertIn('NON_MINIMUM_PHASE_TRAP_REQUIRED', result['flags'])
        self.assertEqual((len(result['trap_recommendations']), result['filters']), (1, []))

    def test_treated(self):
        self.assertEqual(self.flags(TREATED), ['MODAL_DECAY_TIGHT', 'CUT_ONLY_ZERO_BOOST_VERIFIED', 'PORTED_SUBSONIC_HPF_VERIFIED'])

    def test_unsafe_presets_raise(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(Refused):
                mdr.evaluate_preset(name)

    def test_unknown_preset(self):
        for name in ('nope', None, 3):
            with self.assertRaises(Refused):
                mdr.evaluate_preset(name)

    def test_ported_preset_can_become_sealed(self):
        self.assertIsNone(mdr.evaluate_preset(TREATED, enclosure_type='sealed')['inputs']['fb_hz'])

    def test_result_is_json(self):
        for name in mdr.SAFE_PRESETS:
            result = mdr.evaluate_preset(name)
            self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)


class RefusalTests(unittest.TestCase):
    def refuse(self, pattern, modes=None, **options):
        with self.assertRaisesRegex(Refused, pattern):
            mdr.evaluate_modal_decay([mode()] if modes is None else modes, **options)

    def test_boost_null(self):
        self.refuse('allow_boost_modal_null', allow_boost_modal_null=True)

    def test_positive_boost(self):
        self.refuse('allow_positive_eq_boost', allow_positive_eq_boost=True)

    def test_eq_non_minimum_phase(self):
        self.refuse('allow_eq_non_minimum_phase', allow_eq_non_minimum_phase=True)

    def test_allow_options_must_be_bool(self):
        for value in (1, 0, 'true', None):
            self.refuse('must be true or false', allow_positive_eq_boost=value)

    def test_no_modes(self):
        self.refuse('modes', modes=[])

    def test_modes_must_be_a_list(self):
        for value in ('x', {}, (mode(),)):
            self.refuse('modes', modes=value)

    def test_seven_modes(self):
        self.refuse('modes', modes=[mode(30 + index) for index in range(7)])

    def test_six_modes_are_fine(self):
        self.assertEqual(len(mdr.evaluate_modal_decay([mode(30 + 20 * index) for index in range(6)])['filters']), 6)

    def test_duplicate_frequency(self):
        self.refuse('same freq_hz', modes=[mode(), mode(peak=5)])

    def test_mode_must_be_a_dict(self):
        self.refuse(r'modes\[0\]', modes=[55])

    def test_missing_fields(self):
        for field in mode():
            self.refuse(f'{field}: is required', modes=[{key: value for key, value in mode().items() if key != field}])

    def test_unknown_field(self):
        self.refuse('unknown field', modes=[mode(q=3)])

    def test_frequency_range(self):
        for value in (14.99, 300.01, -50, 0):
            self.refuse('freq_hz', modes=[mode(value)])

    def test_t60_range(self):
        for value in (0, -1, 5000.1):
            self.refuse('t60_ms', modes=[mode(t60_ms=value)])

    def test_peak_range(self):
        for value in (-24.1, 24.1):
            self.refuse('peak_above_target_db', modes=[mode(peak=value)])

    def test_accepted_outside_the_documented_range_with_a_note(self):
        for fields in ({'freq_hz': 15}, {'freq_hz': 300}, {'t60_ms': 5000}, {'t60_ms': 40}):
            self.assertEqual(len(judge(**fields)['notes']), 1, fields)
        self.assertEqual(judge()['notes'], [])

    def test_bad_mode_numbers(self):
        for field in ('freq_hz', 'peak_above_target_db', 't60_ms'):
            for value in (True, '50', None, math.nan, math.inf, -math.inf, 10 ** 400, [50]):
                self.refuse(field, modes=[{**mode(), field: value}])

    def test_bad_option_numbers(self):
        for field in ('target_t60_ms', 'max_cut_db', 'limiter_db', 'subsonic_hpf_hz'):
            for value in (True, '50', math.nan, math.inf):
                self.refuse(field, **{field: value})

    def test_minimum_phase_must_be_bool(self):
        for value in (1, 0, 'yes', None):
            self.refuse('is_minimum_phase', modes=[mode(minimum_phase=value)])

    def test_labels(self):
        for value in ('', 5, 'a\nb', '\x1b[31m', 'x' * 65):
            self.refuse('label', modes=[mode(label=value)])
        self.assertEqual(judge(label='axial')['label'], 'axial')

    def test_max_cut(self):
        for value in (0, 3, -0.9, -18.1, -24.1):
            self.refuse('max_cut_db', max_cut_db=value)

    def test_limiter(self):
        for value in (0, -0.05, -12.1):
            self.refuse('limiter_db', limiter_db=value)
        for value in (-12, -0.1):
            self.assertEqual(mdr.evaluate_modal_decay([mode()], limiter_db=value)['safety']['limiter_db'], value)

    def test_target(self):
        for value in (149.9, 600.1):
            self.refuse('target_t60_ms', target_t60_ms=value)

    def test_enclosure(self):
        for value in ('bandpass', 'Ported', 1, []):
            self.refuse('enclosure_type', enclosure_type=value)

    def test_ported_needs_fb(self):
        self.refuse('fb_hz: is required', enclosure_type='ported')

    def test_fb_needs_ported(self):
        self.refuse('fb_hz: is only', enclosure_type='sealed', fb_hz=30)

    def test_bad_fb(self):
        for value in (True, '30', math.nan, 9, 81):
            self.refuse('fb_hz', enclosure_type='ported', fb_hz=value)


class SubsonicTests(unittest.TestCase):
    def ported(self, fb_hz, subsonic_hpf_hz=None):
        return mdr.evaluate_modal_decay([mode()], enclosure_type='ported', fb_hz=fb_hz, subsonic_hpf_hz=subsonic_hpf_hz)

    def test_floor(self):
        self.assertEqual([mdr.subsonic_floor_hz(fb) for fb in (15, 24, 40)], [18, 18, 30])

    def test_boundary_is_accepted(self):
        self.assertEqual(self.ported(40, 30)['safety']['subsonic_hpf_hz'], 30)
        self.assertEqual(self.ported(20, 18)['safety']['subsonic_hpf_hz'], 18)

    def test_below_the_boundary(self):
        for fb, corner in ((40, 29.99), (20, 17.99), (28, 20.9)):
            with self.assertRaises(Refused):
                self.ported(fb, corner)

    def test_default_is_the_floor(self):
        self.assertEqual(self.ported(36)['safety']['subsonic_hpf_hz'], 27)
        self.assertEqual(self.ported(16)['safety']['subsonic_hpf_hz'], 18)

    def test_every_tuning_lints(self):
        for fb in range(10, 81, 5):
            self.assertEqual(self.ported(fb)['lint']['verdict'], 'pass')

    def test_not_ported(self):
        result = mdr.evaluate_modal_decay([mode()])
        self.assertEqual(result['safety']['subsonic_hpf_hz'], 20)
        self.assertNotIn('PORTED_SUBSONIC_HPF_VERIFIED', result['flags'])
        with self.assertRaises(Refused):
            mdr.evaluate_modal_decay([mode()], enclosure_type='sealed', subsonic_hpf_hz=17)


class ConfigTests(unittest.TestCase):
    def test_every_safe_preset_lints_clean(self):
        for name in mdr.SAFE_PRESETS:
            with self.subTest(name):
                result = mdr.evaluate_preset(name)
                fb = result['inputs']['fb_hz']
                lint = lint_dsp_config(result['camilladsp_config'], **(
                    {} if fb is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb}))
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_order(self):
        for name in mdr.SAFE_PRESETS:
            config = mdr.evaluate_preset(name)['camilladsp_config']
            chain = [config['filters'][item] for item in config['pipeline'][0]['names']]
            self.assertEqual(chain[0]['parameters']['type'], 'Highpass')
            self.assertEqual(chain[-1]['type'], 'Limiter')
            self.assertTrue(all(item['parameters']['type'] == 'Peaking' for item in chain[1:-1]))

    def test_response_never_above_0_db(self):
        for channel in analyze_chain_response(mdr.build_camilladsp_config([mode(), mode(41, 6)]))['channels']:
            self.assertLessEqual(channel['peak_gain_db'], 0.001)

    def test_response_at_the_mode_is_the_cut(self):
        response = analyze_chain_response(mdr.build_camilladsp_config([mode(120, 8, 400)]), frequencies_hz=[120])
        self.assertAlmostEqual(response['channels'][0]['magnitude_db'][0], -8, delta=0.05)

    def test_yaml_order_and_gains(self):
        for name in mdr.SAFE_PRESETS:
            text = mdr.render_yaml(mdr.evaluate_preset(name)['camilladsp_config'])
            types = re.findall(r'^ +type: (Highpass|Peaking|Limiter)$', text, re.M)
            self.assertEqual((types[0], types[-1], types.count('Limiter')), ('Highpass', 'Limiter', 1))
            self.assertRegex(text, r'names: \[subsonic_highpass, .*output_limiter\]\n$')
            gains = [float(value) for value in re.findall(r'^ +gain: (.*)$', text, re.M)]
            self.assertEqual(len(gains), types.count('Peaking'))
            self.assertTrue(all(value <= 0 for value in gains))

    def test_placeholder_devices(self):
        text = mdr.render_yaml(mdr.build_camilladsp_config([mode()]))
        self.assertEqual(re.findall(r'device: "(.*)"', text), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_label_is_not_in_the_yaml(self):
        self.assertNotIn('secret', mdr.render_yaml(mdr.build_camilladsp_config([mode(label='secret: [')])))


class CommandLineTests(unittest.TestCase):
    def test_default_evaluates_all_safe_presets(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for name in mdr.SAFE_PRESETS:
            self.assertIn(name + ':', done.stdout)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for output in ((), ('--json',), ('--emit-yaml',)):
                done = cli('--preset', name, *output)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertTrue(done.stderr.startswith('refused: '))

    def test_refused_flags_exit_2(self):
        for flag in ('--allow-boost-modal-null', '--allow-positive-eq-boost', '--allow-eq-non-minimum-phase'):
            self.assertEqual(cli('--preset', BOOM, flag).returncode, 2)

    def test_unsafe_values_exit_2(self):
        for args in (('--max-cut', '0'), ('--max-cut', '-25'), ('--limiter', '0'), ('--limiter', 'nan'),
                     ('--target-t60', '100'), ('--enclosure', 'ported'), ('--enclosure', 'horn'),
                     ('--enclosure', 'ported', '--fb', '40', '--subsonic-hpf', '29'),
                     ('--mode', '14:3:300:min'), ('--mode', '50:3:0:min'), ('--mode', '50:3:5001:min')):
            with self.subTest(args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('refused: '))

    def test_seven_modes_exit_2(self):
        self.assertEqual(run(*[part for index in range(7) for part in ('--mode', f'{40 + index}:3:300:min')])[0], 2)

    def test_json_one_preset(self):
        done = cli('--preset', BOOM, '--json')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout), mdr.evaluate_preset(BOOM))

    def test_json_all(self):
        self.assertEqual(list(json.loads(run('--json')[1])['presets']), list(mdr.SAFE_PRESETS))

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, [line.split(':')[0] for line in out.splitlines()]), (0, list(mdr.PRESETS)))

    def test_emit_yaml(self):
        status, out, _ = run('--preset', MIXED, '--emit-yaml')
        self.assertEqual(status, 0)
        self.assertEqual(out, f'# {MIXED}\n' + mdr.render_yaml(mdr.evaluate_preset(MIXED)['camilladsp_config']))

    def test_emit_yaml_all_is_one_document_each(self):
        self.assertEqual(run('--emit-yaml')[1].split('\n').count('---'), 3)

    def test_overrides(self):
        result = json.loads(run('--preset', BOOM, '--max-cut', '-6', '--limiter', '-3', '--target-t60', '400',
                                '--enclosure', 'ported', '--fb', '40', '--json')[1])
        self.assertEqual(result['filters'][0]['gain_db'], -6)
        self.assertEqual([result['inputs'][key] for key in ('limiter_db', 'target_t60_ms', 'subsonic_hpf_hz')], [-3, 400, 30])

    def test_own_modes(self):
        result = json.loads(run('--mode', '48:8:700:min', '--mode', '70:5:350:nonmin', '--json')[1])
        self.assertEqual([item['action'] for item in result['modes']],
                         ['MIN_PHASE_CUT_DAMPING_APPLIED', 'NON_MINIMUM_PHASE_TRAP_REQUIRED'])

    def test_usage_errors(self):
        for args in (('--mode', '50:3:300'), ('--mode', '50:3:300:maybe'), ('--nope',), ('--json', '--emit-yaml'),
                     ('--preset', BOOM, '--mode', '50:3:300:min')):
            self.assertEqual(run(*args)[0], 2)


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', str(ROOT / 'scripts/run-synthetic-tests'))
        spec = importlib.util.spec_from_file_location(loader.name, loader.path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        self.assertIn('modal_decay_ringing_engine.py', module.TESTS)

    def test_guide_examples_are_real(self):
        """Every console block of the guide is a command and exactly what it prints."""
        examples = re.findall(r'```console\n\$ python3 -m ' + re.escape(MODULE) + r'([^\n]*)\n(.*?)```',
                              DOC.read_text(), re.S)
        self.assertGreaterEqual(len(examples), 4)
        for args, text in examples:
            with self.subTest(args):
                _, out, err = run(*args.split())
                self.assertEqual(out + err, text)

    def test_guide_names_every_preset(self):
        text = DOC.read_text()
        for name in mdr.PRESETS:
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
