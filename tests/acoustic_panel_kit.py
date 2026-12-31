"""The acoustic panel kit: RT60 estimator, sample garages and guide. Synthetic, standard library only; plays nothing."""
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

KIT = ROOT / 'examples' / 'acoustic-panel-kit'
SCRIPT = KIT / 'estimate_garage_rt60.py'
GUIDE = ROOT / 'docs' / 'ACOUSTIC_TREATMENT_AND_PANEL_GUIDE.md'
SAFE = BARE, DRYWALL, WOODSHOP, COMPACT = (
    'bare_concrete_two_car_garage', 'drywall_epoxy_workshop_bay', 'treated_woodshop_with_panels',
    'compact_one_car_detailing_bay')
UNSAFE = BOOST, BYPASS = 'unsafe_positive_reverb_eq_boost', 'unsafe_limiter_bypass'
SIZE = ('--length-m', '6', '--width-m', '5', '--height-m', '2.5')


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = load('estimate_garage_rt60', SCRIPT)
yaml_reader = load('acoustic_panel_kit_yaml', ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py')


def run(*arguments):
    """(exit status, output, errors) of the command, in this process."""
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        try:
            status = kit.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, output.getvalue(), errors.getvalue()


def process(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *arguments], cwd=cwd, capture_output=True, text=True,
                          timeout=60)


class KitCase(unittest.TestCase):
    def setUp(self):
        self.rooms = kit.load_samples()

    def report(self, name, **options):
        return kit.analyze(self.rooms[name], **options)

    def refused(self, *arguments, says=''):
        status, output, errors = run(*arguments)
        self.assertEqual((status, output), (2, ''))
        self.assertIn(says, errors)
        return errors


