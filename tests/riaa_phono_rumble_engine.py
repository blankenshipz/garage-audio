"""The RIAA, phono headroom and rumble-filter engine: formulas, refusals, CamillaDSP YAML, CLI and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/riaa_phono_rumble_engine.py.
"""
import json
import math
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import riaa_phono_rumble_engine as engine
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.subwoofer_excursion_protection_engine import parse_yaml

PAGE = ROOT / 'docs/riaa-phono-rumble-engine.md'
PORTED, HOT = 'mm_hardware_preamp_ported_sub_optimal', 'hot_mm_clipping_consumer_adc'
DIGITAL, SLAB = 'low_output_mc_flat_preamp_digital_riaa', 'concrete_slab_warped_vinyl_sealed_sub'
SAFE = (PORTED, HOT, DIGITAL, SLAB)
UNSAFE = {'unsafe_positive_riaa_boost': 'allow_positive_riaa_boost',
          'unsafe_ported_rumble_hpf_below_floor': 'rumble_hpf_hz'}
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
RIAA_FILTERS = ('riaa_bass_turnover', 'riaa_treble_cut', 'riaa_treble_trim')


def exact(freq):
    """The definition as a complex transfer function, written here on its own."""
    s = 2j * math.pi * freq
    return 20 * math.log10(abs((1 + s * 318e-6) / ((1 + s * 3180e-6) * (1 + s * 75e-6))))


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.riaa_phono_rumble_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def cli_all(commands):
    """The results of several commands, of which four run at a time."""
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(lambda args: cli(*args), commands))


def config(preset, **values):
    return parse_yaml(engine.emit_yaml(preset, **values))


class Case(unittest.TestCase):
    def refused(self, field, preset=PORTED, **values):
        for call in (engine.analyze, engine.emit_yaml):
            with self.assertRaises(engine.RiaaPhonoRumbleError) as caught:
                call(preset, **values)
            self.assertTrue(str(caught.exception).startswith(field + ':'), str(caught.exception))

    def cli_refused(self, field, *args):
        for done in cli_all([(*args, *extra) for extra in ((), ('--json',), ('--emit-yaml',))]):
            self.assertEqual((done.returncode, done.stdout), (2, ''), done.stderr)
            self.assertTrue(done.stderr.startswith(f'error: {field}:'), done.stderr)
            self.assertNotIn('Traceback', done.stderr)


class RiaaMath(Case):
    def test_20hz_to_1khz_delta(self):
        self.assertAlmostEqual(engine.riaa_db(20) - engine.riaa_db(1000), 19.274, places=3)

    def test_1khz_to_20khz_delta(self):
        self.assertAlmostEqual(engine.riaa_db(20000) - engine.riaa_db(1000), -19.620, places=3)

    def test_matches_the_complex_definition(self):
        for freq in engine.THIRD_OCTAVES_HZ:
            self.assertAlmostEqual(engine.riaa_db(freq), exact(freq), places=9)

    def test_published_table(self):
        for freq, wanted in ((50, 16.95), (100, 13.09), (500, 2.65), (2000, -2.59), (5000, -8.21), (10000, -13.73)):
            self.assertAlmostEqual(engine.riaa_db(freq) - engine.riaa_db(1000), wanted, delta=0.011)

    def test_turnover_frequencies(self):
        for seconds, wanted in ((engine.RIAA_T1_S, 50.05), (engine.RIAA_T2_S, 500.5), (engine.RIAA_T3_S, 2122.1)):
            self.assertAlmostEqual(1 / (2 * math.pi * seconds), wanted, delta=0.05)

    def test_cut_only_is_zero_at_20hz(self):
        self.assertEqual(engine.riaa_cut_only_db(20), 0.0)

    def test_cut_only_at_1khz_and_20khz(self):
        self.assertAlmostEqual(engine.riaa_cut_only_db(1000), -19.27, delta=0.01)
        self.assertAlmostEqual(engine.riaa_cut_only_db(20000), -38.89, delta=0.01)

    def test_cut_only_never_boosts(self):
        for step in range(1001):
            self.assertLessEqual(engine.riaa_cut_only_db(20 * 1000 ** (step / 1000)), 0.0)

    def test_cut_only_falls_all_the_way(self):
        levels = [engine.riaa_cut_only_db(freq) for freq in engine.THIRD_OCTAVES_HZ]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_cut_only_refuses_below_20hz(self):
        for freq in (19.99, 0, -1, math.nan):
            with self.assertRaises(engine.RiaaPhonoRumbleError):
                engine.riaa_cut_only_db(freq)

    def test_unity_at_dc(self):
        self.assertEqual(engine.riaa_db(0), 0.0)

    def test_report_has_the_curve(self):
        riaa = engine.analyze(PORTED)['riaa']
        self.assertEqual([point['freq_hz'] for point in riaa['curve']], list(engine.THIRD_OCTAVES_HZ))
        self.assertEqual((len(riaa['curve']), riaa['curve'][0]['cut_only_db'], riaa['max_gain_db']), (31, 0.0, 0.0))
        self.assertAlmostEqual(riaa['delta_20hz_to_1khz_db'], 19.274, places=3)
        self.assertAlmostEqual(riaa['delta_1khz_to_20khz_db'], -19.620, places=3)


