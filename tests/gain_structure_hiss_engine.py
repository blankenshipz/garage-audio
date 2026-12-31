"""The gain structure and hiss engine: noise math, pad advice, flags, refusals, emitted YAML and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
python3 -m unittest tests/gain_structure_hiss_engine.py from the root of the checkout.
"""
import ast
import contextlib
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import gain_structure_hiss_engine as gs

SAFE = ('pro_dac_high_gain_pa_horn_hiss', 'consumer_dac_bookshelf_optimal', 'umc_dac_overdriving_amp_input_clip',
        'studio_monitor_pad_fixed_quiet')
UNSAFE = ('unsafe_positive_analog_pad', 'unsafe_amp_gain_90db')
HISS, CLIP, TRIM, OPTIMAL = ('AUDIBLE_TWEETER_HISS_RISK', 'AMP_INPUT_CLIPPING_RISK', 'EXCESSIVE_DIGITAL_ATTENUATION',
                             'OPTIMAL_GAIN_STRUCTURE')
FLAGS = {SAFE[0]: [HISS, CLIP, TRIM], SAFE[1]: [OPTIMAL], SAFE[2]: [CLIP], SAFE[3]: [OPTIMAL]}

# Round figures: 0 dBu is 0.7746 V and 100 dB of range leave 7.746 uV; 20 dB of gain make that 77.46 uV. 100 W into
# 4 ohm are 20 V, and 100 dB of SNR leave 200 uV. The DAC drives the speaker with 7.746 V, which is 15.0002 W.
BASE = {'dac_max_output_dbu': 0.0, 'dac_dynamic_range_db': 100.0, 'analog_attenuator_db': 0.0,
        'amp_voltage_gain_db': 20.0, 'amp_rated_watts': 100.0, 'amp_snr_db': 100.0,
        'speaker_sensitivity_db_1w1m': 90.0, 'speaker_impedance_ohm': 4.0, 'listening_distance_m': 2.0,
        'target_peak_spl_seat_db': 90.0, 'room_ambient_noise_dba': 35.0}


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.gain_structure_hiss_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def parse_yaml(text):
    """The dict of the plain block YAML that the engine emits, read independently of its writer."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                rest = lines[at][1][2:]
                if re.match(r'\w+:', rest):
                    lines[at] = (indent + 2, rest)
                    value, at = block(at, indent + 2)
                else:
                    value, at = json.loads(rest), at + 1
                items.append(value)
            return items, at
        found = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, _, rest = lines[at][1].partition(':')
            if rest.strip():
                found[key], at = json.loads(rest), at + 1
            else:
                found[key], at = block(at + 1, lines[at + 1][0])
        return found, at

    value, end = block(0, 0)
    assert end == len(lines), 'not all of the YAML was read'
    return value


class Case(unittest.TestCase):
    def refused(self, code='invalid_argument', text='', **changes):
        with self.assertRaises(gs.GainStructureHissError) as caught:
            gs.analyze({**BASE, **changes})
        self.assertEqual(caught.exception.code, code)
        self.assertIn(text or next(iter(changes)), caught.exception.message)

    def now(self, **changes):
        return gs.compute({**BASE, **changes})['now']

    def plan(self, **changes):
        return gs.compute({**BASE, **changes})['plan']


class Voltages(Case):
    def test_zero_dbu(self):
        self.assertAlmostEqual(gs.dbu_to_vrms(0), 0.7746, 12)

    def test_twenty_dbu_is_ten_times(self):
        self.assertAlmostEqual(gs.dbu_to_vrms(20), 7.746, 12)

    def test_pro_18_dbu(self):
        self.assertAlmostEqual(gs.dbu_to_vrms(18), 6.1529, 4)

    def test_consumer_is_two_volts(self):
        self.assertAlmostEqual(gs.dbu_to_vrms(8.2), 1.991, 3)

    def test_negative_dbu(self):
        self.assertAlmostEqual(gs.dbu_to_vrms(-20), 0.07746, 12)

    def test_dac_noise(self):
        self.assertAlmostEqual(self.now()['dac_noise_at_dac_uv'], 7.746, 9)

    def test_dac_noise_is_amplified(self):
        self.assertAlmostEqual(self.now()['dac_noise_at_speaker_uv'], 77.46, 9)

    def test_pad_lowers_dac_noise(self):
        self.assertAlmostEqual(self.now(analog_attenuator_db=-20)['dac_noise_at_speaker_uv'], 7.746, 9)

    def test_dac_range_lowers_dac_noise(self):
        self.assertAlmostEqual(self.now(dac_dynamic_range_db=120)['dac_noise_at_speaker_uv'], 7.746, 9)

    def test_rated_voltage(self):
        self.assertAlmostEqual(gs.rated_voltage(100, 4), 20.0, 12)

    def test_amp_noise(self):
        self.assertAlmostEqual(self.now()['amp_noise_uv'], 200.0, 9)

    def test_pad_does_not_change_amp_noise(self):
        self.assertEqual(self.now(analog_attenuator_db=-40)['amp_noise_uv'], self.now()['amp_noise_uv'])

    def test_rss_3_4_5(self):
        self.assertAlmostEqual(gs.rss(3, 4), 5.0, 12)

    def test_combined_noise(self):
        self.assertAlmostEqual(self.now()['combined_noise_uv'], 214.47623, 5)  # sqrt(77.46^2 + 200^2)

    def test_digital_gain_does_not_change_the_noise(self):
        self.assertEqual(self.now(camilladsp_gain_db=-30)['combined_noise_uv'], self.now()['combined_noise_uv'])


class Levels(Case):
    def test_one_watt_is_the_sensitivity(self):
        self.assertAlmostEqual(gs.spl_1m(math.sqrt(8), 8, 90), 90.0, 9)

    def test_ten_watts(self):
        self.assertAlmostEqual(gs.spl_1m(math.sqrt(80), 8, 90), 100.0, 9)

    def test_distance_ten(self):
        self.assertAlmostEqual(gs.spl_at(50, 10), 30.0, 12)

    def test_distance_half_metre_is_louder(self):
        self.assertAlmostEqual(gs.spl_at(50, 0.5), 56.0206, 4)

    def test_hiss_1m(self):
        # 214.47623 uV into 4 ohm are 1.150001e-8 W, or -79.39302 dBW.
        self.assertAlmostEqual(self.now()['hiss_spl_1m_dba'], 10.607, 3)

    def test_hiss_seat(self):
        self.assertAlmostEqual(self.now()['hiss_spl_seat_dba'], 4.58638, 5)

    def test_sensitivity_moves_hiss_one_to_one(self):
        self.assertAlmostEqual(self.now(speaker_sensitivity_db_1w1m=108)['hiss_spl_1m_dba'], 28.607, 3)

    def test_peak_limited_by_the_dac(self):
        now = self.now()
        self.assertAlmostEqual(now['peak_speaker_v'], 7.746, 9)
        self.assertAlmostEqual(now['max_peak_spl_seat_db'], 95.7404, 3)  # 90 + 11.761 - 6.021

    def test_peak_limited_by_the_amplifier(self):
        now = self.now(dac_max_output_dbu=20)
        self.assertAlmostEqual(now['peak_speaker_v'], 20.0, 12)
        self.assertAlmostEqual(now['max_peak_spl_seat_db'], 103.9794, 4)  # 90 + 20 - 6.0206

    def test_current_level_follows_the_digital_gain(self):
        now = self.now(camilladsp_gain_db=-10)
        self.assertAlmostEqual(now['max_peak_spl_seat_db'] - now['current_peak_spl_seat_db'], 10.0, 9)


class AmplifierInput(Case):
    def test_input_for_full_power(self):
        self.assertAlmostEqual(self.now()['amp_input_full_power_v'], 2.0, 12)

    def test_excess(self):
        self.assertAlmostEqual(self.now(dac_max_output_dbu=20)['amp_input_excess_db'], 11.76095, 5)  # 7.746 V / 2 V

    def test_shortfall_is_negative(self):
        self.assertAlmostEqual(self.now()['amp_input_excess_db'], -8.23905, 5)

    def test_pad_lowers_excess_one_to_one(self):
        self.assertAlmostEqual(self.now(dac_max_output_dbu=20, analog_attenuator_db=-7)['amp_input_excess_db'],
                               4.76095, 5)

    def test_flag_on_both_sides_of_the_threshold(self):
        for pad, expected in ((-5.7, True), (-5.8, False)):
            flags = gs.analyze({**BASE, 'dac_max_output_dbu': 20, 'analog_attenuator_db': pad})['flags']
            self.assertEqual(CLIP in flags, expected, pad)


class PadPlan(Case):
    def test_trim_needed(self):
        self.assertAlmostEqual(self.plan()['digital_trim_needed_db'], -5.7404, 3)

    def test_recommended_pad(self):
        plan = self.plan(analog_attenuator_db=-2)
        self.assertAlmostEqual(plan['digital_trim_needed_db'], -3.7404, 3)
        self.assertAlmostEqual(plan['recommended_analog_pad_db'], -5.7404, 3)

    def test_pad_takes_all_of_the_trim_without_overdrive(self):
        self.assertAlmostEqual(self.plan()['digital_trim_after_pad_db'], 0.0, 9)

    def test_target_out_of_reach(self):
        plan = self.plan(target_peak_spl_seat_db=110, analog_attenuator_db=-3)
        self.assertEqual((plan['digital_trim_needed_db'], plan['recommended_analog_pad_db'], plan['hiss_reduction_db'],
                          plan['target_reachable']), (0.0, -3.0, 0.0, False))

    def test_hiss_reduction(self):
        # The pad leaves 77.46 uV * 10^(-5.7404 / 20) = 40.0 uV of the DAC: 20 * log10(214.477 / 203.96).
        self.assertAlmostEqual(self.plan()['hiss_reduction_db'], 0.4368, 3)

    def test_reduction_equals_pad_with_a_silent_amplifier(self):
        self.assertAlmostEqual(self.plan(amp_snr_db=150, dac_dynamic_range_db=60)['hiss_reduction_db'], 5.7404, 3)

    def test_reduction_vanishes_with_a_noisy_amplifier(self):
        self.assertLess(self.plan(amp_snr_db=60)['hiss_reduction_db'], 0.001)

    def test_reduction_is_never_more_than_the_pad_change(self):
        for snr in (60, 90, 120, 150):
            plan = self.plan(amp_snr_db=snr)
            self.assertTrue(0 <= plan['hiss_reduction_db'] <= -plan['digital_trim_needed_db'] + 1e-9)

    def test_left_over_overdrive_stays_in_the_trim(self):
        # 11.76 dB too much and a target 3.979 dB below rated power: the pad takes 3.979 dB, the trim the 11.761 dB.
        plan = self.plan(dac_max_output_dbu=20, target_peak_spl_seat_db=100)
        self.assertAlmostEqual(plan['recommended_analog_pad_db'], -3.9794, 4)
        self.assertAlmostEqual(plan['digital_trim_after_pad_db'], -11.76095, 5)
        self.assertAlmostEqual(plan['full_pad_db'], -15.74035, 5)

    def test_pad_and_trim_together_hit_the_target(self):
        for dbu in (0, 10, 20, 30):
            for target in (70, 90, 95, 100):
                data = gs.compute({**BASE, 'dac_max_output_dbu': dbu, 'target_peak_spl_seat_db': target})
                level = data['with_pad']['unclipped_peak_spl_seat_db'] + data['plan']['digital_trim_after_pad_db']
                wanted = min(target, data['now']['max_peak_spl_seat_db'])
                self.assertAlmostEqual(level, wanted, 9)

    def test_full_pad_needs_no_trim(self):
        values = {**BASE, 'dac_max_output_dbu': 20, 'target_peak_spl_seat_db': 100}
        values['analog_attenuator_db'] = gs.compute(values)['plan']['full_pad_db']
        self.assertAlmostEqual(gs.compute(values)['plan']['digital_trim_needed_db'], 0.0, 9)


class Flags(Case):
    def codes(self, hiss=0.0, ambient=35.0, excess=0.0, trim=0.0):
        return [item['code'] for item in gs.diagnose(hiss, ambient, excess, trim)]

    def test_hiss_limit(self):
        self.assertEqual([gs.hiss_limit_dba(value) for value in (20, 31, 35, 60)], [14, 25, 25, 25])

    def test_hiss_below_ambient(self):
        self.assertEqual(self.codes(hiss=14.0, ambient=20), [HISS])
        self.assertEqual(self.codes(hiss=13.99, ambient=20), [OPTIMAL])

    def test_hiss_absolute(self):
        self.assertEqual(self.codes(hiss=25.0, ambient=60), [HISS])
        self.assertEqual(self.codes(hiss=24.99, ambient=60), [OPTIMAL])

    def test_input_clipping_needs_more_than_6_db(self):
        self.assertEqual(self.codes(excess=6.0), [OPTIMAL])
        self.assertEqual(self.codes(excess=6.01), [CLIP])

    def test_trim_needs_more_than_24_db(self):
        self.assertEqual(self.codes(trim=-24.0), [OPTIMAL])
        self.assertEqual(self.codes(trim=-24.01), [TRIM])

    def test_all_risks_exclude_optimal(self):
        self.assertEqual(self.codes(30, 35, 10, -30), [HISS, CLIP, TRIM])

    def test_finding_shape(self):
        for item in gs.diagnose(30, 35, 10, -30) + gs.diagnose(0, 35, 0, 0):
            self.assertEqual(set(item), {'code', 'severity', 'message'})
            self.assertEqual(item['severity'], 'info' if item['code'] == OPTIMAL else 'warning')


class Refusals(Case):
    def test_positive_pad(self):
        self.refused(analog_attenuator_db=0.01)

    def test_dac_range(self):
        for value in (0, -1, 150.1):
            self.refused(dac_dynamic_range_db=value)

    def test_dac_output(self):
        for value in (-20.1, 30.1):
            self.refused(dac_max_output_dbu=value)

    def test_amp_gain(self):
        for value in (0, -3, 60.1, 90):
            self.refused(amp_voltage_gain_db=value)

    def test_watts(self):
        for value in (0, -100):
            self.refused(amp_rated_watts=value)

    def test_amp_snr(self):
        for value in (0, -1, 150.1):
            self.refused(amp_snr_db=value)

    def test_sensitivity(self):
        for value in (59.9, 125.1):
            self.refused(speaker_sensitivity_db_1w1m=value)

    def test_impedance(self):
        for value in (0, -8):
            self.refused(speaker_impedance_ohm=value)

    def test_distance(self):
        for value in (0, -1):
            self.refused(listening_distance_m=value)

    def test_digital_boost(self):
        self.refused(camilladsp_gain_db=0.1)

    def test_limiter(self):
        for value in (0, -0.05, -12.1, 3):
            self.refused(limiter_dbfs=value)

    def test_limits_themselves_are_allowed(self):
        for name, (low, high, _) in gs.LIMITS.items():
            for value in (low, high):
                report = gs.analyze({**BASE, name: value})
                self.assertLessEqual(report['recommendation']['digital_trim_after_pad_db'], 0, (name, value))

    def test_not_finite(self):
        for name in gs.LIMITS:
            for value in (math.nan, math.inf, -math.inf, 10 ** 400):
                with self.subTest(name=name, value=str(value)[:5]):
                    self.refused(**{name: value})

    def test_not_a_number(self):
        for name in gs.LIMITS:
            for value in ('1', None, True, [], {}, 1j):
                with self.subTest(name=name, value=value):
                    self.refused(**{name: value})

    def test_missing_fields(self):
        for name in gs.REQUIRED:
            with self.assertRaises(gs.GainStructureHissError) as caught:
                gs.analyze({key: value for key, value in BASE.items() if key != name})
            self.assertEqual(caught.exception.code, 'missing_field')
            self.assertIn(name, caught.exception.message)

    def test_unknown_field(self):
        self.refused('unknown_field', gain=1)

    def test_not_an_object(self):
        for value in (None, [], 'x', 3):
            with self.assertRaises(gs.GainStructureHissError):
                gs.analyze(value)

    def test_unknown_preset(self):
        for name in ('nope', '', None, 1, []):
            with self.assertRaises(gs.GainStructureHissError) as caught:
                gs.analyze_preset(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(gs.GainStructureHissError):
                gs.analyze_preset(name)

    def test_error_payload(self):
        self.assertEqual(gs.error_payload(gs.GainStructureHissError('text', 'code')),
                         {'code': 'code', 'message': 'text'})


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(gs.PRESETS), SAFE + UNSAFE)

    def test_flags(self):
        for name, flags in FLAGS.items():
            self.assertEqual(gs.analyze_preset(name)['flags'], flags, name)

    def test_figures(self):
        # hiss at the seat, trim needed, recommended pad, hiss reduction, trim left with that pad
        for name, expected in {SAFE[0]: (30.7, -29.0, -29.0, 1.7, -11.8), SAFE[1]: (-1.2, -3.0, -3.0, 0.4, -3.0),
                               SAFE[2]: (3.7, -3.5, -3.5, 2.1, -13.8), SAFE[3]: (4.4, -8.8, -28.8, 0.3, 0.0)}.items():
            report = gs.analyze_preset(name)
            plan = report['recommendation']
            self.assertEqual(tuple(round(value, 1) for value in (
                report['chain']['hiss_spl_seat_dba'], plan['digital_trim_needed_db'],
                plan['recommended_analog_pad_db'], plan['hiss_reduction_db'], plan['digital_trim_after_pad_db'])),
                expected, name)

    def test_copies(self):
        gs.list_presets()[SAFE[0]]['values'].clear()
        gs.preset_values(SAFE[0]).clear()
        self.assertEqual(gs.analyze_preset(SAFE[0])['flags'], FLAGS[SAFE[0]])

    def test_deterministic(self):
        self.assertEqual(gs.analyze_preset(SAFE[2]), gs.analyze_preset(SAFE[2]))


class Yaml(Case):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            report = gs.analyze_preset(name)
            config = parse_yaml(report['camilladsp']['yaml'])
            self.assertEqual(config, report['camilladsp']['config'])
            lint = dsp_linter.lint_dsp_config(config)
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)
            self.assertEqual(report['camilladsp']['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_gain_is_the_trim_after_the_pad_and_never_louder(self):
        for name in SAFE:
            report = gs.analyze_preset(name)
            gain = report['camilladsp']['config']['filters']['digital_trim']['parameters']['gain']
            trim = report['recommendation']['digital_trim_after_pad_db']
            self.assertLessEqual(gain, 0)
            self.assertTrue(trim - 0.0101 <= gain <= trim + 1e-4, name)

    def test_limiter_is_last(self):
        config = gs.analyze({**BASE, 'limiter_dbfs': -3})['camilladsp']['config']
        self.assertEqual(config['pipeline'][-1]['names'][-1], 'output_limiter')
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -3.0)

    def test_unsafe_configuration_is_refused(self):
        for args in ((0.1,), (-3, 0.0), (-3, -12.5), (math.nan,)):
            with self.assertRaises(gs.GainStructureHissError):
                gs.camilladsp_config(*args)

    def test_linter_objection_is_refused(self):
        for lint in ({'verdict': 'fail', 'violations': ['x'], 'warnings': []},
                     {'verdict': 'warn', 'violations': [], 'warnings': ['x']}):
            with mock.patch.object(gs, 'lint_dsp_config', return_value=lint):
                with self.assertRaises(gs.GainStructureHissError) as caught:
                    gs.camilladsp_config(-3)
                self.assertEqual(caught.exception.code, 'lint_failed')

    def test_cut_rounds_to_the_quiet_side(self):
        self.assertEqual([gs._cut(value) for value in (-3.001, -3.5, -1e-12, 0.0)], [-3.01, -3.5, 0.0, 0.0])

    def test_placeholders(self):
        text = gs.emit_camilladsp_yaml(BASE)
        self.assertEqual(re.findall(r'hw:\w+', text), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])


class CommandLine(Case):
    def with_file(self, content, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chain.json'
            path.write_text(content)
            return cli('--input', str(path), *args)

    def test_json(self):
        done = cli('--preset', SAFE[0], '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertEqual(set(report), {
            'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs', 'chain',
            'recommendation', 'chain_with_recommended_pad', 'flags', 'findings', 'advice', 'camilladsp', 'safety_note'})
        self.assertEqual(report, gs.analyze_preset(SAFE[0]))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_risks_exit_0(self):
        for name in SAFE:
            done = cli('--preset', name)
            self.assertEqual(done.returncode, 0, name)
            for flag in FLAGS[name]:
                self.assertIn(flag, done.stdout)

    def test_default_preset(self):
        self.assertEqual(json.loads(cli('--json').stdout)['preset'], gs.DEFAULT_PRESET)

    def test_emit_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual(done.returncode, 0)
            lint = dsp_linter.lint_dsp_config(parse_yaml(done.stdout))
            self.assertEqual((lint['violations'], lint['warnings']), ([], []))

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()[1:]], list(gs.PRESETS))

    def test_list_presets_json(self):
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), gs.PRESETS)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for output in ((), ('--emit-yaml',)):
                done = cli('--preset', name, *output)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('error: invalid_argument', done.stderr)

    def test_unknown_preset_exits_2(self):
        done = cli('--preset', 'nope', '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout)['code'], 'unknown_preset')

    def test_input_file(self):
        done = self.with_file(json.dumps(BASE), '--json')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout), gs.analyze(BASE))

    def test_unsafe_input_files_exit_2(self):
        for changes in ({'analog_attenuator_db': 1}, {'dac_dynamic_range_db': 0}, {'amp_voltage_gain_db': 61},
                        {'amp_rated_watts': 0}, {'amp_snr_db': 151}, {'speaker_sensitivity_db_1w1m': 126},
                        {'speaker_impedance_ohm': 0}, {'listening_distance_m': 0}, {'camilladsp_gain_db': 1},
                        {'limiter_dbfs': 0}, {'amp_snr_db': math.nan}, {'amp_snr_db': '100'}, {'extra': 1}):
            with self.subTest(changes):
                self.assertEqual(self.with_file(json.dumps({**BASE, **changes})).returncode, 2)

    def test_unusable_files_exit_2(self):
        for content in ('', '{', '[]', '{}'):
            self.assertEqual(self.with_file(content).returncode, 2)
        self.assertEqual(cli('--input', str(ROOT / 'no-such-file.json')).returncode, 2)

    def test_wrong_arguments_exit_2(self):
        for args in (('--nope',), ('--json', '--emit-yaml'), ('--preset', SAFE[0], '--input', 'x')):
            self.assertEqual(cli(*args).returncode, 2)

    def test_main_in_process(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(gs.main(['--preset', SAFE[1]]), 0)
        self.assertIn(OPTIMAL, output.getvalue())


class Repository(unittest.TestCase):
    def test_registered_last(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text())
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertEqual(tests[-1], 'gain_structure_hiss_engine.py')
        self.assertEqual(tests.count('gain_structure_hiss_engine.py'), 1)
        at = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[at:at + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_document(self):
        text = (ROOT / 'docs/gain-structure-hiss-engine.md').read_text()
        self.assertNotIn('/discussions', text)
        for name in (*FLAGS[SAFE[0]], OPTIMAL, *gs.PRESETS, *gs.LIMITS):
            self.assertIn(name, text)

    def test_document_examples(self):
        text = (ROOT / 'docs/gain-structure-hiss-engine.md').read_text()
        examples = re.findall(r'```sh\npython3 -m garage_audio\.gain_structure_hiss_engine ?(.*?)\n```\n+'
                              r'```(?:text|yaml)\n(.*?)```', text, re.S)
        self.assertGreaterEqual(len(examples), 4)
        for args, expected in examples:
            with self.subTest(args):
                done = cli(*args.split())
                self.assertEqual(done.stdout + done.stderr, expected)


if __name__ == '__main__':
    unittest.main()