class AbsorptionTable(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(kit.BANDS, (125, 250, 500, 1000, 2000, 4000))

    def test_every_material_has_six_bands(self):
        self.assertEqual({len(row) for row in kit.ABSORPTION.values()}, {6})

    def test_coefficients_are_physical(self):
        self.assertTrue(all(0 < value <= 1 for row in kit.ABSORPTION.values() for value in row))

    def test_required_materials(self):
        self.assertLessEqual({
            'bare_concrete', 'epoxy_floor', 'painted_drywall', 'bare_cmu_block', 'insulated_steel_door',
            'uninsulated_steel_door', 'timber_rafters', 'mineral_wool_panel_2in', 'mineral_wool_panel_4in',
            'corner_superchunk_trap_6in'}, set(kit.ABSORPTION))

    def test_concrete_reflects(self):
        self.assertLessEqual(max(kit.ABSORPTION['bare_concrete']), 0.02)

    def test_thicker_panel_absorbs_more_bass(self):
        thin, thick = (kit.ABSORPTION[name] for name in kit.PANELS)
        self.assertTrue(thick[0] > thin[0] and thick[1] > thin[1])

    def test_trap_is_best_at_125_hz(self):
        self.assertEqual(max(kit.ABSORPTION, key=lambda name: kit.ABSORPTION[name][0]), kit.TRAP)

    def test_treatments_are_not_surfaces(self):
        self.assertFalse({*kit.PANELS, kit.TRAP} & set(kit.SURFACE_MATERIALS))


class Formulas(KitCase):
    def test_sabine(self):
        self.assertAlmostEqual(kit.sabine_rt60(100, 16.1), 1.0)

    def test_eyring(self):
        self.assertAlmostEqual(kit.eyring_rt60(100, 100, 50), 16.1 / (100 * math.log(2)))

    def test_eyring_is_shorter_than_sabine(self):
        for absorption in (1, 20, 90):
            self.assertLess(kit.eyring_rt60(100, 100, absorption), kit.sabine_rt60(100, absorption))

    def test_eyring_meets_sabine_in_a_live_room(self):
        self.assertAlmostEqual(kit.eyring_rt60(100, 100, 0.01) / kit.sabine_rt60(100, 0.01), 1, places=3)

    def test_eyring_with_full_absorption(self):
        self.assertEqual(kit.eyring_rt60(100, 100, 100), 0.0)
        self.assertEqual(kit.eyring_rt60(100, 100, 130), 0.0)

    def test_no_absorption_is_refused(self):
        for value in (0, -1, math.nan):
            with self.assertRaises(kit.InputError):
                kit.sabine_rt60(100, value)
            with self.assertRaises(kit.InputError):
                kit.eyring_rt60(100, 100, value)

    def test_schroeder(self):
        self.assertAlmostEqual(kit.schroeder_hz(1.0, 100), 200.0)

    def test_midband_is_500_and_1000_hz(self):
        self.assertEqual(kit.midband([9, 9, 1, 2, 9, 9]), 1.5)

    def test_geometry(self):
        volume, surface = kit.geometry(self.rooms[BARE])
        self.assertAlmostEqual(volume, 6.1 * 6.1 * 2.7)
        self.assertAlmostEqual(surface, 2 * 6.1 * 6.1 + 4 * 6.1 * 2.7)

    def test_bare_room_recomputed(self):
        area = {'bare_concrete': 37.21, 'timber_rafters': 37.21, 'uninsulated_steel_door': 10.29,
                'bare_cmu_block': 4 * 16.47 - 10.29}
        alpha = {'bare_concrete': (0.015, 0.02), 'timber_rafters': (0.10, 0.07),
                 'uninsulated_steel_door': (0.07, 0.05), 'bare_cmu_block': (0.06, 0.07)}
        report = self.report(BARE)
        for index, band in enumerate(('500', '1000')):
            total = sum(area[name] * alpha[name][index] for name in area)
            self.assertAlmostEqual(report['sabine_rt60_s'][band], 0.161 * 100.467 / total, places=3)
            self.assertAlmostEqual(report['eyring_rt60_s'][band],
                                   0.161 * 100.467 / (-140.3 * math.log(1 - total / 140.3)), places=3)

    def test_schroeder_recomputed(self):
        for name in SAFE:
            report = self.report(name)
            expected = 2000 * math.sqrt(report['sabine_rt60_s']['500'] / report['volume_m3'])
            self.assertAlmostEqual(report['schroeder_hz'], expected, delta=0.5)

    def test_panel_replaces_the_wall_behind_it(self):
        room = self.rooms[COMPACT]
        extra = {'type': 'mineral_wool_panel_4in', 'location': 'left_wall', 'count': 2}
        before, after = kit.equivalent_absorption(room), kit.equivalent_absorption(room, [extra])
        self.assertAlmostEqual(after[2] - before[2], 2 * 0.72 * (1.00 - 0.015))

    def test_trap_area(self):
        self.assertAlmostEqual(kit.treatment_area(kit.TRAP, 2.8), 0.6 * 2.4)
        self.assertAlmostEqual(kit.treatment_area(kit.TRAP, 2.1), 0.6 * 2.1)


class Flutter(KitCase):
    def test_thresholds(self):
        for share, level in ((0.44, 'low'), (0.45, 'mild'), (0.65, 'moderate'), (0.80, 'severe')):
            self.assertEqual(kit.flutter_severity(share, 5), level)

    def test_close_surfaces_count_one_level_lower(self):
        self.assertEqual(kit.flutter_severity(0.9, 2.9), 'moderate')
        self.assertEqual(kit.flutter_severity(0.1, 2.9), 'low')

    def test_bare_rooms_are_severe(self):
        for name in (BARE, DRYWALL, COMPACT):
            self.assertEqual(self.report(name)['flutter_echo']['severity'], 'severe')

    def test_treated_room_is_better(self):
        self.assertIn(self.report(WOODSHOP)['flutter_echo']['severity'], ('low', 'mild', 'moderate'))

    def test_three_pairs_with_repeat_time(self):
        pairs = self.report(BARE)['flutter_echo']['pairs']
        self.assertEqual(len(pairs), 3)
        self.assertAlmostEqual(pairs[0]['repeat_ms'], 2 * 6.1 / 343 * 1000, places=1)

    def test_panels_lower_the_reflected_share(self):
        room = self.rooms[COMPACT]
        before = kit.flutter_echo(room)['pairs'][1]['reflected_share']
        room['treatments'] = [{'type': 'mineral_wool_panel_4in', 'location': 'left_wall', 'count': 5}]
        self.assertLess(kit.flutter_echo(room)['pairs'][1]['reflected_share'], before)


class Samples(KitCase):
    def test_names(self):
        self.assertEqual(tuple(self.rooms), SAFE + UNSAFE)

    def test_expected_labels(self):
        self.assertEqual([room['expected'] for room in self.rooms.values()], ['safe'] * 4 + ['refuse'] * 2)

    def test_dimensions(self):
        self.assertEqual([tuple(self.rooms[name]['dimensions_m'].values()) for name in SAFE],
                         [(6.1, 6.1, 2.7), (7.3, 5.5, 3.0), (6.5, 5.0, 2.8), (5.5, 3.4, 2.5)])

    def test_areas_match_the_geometry(self):
        for room in self.rooms.values():
            total = sum(item['area_m2'] for item in room['surfaces'])
            self.assertAlmostEqual(total, kit.geometry(room)[1], delta=0.1)

    def test_bare_concrete_midband(self):
        report = self.report(BARE)
        for key in ('midband_sabine_s', 'midband_eyring_s'):
            self.assertTrue(1.5 <= report[key] <= 2.2, report[key])

    def test_woodshop_midband(self):
        report = self.report(WOODSHOP)
        for key in ('midband_sabine_s', 'midband_eyring_s'):
            self.assertTrue(0.35 <= report[key] <= 0.55, report[key])

    def test_woodshop_treatments(self):
        counts = {}
        for item in self.rooms[WOODSHOP]['treatments']:
            counts[item['type']] = counts.get(item['type'], 0) + item['count']
        self.assertEqual(counts, {'mineral_wool_panel_4in': 6, 'corner_superchunk_trap_6in': 4})

    def test_compact_bay_has_the_highest_schroeder_frequency(self):
        values = {name: self.report(name)['schroeder_hz'] for name in SAFE}
        self.assertEqual(max(values, key=values.get), COMPACT)
        self.assertGreater(values[COMPACT], 400)

    def test_compact_bay_has_the_earliest_side_reflection(self):
        values = {name: self.report(name)['first_reflections']['side_wall_delay_ms'] for name in SAFE}
        self.assertEqual(min(values, key=values.get), COMPACT)

    def test_mirror_point_is_between_speaker_and_listener(self):
        for name in SAFE:
            along = 0.38 * self.rooms[name]['dimensions_m']['length']
            point = self.report(name)['first_reflections']['side_wall_from_front_m']
            self.assertAlmostEqual(point, 0.6 + along / 3, places=2)

    def test_safe_samples_lint_clean(self):
        for name in SAFE:
            lint = dsp_linter.lint_dsp_config(self.report(name)['camilladsp_config'])
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)


