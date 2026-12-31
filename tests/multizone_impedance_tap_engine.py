"""Multi-zone impedance and transformer tap engine: formulas, refusals, CamillaDSP output and command line. Synthetic."""
import ast
import contextlib
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest
from unittest import mock

from garage_audio import multizone_impedance_tap_engine as engine
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.dynamic_range_compressor_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs/multizone-impedance-tap-engine.md'
MODULE = 'garage_audio.multizone_impedance_tap_engine'
UNSAFE = [name for name in engine.PRESETS if name.startswith('unsafe_')]
SAFE = [name for name in engine.PRESETS if name not in UNSAFE]


def low_z(topology='parallel', speakers=(8.0, 8.0), **changes):
    return engine.evaluate(**{'mode': 'low_z', 'wiring_topology': topology, 'speaker_impedances_ohm': list(speakers),
                              'amp_min_load_ohm': 4.0, 'amp_power_at_min_load_w': 150.0, **changes})


def line(taps=(15.0, 15.0, 10.0, 10.0), **changes):
    return engine.evaluate(**{'mode': 'constant_voltage', 'line_voltage_v': 70.0, 'speaker_taps_w': list(taps),
                              'amp_rated_w': 120.0, **changes})


def command(*arguments):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *arguments], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def refused(self, call, *arguments, says='', code=None, **inputs):
        with self.assertRaises(engine.MultizoneImpedanceTapError) as caught:
            call(*arguments, **inputs)
        self.assertIn(says, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)

    def computed(self, result, **expected):
        for name, value in expected.items():
            self.assertAlmostEqual(result['computed'][name], value, places=5, msg=name)


class Impedance(Case):
    def test_two_8_parallel(self):
        self.computed(low_z(), z_nom_eq_ohm=4.0, z_min_eq_ohm=3.0)

    def test_two_8_series(self):
        self.computed(low_z('series'), z_nom_eq_ohm=16.0, z_min_eq_ohm=12.0)

    def test_four_8_series_parallel(self):
        self.computed(low_z('series_parallel', [8.0] * 4), z_nom_eq_ohm=8.0, z_min_eq_ohm=6.0)

    def test_six_8_series_parallel(self):
        self.computed(low_z('series_parallel', [8.0] * 6), z_nom_eq_ohm=12.0)

    def test_4_and_8_parallel(self):
        self.computed(low_z(speakers=(4, 8), amp_min_load_ohm=2), z_nom_eq_ohm=8 / 3, z_min_eq_ohm=2.0)

    def test_4_and_8_series(self):
        self.computed(low_z('series', (4, 8)), z_nom_eq_ohm=12.0)

    def test_mixed_but_equal_branches(self):
        self.computed(low_z('series_parallel', (4, 8, 8, 4)), z_nom_eq_ohm=6.0)

    def test_single_speaker(self):
        for topology in ('parallel', 'series'):
            result = low_z(topology, [8])
            self.computed(result, z_nom_eq_ohm=8.0)
            self.assertNotIn(engine.SERIES_NOTE, result['flags'])

    def test_min_ratio(self):
        self.computed(low_z(z_min_ratio=0.8), z_min_eq_ohm=3.2)
        self.computed(low_z(z_min_ratio=1), z_min_eq_ohm=4.0)

    def test_rounding_does_not_make_an_exact_load_unsafe(self):
        for count in range(1, 60):
            result = low_z(speakers=[4.0 * count] * count)
            self.assertTrue(result['computed']['amp_load_safe'], count)
            self.assertEqual(result['trim_db'], 0.0)