class Levels(Case):
    def test_mm_output_voltage(self):
        self.assertAlmostEqual(engine.preamp_output_vrms(5, 40), 0.5)

    def test_mc_output_voltage(self):
        self.assertAlmostEqual(engine.preamp_output_vrms(0.5, 60), 0.5)

    def test_no_gain(self):
        self.assertAlmostEqual(engine.preamp_output_vrms(5, 0), 0.005)

    def test_dbfs(self):
        self.assertEqual(engine.nominal_dbfs(2, 2), 0)
        self.assertAlmostEqual(engine.nominal_dbfs(0.2, 2), -20)

    def test_mm_report(self):
        levels = engine.analyze(PORTED)['levels']
        self.assertAlmostEqual(levels['nominal_adc_dbfs'], 20 * math.log10(0.4 / 4.9), places=4)
        self.assertAlmostEqual(levels['click_peak_adc_dbfs'], -1.7627, places=4)

    def test_mc_report(self):
        self.assertEqual(engine.analyze(DIGITAL)['levels']['preamp_output_vrms'], 0.4)

    def test_margins(self):
        levels = engine.analyze(HOT)['levels']
        self.assertAlmostEqual(levels['adc_clip_margin_db'], -levels['click_peak_adc_dbfs'])
        self.assertAlmostEqual(levels['click_threshold_margin_db'], levels['adc_clip_margin_db'] - 1, places=3)

    def test_headroom_moves_the_click_peak(self):
        low, high = (engine.analyze(PORTED, pop_transient_headroom_db=value)['levels'] for value in (6, 36))
        self.assertAlmostEqual(high['click_peak_adc_dbfs'] - low['click_peak_adc_dbfs'], 30)
        self.assertEqual(high['nominal_adc_dbfs'], low['nominal_adc_dbfs'])

    def test_recommendation_ends_the_clipping(self):
        gain = engine.analyze(HOT)['levels']['recommended_preamp_gain_db']
        again = engine.analyze(HOT, preamp_gain_db=gain)
        self.assertAlmostEqual(again['levels']['click_peak_adc_dbfs'], -3.0, places=3)
        self.assertIn(engine.OPTIMAL, again['flags'])

    def test_recommendation_ends_the_underdrive(self):
        report = engine.analyze(PORTED, preamp_gain_db=20)
        gain = report['levels']['recommended_preamp_gain_db']
        self.assertGreater(gain, 20)
        self.assertIn(engine.OPTIMAL, engine.analyze(PORTED, preamp_gain_db=gain)['flags'])

    def test_good_gain_is_kept(self):
        self.assertEqual(engine.analyze(PORTED)['levels']['recommended_preamp_gain_db'], 40)

    def test_recommendation_is_from_0_to_80(self):
        self.assertEqual(engine.recommended_gain_db(5, 20, 20), 0)
        self.assertEqual(engine.recommended_gain_db(75, -100, 20), 80)

    def test_recommendation_never_clips_with_much_headroom(self):
        for headroom in (6, 20, 33, 34, 35, 36):
            for nominal in (-90, -50, -37, -10, 0):
                peak = nominal + headroom + engine.recommended_gain_db(40, nominal, headroom) - 40
                self.assertLessEqual(peak, -1 + 1e-9)

    def test_input_that_no_gain_saves(self):
        report = engine.analyze(HOT, cartridge_output_mv=100, adc_max_vrms=0.05, preamp_gain_db=0)
        self.assertEqual(report['levels']['recommended_preamp_gain_db'], 0)
        self.assertIn('attenuator', ' '.join(report['notes']))

    def test_unusual_output_is_only_noted(self):
        self.assertIn('unusual', ' '.join(engine.analyze(DIGITAL, cartridge_type='mm')['notes']))