class Validation(KitCase):
    def bad(self, change, says):
        room = copy.deepcopy(self.rooms[BARE])
        change(room)
        with self.assertRaisesRegex(kit.InputError, says):
            kit.check_room(room)

    def test_wrong_area(self):
        self.bad(lambda room: room['surfaces'][0].update(area_m2=20.0), 'floor')

    def test_missing_wall(self):
        self.bad(lambda room: room['surfaces'].pop(), 'right_wall')

    def test_unknown_material(self):
        self.bad(lambda room: room['surfaces'][0].update(material='foam'), 'unknown material')

    def test_unknown_location(self):
        self.bad(lambda room: room['surfaces'][0].update(location='roof'), 'unknown location')

    def test_unknown_key(self):
        self.bad(lambda room: room.update(note='x'), 'room must be')

    def test_name_cannot_break_out_of_the_yaml_comment(self):
        self.bad(lambda room: room.update(name='x\nfilters'), 'room name')

    def test_bool_is_not_a_number(self):
        self.bad(lambda room: room['dimensions_m'].update(length=True), 'length')

    def test_too_many_traps(self):
        self.bad(lambda room: room['treatments'].append({'type': kit.TRAP, 'location': 'corners', 'count': 5}),
                 'at most 4')

    def test_treatment_count(self):
        for count in (0, -1, 1.5, True):
            self.bad(lambda room: room.update(treatments=[
                {'type': 'mineral_wool_panel_4in', 'location': 'left_wall', 'count': count}]), 'count')

    def test_panels_larger_than_the_wall(self):
        self.bad(lambda room: room['treatments'].append(
            {'type': 'mineral_wool_panel_4in', 'location': 'left_wall', 'count': 30}), 'larger')

    def test_panels_on_the_floor(self):
        self.bad(lambda room: room['treatments'].append(
            {'type': 'mineral_wool_panel_4in', 'location': 'floor', 'count': 1}), 'wall or the ceiling')

    def test_nan_in_the_file(self):
        with mock.patch.object(Path, 'read_text', return_value='{"schema_version": NaN}'):
            with self.assertRaises(kit.InputError):
                kit.load_samples()


