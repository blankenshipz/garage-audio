"""The DIY subwoofer cut-list kit and its guide. Synthetic, standard library only; plays nothing."""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

KIT = ROOT / 'examples' / 'diy-sub-cutlist-kit'
SCRIPT = KIT / 'plan_sub_cutlist.py'
GUIDE = ROOT / 'docs' / 'DIY_SUBWOOFER_BUILD_AND_SAFETY_GUIDE.md'
SAFE = BENCH, TWO_BAY, COMPACT, FLAGSHIP = (
    'under_workbench_12in_sealed_birch', 'two_bay_15in_ported_28hz_birch', 'compact_10in_sealed_mdf_corner',
    'flagship_18in_ported_22hz_shop_sub')
UNSAFE = THIN, SUBSONIC, BOOST = (
    'unsafe_thin_12mm_unbraced_cabinet', 'unsafe_ported_subsonic_below_floor', 'unsafe_positive_sub_eq_boost')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = load('plan_sub_cutlist', SCRIPT)
reader = load('cutlist_yaml_reader', ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py')
BUILDS = kit.load_builds()


def changed(name, **fields):
    return {**copy.deepcopy(BUILDS[name]), **fields}


def pieces(build):
    return {item['piece']: (item['quantity'], *item['size_mm']) for item in kit.cut_list(build)['pieces']}


def run(*arguments):
    """(exit status, stdout, stderr) of the command, in this process."""
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        status = kit.main(list(arguments))
    return status, output.getvalue(), errors.getvalue()


class Data(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(BUILDS), SAFE + UNSAFE)

    def test_outer_sizes(self):
        sizes = [tuple(BUILDS[name][f'outer_{axis}_mm'] for axis in 'whd') for name in SAFE]
        self.assertEqual(sizes, [(450, 450, 420), (520, 620, 540), (360, 360, 360), (600, 720, 620)])

    def test_materials(self):
        found = [(BUILDS[name]['material'], BUILDS[name]['wall_thickness_mm']) for name in SAFE]
        self.assertEqual(found, [('baltic_birch', 18), ('baltic_birch', 18), ('mdf', 19), ('baltic_birch', 18)])

    def test_driver_sizes_and_braces(self):
        self.assertEqual([(BUILDS[name]['driver_size_in'], BUILDS[name]['brace_count']) for name in SAFE],
                         [(12, 1), (15, 2), (10, 0), (18, 3)])

    def test_tunings(self):
        self.assertEqual([(BUILDS[name]['fb_hz'], BUILDS[name]['subsonic_hpf_hz']) for name in (TWO_BAY, FLAGSHIP)],
                         [(28, 21), (22, 18)])

    def test_only_the_flagship_has_a_double_baffle(self):
        self.assertEqual([name for name in BUILDS if BUILDS[name]['double_baffle']], [FLAGSHIP])

    def test_brace_displacement_is_the_brace_wood(self):
        for name, build in BUILDS.items():
            with self.subTest(name):
                self.assertAlmostEqual(kit.brace_wood_l(build), build['brace_displacement_l'], delta=0.01)

    def test_missing_file(self):
        with self.assertRaises(kit.Refusal):
            kit.load_builds(KIT / 'missing.json')

    def test_bad_files(self):
        for text in ('{', '[]', '{}', '{"a": 1}', '{"a": {}, "a": {}}'):
            with self.subTest(text), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'builds.json'
                path.write_text(text, encoding='utf-8')
                with self.assertRaises(kit.Refusal):
                    kit.load_builds(path)


class CutList(unittest.TestCase):
    def test_bench(self):
        self.assertEqual(pieces(BUILDS[BENCH]), {
            'front_baffle': (1, 450, 450), 'back': (1, 450, 450), 'top_bottom': (2, 450, 384),
            'left_right': (2, 414, 384), 'window_brace': (1, 414, 384)})

    def test_two_bay(self):
        self.assertEqual(pieces(BUILDS[TWO_BAY]), {
            'front_baffle': (1, 520, 620), 'back': (1, 520, 620), 'top_bottom': (2, 520, 504),
            'left_right': (2, 584, 504), 'window_brace': (2, 484, 504)})

    def test_compact_has_no_brace(self):
        self.assertEqual(pieces(BUILDS[COMPACT]), {
            'front_baffle': (1, 360, 360), 'back': (1, 360, 360), 'top_bottom': (2, 360, 322),
            'left_right': (2, 322, 322)})
        self.assertIsNone(kit.cut_list(BUILDS[COMPACT])['brace_window_mm'])

    def test_flagship_double_baffle(self):
        self.assertEqual(pieces(BUILDS[FLAGSHIP]), {
            'front_baffle': (2, 600, 720), 'back': (1, 600, 720), 'top_bottom': (2, 600, 566),
            'left_right': (2, 684, 566), 'window_brace': (3, 564, 566)})

    def test_double_baffle_costs_one_thickness_of_depth(self):
        single, double = (kit.inner_size(changed(TWO_BAY, double_baffle=value)) for value in (False, True))
        self.assertEqual(single[:2], double[:2])
        self.assertEqual(single[2] - double[2], 18)

    def test_six_panels(self):
        for name in SAFE:
            with self.subTest(name):
                count = sum(value[0] for key, value in pieces(BUILDS[name]).items() if key != 'window_brace')
                self.assertEqual(count, 7 if name == FLAGSHIP else 6)

    def test_panels_enclose_the_outer_size(self):
        for name in SAFE:
            build, found = BUILDS[name], pieces(BUILDS[name])
            wall, layers = build['wall_thickness_mm'], 3 if build['double_baffle'] else 2
            with self.subTest(name):
                self.assertEqual(found['left_right'][1] + 2 * wall, build['outer_h_mm'])
                self.assertEqual(found['left_right'][2] + layers * wall, build['outer_d_mm'])

    def test_inches(self):
        for item in kit.cut_list(BUILDS[BENCH])['pieces']:
            for metric, inches in zip(item['size_mm'], item['size_in']):
                self.assertAlmostEqual(inches, metric / 25.4, delta=0.005)

    def test_brace_window(self):
        self.assertEqual(kit.cut_list(BUILDS[BENCH])['brace_window_mm'], [207, 192])

    def test_area(self):
        self.assertAlmostEqual(kit.cut_list(BUILDS[COMPACT])['area_m2'], 0.698408)

    def test_waste(self):
        cut = kit.cut_list(BUILDS[BENCH])
        self.assertAlmostEqual(cut['area_with_waste_m2'], cut['area_m2'] * 1.15)

    def test_sheets(self):
        self.assertEqual([kit.cut_list(BUILDS[name])['sheets'] for name in SAFE], [1, 1, 1, 2])

    def test_sheets_round_up(self):
        cut = kit.cut_list(changed(FLAGSHIP, outer_h_mm=1500))
        self.assertGreaterEqual(cut['sheets'] * 1.22 * 2.44, cut['area_with_waste_m2'])
        self.assertLess((cut['sheets'] - 1) * 1.22 * 2.44, cut['area_with_waste_m2'])


class Volume(unittest.TestCase):
    def test_gross(self):
        self.assertAlmostEqual(kit.net_volume(BUILDS[BENCH])['gross_l'], 414 * 414 * 384 / 1e6)

    def test_gross_with_double_baffle(self):
        self.assertAlmostEqual(kit.net_volume(BUILDS[FLAGSHIP])['gross_l'], 564 * 684 * 566 / 1e6)

    def test_net_subtracts_all_three(self):
        volume = kit.net_volume(BUILDS[TWO_BAY])
        self.assertAlmostEqual(volume['gross_l'] - volume['net_l'], 6.0 + 6.59 + 9.3)

    def test_targets(self):
        for name, litres in ((BENCH, 55), (TWO_BAY, 120), (COMPACT, 31)):
            with self.subTest(name):
                self.assertAlmostEqual(kit.net_volume(BUILDS[name])['net_l'], litres, delta=3)

    def test_flagship(self):
        self.assertAlmostEqual(kit.net_volume(BUILDS[FLAGSHIP])['net_l'], 158.9, delta=0.1)

    def test_full_box_is_refused(self):
        self.assertIn('net volume', ' '.join(kit.check_safety(changed(COMPACT, driver_displacement_l=50))))

    def test_exactly_zero_is_refused(self):
        build = changed(COMPACT, brace_displacement_l=0, driver_displacement_l=322 ** 3 / 1e6)
        self.assertEqual(len(kit.check_safety(build)), 1)


class Weight(unittest.TestCase):
    def test_compact_by_hand(self):
        self.assertAlmostEqual(kit.weight(BUILDS[COMPACT])['total_kg'], 0.698408 * 0.019 * 750 + 5.5)

    def test_brace_wood(self):
        self.assertAlmostEqual(kit.brace_wood_l(BUILDS[BENCH]), 414 * 384 * 18 * 0.75 / 1e6)

    def test_braces_add_weight(self):
        more = kit.weight(changed(BENCH, brace_count=2))['total_kg'] - kit.weight(BUILDS[BENCH])['total_kg']
        self.assertAlmostEqual(more, kit.brace_wood_l(BUILDS[BENCH]) * 0.68)

    def test_mdf_is_heavier(self):
        birch, mdf = (kit.weight(changed(BENCH, material=name))['cabinet_kg'] for name in ('baltic_birch', 'mdf'))
        self.assertAlmostEqual(mdf / birch, 750 / 680)

    def test_pounds(self):
        mass = kit.weight(BUILDS[BENCH])
        self.assertAlmostEqual(mass['total_lb'], mass['total_kg'] * 2.20462)

    def test_lift_flags(self):
        self.assertEqual([kit.weight(BUILDS[name])['two_person_lift'] for name in SAFE], [False, True, False, True])

    def test_lift_limit_is_exclusive(self):
        cabinet = kit.weight(BUILDS[BENCH])['cabinet_kg']
        self.assertFalse(kit.weight(changed(BENCH, driver_mass_kg=29.99 - cabinet))['two_person_lift'])
        self.assertTrue(kit.weight(changed(BENCH, driver_mass_kg=30.01 - cabinet))['two_person_lift'])


class Resonance(unittest.TestCase):
    def test_formula_by_hand(self):
        stiffness = 4e9 * 0.019 ** 3 / (12 * 0.91)
        expected = 35.99 / (2 * math.pi) * math.sqrt(stiffness / (750 * 0.019)) / 0.36 ** 2
        self.assertAlmostEqual(kit.plate_frequency('mdf', 19, 360), expected)

    def test_proportional_to_thickness(self):
        self.assertAlmostEqual(kit.plate_frequency('mdf', 36, 400), 2 * kit.plate_frequency('mdf', 18, 400))

    def test_inverse_square_of_span(self):
        self.assertAlmostEqual(kit.plate_frequency('mdf', 18, 200), 4 * kit.plate_frequency('mdf', 18, 400))

    def test_birch_is_stiffer(self):
        self.assertGreater(kit.plate_frequency('baltic_birch', 18, 400), kit.plate_frequency('mdf', 18, 400))

    def test_braces_divide_the_span(self):
        self.assertEqual([round(kit.panel_resonance(BUILDS[name])['span_mm']) for name in SAFE], [225, 207, 360, 180])

    def test_braces_do_not_support_top_and_bottom(self):
        found = [kit.panel_resonance(changed(TWO_BAY, brace_count=count)) for count in (0, 4)]
        self.assertEqual(found[0]['f_top_bottom_hz'], found[1]['f_top_bottom_hz'])
        self.assertGreater(found[1]['f_panel_hz'], found[0]['f_panel_hz'])

    def test_safe_builds_need_no_more_braces(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertFalse(kit.panel_resonance(BUILDS[name])['add_bracing'])

    def test_large_unbraced_panel_is_flagged(self):
        build = changed(TWO_BAY, outer_h_mm=1000, brace_count=0, brace_displacement_l=0)
        found = kit.panel_resonance(build)
        self.assertLess(found['f_panel_hz'], 250)
        self.assertTrue(found['add_bracing'])

    def test_large_top_is_flagged_despite_braces(self):
        found = kit.panel_resonance(changed(TWO_BAY, outer_w_mm=900))
        self.assertGreater(found['f_panel_hz'], 250)
        self.assertTrue(found['add_bracing'])

    def test_flag_is_not_a_refusal(self):
        plan = kit.evaluate('big', changed(TWO_BAY, outer_w_mm=900))
        self.assertIn('ADD_INTERNAL_BRACING', plan['flags'])


class Safety(unittest.TestCase):
    def refused(self, build, text):
        reasons = kit.check_safety(build)
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn(text, reasons[0])
        with self.assertRaises(kit.Refusal):
            kit.build_config(build)

    def test_safe_builds(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertEqual(kit.check_safety(BUILDS[name]), [])

    def test_thin_wall(self):
        self.refused(BUILDS[THIN], 'wall thickness')

    def test_low_subsonic(self):
        self.refused(BUILDS[SUBSONIC], 'cone unloading')

    def test_boost(self):
        self.refused(BUILDS[BOOST], 'boost')

    def test_wall_limit(self):
        self.assertEqual(kit.check_safety(changed(BENCH, wall_thickness_mm=15)), [])
        self.refused(changed(BENCH, wall_thickness_mm=14.9), 'wall thickness')

    def test_subsonic_floor(self):
        self.assertEqual([kit.subsonic_floor(value) for value in (20, 22, 24, 28, 40)], [18, 18, 18, 21, 30])

    def test_subsonic_limits(self):
        self.refused(changed(TWO_BAY, subsonic_hpf_hz=20.9), 'below 21.0 Hz')
        self.refused(changed(FLAGSHIP, subsonic_hpf_hz=17.9), 'below 18.0 Hz')

    def test_missing_subsonic(self):
        build = changed(TWO_BAY)
        del build['subsonic_hpf_hz']
        self.refused(build, 'subsonic_hpf_hz: missing')

    def test_smallest_boost(self):
        self.refused(changed(BENCH, trim_db=0.01), 'boost')
        self.assertEqual(kit.check_safety(changed(BENCH, trim_db=0)), [])

    def test_limiter_range(self):
        for value in (-12.0, -0.1):
            self.assertEqual(kit.check_safety(changed(BENCH, limiter_dbfs=value)), [])
        for value in (-12.1, -0.05, 0.0, 3.0):
            with self.subTest(value):
                self.refused(changed(BENCH, limiter_dbfs=value), 'limiter')

    def test_all_reasons_are_given(self):
        self.assertEqual(len(kit.check_safety(changed(SUBSONIC, wall_thickness_mm=12, trim_db=1, limiter_dbfs=0))), 4)

    def test_every_number_refuses_nonsense(self):
        for name in (BENCH, TWO_BAY):
            for key in {**kit.NUMBERS, **(kit.PORTED_NUMBERS if name == TWO_BAY else {})}:
                for value in (math.nan, math.inf, -math.inf, True, False, None, '18', [], 1e9, -1e9):
                    with self.subTest(name=name, key=key, value=value):
                        reasons = kit.check_safety(changed(name, **{key: value}))
                        self.assertTrue(any(key in reason for reason in reasons))

    def test_fractional_brace(self):
        self.refused(changed(BENCH, brace_count=1.5), 'whole number')

    def test_missing_fields(self):
        for key in BUILDS[TWO_BAY]:
            with self.subTest(key):
                build = changed(TWO_BAY)
                del build[key]
                self.assertTrue(kit.check_safety(build))

    def test_unknown_field(self):
        self.refused(changed(BENCH, trim=3), 'unknown field')

    def test_unknown_material_and_enclosure(self):
        self.refused(changed(BENCH, material='cardboard'), 'material')
        self.refused(changed(BENCH, enclosure='bandpass'), 'enclosure')

    def test_double_baffle_must_be_boolean(self):
        self.refused(changed(BENCH, double_baffle=1), 'double_baffle')

    def test_port_in_sealed_box(self):
        self.refused(changed(BENCH, port_displacement_l=1), 'sealed')

    def test_no_room_inside(self):
        self.refused(changed(BENCH, outer_w_mm=100, wall_thickness_mm=50), 'no room')

    def test_not_a_mapping(self):
        self.assertTrue(kit.check_safety([]))


class Starter(unittest.TestCase):
    def test_linter_is_clean(self):
        for name in SAFE:
            build, options = BUILDS[name], {'speaker_mode': '2.1'}
            if build['enclosure'] == 'ported':
                options.update(ported_sub_channels=['sub'], port_tuning_hz=build['fb_hz'])
            report = dsp_linter.lint_dsp_config(kit.build_config(build), **options)
            with self.subTest(name):
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = kit.build_config(BUILDS[name])
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            with self.subTest(name):
                self.assertEqual(sorted(index for step in steps for index in step['channels']), [0, 1, 2])
                for step in steps:
                    self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_limiter_value(self):
        config = kit.build_config(changed(BENCH, limiter_dbfs=-6))
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -6)

    def test_all_gains_are_cuts(self):
        def gains(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == 'gain':
                        yield item
                    yield from gains(item)
            elif isinstance(value, list):
                for item in value:
                    yield from gains(item)
        for name in SAFE:
            found = list(gains(kit.build_config(BUILDS[name])))
            with self.subTest(name):
                self.assertEqual(len(found), 5)
                self.assertLessEqual(max(found), 0)

    def test_ported_subs_have_the_subsonic_filter(self):
        for name in (TWO_BAY, FLAGSHIP):
            config, build = kit.build_config(BUILDS[name]), BUILDS[name]
            with self.subTest(name):
                self.assertEqual(config['pipeline'][-1]['names'][0], 'sub_subsonic')
                parameters = config['filters']['sub_subsonic']['parameters']
                self.assertEqual(parameters['type'], 'ButterworthHighpass')
                self.assertGreaterEqual(parameters['freq'], max(18.0, 0.75 * build['fb_hz']))

    def test_sealed_subs_have_none(self):
        self.assertNotIn('sub_subsonic', kit.build_config(BUILDS[BENCH])['filters'])

    def test_every_filter_is_used(self):
        for name in SAFE:
            config = kit.build_config(BUILDS[name])
            used = {item for step in config['pipeline'] for item in step.get('names', ())}
            self.assertEqual(used, set(config['filters']))

    def test_placeholder_devices(self):
        devices = kit.build_config(BUILDS[BENCH])['devices']
        self.assertEqual({devices[side]['device'] for side in ('capture', 'playback')}, {'hw:AudioInterface,0'})

    def test_channels_match_the_mixer(self):
        config = kit.build_config(BUILDS[BENCH])
        self.assertEqual(config['devices']['playback']['channels'],
                         config['mixers']['stereo_to_2_1']['channels']['out'])

    def test_yaml_round_trip(self):
        for name in SAFE:
            config = kit.build_config(BUILDS[name])
            with self.subTest(name):
                self.assertEqual(reader.parse_yaml(kit.render_yaml(config)), config)

    def test_yaml_quotes_ambiguous_text(self):
        value = {'a': 'true', 'b': 'hw:X,0', 'c': '1', 'd': '', 'e': True, 'f': None}
        self.assertEqual(reader.parse_yaml(kit.render_yaml(value)), value)

    def test_yaml_comments(self):
        self.assertEqual(kit.render_yaml({'a': 1}, ['note']), '# note\na: 1\n')

    def test_preset_validator_accepts_the_starters(self):
        validator = ROOT / 'examples' / 'starter-presets' / 'validate_presets.py'
        with tempfile.TemporaryDirectory() as folder:
            for name in SAFE:
                (Path(folder) / f'{name}.yml').write_text(kit.starter_yaml(name, BUILDS[name]), encoding='utf-8')
            result = subprocess.run([sys.executable, str(validator), folder], capture_output=True, text=True,
                                    timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class Command(unittest.TestCase):
    def refused(self, *arguments):
        status, output, errors = run(*arguments)
        self.assertEqual((status, output), (2, ''))
        self.assertIn('REFUSED', errors)
        return errors

    def test_default_is_all(self):
        self.assertEqual(run(), run('--all'))
        self.assertEqual(run()[0], 0)

    def test_all_names_every_build(self):
        plans, refused = run('--all')[1].split('Refused, as they must be:')
        for name in SAFE:
            self.assertIn(name, plans)
        for name in UNSAFE:
            self.assertNotIn(name, plans)
            self.assertIn(name, refused)

    def test_list(self):
        status, output, _ = run('--list')
        self.assertEqual((status, [line.split(':')[0] for line in output.splitlines()]), (0, list(BUILDS)))

    def test_list_json(self):
        self.assertEqual(json.loads(run('--list', '--json')[1])['names'], list(BUILDS))

    def test_each_safe_sample(self):
        for name in SAFE:
            with self.subTest(name):
                status, output, errors = run('--sample', name)
                self.assertEqual((status, errors), (0, ''))
                self.assertIn('linter PASS', output)

    def test_thin_sample(self):
        self.assertIn('wall thickness', self.refused('--sample', THIN))

    def test_subsonic_sample(self):
        self.assertIn('cone unloading', self.refused('--sample', SUBSONIC))

    def test_boost_sample(self):
        self.assertIn('boost', self.refused('--sample', BOOST))

    def test_unsafe_samples_give_no_yaml_or_json(self):
        for name in UNSAFE:
            for option in ('--json', '--emit-safe-yaml'):
                with self.subTest(name=name, option=option):
                    self.refused('--sample', name, option)

    def test_allow_thin_wall(self):
        self.refused('--allow-thin-wall')

    def test_allow_subsonic_bypass(self):
        self.refused('--allow-subsonic-bypass')

    def test_allow_positive_eq(self):
        self.refused('--allow-positive-eq')

    def test_bypass_limiter(self):
        self.refused('--bypass-limiter')

    def test_unsafe_flags_with_a_safe_sample(self):
        for flag in kit.UNSAFE_FLAGS:
            with self.subTest(flag):
                self.refused('--sample', BENCH, flag)

    def test_unknown_sample(self):
        self.assertIn('unknown sample', self.refused('--sample', 'nope'))
        self.refused('--sample', '')

    def test_wrong_options(self):
        for arguments in (['--nope'], ['--sample'], ['--all', '--list'], ['--sample', BENCH, '--all'], ['--js'], ['x']):
            with self.subTest(arguments):
                self.refused(*arguments)

    def test_yaml_needs_a_sample(self):
        self.refused('--emit-safe-yaml')

    def test_emitted_yaml(self):
        status, output, _ = run('--sample', TWO_BAY, '--emit-safe-yaml')
        self.assertEqual(status, 0)
        self.assertEqual(reader.parse_yaml(output), kit.build_config(BUILDS[TWO_BAY]))

    def test_sample_json(self):
        plan = json.loads(run('--sample', FLAGSHIP, '--json')[1])
        self.assertEqual((plan['name'], plan['flags']), (FLAGSHIP, ['TWO_PERSON_LIFT_RECOMMENDED']))
        self.assertEqual(plan['config'], kit.build_config(BUILDS[FLAGSHIP]))
        self.assertNotIn('yaml', plan)

    def test_sample_json_with_yaml(self):
        plan = json.loads(run('--sample', BENCH, '--json', '--emit-safe-yaml')[1])
        self.assertEqual(reader.parse_yaml(plan['yaml']), plan['config'])

    def test_all_json(self):
        report = json.loads(run('--all', '--json')[1])
        self.assertEqual([plan['name'] for plan in report['builds']], list(SAFE))
        self.assertEqual(tuple(report['refused']), UNSAFE)

    def test_as_a_program(self):
        for arguments, status in (([], 0), (['--sample', THIN], 2), (['--bypass-limiter'], 2), (['--nope'], 2)):
            with self.subTest(arguments):
                result = subprocess.run([sys.executable, str(SCRIPT), *arguments], capture_output=True, text=True,
                                        timeout=60)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertNotIn('Traceback', result.stderr)


class Docs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')
        cls.flat = ' '.join(cls.text.split())

    def test_no_forum_links(self):
        for path in (GUIDE, SCRIPT, KIT / 'sample_builds.json'):
            self.assertNotIn('/' + 'discussions', path.read_text(encoding='utf-8'))

    def test_mcp_counts(self):
        for phrase in ('116 Garage Audio MCP tools', '197 Ops MCP tools, 136 of them read-only', '3 Remote MCP tools'):
            self.assertIn(phrase, self.flat)

    def test_no_other_mcp_counts(self):
        self.assertEqual(re.findall(r'(\d+) (?:\w+ ){0,2}MCP tools', self.flat), ['116', '197', '3'])

    def test_calls_to_action(self):
        for link in ('https://github.com/blankenshipz/garage-audio/issues',
                     'https://github.com/blankenshipz/garage-audio/pulls', '../CONTRIBUTING.md'):
            self.assertIn(f']({link})', self.text)

    def test_mermaid(self):
        chart = re.search(r'```mermaid\n(flowchart .*?)```', self.text, re.S)[1]
        for step in ('Cut-list', 'glue-up', 'Speakon', 'CamillaDSP', 'UMIK-1'):
            self.assertIn(step, chart)

    def test_protective_equipment(self):
        for word in ('PPE', 'Respirator', 'Eye protection', 'Dust collection', 'rubber isolation feet'):
            self.assertIn(word, self.text)

    def test_play_cap(self):
        self.assertIn('<= 240 min', self.text)

    def test_no_host_values(self):
        for path in (GUIDE, SCRIPT, KIT / 'sample_builds.json'):
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(re.search(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/home/|/[U]sers/|\.ts\.net', text), path.name)

    def test_example_output_is_real(self):
        block = re.search(r'```text\n(.*?)```', self.text, re.S)[1]
        self.assertEqual(block, run('--sample', TWO_BAY)[1])

    def test_refusals_are_real(self):
        for name in UNSAFE:
            with self.subTest(name):
                self.assertIn(f'--sample {name}\n{run("--sample", name)[2]}', self.text)

    def test_table_numbers_are_real(self):
        rows = {row.split('|')[1].strip(' *'): row for row in self.text.splitlines() if row.startswith('| **')}
        for name in SAFE:
            plan = kit.evaluate(name, BUILDS[name])
            column = SAFE.index(name) + 2
            mass, panels = plan['weight'], plan['panel_resonance']
            expected = {'Net volume': f"{plan['volume']['net_l']:.1f} L",
                        'Sheets, 1220 x 2440 mm': str(plan['cut_list']['sheets']),
                        'Weight with driver': f"{mass['total_kg']:.1f} kg ({mass['total_lb']:.1f} lb)",
                        'Panel resonance, braced span': f"{panels['f_panel_hz']:.0f} Hz",
                        'Panel resonance, top and bottom': f"{panels['f_top_bottom_hz']:.0f} Hz",
                        'Lift': '**Two people**' if mass['two_person_lift'] else 'One person'}
            for row, value in expected.items():
                with self.subTest(name=name, row=row):
                    self.assertEqual(rows[row].split('|')[column].strip(), value)

    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == 'TESTS' for target in node.targets))
        self.assertIn('diy_sub_cutlist_kit.py', tests)
        self.assertEqual(len(tests), len(set(tests)))


if __name__ == '__main__':
    unittest.main()
