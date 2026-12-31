"""Dispersion, beaming and toe-in engine. Offline, standard library only."""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import dispersion_toein_beaming_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.dispersion_toein_beaming_engine'
DOCS = ROOT / 'docs' / 'dispersion-toein-beaming-engine.md'
UNSAFE = ('unsafe_tweeter_hpf_600hz', 'unsafe_boost_treble')
SAFE = tuple(name for name in engine.PRESETS if name not in UNSAFE)
BOOKSHELF, HORN, FLARE, BENCH = SAFE
NOT_NUMBERS = (True, math.nan, math.inf, -math.inf, '1', [1], {}, 10 ** 400, 1j)


class Case(unittest.TestCase):
    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(engine.DispersionError) as caught:
            function(*args, **kwargs)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = engine.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def run_input(self, content, command='analyze', *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.json'
            path.write_text(content if isinstance(content, str) else json.dumps(content))
            return self.run_main(command, '--input', str(path), *args)

    def codes(self, *args, **values):
        return {item['code'] for item in engine.analyze_dispersion(*args, **values)['findings']}


class BesselTests(Case):
    def test_known_values(self):
        for x, value in ((0.5, 0.2422684576748739), (1, 0.4400505857449335), (2, 0.5767248077568734),
                         (5, -0.3275791375914652), (10, 0.04347274616886144), (20, 0.06683312417584991),
                         (50, -0.09751182812517514)):
            with self.subTest(x=x):
                self.assertAlmostEqual(engine.bessel_j1(x), value, delta=2e-10)

    def test_agrees_with_the_integral_form(self):
        # J1(x) = 1/pi * integral_0^pi cos(t - x sin t) dt; the trapezoidal rule is exact here to rounding.
        for x in (0.01, 0.7, 3.3, 7.9, 11.9, 12.0, 12.1, 15, 30, 77.7, 150):
            count = 1000
            values = [math.cos(math.pi * i / count - x * math.sin(math.pi * i / count)) for i in range(count + 1)]
            expected = (sum(values) - (values[0] + values[-1]) / 2) / count
            with self.subTest(x=x):
                self.assertAlmostEqual(engine.bessel_j1(x), expected, delta=2e-10)

    def test_zeros(self):
        for zero in (3.8317059702, 7.0155866698, 10.1734681351, 13.3236919363, 16.4706300509):
            with self.subTest(zero=zero):
                self.assertAlmostEqual(engine.bessel_j1(zero), 0, delta=1e-9)
                self.assertLess(engine.bessel_j1(zero - 0.01) * engine.bessel_j1(zero + 0.01), 0)

    def test_zero_argument(self):
        self.assertEqual(engine.bessel_j1(0), 0)

    def test_odd(self):
        for x in (0.3, 4, 25):
            self.assertEqual(engine.bessel_j1(-x), -engine.bessel_j1(x))

    def test_limit_of_the_directivity_term(self):
        for x in (1e-1, 1e-3, 1e-6):
            self.assertAlmostEqual(2 * engine.bessel_j1(x) / x, 1, delta=x * x / 7 + 1e-12)

    def test_continuous_where_the_method_changes(self):
        limit = engine.J1_SERIES_LIMIT
        self.assertAlmostEqual(engine.bessel_j1(limit - 1e-9), engine.bessel_j1(limit), delta=1e-9)

    def test_refuses_what_is_not_a_number(self):
        for value in NOT_NUMBERS:
            with self.subTest(value=str(value)[:9]):
                self.refused('x:', engine.bessel_j1, value)


class PistonTests(Case):
    def test_one_on_the_axis(self):
        for freq in (100, 1000, 16000):
            self.assertEqual(engine.piston_directivity(freq, 0, 0.165), 1)

    def test_formula(self):
        x = 2 * math.pi * 3000 / 343 * 0.065 * math.sin(math.radians(30))
        self.assertAlmostEqual(engine.piston_directivity(3000, 30, 0.13), 2 * engine.bessel_j1(x) / x)

    def test_narrower_at_a_higher_frequency(self):
        values = [engine.piston_directivity(freq, 45, 0.13) for freq in (200, 500, 1000, 2000, 3000)]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertGreater(values[0] - values[-1], 0.5)

    def test_narrower_for_a_larger_driver(self):
        self.assertLess(engine.piston_directivity(2000, 40, 0.20), engine.piston_directivity(2000, 40, 0.10))

    def test_first_null(self):
        freq, diameter = 5000, 0.165
        angle = math.degrees(math.asin(3.8317059702 * 343 / (math.pi * freq * diameter)))
        self.assertAlmostEqual(engine.piston_directivity(freq, angle, diameter), 0, places=8)

    def test_symmetric(self):
        self.assertEqual(engine.piston_directivity(2000, -30, 0.13), engine.piston_directivity(2000, 30, 0.13))

    def test_behind_the_baffle_is_not_louder_than_the_side(self):
        self.assertEqual(engine.piston_directivity(2000, 170, 0.13), engine.piston_directivity(2000, 90, 0.13))

    def test_beaming_frequency(self):
        for diameter in (0.025, 0.13, 0.26):
            self.assertAlmostEqual(engine.beaming_frequency_hz(diameter), 343 / (math.pi * diameter))
        self.assertAlmostEqual(engine.beaming_frequency_hz(0.13, 350), 350 / (math.pi * 0.13))

    def test_ka_is_one_at_the_beaming_frequency(self):
        freq = engine.beaming_frequency_hz(0.13)
        self.assertAlmostEqual(engine.piston_directivity(freq, 90, 0.13), 2 * engine.bessel_j1(1))

    def test_invalid_arguments(self):
        self.refused('freq_hz:', engine.piston_directivity, 0, 0, 0.1)
        self.refused('angle_deg:', engine.piston_directivity, 100, 181, 0.1)
        self.refused('diameter_m:', engine.piston_directivity, 100, 0, -0.1)
        self.refused('diameter_m:', engine.beaming_frequency_hz, math.nan)


class HornTests(Case):
    def test_half_of_the_coverage_is_6_db_down(self):
        for coverage in (60, 90, 120):
            self.assertAlmostEqual(engine.horn_directivity(4000, coverage / 2, coverage), 0.5)

    def test_flat_inside(self):
        self.assertEqual(engine.horn_directivity(4000, 0, 90), 1)
        self.assertGreater(20 * math.log10(engine.horn_directivity(4000, 20, 90)), -0.6)

    def test_falls_steadily(self):
        values = [engine.horn_directivity(4000, angle, 90) for angle in range(0, 91, 5)]
        self.assertEqual(values, sorted(set(values), reverse=True))

    def test_constant_over_frequency_where_it_has_control(self):
        self.assertEqual(engine.horn_directivity(2000, 40, 90, 0.3), engine.horn_directivity(16000, 40, 90, 0.3))

    def test_loses_control_below_the_mouth(self):
        self.assertGreater(engine.horn_directivity(500, 45, 90, 0.3), engine.horn_directivity(2000, 45, 90, 0.3))


class DirectivityIndexTests(Case):
    def test_numeric_matches_the_closed_form(self):
        for diameter in (0.025, 0.13, 0.26):
            for freq in (100, 1000, 4000, 16000):
                with self.subTest(diameter=diameter, freq=freq):
                    numeric = engine.directivity_index_db(
                        lambda angle: engine.piston_directivity(freq, angle, diameter))
                    self.assertAlmostEqual(numeric, engine.piston_di_db(freq, diameter), places=3)

    def test_half_space_at_low_frequencies(self):
        self.assertAlmostEqual(engine.piston_di_db(20, 0.1), 10 * math.log10(2), places=2)
        self.assertAlmostEqual(engine.directivity_index_db(lambda angle: 1.0), 10 * math.log10(2), places=6)

    def test_ka_squared_at_high_frequencies(self):
        ka = math.pi * 16000 * 0.26 / 343
        self.assertAlmostEqual(engine.piston_di_db(16000, 0.26), 20 * math.log10(ka), delta=0.05)

    def test_closed_form_is_continuous_at_small_ka(self):
        freq = 1e-2 * 343 / (math.pi * 0.05)
        below, above = (engine.piston_di_db(freq * share, 0.05) for share in (0.999, 1.001))
        self.assertAlmostEqual(below, above, places=4)

    def test_narrower_horn_has_a_higher_index(self):
        def index(coverage):
            return engine.directivity_index_db(lambda angle: engine.horn_directivity(4000, angle, coverage))
        self.assertGreater(index(60), index(90))
        self.assertGreater(index(90), index(120))

    def test_curve_of_the_report(self):
        curve = engine.analyze_dispersion(BOOKSHELF)['directivity_index']
        self.assertEqual((curve[0]['freq_hz'], curve[-1]['freq_hz']), (100, 16000))
        woofer = [row['woofer_db'] for row in curve]
        self.assertGreater(woofer[-1] - woofer[0], 10)
        self.assertAlmostEqual(curve[0]['system_db'], curve[0]['woofer_db'], delta=0.05)
        self.assertAlmostEqual(curve[-1]['system_db'], curve[-1]['tweeter_db'], delta=0.1)


class CrossoverTests(Case):
    def test_flare(self):
        crossover = engine.analyze_dispersion(FLARE)['crossover']
        self.assertEqual(crossover['match'], 'flare')
        self.assertGreater(crossover['delta_di_db'], 10)
        self.assertIn('DIRECTIVITY_FLARE', self.codes(FLARE))

    def test_step_is_the_difference(self):
        crossover = engine.analyze_dispersion(FLARE)['crossover']
        expected = engine.piston_di_db(3500, 0.165) - engine.piston_di_db(3500, 0.025)
        self.assertAlmostEqual(crossover['delta_di_db'], expected, delta=0.011)

    def test_lower_crossover_removes_the_flare(self):
        self.assertNotIn('DIRECTIVITY_FLARE', self.codes(FLARE, crossover_hz=1600))

    def test_horn_matches_a_large_woofer(self):
        crossover = engine.analyze_dispersion(HORN)['crossover']
        self.assertEqual(crossover['match'], 'matched')
        self.assertLess(abs(crossover['delta_di_db']), 3)

    def test_narrow_horn_after_a_small_woofer(self):
        self.assertIn('DIRECTIVITY_NARROWING', self.codes(
            woofer_diameter_m=0.06, tweeter_type='horn', nominal_coverage_deg=40, horn_mouth_width_m=0.6,
            crossover_hz=1500))

    def test_beaming_below_the_crossover_warns(self):
        for name in SAFE:
            self.assertIn('WOOFER_BEAMS_BELOW_CROSSOVER', self.codes(name))

    def test_small_woofer_with_a_low_crossover_passes(self):
        report = engine.analyze_dispersion(BENCH, woofer_diameter_m=0.06, crossover_hz=1500)
        self.assertEqual((report['status'], report['ok']), ('PASS', True))


class ToeInTests(Case):
    def test_every_degree(self):
        rows = engine.optimize_toe_in(BOOKSHELF)['candidates']
        self.assertEqual([row['toe_in_deg'] for row in rows], list(range(46)))

    def test_best_has_the_lowest_cost(self):
        for name in SAFE:
            toe_in = engine.optimize_toe_in(name)
            self.assertEqual(toe_in['best']['cost_db'], min(row['cost_db'] for row in toe_in['candidates']))
            self.assertEqual(toe_in['best']['toe_in_deg'], toe_in['recommended_toe_in_deg'])

    def test_presets_have_an_optimum_inside_the_range(self):
        for name in SAFE:
            toe_in = engine.optimize_toe_in(name)
            self.assertTrue(0 < toe_in['recommended_toe_in_deg'] < 45, name)
            self.assertFalse(toe_in['at_search_limit'])

    def test_steadier_image_off_the_center_than_parallel(self):
        for name in SAFE:
            toe_in = engine.optimize_toe_in(name)
            for before, after in zip(toe_in['parallel']['zones'][1:], toe_in['best']['zones'][1:]):
                with self.subTest(name=name, zone=before['zone']):
                    self.assertLess(abs(after['image_offset_db']), abs(before['image_offset_db']))

    def test_better_coverage_off_the_center_at_the_bench(self):
        toe_in = engine.optimize_toe_in(BENCH)
        for before, after in zip(toe_in['parallel']['zones'][1:], toe_in['best']['zones'][1:]):
            self.assertLess(after['off_axis_loss_db'], before['off_axis_loss_db'])

    def test_angles(self):
        row = engine.optimize_toe_in(BOOKSHELF, zones={'a': [0, 1.2]})['candidates'][45]
        self.assertEqual((row['zones'][0]['left_angle_deg'], row['zones'][0]['right_angle_deg']), (0, 0))
        self.assertAlmostEqual(row['axes_cross_at_m'], 1.2)
        row = engine.optimize_toe_in(BOOKSHELF, zones={'a': [-1.2, 2]})['candidates'][20]
        self.assertAlmostEqual(row['zones'][0]['left_angle_deg'], 20)
        self.assertAlmostEqual(row['zones'][0]['right_angle_deg'], math.degrees(math.atan2(2.4, 2)) - 20, delta=0.05)

    def test_center_has_no_differences(self):
        for row in engine.optimize_toe_in(BOOKSHELF)['candidates']:
            center = row['zones'][0]
            self.assertEqual((center['level_difference_db'], center['time_difference_ms'], center['image_offset_db']),
                             (0, 0, 0))

    def test_time_difference(self):
        zone = engine.optimize_toe_in(BOOKSHELF, zones={'a': [1.2, 2]})['parallel']['zones'][0]
        self.assertAlmostEqual(zone['time_difference_ms'], (math.hypot(2.4, 2) - 2) / 343 * 1000, places=3)

    def test_mirrored_zones(self):
        left, right = engine.optimize_toe_in(BENCH)['best']['zones'][1:]
        self.assertEqual(left['image_offset_db'], -right['image_offset_db'])
        self.assertEqual(left['level_db'], right['level_db'])

    def test_time_is_traded_for_level(self):
        self.assertEqual(engine.image_offset_db(-5, 0.5), 0)
        self.assertEqual(engine.image_offset_db(0, 3), engine.TRADE_MAX_DB)
        self.assertEqual(engine.image_offset_db(0, -3), -engine.TRADE_MAX_DB)

    def test_toe_in_makes_the_far_speaker_louder(self):
        # The left bay is near the left speaker, so the right one is the far one.
        rows = engine.optimize_toe_in(HORN)['candidates']
        self.assertGreater(rows[35]['zones'][1]['level_difference_db'], rows[0]['zones'][1]['level_difference_db'] + 5)

    def test_axes_cross(self):
        toe_in = engine.optimize_toe_in(BOOKSHELF)
        self.assertIsNone(toe_in['parallel']['axes_cross_at_m'])
        self.assertTrue(toe_in['axes_cross_in_front_of_center'])

    def test_uneven_coverage_warns_and_fails(self):
        near = [0, 1]
        self.assertIn('UNEVEN_COVERAGE', self.codes(BOOKSHELF, zones={'near': near, 'far': [0, 4]}))
        report = engine.analyze_dispersion(BOOKSHELF, zones={'near': near, 'far': [0, 20]})
        self.assertEqual((report['status'], report['ok']), ('FAIL', False))

    def test_limit_of_the_search_is_reported(self):
        self.assertIn('TOE_IN_AT_LIMIT', self.codes(HORN, zones={'near': [0, 2.4], 'left': [-2, 1], 'right': [2, 1]}))

    def test_invalid_zones(self):
        for zones in ({}, [], {'': [0, 1]}, {'a': [0]}, {'a': [0, 0]}, {'a': [math.nan, 1]}, {'a': [0, True]},
                      {'a\n': [0, 1]}, {str(index): [0, 1] for index in range(17)}):
            with self.subTest(zones=str(zones)[:30]):
                self.refused('zones', engine.optimize_toe_in, BOOKSHELF, zones=zones)


class SafetyTests(Case):
    def test_boosts_are_refused(self):
        for name in ('treble_shelf_gain_db', 'presence_dip_db'):
            for value in (0.001, 4, 12):
                with self.subTest(name=name, value=value):
                    self.refused(name, engine.analyze_dispersion, BOOKSHELF, code='unsafe', **{name: value})

    def test_edges(self):
        for name, good, bad in (('limiter_dbfs', (-12, -0.1), (-12.001, -0.099, 0, 3)),
                                ('treble_shelf_q', (0.1, 0.5, 0.7071), (0.70711, 1, 0)),
                                ('mains_delay_ms', (0, 20), (-0.001, 20.001)),
                                ('tweeter_delay_ms', (0, 20), (-0.001, 20.001)),
                                ('tweeter_hpf_hz', (800, 1400), (799.9, 100)),
                                ('treble_shelf_gain_db', (0, -12), (-12.1, 0.1))):
            for value in good:
                with self.subTest(name=name, good=value):
                    engine.build_camilladsp_config(HORN, **{name: value})
            for value in bad:
                with self.subTest(name=name, bad=value):
                    self.refused(name, engine.build_camilladsp_config, HORN, code='unsafe', **{name: value})

    def test_what_is_not_a_number(self):
        names = [name for name in engine.DEFAULTS if name in engine.LIMITS or name in engine.SAFETY_LIMITS]
        for name in names:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    preset = HORN if name in ('nominal_coverage_deg', 'horn_mouth_width_m') else BOOKSHELF
                    self.refused(name, engine.analyze_dispersion, preset, **{name: value})

    def test_out_of_range(self):
        for name, value in (('woofer_diameter_m', 5), ('crossover_hz', 50), ('spacing_m', 0), ('band_low_hz', 9000)):
            self.refused(name, engine.analyze_dispersion, BOOKSHELF, **{name: value})

    def test_missing_limiter(self):
        self.refused('limiter_dbfs', engine.analyze_dispersion, BOOKSHELF, code='unsafe', limiter_dbfs=None)

    def test_missing_tweeter_highpass(self):
        self.refused('tweeter_hpf_hz', engine.analyze_dispersion, BOOKSHELF, code='unsafe', layout='biamp')

    def test_required_unknown_and_conflicting_fields(self):
        self.refused('woofer_diameter_m', engine.analyze_dispersion, code='missing_field', crossover_hz=2000)
        self.refused('bogus', engine.analyze_dispersion, BOOKSHELF, code='unknown_field', bogus=1)
        self.refused('nominal_coverage_deg', engine.analyze_dispersion, BOOKSHELF, code='conflict',
                     nominal_coverage_deg=90)

    def test_other_tweeter_for_a_preset(self):
        report = engine.analyze_dispersion(BOOKSHELF, tweeter_type='horn', nominal_coverage_deg=90,
                                           horn_mouth_width_m=0.2)
        self.assertIsNone(report['inputs']['tweeter_diameter_m'])

    def test_cut_only_check(self):
        shelf = {'type': 'Highshelf', 'freq_hz': 8000, 'q': 0.7, 'gain_db': -1.0}
        self.assertEqual(engine.assert_cut_only([shelf]), [shelf])
        self.refused('treble_shelf_gain_db', engine.assert_cut_only, [{**shelf, 'gain_db': 1}])
        self.refused('treble_shelf_q', engine.assert_cut_only, [{**shelf, 'q': 0.8}])

    def test_flare_gets_a_dip_and_no_boost(self):
        filters = engine.analyze_dispersion(FLARE)['compensation']['filters']
        self.assertEqual([item['type'] for item in filters], ['Peaking', 'Highshelf'])
        self.assertTrue(all(-12 <= item['gain_db'] < 0 for item in filters))

    def test_cuts_can_be_switched_off(self):
        report = engine.analyze_dispersion(FLARE, presence_dip_db=0, treble_shelf_gain_db=0)
        self.assertEqual(report['compensation']['filters'], [])


class ConfigTests(Case):
    def test_linter_finds_nothing(self):
        for name in SAFE:
            for rate in engine.SAMPLE_RATES_HZ:
                with self.subTest(name=name, rate=rate):
                    config = engine.build_camilladsp_config(name, sample_rate_hz=rate)
                    options = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if name == HORN else {}
                    lint = lint_dsp_config(config, **options)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_no_output_is_ever_boosted(self):
        for name in SAFE:
            for row in analyze_chain_response(engine.build_camilladsp_config(name))['channels']:
                self.assertLessEqual(row['peak_gain_db'], 0.01)

    def test_every_output_ends_in_the_limiter(self):
        for name in SAFE:
            config = engine.build_camilladsp_config(name)
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertTrue(all(step['names'][-1] == 'output_limiter' for step in steps))
            self.assertEqual(sorted(sum((step['channels'] for step in steps), [])),
                             list(range(config['devices']['playback']['channels'])))

    def test_biamp_cuts_only_the_tweeters(self):
        pipeline = engine.build_camilladsp_config(HORN)['pipeline']
        self.assertNotIn('treble_shelf', pipeline[1]['names'])
        self.assertEqual(pipeline[2]['names'][:2], ['tweeter_highpass', 'treble_shelf'])

    def test_changed_configuration_is_refused(self):
        def change(path, value):
            config = copy.deepcopy(engine.build_camilladsp_config(HORN))
            item = config
            for key in path[:-1]:
                item = item[key]
            item[path[-1]] = value
            return config

        for path, value in ((('filters', 'treble_shelf', 'parameters', 'gain'), 3.0),
                            (('filters', 'treble_shelf', 'parameters', 'gain'), math.nan),
                            (('filters', 'treble_shelf', 'parameters', 'q'), 1.0),
                            (('filters', 'output_limiter', 'parameters', 'clip_limit'), 0.0),
                            (('filters', 'tweeter_highpass', 'parameters', 'freq'), 600.0),
                            (('filters', 'tweeter_delay', 'parameters', 'delay'), 21.0),
                            (('filters', 'tweeter_delay', 'parameters', 'unit'), 'samples'),
                            (('mixers', 'outputs', 'mapping', 0, 'sources', 0, 'gain'), 6.0),
                            (('pipeline', 1, 'names'), ['woofer_lowpass']),
                            (('pipeline', 2, 'names'), ['output_limiter'])):
            with self.subTest(path=path, value=value):
                self.refused('', engine.render_yaml, change(path, value), code='unsafe')

    def test_not_a_configuration(self):
        for value in (None, {}, [], {'filters': {}}):
            self.refused('config:', engine.render_yaml, value)

    def test_yaml(self):
        text = engine.render_yaml(engine.build_camilladsp_config(HORN))
        for part in ('hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER', '      clip_limit: -3.0\n',
                     '      type: LinkwitzRileyHighpass\n      freq: 1400.0\n', '    channels: [2, 3]\n'):
            self.assertIn(part, text)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(set(engine.PRESETS), {
            'two_car_bookshelf_6p5_dome', 'wide_shop_pa_horn_constant_directivity',
            'mismatched_8in_woofer_high_xo_flare', 'workbench_nearfield_time_intensity_toein', *UNSAFE})

    def test_safe_presets(self):
        for name in SAFE:
            for command in ('analyze', 'toe-in', 'dsp-config'):
                with self.subTest(name=name, command=command):
                    status, out, err = self.run_main(command, '--preset', name)
                    self.assertEqual((status, err), (0, ''))
                    self.assertTrue(out)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for command in ('analyze', 'toe-in', 'dsp-config'):
                with self.subTest(name=name, command=command):
                    status, out, err = self.run_main(command, '--preset', name)
                    self.assertEqual((status, out), (2, ''))
                    self.assertIn('is refused', err)

    def test_list_is_a_copy(self):
        engine.list_presets()[BENCH]['zones'].clear()
        self.assertEqual(len(engine.PRESETS[BENCH]['zones']), 3)


class CommandLineTests(Case):
    def test_analyze_json(self):
        status, out, _ = self.run_main('analyze', '--preset', FLARE, '--json')
        report = json.loads(out)
        self.assertEqual((status, report['status'], report['ok'], report['applied']), (0, 'WARN', True, False))
        self.assertEqual(report, json.loads(json.dumps(engine.analyze_dispersion(FLARE))))

    def test_toe_in_json_and_alias(self):
        first, second = (self.run_main(name, '--preset', BENCH, '--json') for name in ('toe-in', 'optimize'))
        self.assertEqual(first, second)
        self.assertEqual(len(json.loads(first[1])['toe_in']['candidates']), 46)

    def test_config_json(self):
        status, out, _ = self.run_main('dsp-config', '--preset', HORN, '--json')
        data = json.loads(out)
        self.assertEqual(status, 0)
        self.assertEqual(data['yaml'], engine.render_yaml(data['config']))

    def test_presets_and_thresholds_json(self):
        self.assertEqual(set(json.loads(self.run_main('presets', '--json')[1])), set(engine.PRESETS))
        limits = json.loads(self.run_main('thresholds', '--json')[1])
        self.assertEqual(limits['safety']['treble_shelf_q']['max'], 0.7071)
        self.assertEqual(limits['safety']['tweeter_hpf_hz']['min'], 800)

    def test_refusal_json(self):
        status, out, err = self.run_main('dsp-config', '--preset', 'unsafe_boost_treble', '--json')
        data = json.loads(out)
        self.assertEqual((status, data['ok'], data['code']), (2, False, 'unsafe'))
        self.assertTrue(err.startswith('error: treble_shelf_gain_db'))

    def test_usage_errors(self):
        for args in ((), ('bogus',), ('analyze',), ('analyze', '--preset', 'bogus'), ('analyze', '--bogus'),
                     ('presets', '--preset', 'bogus'), ('analyze', '--input', '/nonexistent/file')):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(*args)[0], 2)

    def test_input_file(self):
        fields = {'preset': BOOKSHELF, 'spacing_m': 3.0, 'zones': {'bench': [0, 3], 'door': [1.5, 4]}}
        status, out, _ = self.run_input(fields, 'analyze', '--json')
        self.assertEqual((status, json.loads(out)['inputs']['spacing_m']), (0, 3))

    def test_failing_coverage_is_status_1(self):
        self.assertEqual(self.run_input({'preset': BOOKSHELF, 'zones': {'a': [0, 1], 'b': [0, 20]}})[0], 1)

    def test_bad_input_files(self):
        for content in ('', '[]', '{"spacing_m": NaN}', '{"spacing_m": 1, "spacing_m": 2}', '[' * 60000,
                        '{"spacing_m": 1e999}', {'preset': BOOKSHELF, 'limiter_dbfs': None},
                        {'preset': BOOKSHELF, 'self': 1}, {'preset': ['a']}, ' ' * 70000):
            with self.subTest(content=str(content)[:30]):
                status, out, err = self.run_input(content)
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(err.count('\n'), 1)

    def test_as_a_program(self):
        for name, expected in ((BENCH, 0), (UNSAFE[0], 2), (UNSAFE[1], 2)):
            done = subprocess.run([sys.executable, '-m', MODULE, 'analyze', '--preset', name], cwd=ROOT,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, expected, done.stderr)

    def test_help(self):
        status, out, _ = self.run_main('--help')
        self.assertEqual(status, 0)
        self.assertIn('toe-in', out)


class DocsTests(Case):
    def test_output_in_the_guide_is_real(self):
        blocks = re.findall(r'```sh\n(python3 -m [^\n]+); echo "exit \$\?"\n```\n\n```text\n(.*?)```',
                            DOCS.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(blocks), 6)
        for command, shown in blocks:
            with self.subTest(command=command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = self.run_main(*words[3:])
                self.assertEqual(shown, f'{out}{err}exit {status}\n')


if __name__ == '__main__':
    unittest.main()