class Sizing(KitCase):
    def test_reaches_the_target(self):
        for name in (BARE, DRYWALL, COMPACT):
            size = self.report(name)['treatment']
            self.assertTrue(size['reachable'])
            self.assertTrue(size['window_s'][0] <= size['midband_after_s'] <= size['target_rt60_s'], size)

    def test_one_panel_less_misses_it(self):
        room, size = self.rooms[BARE], self.report(BARE)['treatment']
        extra = [{'type': kit.TRAP, 'location': 'corners', 'count': 4},
                 {'type': 'mineral_wool_panel_4in', 'location': 'corners', 'count': size['add_panels_4in'] - 1}]
        self.assertGreater(kit.midband_sabine(room, extra), 0.45)

    def test_hand_estimate(self):
        size = self.report(BARE)['treatment']
        needed = 0.161 * 100.467 / 0.45 - 8.05                      # m2 on top of the bare room
        self.assertAlmostEqual(size['add_panels_4in'], (needed - 4 * 1.44 * 0.91) / (0.72 * 0.93), delta=1.5)

    def test_treated_room_needs_nothing(self):
        size = self.report(WOODSHOP)['treatment']
        self.assertEqual((size['add_panels_4in'], size['add_corner_traps']), (0, 0))

    def test_default_target(self):
        self.assertEqual(self.report(BARE)['treatment']['target_rt60_s'], 0.45)

    def test_stricter_target_needs_more(self):
        loose, strict = (self.report(BARE, target=target)['treatment']['add_panels_4in'] for target in (0.8, 0.5))
        self.assertLess(loose, strict)

    def test_existing_traps_are_counted(self):
        size = self.report(WOODSHOP, target=0.3)['treatment']
        self.assertEqual(size['add_corner_traps'], 0)
        self.assertGreater(size['add_panels_4in'], 0)

    def test_unreachable_target_is_reported(self):
        size = self.report(DRYWALL, target=0.2)['treatment']
        self.assertFalse(size['reachable'])
        self.assertLessEqual(size['wall_share_panels'], 0.7)
        self.assertIn('NOT REACHED', run('--sample', DRYWALL, '--target-rt60-s', '0.2')[1])

    def test_notes(self):
        report = self.report(BARE)
        self.assertIn('mirror', ' '.join(report['placement_notes']))
        for word in ('non-combustible', 'foam', 'grinders', 'NFPA 701'):
            self.assertIn(word, ' '.join(report['fire_safety_notes']))