class Power(Case):
    def shares(self, result, *expected):
        for share, value in zip(result['computed']['speaker_power_w'], expected, strict=True):
            self.assertAlmostEqual(share, value, places=5)

    def test_parallel_equal(self):
        self.shares(low_z(), 75, 75)

    def test_parallel_lower_impedance_gets_more(self):
        self.shares(low_z(speakers=(4, 8), amp_min_load_ohm=8 / 3), 100, 50)

    def test_series_higher_impedance_gets_more(self):
        result = low_z('series', (4, 8))
        self.computed(result, total_power_w=50.0)
        self.shares(result, 50 / 3, 100 / 3)

    def test_series_parallel_equal(self):
        self.shares(low_z('series_parallel', [8.0] * 4), *[18.75] * 4)

    def test_series_parallel_mixed(self):
        self.shares(low_z('series_parallel', (4, 8, 8, 4)), 50 / 3, 100 / 3, 100 / 3, 50 / 3)

    def test_higher_load_takes_less(self):
        self.computed(low_z('series'), total_power_w=37.5)

    def test_capped_at_the_rating(self):
        self.computed(low_z(amp_min_load_ohm=8.0), total_power_w=150.0)

    def test_shares_add_up(self):
        for topology, speakers in (('parallel', (4, 6, 8)), ('series', (4, 6, 8)), ('series_parallel', (4, 8, 6, 6))):
            computed = low_z(topology, speakers, amp_min_load_ohm=2, z_min_ratio=1)['computed']
            self.assertAlmostEqual(sum(computed['speaker_power_w']), computed['total_power_w'], places=4)


class LowImpedanceLoad(Case):
    def test_safe(self):
        result = low_z()
        self.assertEqual(result['flags'], [engine.IMPEDANCE_LOAD_SAFE, engine.VERIFIED])
        self.assertEqual(result['trim_db'], 0.0)
        self.assertIsNone(result['rewire_recommendation'])

    def test_nominal_below_minimum_is_capped(self):
        result = low_z(amp_min_load_ohm=8.0)
        self.assertFalse(result['computed']['amp_load_safe'])
        self.assertEqual(result['flags'], [engine.LOW_Z_CAPPED, engine.VERIFIED])
        self.assertAlmostEqual(result['trim_db'], 10 * math.log10(0.5), places=5)

    def test_dip_alone_is_capped(self):
        result = low_z(z_min_ratio=0.5)
        self.assertIn(engine.LOW_Z_CAPPED, result['flags'])
        self.assertNotIn(engine.IMPEDANCE_LOAD_SAFE, result['flags'])
        self.assertAlmostEqual(result['trim_db'], 10 * math.log10(2 / 3), places=5)

    def test_deeper_cut_wins(self):
        result = low_z(amp_min_load_ohm=8.0, z_min_ratio=0.5)
        self.assertAlmostEqual(result['trim_db'], 10 * math.log10(2 / 6), places=5)

    def test_dip_exactly_at_the_allowance_is_safe(self):
        self.assertTrue(low_z(z_min_ratio=0.75)['computed']['amp_load_safe'])
        self.assertFalse(low_z(z_min_ratio=0.749)['computed']['amp_load_safe'])

    def test_rewire_two_to_series(self):
        advice = low_z(speakers=(4, 4))['rewire_recommendation']
        self.assertEqual((advice['topology'], advice['z_nom_eq_ohm']), ('series', 8.0))

    def test_rewire_four_to_series_parallel(self):
        advice = low_z(speakers=[8.0] * 4)['rewire_recommendation']
        self.assertEqual((advice['topology'], advice['z_nom_eq_ohm']), ('series_parallel', 8.0))

    def test_rewire_four_to_series_if_series_parallel_is_too_low(self):
        advice = low_z(speakers=[8.0] * 4, amp_min_load_ohm=16)['rewire_recommendation']
        self.assertEqual((advice['topology'], advice['z_nom_eq_ohm']), ('series', 32.0))

    def test_rewire_series_parallel_to_series(self):
        advice = low_z('series_parallel', [4.0] * 4, amp_min_load_ohm=8)['rewire_recommendation']
        self.assertEqual(advice['topology'], 'series')

    def test_no_rewiring_helps(self):
        for topology, speakers in (('series', (2, 2)), ('parallel', [4])):
            advice = low_z(topology, speakers, amp_min_load_ohm=8)['rewire_recommendation']
            self.assertIsNone(advice['topology'])
            self.assertIn('higher impedance', advice['message'])

    def test_series_note(self):
        self.assertIn(engine.SERIES_NOTE, low_z('series')['flags'])
        self.assertIn(engine.SERIES_NOTE, low_z('series_parallel', [8.0] * 4)['flags'])
        self.assertNotIn(engine.SERIES_NOTE, low_z()['flags'])

    def test_trim_is_never_positive(self):
        for amp_min in (0.5, 2, 3.999, 4, 4.0000001, 4.001, 6, 16, 1000):
            for ratio in (0.4, 0.75, 1.0):
                self.assertLessEqual(low_z(amp_min_load_ohm=amp_min, z_min_ratio=ratio)['trim_db'], 0.0)