class Flags(Case):
    def test_click_clip(self):
        flags = engine.analyze(HOT)['flags']
        self.assertIn(engine.CLIP, flags)
        self.assertNotIn(engine.OPTIMAL, flags)

    def test_click_clip_starts_above_minus_1(self):
        for headroom, wanted in ((20.70, False), (20.80, True)):    # nominal is -21.76 dBFS
            self.assertEqual(engine.CLIP in engine.analyze(PORTED, pop_transient_headroom_db=headroom)['flags'], wanted)

    def test_underdriven(self):
        flags = engine.analyze(PORTED, preamp_gain_db=20)['flags']
        self.assertIn(engine.UNDERDRIVEN, flags)
        self.assertNotIn(engine.OPTIMAL, flags)

    def test_underdriven_starts_below_minus_36(self):
        for gain, wanted in ((25.8, False), (25.7, True)):
            self.assertEqual(engine.UNDERDRIVEN in engine.analyze(PORTED, preamp_gain_db=gain)['flags'], wanted)

    def test_ported_guard(self):
        self.assertIn(engine.PORTED_GUARD, engine.analyze(PORTED)['flags'])
        self.assertNotIn(engine.PORTED_GUARD, engine.analyze(SLAB)['flags'])

    def test_digital_riaa(self):
        self.assertIn(engine.DIGITAL_RIAA, engine.analyze(DIGITAL)['flags'])
        self.assertNotIn(engine.DIGITAL_RIAA, engine.analyze(PORTED)['flags'])

    def test_mono_bass_is_always_recommended(self):
        for name in SAFE:
            self.assertIn(engine.MONO_BASS, engine.analyze(name)['flags'])

    def test_optimal(self):
        self.assertIn(engine.OPTIMAL, engine.analyze(PORTED)['flags'])