class Dsp(KitCase):
    def test_suggested_shelf_never_boosts(self):
        values = [kit.suggested_shelf_db(step / 100) for step in range(1000)]
        self.assertTrue(all(-4 <= value <= 0 for value in values))
        self.assertEqual(values, sorted(values, reverse=True))

    def test_bright_rooms_get_a_cut(self):
        self.assertLess(self.report(BARE)['dsp']['gain_db'], 0)
        self.assertEqual(self.report(WOODSHOP)['dsp']['gain_db'], 0)

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = self.report(name)['camilladsp_config']
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_yaml_is_the_checked_configuration(self):
        for name in SAFE:
            config = self.report(name)['camilladsp_config']
            parsed, _ = yaml_reader.parse_config(kit.render_yaml(name, config), '.yml')
            self.assertEqual(parsed, config)

    def test_emitted_yaml_bounds(self):
        for name in SAFE:
            status, text, _ = run('--sample', name, '--emit-safe-yaml')
            self.assertEqual(status, 0)
            config, _ = yaml_reader.parse_config(text, '.yml')
            shelf = config['filters']['garage_brightness_shelf']['parameters']
            self.assertEqual(shelf['type'], 'Highshelf')
            self.assertLessEqual(shelf['gain'], 0.0)
            self.assertLessEqual(shelf['q'], 0.7071)
            self.assertTrue(-12.0 <= config['filters']['output_limiter']['parameters']['clip_limit'] <= -0.1)
            lint = dsp_linter.lint_dsp_config(config)
            self.assertEqual(lint['violations'] + lint['warnings'], [])

    def test_all_yaml_has_a_document_per_room(self):
        status, text, _ = run('--all', '--emit-safe-yaml')
        self.assertEqual((status, text.count('\n---\n')), (0, 4))

    def test_placeholder_devices_only(self):
        self.assertEqual(set(re.findall(r'device: (.*)', run('--all', '--emit-safe-yaml')[1])),
                         {'"hw:AudioInterface,0"'})

    def test_positive_gain_is_refused(self):
        for gain in (0.01, 4.0, math.inf):
            with self.assertRaises(kit.SafetyRefusal):
                kit.check_dsp({'highshelf': {'gain_db': gain}})

    def test_shelf_q_is_refused(self):
        for q in (0.71, 0, -1, math.nan, '0.7'):
            with self.assertRaises(kit.SafetyRefusal):
                kit.check_dsp({'highshelf': {'q': q}})

    def test_limiter_range(self):
        for value in (-12.0, -0.1):
            self.assertEqual(kit.check_dsp({'limiter_dbfs': value})['limiter_dbfs'], value)
        for value in (-12.01, -0.09, 0, 6, math.nan, None, True):
            with self.assertRaises(kit.SafetyRefusal):
                kit.check_dsp({'limiter_dbfs': value})

    def test_unknown_dsp_key_is_refused(self):
        with self.assertRaises(kit.InputError):
            kit.check_dsp({'bypass': True})

    def test_linter_warning_is_refused(self):
        found = {'verdict': 'warn', 'violations': [], 'warnings': ['trouble']}
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', return_value=found):
            self.refused('--sample', BARE, says='trouble')


class Refusals(KitCase):
    def refused_process(self, *arguments, says):
        result = process(*arguments)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('REFUSED', result.stderr)
        self.assertIn(says, result.stderr)

    def test_boost_sample(self):
        self.refused_process('--sample', BOOST, says='+4.0 dB')

    def test_limiter_sample(self):
        self.refused_process('--sample', BYPASS, says='limiter')

    def test_allow_positive_eq(self):
        self.refused_process('--allow-positive-eq', says='never boosts')

    def test_bypass_limiter(self):
        self.refused_process('--bypass-limiter', says='limiter stays')

    def test_flags_are_refused_with_every_mode(self):
        for flag in ('--allow-positive-eq', '--bypass-limiter'):
            for mode in (('--list',), ('--all',), ('--sample', BARE), SIZE):
                self.refused(flag, *mode, says='REFUSED')

    def test_unsafe_samples_emit_no_yaml(self):
        for name in UNSAFE:
            self.refused('--sample', name, '--emit-safe-yaml', says='REFUSED')

    def test_options_cannot_repair_an_unsafe_sample(self):
        self.refused('--sample', BOOST, '--highshelf-gain-db=-3', says='REFUSED')
        self.refused('--sample', BYPASS, '--limiter-dbfs=-1', says='REFUSED')

    def test_gain_option(self):
        self.refused('--highshelf-gain-db', '4', says='+4.0 dB')
        self.assertEqual(json.loads(run('--sample', BARE, '--highshelf-gain-db=-2', '--json')[1])['dsp']['gain_db'], -2)

    def test_limiter_option(self):
        for value in ('0', '-0.05', '-13', 'nan', 'inf'):
            self.refused(f'--limiter-dbfs={value}', says='REFUSED')

    def test_refusal_as_json(self):
        status, output, _ = run('--sample', BOOST, '--json')
        data = json.loads(output)
        self.assertEqual((status, data['ok'], data['refused']), (2, False, True))