class LowImpedanceRefusals(Case):
    def test_nominal_short_circuit(self):
        self.refused(low_z, speakers=(2, 2), z_min_ratio=1, says='z_nom_eq_ohm', code='unsafe_request')

    def test_dip_short_circuit(self):
        self.refused(low_z, speakers=(4, 4), z_min_ratio=0.74, says='z_min_eq_ohm', code='unsafe_request')

    def test_three_4_ohm_parallel(self):
        self.refused(low_z, speakers=(4, 4, 4), says='short-circuit')

    def test_exactly_1_5_ohm_is_capped_not_refused(self):
        self.computed(low_z(speakers=(4, 4)), z_min_eq_ohm=1.5)
        self.assertIn(engine.LOW_Z_CAPPED, low_z(speakers=(4, 4))['flags'])
        self.computed(low_z(speakers=(3, 3), z_min_ratio=1), z_nom_eq_ohm=1.5)

    def test_short_circuit_even_if_the_amplifier_claims_it(self):
        self.refused(low_z, speakers=(2, 2), amp_min_load_ohm=1, says='short-circuit')

    def test_series_parallel_count(self):
        for count in (1, 2, 3, 5, 7):
            self.refused(low_z, 'series_parallel', [8.0] * count, says='even number', code='unsafe_request')

    def test_series_parallel_unequal_branches(self):
        self.refused(low_z, 'series_parallel', (4, 4, 8, 8), says='unevenly', code='unsafe_request')

    def test_topology(self):
        for value in ('star', '', None, 3, ['parallel']):
            self.refused(low_z, value, says='wiring_topology')

    def test_speakers(self):
        for value in ([], [0], [-8], [8, 0], [math.nan], [math.inf], ['8'], [None], [True], [1e-320], [8] * 257):
            self.refused(low_z, speakers=value, says='speaker_impedances_ohm')

    def test_speakers_must_be_a_list(self):
        for value in (None, 8, '88', {8: 8}):
            self.refused(low_z, speaker_impedances_ohm=value, says='speaker_impedances_ohm')

    def test_ratio(self):
        for value in (0, -0.5, 1.0001, math.nan, None, '0.75'):
            self.refused(low_z, z_min_ratio=value, says='z_min_ratio')

    def test_amplifier(self):
        for name in ('amp_min_load_ohm', 'amp_power_at_min_load_w'):
            for value in (0, -4, None, math.nan, math.inf, 'x', False, 10 ** 400):
                self.refused(low_z, says=name, **{name: value})

    def test_highpass(self):
        for value in (17.999, 0, -20, math.nan, 1000.1):
            self.refused(low_z, sub_hpf_hz=value, says='sub_hpf_hz')
        self.assertEqual(low_z(sub_hpf_hz=18)['highpass_hz'], 18.0)