class Rumble(Case):
    def test_floor_follows_the_tuning(self):
        for tuning, wanted in ((5, 18), (20, 18), (24, 18), (32, 24), (40, 30), (200, 150)):
            self.assertEqual(engine.rumble_floor_hz('ported', tuning), wanted)

    def test_sealed_floor(self):
        self.assertEqual(engine.rumble_floor_hz('sealed'), 18)

    def test_default_is_raised_for_ported(self):
        self.assertEqual(engine.analyze(PORTED, port_tuning_fb_hz=40)['rumble']['hpf_hz'], 30)

    def test_default_is_never_below_20(self):
        self.assertEqual(engine.analyze(PORTED, port_tuning_fb_hz=20)['rumble']['hpf_hz'], 20)
        self.assertEqual(engine.analyze(HOT)['rumble']['hpf_hz'], 20)

    def test_exact_floor_is_allowed(self):
        self.assertEqual(engine.analyze(PORTED, rumble_hpf_hz=24)['rumble']['hpf_hz'], 24)
        self.assertEqual(engine.analyze(HOT, rumble_hpf_hz=18)['rumble']['hpf_hz'], 18)

    def test_linkwitz_riley_math(self):
        self.assertAlmostEqual(engine.rumble_hpf_db(24, 24), -6.0206, places=4)
        self.assertAlmostEqual(engine.rumble_hpf_db(10, 20), -24.61, places=2)
        self.assertLess(engine.rumble_hpf_db(1000, 20), 0.0)

    def test_yaml_corner_is_never_below_the_floor(self):
        for tuning in (26.6666667, 33.3333333, 60.1234567, 24.0000001):
            corner = config(PORTED, port_tuning_fb_hz=tuning)['filters']['rumble_highpass']['parameters']['freq']
            self.assertGreaterEqual(corner, 0.75 * tuning)

    def test_sealed_ignores_the_tuning_and_says_so(self):
        report = engine.analyze(PORTED, sub_enclosure='sealed')
        self.assertEqual(report['rumble']['floor_hz'], 18)
        self.assertIn('not used', ' '.join(report['notes']))


class Refusals(Case):
    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(engine.RiaaPhonoRumbleError, ValueError))

    def test_positive_boost(self):
        for name in SAFE:
            self.refused('allow_positive_riaa_boost', name, allow_positive_riaa_boost=True)

    def test_cartridge_output(self):
        for value in (0, -1, 101):
            self.refused('cartridge_output_mv', cartridge_output_mv=value)

    def test_gain(self):
        for value in (-0.1, 80.1):
            self.refused('preamp_gain_db', preamp_gain_db=value)

    def test_adc(self):
        for value in (0, -2):
            self.refused('adc_max_vrms', adc_max_vrms=value)

    def test_headroom(self):
        for value in (5.9, 36.1):
            self.refused('pop_transient_headroom_db', pop_transient_headroom_db=value)

    def test_highpass_below_18(self):
        for name in (PORTED, HOT):
            self.refused('rumble_hpf_hz', name, rumble_hpf_hz=17.99)

    def test_highpass_below_the_ported_floor(self):
        self.refused('rumble_hpf_hz', rumble_hpf_hz=23.99)

    def test_ported_without_a_tuning(self):
        self.refused('port_tuning_fb_hz', port_tuning_fb_hz=None)

    def test_invalid_tuning(self):
        for value in (0, -30, 201):
            self.refused('port_tuning_fb_hz', port_tuning_fb_hz=value)

    def test_shelf_q(self):
        for value in (0.7072, 1, 0, -0.5):
            self.refused('shelf_q', shelf_q=value)

    def test_limiter(self):
        for value in (0, -0.09, -12.1, 1):
            self.refused('limiter_db', limiter_db=value)

    def test_unknown_choices(self):
        for value in ('mi', '', 'MM', None, 1, ['mm']):
            self.refused('cartridge_type', cartridge_type=value)
            self.refused('sub_enclosure', sub_enclosure=value)

    def test_no_number(self):
        for field in engine.LIMITS:
            for value in NOT_NUMBERS:
                with self.subTest(field=field, value=type(value)):
                    self.refused(field, **{field: value})

    def test_no_bool(self):
        for field in ('apply_digital_riaa', 'allow_positive_riaa_boost'):
            for value in (1, 0, 'yes', None):
                self.refused(field, **{field: value})

    def test_missing_fields(self):
        for field in engine.REQUIRED:
            values = {key: value for key, value in engine.PRESETS[PORTED].items() if key != field}
            self.refused(field, None, **values)

    def test_unknown_field_and_preset(self):
        self.refused('volume', volume=1)
        for name in ('nothing', 1, []):
            self.refused('preset', name)

    def test_unsafe_presets(self):
        for name, field in UNSAFE.items():
            self.refused(field, name)

    def test_limits_themselves_are_allowed(self):
        for field, (low, high, _) in engine.LIMITS.items():
            for value in (low, high):
                # 18 Hz is the floor of a port tuned to 24 Hz, and 150 Hz that of one tuned to 200 Hz.
                tuning = {'port_tuning_fb_hz': 24} if field == 'rumble_hpf_hz' else {'rumble_hpf_hz': 150}
                self.assertEqual(engine.analyze(PORTED, **{**tuning, field: value})['inputs'][field], value)