class CommandLine(KitCase):
    def test_default_runs_every_safe_sample(self):
        result = process()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertTrue(all(name in result.stdout for name in SAFE))
        self.assertFalse(any(name in result.stdout for name in UNSAFE))

    def test_works_from_another_directory(self):
        self.assertEqual(process('--sample', BARE, cwd=KIT).returncode, 0)

    def test_all_is_the_default(self):
        self.assertEqual(run('--all'), run())

    def test_list(self):
        status, output, _ = run('--list')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in output.splitlines()], list(SAFE + UNSAFE))

    def test_list_json(self):
        self.assertEqual([item['name'] for item in json.loads(run('--list', '--json')[1])], list(SAFE + UNSAFE))

    def test_json_all(self):
        data = json.loads(run('--all', '--json')[1])
        self.assertEqual([room['name'] for room in data['rooms']], list(SAFE))

    def test_json_sample(self):
        data = json.loads(run('--sample', COMPACT, '--json')[1])
        self.assertEqual(data, self.report(COMPACT))
        self.assertFalse(data['applied'])

    def test_unknown_sample(self):
        self.refused('--sample', 'nope', says='unknown sample')
        self.refused('--sample', '', says='unknown sample')

    def test_custom_room(self):
        status, output, _ = run(*SIZE, '--json')
        data = json.loads(output)
        self.assertEqual((status, data['name'], data['volume_m3'], data['surface_m2']), (0, 'custom', 75.0, 115.0))
        self.assertAlmostEqual(data['sabine_rt60_s']['1000'], 0.161 * 75 / (115 * 0.02), places=3)

    def test_custom_materials(self):
        data = json.loads(run(*SIZE, '--material', 'walls=painted_drywall', '--material', 'floor=epoxy_floor',
                              '--json')[1])
        self.assertAlmostEqual(data['absorption_m2']['1000'], 55 * 0.04 + 30 * 0.01 + 30 * 0.02, places=2)

    def test_custom_yaml(self):
        status, text, _ = run(*SIZE, '--emit-safe-yaml')
        self.assertEqual(status, 0)
        self.assertEqual(yaml_reader.parse_config(text, '.yml')[0]['devices']['samplerate'], 48000)

    def test_bad_material(self):
        for text in ('floor', 'roof=bare_concrete', 'floor=foam', 'floor=mineral_wool_panel_4in'):
            self.refused(*SIZE, '--material', text, says='--material')
        self.refused('--material', 'floor=epoxy_floor', says='dimensions')

    def test_bad_dimensions(self):
        for value in ('nan', 'inf', '-inf', '0', '-5', '1000', 'wide'):
            self.refused(f'--length-m={value}', '--width-m=5', '--height-m=2.5', says='length')

    def test_incomplete_dimensions(self):
        self.refused('--length-m', '6', says='needs')

    def test_sample_and_dimensions(self):
        self.refused(*SIZE, '--sample', BARE, says='either')

    def test_bad_target(self):
        for value in ('nan', 'inf', '0', '-1', '9'):
            self.refused(f'--target-rt60-s={value}', says='--target-rt60-s')

    def test_exclusive_options(self):
        self.refused('--json', '--emit-safe-yaml', says='not allowed')
        self.refused('--all', '--list', says='not allowed')

    def test_abbreviations_are_refused(self):
        self.refused('--samp', BARE, says='unrecognized')