class ConstantVoltage(Case):
    def test_70v_50w(self):
        self.computed(line(), total_tap_w=50, equivalent_line_impedance_ohm=98)

    def test_100v_100w(self):
        self.computed(line([25] * 4, line_voltage_v=100), equivalent_line_impedance_ohm=100, total_tap_w=100)

    def test_integer_voltage(self):
        self.assertEqual(line(line_voltage_v=70), line())

    def test_budget_and_utilization(self):
        self.computed(line([15] * 6), safe_tap_budget_w=96, utilization_pct=75)

    def test_safe(self):
        result = line()
        self.assertEqual(result['flags'], [engine.HEADROOM_SAFE, engine.HPF_ACTIVE, engine.VERIFIED])
        self.assertEqual(result['trim_db'], 0.0)

    def test_exactly_80_percent_is_safe(self):
        result = line([80], amp_rated_w=100)
        self.assertIn(engine.HEADROOM_SAFE, result['flags'])
        self.assertEqual(result['trim_db'], 0.0)

    def test_just_above_80_percent_is_capped(self):
        result = line([80.01], amp_rated_w=100)
        self.assertIn(engine.HEADROOM_CAPPED, result['flags'])
        self.assertLess(result['trim_db'], 0.0)

    def test_90_percent(self):
        result = line([15] * 6, amp_rated_w=100)
        self.assertEqual(result['flags'], [engine.HEADROOM_CAPPED, engine.HPF_ACTIVE, engine.VERIFIED])
        self.assertAlmostEqual(result['trim_db'], 10 * math.log10(80 / 90), places=5)

    def test_100_percent(self):
        self.assertAlmostEqual(line([100], amp_rated_w=100)['trim_db'], 10 * math.log10(0.8), places=5)

    def test_trimmed_power_is_never_above_the_budget(self):
        for total in range(81, 101):
            trim = line([total], amp_rated_w=100)['trim_db']
            self.assertLessEqual(total * 10 ** (trim / 10), 80 * (1 + 1e-12))

    def test_own_headroom(self):
        self.assertIn(engine.HEADROOM_CAPPED, line([75], amp_rated_w=100, headroom_limit_fraction=0.7)['flags'])
        self.assertIn(engine.HEADROOM_SAFE, line([85], amp_rated_w=100, headroom_limit_fraction=0.85)['flags'])

    def test_default_highpass(self):
        self.assertEqual(line()['highpass_hz'], 70.0)


class ConstantVoltageRefusals(Case):
    def test_voltage(self):
        for value in (0, 25, 69.9, 70.7, 99, 140, -70, None, '70', math.nan):
            self.refused(line, line_voltage_v=value, says='line_voltage_v')

    def test_overload(self):
        self.refused(line, [100.01], amp_rated_w=100, says='more than', code='unsafe_request')
        self.refused(line, [30] * 6, says='more than')

    def test_highpass(self):
        for value in (59.999, 25, 0, -70):
            self.refused(line, transformer_hpf_hz=value, says='saturates', code='unsafe_request')
        self.refused(line, transformer_hpf_hz=math.nan, says='transformer_hpf_hz')
        self.refused(line, transformer_hpf_hz=1001, says='transformer_hpf_hz')
        self.assertEqual(line(transformer_hpf_hz=60)['highpass_hz'], 60.0)

    def test_headroom(self):
        for value in (0, -0.1, 0.8501, 1, math.inf, None):
            self.refused(line, headroom_limit_fraction=value, says='headroom_limit_fraction')

    def test_taps(self):
        for value in ([], [0], [15, -1], [math.nan], ['15'], [True]):
            self.refused(line, value, says='speaker_taps_w')

    def test_amplifier(self):
        for value in (0, -120, None, math.inf):
            self.refused(line, amp_rated_w=value, says='amp_rated_w')


class CommonRefusals(Case):
    def test_mode(self):
        for value in ('', 'high_z', None, 1):
            self.refused(engine.evaluate, value, says='mode')

    def test_overrides_are_refused(self):
        for name in ('allow_short_circuit_load', 'allow_transformer_saturation'):
            for value in (True, 1, 'yes', None):
                self.refused(low_z, says=name, code='unsafe_request', **{name: value})
                self.refused(line, says=name, code='unsafe_request', **{name: value})
            self.assertEqual(low_z(**{name: False}), low_z())

    def test_limiter(self):
        for call in (low_z, line):
            for value in (-12.001, -0.099, 0, 3, math.nan, None):
                self.refused(call, limiter_db=value, says='limiter_db')
            for value in (-12, -0.1):
                self.assertEqual(call(limiter_db=value)['limiter_db'], value)

    def test_inputs_of_the_other_mode(self):
        self.refused(low_z, transformer_hpf_hz=70, says='transformer_hpf_hz')
        self.refused(line, sub_hpf_hz=20, says='sub_hpf_hz')

    def test_unknown_preset(self):
        for name in ('nope', None, ['x']):
            self.refused(engine.evaluate_preset, name, says='unknown preset')