class Yaml(Case):
    def test_linter_has_nothing_to_say(self):
        for name in SAFE:
            tuning = engine.PRESETS[name].get('port_tuning_fb_hz')
            options = {'ported_sub_channels': [0, 1], 'port_tuning_hz': tuning} if tuning else {}
            report = lint_dsp_config(config(name), max_gain_db=0.0, **options)
            self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []), name)

    def test_linter_with_digital_riaa_everywhere(self):
        for name in SAFE:
            for shelf_q in (0.1, 0.3, 0.5, 0.7071):
                lint = engine.analyze(name, apply_digital_riaa=True, shelf_q=shelf_q)['linter']
                self.assertEqual(lint, {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_sections(self):
        self.assertEqual(list(config(PORTED)), ['devices', 'mixers', 'filters', 'pipeline'])

    def test_highpass_first_and_limiter_last_on_both_channels(self):
        for name in SAFE:
            steps = config(name)['pipeline'][1:]
            self.assertEqual([step['channels'] for step in steps], [[0], [1]])
            for step in steps:
                self.assertEqual((step['names'][0], step['names'][-1]), ('rumble_highpass', 'output_limiter'))

    def test_highpass(self):
        self.assertEqual(config(PORTED)['filters']['rumble_highpass']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 24.0, 'order': 4})

    def test_limiter(self):
        for value in (-12, -3.5, -0.1):
            self.assertEqual(config(HOT, limiter_db=value)['filters']['output_limiter']['parameters'],
                             {'clip_limit': value, 'soft_clip': False})

    def test_riaa_only_on_request(self):
        self.assertFalse(set(RIAA_FILTERS) & set(config(PORTED)['filters']))
        self.assertLessEqual(set(RIAA_FILTERS), set(config(DIGITAL)['filters']))

    def test_every_gain_is_a_cut(self):
        for shelf_q in (0.1, 0.4, 0.7071):
            for item in config(DIGITAL, shelf_q=shelf_q)['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertLessEqual(item['parameters'].get('q', 0), 0.7071)

    def test_bass_shelf_has_the_exact_time_constants(self):
        corner, gain, _ = engine.riaa_cascade(0.7071)[0][0]
        size = 10 ** (gain / 40)
        self.assertAlmostEqual(corner * size, 50.05, places=2)
        self.assertAlmostEqual(corner / size, 500.5, delta=0.02)

    def test_chain_follows_the_curve(self):
        """The level that the linter calculates from the YAML, on its own, against the definition."""
        for shelf_q in (0.1, 0.3, 0.7071):
            points = list(engine.THIRD_OCTAVES_HZ)
            response = analyze_chain_response(config(DIGITAL, shelf_q=shelf_q), frequencies_hz=points)
            for channel in response['channels']:
                levels = channel['magnitude_db']
                for freq, level in zip(points, levels, strict=True):
                    wanted = exact(freq) + engine.rumble_hpf_db(freq, 20)
                    self.assertAlmostEqual(level, wanted, delta=0.2, msg=f'{freq} Hz, Q {shelf_q}')
                    self.assertLessEqual(level, 0)

    def test_reported_error_is_small(self):
        for step in range(13):
            self.assertLess(engine.riaa_cascade(min(0.7071, 0.1 + step * 0.05))[1], 0.2)

    def test_deterministic(self):
        self.assertEqual(engine.emit_yaml(DIGITAL), engine.emit_yaml(DIGITAL))


class CommandLine(Case):
    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual((done.returncode, done.stdout.split()), (0, [*SAFE, *UNSAFE]))

    def test_list_presets_json(self):
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), list(engine.PRESETS))

    def test_default_preset(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn(PORTED, done.stdout)

    def test_json(self):
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout), json.loads(json.dumps(engine.analyze(name))))

    def test_emit_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (0, engine.emit_yaml(name)))

    def test_emit_yaml_in_json(self):
        report = json.loads(cli('--json', '--emit-yaml').stdout)
        self.assertEqual(report['camilladsp_yaml'], engine.emit_yaml(PORTED))

    def test_field_options(self):
        done = cli('--port-tuning-fb-hz', '40', '--apply-digital-riaa', '--json')
        report = json.loads(done.stdout)
        self.assertEqual((report['rumble']['hpf_hz'], report['riaa']['applied_digitally']), (30, True))

    def test_unsafe_presets(self):
        for name, field in UNSAFE.items():
            self.cli_refused(field, '--preset', name)

    def test_unknown_preset(self):
        self.cli_refused('preset', '--preset', 'nothing')
        self.cli_refused('preset', '--preset', '')

    def test_positive_boost(self):
        self.cli_refused('allow_positive_riaa_boost', '--allow-positive-riaa-boost')

    def test_numbers_out_of_bounds(self):
        cases = (('cartridge_output_mv', '0'), ('preamp_gain_db', '80.5'), ('preamp_gain_db', '-1'),
                 ('adc_max_vrms', '0'), ('pop_transient_headroom_db', '5'),
                 ('pop_transient_headroom_db', '37'), ('rumble_hpf_hz', '17'), ('rumble_hpf_hz', '23'),
                 ('port_tuning_fb_hz', '0'), ('shelf_q', '0.8'), ('limiter_db', '0'),
                 ('limiter_db', '-13'))
        results = cli_all([(f"--{field.replace('_', '-')}={value}",) for field, value in cases])
        for (field, value), done in zip(cases, results, strict=True):
            with self.subTest(field=field, value=value):
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertTrue(done.stderr.startswith(f'error: {field}:'), done.stderr)

    def test_nan_and_infinity(self):
        self.cli_refused('shelf_q', '--shelf-q=nan')
        self.cli_refused('adc_max_vrms', '--adc-max-vrms=inf')

    def test_unknown_choices(self):
        self.cli_refused('cartridge_type', '--cartridge-type', 'ceramic')
        self.cli_refused('sub_enclosure', '--sub-enclosure', 'bandpass')

    def test_ported_without_a_tuning(self):
        self.cli_refused('port_tuning_fb_hz', '--preset', HOT, '--sub-enclosure', 'ported')


class Page(Case):
    def test_examples_are_verbatim(self):
        """Every line of a console block is in the output of its command; [...] stands for lines left out."""
        count = 0
        for block in PAGE.read_text().split('```console\n')[1:]:
            command, *lines = block.split('\n```')[0].splitlines()
            words = command.split()
            self.assertEqual(words[:4], ['$', 'python3', '-m', 'garage_audio.riaa_phono_rumble_engine'])
            done = cli(*words[4:])
            shown = (done.stdout + done.stderr).splitlines()
            for line in lines:
                if line != '[...]':
                    self.assertIn(line, shown, command)
            count += 1
        self.assertGreaterEqual(count, 5)

    def test_names_every_flag_preset_and_field(self):
        text = PAGE.read_text()
        for name in (*engine.PRESETS, *engine.LIMITS, engine.CLIP, engine.UNDERDRIVEN, engine.PORTED_GUARD,
                     engine.DIGITAL_RIAA, engine.MONO_BASS, engine.OPTIMAL):
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