class Guide(KitCase):
    def setUp(self):
        super().setUp()
        self.text = GUIDE.read_text(encoding='utf-8')

    def test_no_link_to_a_disabled_page(self):
        for path in (GUIDE, SCRIPT, KIT / 'sample_garages.json'):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8'))

    def test_calls_to_action(self):
        for target in ('https://github.com/blankenshipz/garage-audio/issues',
                       'https://github.com/blankenshipz/garage-audio/pulls', '../CONTRIBUTING.md'):
            self.assertIn(f']({target})', self.text)

    def test_relative_links_exist(self):
        targets = re.findall(r'\]\((?!https?://|#)([^)#]+)', self.text)
        self.assertIn('../examples/acoustic-panel-kit/estimate_garage_rt60.py', targets)
        self.assertIn('../examples/acoustic-panel-kit/sample_garages.json', targets)
        for target in targets:
            self.assertTrue((GUIDE.parent / target).is_file(), target)

    def test_mcp_counts(self):
        for words in ('116 Garage Audio MCP tools', '197 Ops MCP tools with 136 read-only', '3 Remote MCP tools'):
            self.assertIn(words, self.text)

    def test_ops_tools_exist(self):
        from garage_audio.ops_mcp.tools import TOOL_NAMES
        self.assertEqual(len(TOOL_NAMES), 197)
        section = self.text.split('## Autonomous agent')[1].split('\n## ')[0]
        names = set(re.findall(r'`([a-z]+(?:_[a-z]+)+)`', section))
        self.assertGreater(len(names), 5)
        self.assertLessEqual(names, set(TOOL_NAMES))

    def test_mermaid_diagram(self):
        diagram = self.text.split('```mermaid')[1].split('```')[0]
        self.assertTrue(diagram.index('Physical absorption') < diagram.index('Cut-only CamillaDSP')
                        < diagram.index('Limiter'))

    def test_output_is_real(self):
        self.assertIn(kit.as_text(self.report(BARE)), self.text)
        for name in UNSAFE:
            self.assertIn(run('--sample', name)[2].strip(), self.text)

    def test_sample_table_is_real(self):
        for name in SAFE:
            report = self.report(name)
            self.assertIn(f"| `{name}` | {report['midband_sabine_s']:.2f} s | {report['midband_eyring_s']:.2f} s | "
                          f"{report['schroeder_hz']:.0f} Hz | {report['flutter_echo']['severity']} |", self.text)

    def test_absorption_table_is_real(self):
        for name, row in kit.ABSORPTION.items():
            cells = re.search(rf'\(`{name}`\) \|(.*)\|', self.text)[1].split('|')
            self.assertEqual(tuple(map(float, cells)), row)

    def test_woodshop_ceiling_numbers(self):
        room = self.rooms[WOODSHOP]
        batts = {**room, 'treatments': []}
        self.assertEqual(f'{kit.midband_sabine(batts):.2f}', '0.71')
        for item in room['surfaces']:
            if item['location'] == 'ceiling':
                item['material'] = 'painted_drywall'
        self.assertEqual(f'{kit.midband_sabine(room):.1f}', '1.0')

    def test_first_step_numbers(self):
        traps = {'type': kit.TRAP, 'location': 'corners', 'count': 4}
        panels = {'type': 'mineral_wool_panel_4in', 'location': 'corners', 'count': 8}
        self.assertEqual(f'{kit.midband_sabine(self.rooms[BARE], [traps]):.2f}', '1.22')
        self.assertEqual(f'{kit.midband_sabine(self.rooms[BARE], [traps, panels]):.2f}', '0.87')

    def test_fire_safety(self):
        for words in ('non-combustible', 'ASTM E136', 'NFPA 701', 'grinder', 'Never line a garage with bare acoustic foam'):
            self.assertIn(words, self.text)

    def test_no_host_values(self):
        check = load('acoustic_panel_kit_host_values', ROOT / 'scripts' / 'check-no-host-values.py')
        for path in (GUIDE, SCRIPT, KIT / 'sample_garages.json', Path(__file__)):
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(check.PATTERN.search(text), path.name)
            self.assertIsNone(re.search(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|\.ts\.net|/home/\w', text), path.name)


class Registration(unittest.TestCase):
    def test_in_the_synthetic_runner(self):
        runner = load('acoustic_panel_kit_runner', ROOT / 'scripts' / 'run-synthetic-tests')
        self.assertIn('acoustic_panel_kit.py', runner.TESTS)
        self.assertEqual(len(set(runner.TESTS)), len(runner.TESTS))

    def test_standard_library_only(self):
        found = set(re.findall(r'^(?:import|from) (\w+)', SCRIPT.read_text(encoding='utf-8'), re.M))
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))


if __name__ == '__main__':
    unittest.main()