class Presets(Case):
    def test_flags(self):
        for name, flag in (('two_8ohm_parallel_4ohm_amp_safe', engine.IMPEDANCE_LOAD_SAFE),
                           ('four_8ohm_series_parallel_8ohm_safe', engine.IMPEDANCE_LOAD_SAFE),
                           ('two_8ohm_parallel_8ohm_amp_capped', engine.LOW_Z_CAPPED),
                           ('patio_70v_six_ceiling_speakers_safe', engine.HEADROOM_SAFE),
                           ('patio_70v_90pct_headroom_capped', engine.HEADROOM_CAPPED)):
            self.assertIn(flag, engine.evaluate_preset(name)['flags'])

    def test_values_match_the_names(self):
        self.computed(engine.evaluate_preset('four_8ohm_series_parallel_8ohm_safe'), z_nom_eq_ohm=8)
        self.computed(engine.evaluate_preset('patio_70v_90pct_headroom_capped'), utilization_pct=90)

    def test_unsafe(self):
        self.assertEqual(len(UNSAFE), 2)
        for name in UNSAFE:
            self.refused(engine.evaluate_preset, name, code='unsafe_request')

    def test_evaluation_does_not_change_a_preset(self):
        name = SAFE[0]
        engine.evaluate_preset(name)['inputs']['speaker_impedances_ohm'].append(1)
        self.assertEqual(engine.PRESETS[name]['inputs']['speaker_impedances_ohm'], [8.0, 8.0])

    def test_all_safe_ones_are_verified(self):
        for name in SAFE:
            self.assertIn(engine.VERIFIED, engine.evaluate_preset(name)['flags'])


class CamillaDsp(Case):
    def test_yaml_of_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                report = lint_dsp_config(parse_yaml(engine.camilladsp_yaml(engine.evaluate_preset(name))),
                                         speaker_mode='stereo')
                self.assertEqual((report['violations'], report['warnings']), ([], []))
                self.assertTrue(report['safe'])

    def test_yaml_is_the_checked_configuration(self):
        for name in SAFE:
            result = engine.evaluate_preset(name)
            self.assertEqual(parse_yaml(engine.camilladsp_yaml(result)), engine.camilladsp_config(result))

    def test_chain_without_trim(self):
        config = engine.camilladsp_config(low_z())
        self.assertEqual(config['pipeline'][0]['names'], ['protection_highpass', 'output_limiter'])
        self.assertEqual(config['pipeline'][0]['channels'], [0, 1])

    def test_chain_with_trim(self):
        result = line([15] * 6, amp_rated_w=100, limiter_db=-3)
        filters = engine.camilladsp_config(result)['filters']
        self.assertEqual(list(filters), ['protection_highpass', 'power_cap_trim', 'output_limiter'])
        self.assertEqual(filters['power_cap_trim']['parameters']['gain'], result['trim_db'])
        self.assertEqual(filters['protection_highpass']['parameters']['freq'], 70.0)
        self.assertEqual(filters['output_limiter']['parameters']['clip_limit'], -3.0)

    def test_boundary_values_pass_the_linter(self):
        for result in (low_z(sub_hpf_hz=18, limiter_db=-0.1), low_z(sub_hpf_hz=1000, limiter_db=-12),
                       line(transformer_hpf_hz=60), low_z(amp_min_load_ohm=1e6), line([80.0001], amp_rated_w=100)):
            engine.camilladsp_yaml(result)

    def test_a_positive_trim_is_refused(self):
        self.refused(engine.camilladsp_yaml, {**low_z(), 'trim_db': 0.1}, says='trim_db')

    def test_linter_findings_stop_the_output(self):
        for kind in ('violations', 'warnings'):
            report = {'safe': True, 'violations': [], 'warnings': [], kind: ['trouble']}
            with mock.patch.object(engine, 'lint_dsp_config', return_value=report):
                self.refused(low_z, says='trouble', code='lint_failed')


