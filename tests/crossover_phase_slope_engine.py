"""Crossover phase-slope engine. Offline, stdlib only."""
import ast
import cmath
import copy
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import crossover_phase_slope_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.crossover_phase_slope_engine'
SOURCE = ROOT / 'garage_audio' / 'crossover_phase_slope_engine.py'
DOC = ROOT / 'docs' / 'crossover-phase-slope-engine.md'
SEALED, FLIP, PORTED, BENCH = engine.SAFE_PRESETS
RESULTS = {name: engine.evaluate(name) for name in engine.SAFE_PRESETS}
FREQUENCIES = (20.0, 40.0, 63.0, 80.0, 100.0, 160.0, 400.0)


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def db(value):
    return 20 * math.log10(abs(value))


def parse_yaml(text):
    """The small part of YAML that the engine writes: nested maps, lists of maps, flow lists and JSON scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def scalar(value):
        if value.startswith('['):
            return [scalar(item.strip()) for item in value[1:-1].split(',')]
        try:
            return json.loads(value)
        except ValueError:
            return value

    def block(indent):
        if lines[0][1].startswith('- '):
            items = []
            while lines and lines[0][0] == indent and lines[0][1].startswith('- '):
                lines[0] = (indent + 2, lines[0][1][2:])
                items.append(block(indent + 2))
            return items
        table = {}
        while lines and lines[0][0] == indent and not lines[0][1].startswith('- '):
            key, value = lines.pop(0)[1].split(':', 1)
            table[key] = scalar(value.strip()) if value.strip() else block(lines[0][0])
        return table

    result = block(0)
    assert not lines, lines
    return result


def fb_of(result):
    setup = result['inputs']
    return setup['sub_fb_hz'] if setup['sub_enclosure'] == 'ported' else None


class TransferFunctionTests(unittest.TestCase):
    def both(self, kind, freq=80.0, corner=80.0):
        return engine.crossover_lowpass(kind, freq, corner), engine.crossover_highpass(kind, freq, corner)

    def assert_level_at_corner(self, kind, expected):
        for value in self.both(kind):
            self.assertAlmostEqual(db(value), expected, 9)

    def test_lr2_is_6_db_down_at_the_corner(self):
        self.assert_level_at_corner('LR2', 20 * math.log10(0.5))

    def test_lr4_is_6_db_down_at_the_corner(self):
        self.assert_level_at_corner('LR4', 20 * math.log10(0.5))

    def test_bw2_is_3_db_down_at_the_corner(self):
        self.assert_level_at_corner('BW2', 10 * math.log10(0.5))

    def test_bw4_is_3_db_down_at_the_corner(self):
        self.assert_level_at_corner('BW4', 10 * math.log10(0.5))

    def test_lr2_formula(self):
        s = 0.5j
        low, high = self.both('LR2', 40.0)
        self.assertAlmostEqual(low, 1 / (1 + s) ** 2, 12)
        self.assertAlmostEqual(high, s ** 2 / (1 + s) ** 2, 12)

    def test_bw2_formula(self):
        s = 2j
        low, high = self.both('BW2', 160.0)
        self.assertAlmostEqual(low, 1 / (s * s + math.sqrt(2) * s + 1), 12)
        self.assertAlmostEqual(high, s * s / (s * s + math.sqrt(2) * s + 1), 12)

    def test_lr4_is_a_squared_butterworth(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(self.both('LR4', freq)[0], self.both('BW2', freq)[0] ** 2, 12)

    def test_bw4_sections(self):
        self.assertEqual([round(q, 4) for q in engine.Q_BUTTERWORTH[4]], [0.5412, 1.3066])

    def test_bw4_magnitude(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(abs(self.both('BW4', freq)[0]) ** 2, 1 / (1 + (freq / 80) ** 8), 12)

    def test_lr2_branches_are_opposite(self):
        for freq in FREQUENCIES:
            low, high = self.both('LR2', freq)
            self.assertAlmostEqual((high / low).imag, 0, 9)
            self.assertLess((high / low).real, 0)

    def test_lr2_sum_is_a_null(self):
        self.assertAlmostEqual(abs(sum(self.both('LR2'))), 0, 12)

    def test_lr2_difference_is_flat(self):
        for freq in FREQUENCIES:
            low, high = self.both('LR2', freq)
            self.assertAlmostEqual(abs(low - high), 1, 12)

    def test_lr4_sum_is_flat(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(abs(sum(self.both('LR4', freq))), 1, 12)

    def test_lr4_branches_are_in_phase(self):
        for freq in FREQUENCIES:
            low, high = self.both('LR4', freq)
            self.assertAlmostEqual((high / low).imag, 0, 9)
            self.assertGreater((high / low).real, 0)

    def test_bw4_sum_is_3_db_up_at_the_corner(self):
        self.assertAlmostEqual(db(sum(self.both('BW4'))), 10 * math.log10(2), 9)

    def test_slopes(self):
        for kind, slope in (('LR2', 12), ('BW2', 12), ('LR4', 24), ('BW4', 24)):
            with self.subTest(kind):
                fall = db(self.both(kind, 5120.0)[0]) - db(self.both(kind, 10240.0)[0])
                self.assertAlmostEqual(fall, slope, delta=0.1)

    def test_enclosures(self):
        for enclosure, slope in (('sealed', 12), ('ported', 24)):
            with self.subTest(enclosure):
                self.assertAlmostEqual(db(engine.enclosure_highpass(enclosure, 30.0, 30.0)), -3.0103, 4)
                fall = db(engine.enclosure_highpass(enclosure, 1.0, 30.0) / engine.enclosure_highpass(enclosure, 0.5, 30.0))
                self.assertAlmostEqual(fall, slope, delta=0.1)

    def test_bad_order(self):
        with self.assertRaises(engine.PhaseSlopeError):
            engine.butterworth_lowpass(80.0, 80.0, 3)

    def test_bad_frequency(self):
        for value in (0, -1.0, math.nan, True):
            with self.subTest(value), self.assertRaises(engine.PhaseSlopeError):
                engine.crossover_lowpass('LR4', value, 80.0)


class PropagationTests(unittest.TestCase):
    def test_speed_of_sound(self):
        self.assertEqual(engine.speed_of_sound_mps(), 343.0)
        self.assertAlmostEqual(engine.speed_of_sound_mps(20.0), 343.42)

    def test_flight_time(self):
        self.assertAlmostEqual(engine.flight_time_ms(3.43), 10.0)

    def test_half_period_inverts(self):
        self.assertAlmostEqual(engine.delay_factor(100.0, 5.0), -1, 12)

    def test_delay_keeps_the_level(self):
        self.assertAlmostEqual(abs(engine.delay_factor(77.0, 3.3)), 1, 12)

    def test_distance_is_in_the_branch(self):
        near, far = (engine.branches(engine.resolve(sub_distance_m=d), 80.0)[1] for d in (1.0, 1.0 + 343 / 160))
        self.assertAlmostEqual(near, -far, 12)

    def test_subsonic_is_in_the_ported_branch(self):
        low, high = (abs(engine.branches(engine.resolve(PORTED, subsonic_hpf_hz=hz), 30.0)[1]) for hz in (21.0, 30.0))
        self.assertGreater(low, high)

    def test_target_is_the_closer(self):
        self.assertEqual(engine.target_channel(engine.resolve(sub_distance_m=1.0)), 'sub')
        self.assertEqual(engine.target_channel(engine.resolve(sub_distance_m=5.0)), 'mains')
        self.assertEqual(engine.target_channel(engine.resolve()), 'sub')

    def test_aligned_moves_only_the_target(self):
        self.assertEqual(engine.aligned((1, 1), 'sub', 100.0, 5.0, 1)[0], 1)
        self.assertEqual(engine.aligned((1, 1), 'mains', 100.0, 5.0, -1)[1], -1)


class GroupDelayTests(unittest.TestCase):
    def test_pure_delay(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(engine.group_delay_ms(lambda f: engine.delay_factor(f, 7.5), freq), 7.5, 6)

    def test_butterworth_at_the_corner(self):
        # With x = f / corner, tau = sqrt(2) (1 + x^2) / (omega0 (1 + x^4)), which is sqrt(2) / omega0 at x = 1.
        value = engine.group_delay_ms(lambda f: engine.butterworth_lowpass(f, 80.0, 2), 80.0)
        self.assertAlmostEqual(value, 1000 * math.sqrt(2) / (2 * math.pi * 80), 4)

    def test_lr2_allpass(self):
        # LP - HP = (1 - s) / (1 + s), whose delay is 2 / (omega0 (1 + x^2)).
        value = engine.group_delay_ms(
            lambda f: engine.crossover_lowpass('LR2', f, 80.0) - engine.crossover_highpass('LR2', f, 80.0), 80.0)
        self.assertAlmostEqual(value, 1000 / (2 * math.pi * 80), 4)

    def test_polarity_does_not_matter(self):
        plus, minus = (engine.group_delay_ms(lambda f: sign * engine.delay_factor(f, 3.0), 90.0) for sign in (1, -1))
        self.assertAlmostEqual(plus, minus, 9)

    def test_undefined_in_a_null(self):
        self.assertIsNone(engine.group_delay_ms(lambda f: 0j, 80.0))
        self.assertIsNone(engine.group_delay_ms(
            lambda f: engine.crossover_lowpass('LR2', f, 80.0) + engine.crossover_highpass('LR2', f, 80.0), 80.0))

    def test_unwrap(self):
        true = [-0.9 * i for i in range(30)]
        wrapped = [math.remainder(value, 2 * math.pi) for value in true]
        for got, expected in zip(engine.unwrap(wrapped), true):
            self.assertAlmostEqual(got, expected, 9)

    def test_wrap(self):
        for angle, expected in ((190, -170), (-190, 170), (720, 0), (90, 90)):
            self.assertAlmostEqual(engine.wrap_deg(angle), expected)

    def test_flight_time_is_left_out(self):
        near, far = (engine.assess(engine.resolve(mains_distance_m=d, sub_distance_m=d)) for d in (1.0, 9.0))
        self.assertAlmostEqual(near['peak_group_delay_ms'], far['peak_group_delay_ms'], 4)


class OptimizerTests(unittest.TestCase):
    def test_grid(self):
        grid = engine.crossover_grid(80.0)
        self.assertEqual((grid[0], grid[-1]), (40.0, 160.0))
        self.assertIn(80.0, grid)

    def test_delay_is_always_in_range_and_on_the_step(self):
        for kind in engine.CROSSOVERS:
            for sub in (0.5, 3.0, 5.0, 14.0):
                with self.subTest(kind=kind, sub=sub):
                    delay, polarity = engine.optimize(engine.resolve(crossover_type=kind, sub_distance_m=sub))
                    self.assertTrue(0.0 <= delay <= 20.0)
                    self.assertAlmostEqual(delay / 0.05, round(delay / 0.05), 6)
                    self.assertIn(polarity, (1, -1))

    def test_no_coarse_step_is_better(self):
        for name in engine.SAFE_PRESETS:
            setup, best = engine.resolve(name), RESULTS[name]['optimized']['rms_deviation_db']
            for polarity in (1, -1):
                for step in range(0, 101, 5):
                    with self.subTest(name=name, polarity=polarity, step=step):
                        self.assertGreaterEqual(engine.assess(setup, step * 0.2, polarity)['rms_deviation_db'],
                                                best - 1e-5)

    def test_never_worse_than_the_baseline(self):
        for name, result in RESULTS.items():
            with self.subTest(name):
                self.assertGreater(result['rms_improvement_db'], 0)

    def test_lr4_without_rolloff_needs_the_geometric_delay(self):
        setup = engine.resolve(crossover_hz=200.0, mains_f3_hz=15.0, sub_f3_hz=10.0, sub_distance_m=3.0 - 0.686)
        delay, polarity = engine.optimize(setup)
        self.assertEqual(polarity, 1)
        self.assertAlmostEqual(delay, 2.0, delta=0.15)

    def test_requested_delay_and_polarity_are_kept(self):
        result = engine.evaluate(SEALED, delay_ms=5.0, polarity=-1)
        self.assertEqual((result['delay_ms'], result['polarity'], result['delay_source']), (5.0, -1, 'requested'))

    def test_requested_polarity_alone(self):
        result = engine.evaluate(FLIP, polarity=1)
        self.assertEqual((result['polarity'], result['delay_source']), (1, 'optimized'))
        self.assertGreater(result['optimized']['rms_deviation_db'], RESULTS[FLIP]['optimized']['rms_deviation_db'])

    def test_deterministic(self):
        for name, result in RESULTS.items():
            self.assertEqual(engine.evaluate(name), result)


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(engine.SAFE_PRESETS, (
            'lr4_80hz_sealed_sub_aligned', 'lr2_80hz_polarity_flip_required',
            'lr4_70hz_ported_28hz_sub_phase_matched', 'bw4_100hz_compact_workbench_satellites'))
        self.assertEqual(engine.UNSAFE_PRESETS, (
            'unsafe_negative_sub_delay', 'unsafe_delay_over_20ms', 'unsafe_ported_subsonic_below_floor'))

    def test_sealed(self):
        result = RESULTS[SEALED]
        self.assertEqual((result['target_channel'], result['polarity']), ('sub', 1))
        self.assertGreater(result['delay_ms'], 0)
        self.assertLess(abs(result['optimized']['phase_error_deg']), 5)
        self.assertGreater(result['optimized']['dip_db'], -1.5)

    def test_sealed_distance(self):
        setup = RESULTS[SEALED]['inputs']
        self.assertAlmostEqual(setup['mains_distance_m'] - setup['sub_distance_m'], 1.2)

    def test_lr2_baseline_has_the_null(self):
        baseline = RESULTS[FLIP]['baseline']
        self.assertLess(baseline['dip_db'], -20)
        self.assertAlmostEqual(baseline['dip_hz'], 80, delta=3)
        self.assertGreater(abs(baseline['phase_error_deg']), 170)

    def test_lr2_flip_removes_the_null(self):
        result = RESULTS[FLIP]
        self.assertEqual(result['polarity'], -1)
        self.assertGreater(result['optimized']['dip_db'], -1)
        self.assertLess(result['optimized']['rms_deviation_db'], 0.5)
        self.assertIn('SUB_POLARITY_INVERTED', result['flags'])

    def test_ported(self):
        result = RESULTS[PORTED]
        self.assertEqual((result['target_channel'], result['polarity']), ('mains', 1))
        self.assertAlmostEqual(result['delay_ms'], result['geometric_delay_ms'], delta=0.3)
        self.assertEqual(result['inputs']['subsonic_hpf_hz'], 21.0)
        self.assertLess(abs(result['optimized']['phase_error_deg']), 10)

    def test_ported_distance(self):
        setup = RESULTS[PORTED]['inputs']
        self.assertAlmostEqual(setup['sub_distance_m'] - setup['mains_distance_m'], 2.1)

    def test_workbench(self):
        result = RESULTS[BENCH]
        self.assertLess(result['optimized']['rms_deviation_db'], 0.5)
        self.assertLess(result['optimized']['peak_db'], 1)
        self.assertIn('BUTTERWORTH_QUADRATURE', result['flags'])

    def test_override_replaces_the_preset(self):
        result = engine.evaluate(SEALED, crossover_hz=90.0, sub_distance_m=6.0)
        self.assertEqual((result['inputs']['crossover_hz'], result['target_channel']), (90.0, 'mains'))

    def test_enclosure_override(self):
        self.assertIsNone(engine.evaluate(PORTED, sub_enclosure='sealed')['inputs']['subsonic_hpf_hz'])

    def test_presets_are_not_changed(self):
        before = copy.deepcopy(engine.PRESETS)
        engine.evaluate(PORTED, crossover_hz=90.0)
        self.assertEqual(engine.PRESETS, before)


class ConfigTests(unittest.TestCase):
    def test_linter_finds_nothing(self):
        for name, result in RESULTS.items():
            with self.subTest(name):
                lint = lint_dsp_config(result['camilladsp_config'])
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(result['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_every_crossover_and_enclosure_passes(self):
        for kind in engine.CROSSOVERS:
            for enclosure in engine.ENCLOSURES:
                with self.subTest(kind=kind, enclosure=enclosure):
                    self.assertEqual(engine.evaluate(crossover_type=kind, sub_enclosure=enclosure)['lint']['verdict'], 'pass')

    def test_yaml_round_trip(self):
        for name, result in RESULTS.items():
            with self.subTest(name):
                config = parse_yaml(engine.render_yaml(result['camilladsp_config'], fb_of(result)))
                self.assertEqual(config, result['camilladsp_config'])
                lint = lint_dsp_config(config)
                self.assertEqual((lint['violations'], lint['warnings']), ([], []))

    def test_limiter_is_last_on_all_three_outputs(self):
        for name, result in RESULTS.items():
            with self.subTest(name):
                config = parse_yaml(engine.render_yaml(result['camilladsp_config']))
                steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
                self.assertEqual(sorted(sum((step['channels'] for step in steps), [])), [0, 1, 2])
                for step in steps:
                    self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_gains_only_cut(self):
        for result in RESULTS.values():
            for item in result['camilladsp_config']['filters'].values():
                if item['type'] == 'Gain':
                    self.assertLessEqual(item['parameters']['gain'], 0)

    def test_inverted_only_with_negative_polarity(self):
        for name, result in RESULTS.items():
            with self.subTest(name):
                filters = result['camilladsp_config']['filters']
                self.assertIs(filters['sub_trim']['parameters']['inverted'], result['polarity'] == -1)
                self.assertIs(filters['mains_trim']['parameters']['inverted'], False)

    def test_one_delay_on_the_target(self):
        for result in RESULTS.values():
            filters = result['camilladsp_config']['filters']
            self.assertEqual([name for name, item in filters.items() if item['type'] == 'Delay'],
                             [f"{result['target_channel']}_delay"])
            self.assertEqual(filters[f"{result['target_channel']}_delay"]['parameters']['delay'], result['delay_ms'])

    def test_crossover_filters(self):
        for name, family, order in ((FLIP, 'LinkwitzRiley', 2), (SEALED, 'LinkwitzRiley', 4), (BENCH, 'Butterworth', 4)):
            filters = RESULTS[name]['camilladsp_config']['filters']
            for key, side in (('mains_highpass', 'Highpass'), ('sub_lowpass', 'Lowpass')):
                with self.subTest(name=name, key=key):
                    self.assertEqual(filters[key]['parameters'], {
                        'type': family + side, 'order': order, 'freq': RESULTS[name]['inputs']['crossover_hz']})

    def test_subsonic_only_for_ported(self):
        self.assertEqual(RESULTS[PORTED]['camilladsp_config']['filters']['sub_subsonic']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 21.0, 'order': 4})
        self.assertNotIn('sub_subsonic', RESULTS[SEALED]['camilladsp_config']['filters'])

    def test_electrical_response_is_the_model(self):
        # The digital chain, with delay and polarity, against the analog prototypes.
        for name, result in RESULTS.items():
            setup = result['inputs']
            kind, corner = setup['crossover_type'], setup['crossover_hz']
            points = [corner / 2, corner, corner * 2]
            rows = analyze_chain_response(result['camilladsp_config'], frequencies_hz=points)['channels']
            for index, freq in enumerate(points):
                mains = engine.crossover_highpass(kind, freq, corner)
                sub = engine.crossover_lowpass(kind, freq, corner)
                if fb_of(result):
                    sub *= engine.butterworth_highpass(freq, setup['subsonic_hpf_hz'], 4)
                pair = engine.aligned((mains, sub), result['target_channel'], freq, result['delay_ms'], result['polarity'])
                for channel, expected in ((0, pair[0]), (1, pair[0]), (2, pair[1])):
                    with self.subTest(name=name, freq=freq, channel=channel):
                        row = rows[channel]
                        self.assertAlmostEqual(row['magnitude_db'][index], db(expected), delta=0.02)
                        off = row['phase_deg'][index] - math.degrees(cmath.phase(expected))
                        self.assertAlmostEqual(engine.wrap_deg(off), 0, delta=0.5)

    def test_placeholder_devices(self):
        devices = RESULTS[SEALED]['camilladsp_config']['devices']
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual((devices['capture']['channels'], devices['playback']['channels']), (2, 3))

    def test_tiny_trim_has_no_exponent(self):
        text = engine.render_yaml(engine.evaluate(sub_trim_db=-0.00001)['camilladsp_config'])
        self.assertIn('gain: -0.00001\n', text)


class TamperedConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(RESULTS[PORTED]['camilladsp_config'])

    def refused(self, error=engine.PhaseSlopeSafetyError):
        with self.assertRaises(error):
            engine.render_yaml(self.config, 28.0)

    def test_untouched_is_accepted(self):
        self.assertTrue(engine.render_yaml(self.config, 28.0))

    def test_boost(self):
        self.config['filters']['sub_trim']['parameters']['gain'] = 1.0
        self.refused()

    def test_mixer_boost(self):
        self.config['mixers']['stereo_to_2_1']['mapping'][0]['sources'][0]['gain'] = 3.0
        self.refused()

    def test_negative_delay(self):
        self.config['filters']['mains_delay']['parameters']['delay'] = -1.0
        self.refused()

    def test_limiter_missing(self):
        self.config['pipeline'][2]['names'].pop()
        self.refused()

    def test_limiter_not_last(self):
        self.config['pipeline'][1]['names'].reverse()
        self.refused()

    def test_channel_missing(self):
        self.config['pipeline'].pop()
        self.refused()

    def test_bypassed(self):
        self.config['pipeline'][1]['bypassed'] = True
        self.refused()

    def test_subsonic_missing(self):
        self.config['pipeline'][2]['names'].remove('sub_subsonic')
        self.refused()

    def test_subsonic_too_low(self):
        self.config['filters']['sub_subsonic']['parameters']['freq'] = 15.0
        self.refused()

    def test_other_filter(self):
        self.config['filters']['eq'] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'gain': 3.0}}
        self.refused()

    def test_not_a_config(self):
        self.config = {}
        self.refused(engine.PhaseSlopeError)


class RefusalTests(unittest.TestCase):
    def refused(self, error=engine.PhaseSlopeSafetyError, preset=None, **values):
        with self.assertRaises(error) as caught:
            engine.evaluate(preset, **values)
        return str(caught.exception)

    def test_unsafe_presets(self):
        for name in engine.UNSAFE_PRESETS:
            with self.subTest(name):
                self.refused(preset=name)

    def test_refused_presets_report(self):
        self.assertEqual([row['preset'] for row in engine.refused_presets()], list(engine.UNSAFE_PRESETS))

    def test_delay(self):
        for value in (-0.01, -3.0, 20.01, 100.0):
            with self.subTest(value):
                self.assertIn('delay_ms', self.refused(delay_ms=value))

    def test_positive_trim(self):
        for name in ('mains_trim_db', 'sub_trim_db'):
            with self.subTest(name):
                self.assertIn(name, self.refused(**{name: 0.1}))

    def test_trim_too_deep(self):
        self.refused(engine.PhaseSlopeError, sub_trim_db=-25.0)

    def test_limiter(self):
        for value in (-12.1, -0.05, 0.0, 3.0):
            with self.subTest(value):
                self.assertIn('limiter_db', self.refused(limiter_db=value))

    def test_crossover_range(self):
        for value in (39.9, 200.1, 0.0, -80.0):
            with self.subTest(value):
                self.assertIn('crossover_hz', self.refused(crossover_hz=value))

    def test_subsonic_floor(self):
        self.assertIn('21 Hz', self.refused(sub_enclosure='ported', sub_fb_hz=28.0, subsonic_hpf_hz=20.9))

    def test_subsonic_floor_is_never_below_18(self):
        self.refused(sub_enclosure='ported', sub_fb_hz=20.0, subsonic_hpf_hz=17.9)

    def test_subsonic_above_the_crossover(self):
        self.refused(engine.PhaseSlopeError, sub_enclosure='ported', subsonic_hpf_hz=80.0)

    def test_subsonic_for_sealed(self):
        self.refused(engine.PhaseSlopeError, subsonic_hpf_hz=25.0)

    def test_not_a_number(self):
        numeric = [name for name in engine.DEFAULTS if name not in engine.CHOICES and name != 'polarity']
        for name in numeric:
            for value in (True, math.nan, math.inf, -math.inf, '80', [1]):
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(engine.PhaseSlopeError, sub_enclosure='ported', **{name: value}))

    def test_none_is_refused_where_a_value_is_needed(self):
        for name in ('crossover_hz', 'mains_distance_m', 'limiter_db', 'sub_trim_db'):
            with self.subTest(name):
                self.refused(engine.PhaseSlopeError, **{name: None})

    def test_huge_integer(self):
        self.refused(engine.PhaseSlopeError, mains_distance_m=10 ** 400)

    def test_polarity(self):
        for value in (0, 2, True, 1.0, '1'):
            with self.subTest(value):
                self.refused(engine.PhaseSlopeError, polarity=value)

    def test_unknown_names(self):
        for name in ('crossover_type', 'mains_enclosure', 'sub_enclosure'):
            for value in ('LR3', None, 4, ['LR4']):
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(engine.PhaseSlopeError, **{name: value}))

    def test_unknown_parameter_and_preset(self):
        self.refused(engine.PhaseSlopeError, bogus=1)
        self.refused(engine.PhaseSlopeError, preset='nope')

    def test_override_flags(self):
        for name in engine.OVERRIDES:
            with self.subTest(name):
                self.refused(**{name: True})
                engine.resolve(**{name: False})


class BoundaryTests(unittest.TestCase):
    def test_delay(self):
        for value in (0.0, 20.0, 0, 20):
            with self.subTest(value):
                self.assertEqual(engine.evaluate(delay_ms=value)['delay_ms'], value)

    def test_minus_zero(self):
        self.assertNotIn('-0.0', engine.render_yaml(engine.evaluate(delay_ms=-0.0, sub_trim_db=-0.0)['camilladsp_config']))

    def test_crossover(self):
        for value in (40.0, 200.0):
            with self.subTest(value):
                self.assertEqual(engine.evaluate(crossover_hz=value)['lint']['verdict'], 'pass')

    def test_limiter(self):
        for value in (-12.0, -0.1):
            with self.subTest(value):
                self.assertEqual(engine.evaluate(limiter_db=value)['limiter']['clip_limit_dbfs'], value)

    def test_trim(self):
        for value in (0.0, -24.0):
            self.assertEqual(engine.evaluate(sub_trim_db=value)['inputs']['sub_trim_db'], value)

    def test_subsonic(self):
        for fb, floor in ((28.0, 21.0), (24.0, 18.0), (18.0, 18.0), (40.0, 30.0)):
            with self.subTest(fb):
                self.assertEqual(engine.subsonic_floor_hz(fb), floor)
                result = engine.evaluate(sub_enclosure='ported', sub_fb_hz=fb, subsonic_hpf_hz=floor)
                self.assertEqual(result['lint']['verdict'], 'pass')


class CommandLineTests(unittest.TestCase):
    def assert_refused(self, *args):
        done = cli(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: '), done.stderr)
        return done.stderr

    def test_default_is_all_presets(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(done.stdout, cli('--all-presets').stdout)
        for name in engine.PRESETS:
            self.assertIn(name, done.stdout)

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual([line for line in done.stdout.splitlines() if line[0] != ' '], list(engine.PRESETS))

    def test_list_presets_json(self):
        rows = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([row['name'] for row in rows if row['safe']], list(engine.SAFE_PRESETS))

    def test_json(self):
        done = cli('--preset', SEALED, '--json')
        self.assertEqual(json.loads(done.stdout), RESULTS[SEALED])

    def test_json_of_all(self):
        report = json.loads(cli('--all-presets', '--json').stdout)
        self.assertEqual([row['preset'] for row in report['results']], list(engine.SAFE_PRESETS))
        self.assertEqual([row['preset'] for row in report['refused']], list(engine.UNSAFE_PRESETS))

    def test_emit_yaml(self):
        done = cli('--preset', PORTED, '--emit-yaml')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(parse_yaml(done.stdout), RESULTS[PORTED]['camilladsp_config'])

    def test_emit_yaml_of_all(self):
        documents = cli('--emit-yaml').stdout.split('\n---\n')
        self.assertEqual([lint_dsp_config(parse_yaml(text))['verdict'] for text in documents], ['pass'] * 4)

    def test_emit_yaml_in_json(self):
        result = json.loads(cli('--preset', FLIP, '--emit-yaml', '--json').stdout)
        self.assertEqual(parse_yaml(result['yaml']), result['camilladsp_config'])

    def test_flags_replace_the_preset(self):
        result = json.loads(cli('--preset', SEALED, '--crossover-type', 'LR2', '--crossover-hz', '90',
                                '--sub-distance-m', '5', '--sub-enclosure', 'ported', '--json').stdout)
        setup = result['inputs']
        self.assertEqual((setup['crossover_type'], setup['crossover_hz'], setup['sub_enclosure'], setup['mains_f3_hz'],
                          result['target_channel']), ('LR2', 90.0, 'ported', 55.0, 'mains'))

    def test_unsafe_presets(self):
        for name in engine.UNSAFE_PRESETS:
            with self.subTest(name):
                self.assert_refused('--preset', name)

    def test_unsafe_flags(self):
        for flag in ('--allow-negative-delay', '--allow-delay-over-20ms', '--allow-positive-trim', '--bypass-limiter'):
            for more in ((), ('--preset', SEALED), ('--list-presets',)):
                with self.subTest(flag=flag, more=more):
                    self.assertIn('refused', self.assert_refused(flag, *more))

    def test_unknown_preset(self):
        self.assertIn('nope', self.assert_refused('--preset', 'nope'))

    def test_bad_values(self):
        for args in (('--delay-ms', '-1'), ('--delay-ms', '20.5'), ('--sub-trim-db', '1'), ('--limiter-db', '0'),
                     ('--crossover-hz', '39'), ('--crossover-hz', 'nan'), ('--crossover-hz', 'x'), ('--bogus',),
                     ('--crossover-type', 'LR3'), ('--polarity', '0'), ('--sub-enclosure', 'open')):
            with self.subTest(args):
                self.assert_refused(*args)

    def test_all_presets_takes_no_values(self):
        self.assert_refused('--all-presets', '--crossover-hz', '90')

    def test_json_error(self):
        done = cli('--preset', engine.UNSAFE_PRESETS[0], '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'safety_refusal')
        self.assertTrue(done.stderr.startswith('error: '))

    def test_main_returns_the_status(self):
        done = subprocess.run([sys.executable, '-c', f'from {MODULE} import main; '
                               "raise SystemExit(10 + main(['--bypass-limiter']))"], cwd=ROOT, capture_output=True)
        self.assertEqual(done.returncode, 12)


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == 'TESTS' for target in node.targets))
        self.assertIn('crossover_phase_slope_engine.py', tests)

    def test_standard_library_only(self):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual({name for name in names if name.split('.')[0] not in sys.stdlib_module_names},
                         {'garage_audio.dsp_linter'})

    def test_doc_names_everything(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*engine.PRESETS, *('--' + name.replace('_', '-') for name in (*engine.OVERRIDES, *engine.DEFAULTS)),
                     '```mermaid', MODULE):
            with self.subTest(name):
                self.assertIn(name, text)

    def test_doc_numbers_are_current(self):
        text = DOC.read_text(encoding='utf-8')
        for name, result in RESULTS.items():
            before, after = result['baseline'], result['optimized']
            row = (f"| `{name}` | {result['target_channel']} {result['delay_ms']:.2f} ms, {result['polarity']:+d} "
                   f"| {before['rms_deviation_db']:.2f} → {after['rms_deviation_db']:.2f} "
                   f"| {before['dip_db']:.2f} → {after['dip_db']:.2f} "
                   f"| {before['phase_error_deg']:.1f} → {after['phase_error_deg']:.1f} "
                   f"| {before['peak_group_delay_ms']:.2f} → {after['peak_group_delay_ms']:.2f} |")
            with self.subTest(name):
                self.assertIn(row, text)

    def test_doc_output_is_real(self):
        text = DOC.read_text(encoding='utf-8')
        self.assertIn(engine.report_text(RESULTS[FLIP]), text)

    def test_doc_has_no_discussion_link(self):
        for path in (DOC, SOURCE):
            self.assertNotIn('/' + 'discussions', path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