class CommandLine(Case):
    def test_json(self):
        done = command('--preset', 'two_8ohm_parallel_8ohm_amp_capped', '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertEqual(report['mode'], 'low_z')
        self.assertEqual(report['computed']['z_nom_eq_ohm'], 4.0)
        self.assertEqual(report['rewire_recommendation']['topology'], 'series')
        self.assertLess(report['trim_db'], 0)
        self.assertLessEqual({'inputs', 'flags', 'limiter_db', 'highpass_hz'}, set(report))

    def test_list_presets(self):
        done = command('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([row.split(':')[0] for row in done.stdout.splitlines()], list(engine.PRESETS))

    def test_emit_yaml(self):
        for name in SAFE:
            done = command('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(done.stdout, engine.camilladsp_yaml(engine.evaluate_preset(name)))

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for option in ((), ('--json',), ('--emit-yaml',)):
                done = command('--preset', name, *option)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: .+\n\Z')

    def test_deterministic(self):
        arguments = ('--preset', SAFE[-1], '--json')
        self.assertEqual(command(*arguments).stdout, command(*arguments).stdout)

    def test_refusals(self):
        safe = ('--preset', 'two_8ohm_parallel_4ohm_amp_safe')
        patio = ('--preset', 'patio_70v_six_ceiling_speakers_safe')
        for arguments in ((), ('--preset', 'nope'), ('--mode', 'low_z'), (*safe, '--allow-short-circuit-load'),
                          (*patio, '--allow-transformer-saturation'), (*safe, '--limiter-db', '0'),
                          (*safe, '--z-min-ratio', 'nan'), (*safe, '--speaker-impedances-ohm', ''),
                          (*safe, '--speaker-impedances-ohm', '8,x'), (*patio, '--amp-rated-w', '89'),
                          (*safe, '--json', '--emit-yaml'), ('--unknown',)):
            with self.subTest(arguments):
                stderr, stdout = io.StringIO(), io.StringIO()
                with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
                    try:
                        status = engine.main(list(arguments))
                    except SystemExit as stop:      # argparse
                        status = stop.code
                self.assertEqual((status, stdout.getvalue()), (2, ''))
                self.assertIn('error:', stderr.getvalue())

    def test_preset_with_a_changed_input(self):
        done = command('--preset', 'patio_70v_six_ceiling_speakers_safe', '--amp-rated-w', '100', '--json')
        self.assertIn(engine.HEADROOM_CAPPED, json.loads(done.stdout)['flags'])


class Repository(Case):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(getattr(target, 'id', None) == 'TESTS' for target in node.targets))
        self.assertIn('multizone_impedance_tap_engine.py', tests)

    def test_document(self):
        text = DOC.read_text(encoding='utf-8')
        self.assertNotIn('discussions', text.lower())
        for flag in (engine.IMPEDANCE_LOAD_SAFE, engine.LOW_Z_CAPPED, engine.HEADROOM_SAFE, engine.HEADROOM_CAPPED,
                     engine.HPF_ACTIVE, engine.SERIES_NOTE, engine.VERIFIED):
            self.assertIn(f'`{flag}`', text)

    def test_examples_of_the_document_are_verbatim(self):
        examples = re.findall(r'```console\n\$ python3 -m (\S+) (.*)\n([^`]*)```', DOC.read_text(encoding='utf-8'))
        self.assertGreaterEqual(len(examples), 6)
        for module, arguments, output in examples:
            with self.subTest(arguments):
                self.assertEqual(module, MODULE)
                done = command(*shlex.split(arguments))
                self.assertEqual(done.stdout + done.stderr, output)


if __name__ == '__main__':
    unittest.main()
