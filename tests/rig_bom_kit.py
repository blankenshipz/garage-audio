"""Rig BOM kit: the example rigs, their arithmetic and refusals, and the builder's guide. Synthetic, standard library only."""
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
KIT = ROOT / 'examples' / 'rig-bom-kit'
SCRIPT = KIT / 'build_rig_bom.py'
DOC = ROOT / 'docs' / 'GARAGE_RIG_BUILDERS_GUIDE.md'
WEEKEND, WORKSHOP, STUDIO, FLAGSHIP = SAFE = (
    'weekend_350_stereo_retrofit', 'workshop_900_two_bay_2_1', 'studio_1800_active_biamp_garage',
    'flagship_3200_multizone_bay_patio')
DAC, TWEETER, PLAY_CAP = UNSAFE = (
    'unsafe_dac_channels_exceeded', 'unsafe_biamp_tweeter_hpf_too_low', 'unsafe_play_cap_over_240min')


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = _load('build_rig_bom', SCRIPT)
presets = _load('rig_bom_validate_presets', ROOT / 'examples' / 'starter-presets' / 'validate_presets.py')


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = kit.main(list(arguments))
    return status, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def setUp(self):
        self.rigs = kit.load_rigs()

    def changed(self, name, **values):
        rig = copy.deepcopy(self.rigs[name])
        rig.update(values)
        return rig

    def refuses(self, name, text, **values):
        reasons = kit.check_safety(self.changed(name, **values))
        self.assertTrue(any(text in reason for reason in reasons), (values, reasons))

    def accepts(self, name, **values):
        self.assertEqual(kit.check_safety(self.changed(name, **values)), [])


class Data(Case):
    def test_four_safe_and_three_unsafe_rigs(self):
        self.assertEqual(tuple(self.rigs), SAFE + UNSAFE)

    def test_note_says_the_prices_are_examples(self):
        note = json.loads(kit.RIGS_FILE.read_text())['note']
        self.assertIn('illustrative example pricing, not live quotes', note)

    def test_every_rig_has_the_same_base_fields(self):
        for name, rig in self.rigs.items():
            with self.subTest(name):
                self.assertLessEqual({'title', 'description', 'bom', 'idle_watts', 'measurement_mic', 'sub_extension_hz',
                                      'ac_voltage'}, set(rig))

    def test_channels(self):
        self.assertEqual([(self.rigs[name]['dac_output_channels'], self.rigs[name]['channels_used']) for name in SAFE],
                         [(2, 2), (4, 3), (8, 5), (8, 6)])

    def test_play_minutes(self):
        self.assertEqual([self.rigs[name]['max_play_minutes'] for name in SAFE], [180, 240, 240, 240])

    def test_every_bom_has_the_essential_parts(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertLessEqual({'host', 'dac', 'amplifier', 'speakers', 'cabling'},
                                     {line['category'] for line in self.rigs[name]['bom']})

    def test_a_missing_file_is_an_error(self):
        with self.assertRaises(kit.RigError):
            kit.load_rigs(KIT / 'missing.json')

    def test_broken_files_are_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rigs.json'
            for text in ('{', '[]', '{"rigs": {}}', '{"rigs": {"a": 1}}'):
                path.write_text(text)
                with self.subTest(text), self.assertRaises(kit.RigError):
                    kit.load_rigs(path)


class Bom(Case):
    def test_exact_totals(self):
        self.assertEqual([kit.bom_rollup(self.rigs[name])['total_usd'] for name in SAFE], [350, 905, 1830, 3260])

    def test_totals_are_within_ten_percent_of_the_tier(self):
        for name, tier in zip(SAFE, (350, 900, 1800, 3200)):
            with self.subTest(name):
                self.assertLessEqual(abs(kit.bom_rollup(self.rigs[name])['total_usd'] / tier - 1), 0.1)

    def test_total_is_the_sum_of_quantity_times_price(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertEqual(kit.bom_rollup(self.rigs[name])['total_usd'],
                                 sum(line['qty'] * line['example_price_usd'] for line in self.rigs[name]['bom']))

    def test_quantity_counts(self):
        lines = kit.bom_rollup(self.rigs[STUDIO])['lines']
        self.assertEqual([line['line_total_usd'] for line in lines if line['qty'] == 2], [300])

    def test_categories_add_up_to_the_total(self):
        for name in SAFE:
            report = kit.bom_rollup(self.rigs[name])
            with self.subTest(name):
                self.assertAlmostEqual(sum(report['categories_usd'].values()), report['total_usd'])

    def test_category_subtotal(self):
        self.assertEqual(kit.bom_rollup(self.rigs[WORKSHOP])['categories_usd']['amplifier'], 230)

    def test_cost_per_used_channel(self):
        self.assertEqual([kit.bom_rollup(self.rigs[name])['cost_per_channel_usd'] for name in SAFE],
                         [175, 301.67, 366, 543.33])

    def test_no_budget_unless_asked(self):
        self.assertNotIn('budget', kit.bom_rollup(self.rigs[WEEKEND]))

    def test_exactly_on_budget_is_within(self):
        self.assertEqual(kit.bom_rollup(self.rigs[WEEKEND], 350)['budget'],
                         {'max_budget_usd': 350, 'within_budget': True, 'remaining_usd': 0})

    def test_over_budget(self):
        budget = kit.bom_rollup(self.rigs[WEEKEND], 300)['budget']
        self.assertEqual((budget['within_budget'], budget['remaining_usd']), (False, -50))

    def test_nonsense_budgets_are_errors(self):
        for value in (-1, math.nan, math.inf, True, '900'):
            with self.subTest(value), self.assertRaises(kit.RigError):
                kit.bom_rollup(self.rigs[WEEKEND], value)

    def test_nonsense_prices_are_errors(self):
        for value in (-1, math.nan, math.inf, True, None, '5'):
            rig = self.changed(WEEKEND)
            rig['bom'][0]['example_price_usd'] = value
            with self.subTest(value), self.assertRaises(kit.RigError):
                kit.bom_rollup(rig)

    def test_nonsense_quantities_are_errors(self):
        for value in (0, -1, 1.5, True, None):
            rig = self.changed(WEEKEND)
            rig['bom'][0]['qty'] = value
            with self.subTest(value), self.assertRaises(kit.RigError):
                kit.bom_rollup(rig)

    def test_a_part_you_own_can_cost_nothing(self):
        rig = self.changed(WEEKEND)
        rig['bom'][0]['example_price_usd'] = 0
        self.assertEqual(kit.bom_rollup(rig)['total_usd'], 265)

    def test_an_empty_bom_is_refused(self):
        self.refuses(WEEKEND, 'bom must be a list', bom=[])


class Safety(Case):
    def test_safe_tiers_have_no_reason(self):
        for name in SAFE:
            with self.subTest(name):
                self.accepts(name)

    def test_unsafe_rigs_have_exactly_the_intended_reason(self):
        for name, text in zip(UNSAFE, ('exceeds the 2 output channels', 'tweeter_hpf_hz 400', 'max_play_minutes 300')):
            with self.subTest(name):
                reasons = kit.check_safety(self.rigs[name])
                self.assertEqual(len(reasons), 1)
                self.assertIn(text, reasons[0])

    def test_all_dac_channels_may_be_used(self):
        self.accepts(WORKSHOP, dac_output_channels=3)

    def test_one_channel_too_many(self):
        self.refuses(WORKSHOP, 'exceeds', dac_output_channels=2)

    def test_nonsense_channel_counts(self):
        for value in (0, -2, 2.0, True, None, '4', 65):
            with self.subTest(value):
                self.refuses(WORKSHOP, 'dac_output_channels', dac_output_channels=value)
                self.refuses(WORKSHOP, 'channels_used', channels_used=value)

    def test_channels_must_match_the_layout(self):
        self.refuses(WORKSHOP, 'needs 3 outputs', channels_used=2)

    def test_tweeter_highpass_floor(self):
        self.accepts(STUDIO, tweeter_hpf_hz=800)
        self.refuses(STUDIO, 'tweeter_hpf_hz', tweeter_hpf_hz=799.9)

    def test_nonsense_tweeter_highpass(self):
        for value in (None, True, math.nan, math.inf, -1800, '1800'):
            with self.subTest(value):
                self.refuses(STUDIO, 'tweeter_hpf_hz', tweeter_hpf_hz=value)

    def test_subsonic_floor(self):
        self.assertEqual([kit.subsonic_floor_hz(tuning) for tuning in (20, 24, 28, 40)], [18, 18, 21, 30])

    def test_subsonic_highpass_at_and_below_the_floor(self):
        self.accepts(WORKSHOP, subsonic_hpf_hz=21)
        self.refuses(WORKSHOP, 'subsonic_hpf_hz', subsonic_hpf_hz=20.9)

    def test_a_low_tuning_still_needs_18_hz(self):
        self.refuses(WORKSHOP, 'subsonic_hpf_hz', fb_hz=18, subsonic_hpf_hz=17)
        self.accepts(WORKSHOP, fb_hz=18, subsonic_hpf_hz=18)

    def test_a_ported_sub_needs_both_frequencies(self):
        self.refuses(WORKSHOP, 'fb_hz', fb_hz=None)
        self.refuses(WORKSHOP, 'subsonic_hpf_hz', subsonic_hpf_hz=None)

    def test_a_sealed_sub_needs_neither(self):
        self.accepts(WORKSHOP, sub='sealed', fb_hz=None, subsonic_hpf_hz=None)

    def test_play_cap_limits(self):
        self.accepts(WEEKEND, max_play_minutes=1)
        self.accepts(WEEKEND, max_play_minutes=240)
        for value in (0, 241, -5, 60.0, True, None, math.inf):
            with self.subTest(value):
                self.refuses(WEEKEND, 'max_play_minutes', max_play_minutes=value)

    def test_limiter_limits(self):
        self.accepts(WEEKEND, limiter_dbfs=-12)
        self.accepts(WEEKEND, limiter_dbfs=-0.1)
        for value in (-12.1, 0, 3, True, None, math.nan):
            with self.subTest(value):
                self.refuses(WEEKEND, 'limiter_dbfs', limiter_dbfs=value)

    def test_breaker_is_15_or_20(self):
        for value in (10, 30, 15.0, True, None):
            with self.subTest(value):
                self.refuses(WEEKEND, 'breaker_amps', breaker_amps=value)

    def test_unknown_mode_and_sub(self):
        self.refuses(WEEKEND, 'speaker_mode', speaker_mode='surround')
        self.refuses(WEEKEND, 'speaker_mode', sub='horn')

    def test_sub_must_fit_the_mode(self):
        self.refuses(WEEKEND, 'does not fit', sub='sealed')
        self.refuses(WORKSHOP, 'does not fit', sub='none')

    def test_nonsense_inputs_of_the_estimates(self):
        for key in kit.RANGES:
            for value in (True, None, math.nan, math.inf, -1, '1'):
                with self.subTest(key=key, value=value):
                    self.refuses(WEEKEND, key, **{key: value})

    def test_an_empty_rig_is_refused_without_a_crash(self):
        self.assertGreater(len(kit.check_safety({})), 5)

    def test_evaluate_raises_for_unsafe_rigs(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(kit.RigRefused):
                kit.evaluate(name, self.rigs[name])

    def test_no_configuration_for_unsafe_rigs(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(kit.RigRefused):
                kit.build_config(self.rigs[name])


class Spl(Case):
    def test_one_watt_at_one_metre_is_the_sensitivity(self):
        self.assertAlmostEqual(kit.spl_at_distance(88, 1, 1), 88)

    def test_twice_the_distance_costs_6_db(self):
        self.assertAlmostEqual(kit.spl_at_distance(88, 50, 2) - kit.spl_at_distance(88, 50, 4), 6.02, 2)

    def test_ten_times_the_power_gives_10_db(self):
        self.assertAlmostEqual(kit.spl_at_distance(88, 100, 2) - kit.spl_at_distance(88, 10, 2), 10)

    def test_twice_the_power_gives_3_db(self):
        self.assertAlmostEqual(kit.spl_at_distance(88, 100, 2) - kit.spl_at_distance(88, 50, 2), 3.01, 2)

    def test_stereo_gives_3_db(self):
        self.assertAlmostEqual(kit.spl_at_distance(88, 50, 2, stereo=True) - kit.spl_at_distance(88, 50, 2), 3)

    def test_worked_example(self):
        self.assertAlmostEqual(kit.spl_at_distance(87, 50, 2.5), 96.03, 2)

    def test_values_of_the_tiers(self):
        found = [kit.evaluate(name, self.rigs[name])['spl'] for name in SAFE]
        self.assertEqual([(item['single_db'], item['stereo_db']) for item in found],
                         [(96.0, 99.0), (99.8, 102.8), (100.0, 103.0), (105.8, 108.8)])

    def test_nonsense_is_an_error(self):
        for arguments in ((88, 0, 1), (88, 1, 0), (88, -1, 1), (math.nan, 1, 1), (88, True, 1), (88, 1, math.inf)):
            with self.subTest(arguments), self.assertRaises(kit.RigError):
                kit.spl_at_distance(*arguments)


class Ac(Case):
    def test_80_percent_of_both_breakers(self):
        self.assertEqual((kit.breaker_budget_amps(15), kit.breaker_budget_amps(20)), (12, 16))

    def test_other_breakers_are_errors(self):
        for value in (0, 30, True, '15'):
            with self.subTest(value), self.assertRaises(kit.RigError):
                kit.breaker_budget_amps(value)

    def test_worked_example(self):
        draw = kit.ac_current(800, 0.8, 190, 10)
        self.assertAlmostEqual(draw['watts'], 1200)
        self.assertAlmostEqual(draw['amps'], 10)

    def test_half_the_voltage_is_twice_the_current(self):
        self.assertAlmostEqual(kit.ac_current(500, 0.85, 30, voltage=120)['amps'],
                               2 * kit.ac_current(500, 0.85, 30, voltage=240)['amps'])

    def test_a_less_efficient_amplifier_draws_more(self):
        self.assertGreater(kit.ac_current(500, 0.6, 30)['amps'], kit.ac_current(500, 0.85, 30)['amps'])

    def test_nonsense_is_an_error(self):
        for arguments in ((0, 0.8, 10), (100, 0, 10), (100, 1.1, 10), (100, 0.8, -1), (100, 0.8, math.nan),
                          (100, 0.8, 10, True), (100, 0.8, 10, 5, 0)):
            with self.subTest(arguments), self.assertRaises(kit.RigError):
                kit.ac_current(*arguments)

    def test_every_tier_fits_its_breaker(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertTrue(kit.evaluate(name, self.rigs[name])['ac']['fits_breaker'])

    def test_headroom_is_budget_minus_draw(self):
        report = kit.evaluate(FLAGSHIP, self.rigs[FLAGSHIP])['ac']
        self.assertEqual([report['circuits'][size]['headroom_amps'] for size in ('15', '20')], [1.82, 5.82])

    def test_the_rated_total_covers_the_main_amplifier(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertGreaterEqual(self.rigs[name]['amp_total_rated_watts'], 2 * self.rigs[name]['amp_rms_watts'])

    def test_too_much_for_the_circuit_is_reported(self):
        report = kit.evaluate(WEEKEND, self.changed(WEEKEND, amp_total_rated_watts=1500.0))
        self.assertFalse(report['ac']['fits_breaker'])
        self.assertIn('OVER THE CONTINUOUS BUDGET', '\n'.join(kit.format_report(report)))


class Config(Case):
    def setUp(self):
        super().setUp()
        self.configs = {name: kit.build_config(self.rigs[name]) for name in SAFE}

    def clean(self, name):
        report = kit.dsp_linter.lint_dsp_config(self.configs[name], **kit.lint_options(self.rigs[name]))
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_weekend_is_clean(self):
        self.clean(WEEKEND)

    def test_workshop_is_clean(self):
        self.clean(WORKSHOP)

    def test_studio_is_clean(self):
        self.clean(STUDIO)

    def test_flagship_is_clean(self):
        self.clean(FLAGSHIP)

    def test_the_linter_knows_the_ported_subs(self):
        for name, tuning in ((WORKSHOP, 28), (FLAGSHIP, 25)):
            options = kit.lint_options(self.rigs[name])
            with self.subTest(name):
                self.assertEqual((options['ported_sub_channels'], options['port_tuning_hz']), ([2], tuning))

    def test_the_linter_knows_the_tweeters(self):
        self.assertEqual(kit.lint_options(self.rigs[STUDIO])['tweeter_channels'], [0, 1])

    def test_limiter_is_last_on_every_output(self):
        for name, config in self.configs.items():
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            with self.subTest(name):
                self.assertEqual([step['channels'] for step in steps], [[n] for n in range(self.rigs[name]['channels_used'])])
                self.assertEqual({step['names'][-1] for step in steps}, {'output_limiter'})

    def test_limiter_has_the_level_of_the_rig(self):
        config = kit.build_config(self.changed(WEEKEND, limiter_dbfs=-6))
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -6)

    def test_no_gain_above_zero(self):
        for name, config in self.configs.items():
            gains = [item['parameters']['gain'] for item in config['filters'].values() if 'gain' in item['parameters']]
            gains += [source['gain'] for entry in config['mixers']['stereo_to_outputs']['mapping']
                      for source in entry['sources']]
            with self.subTest(name):
                self.assertTrue(gains)
                self.assertLessEqual(max(gains), 0)

    def test_mono_sums_do_not_boost(self):
        for name, config in self.configs.items():
            for entry in config['mixers']['stereo_to_outputs']['mapping']:
                with self.subTest(name, dest=entry['dest']):
                    self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in entry['sources']), 1.001)

    def test_playback_channels_are_the_used_ones(self):
        for name, config in self.configs.items():
            with self.subTest(name):
                self.assertEqual(config['devices']['playback']['channels'], self.rigs[name]['channels_used'])
                self.assertEqual(config['mixers']['stereo_to_outputs']['channels']['out'],
                                 self.rigs[name]['channels_used'])

    def test_every_filter_is_used(self):
        for name, config in self.configs.items():
            with self.subTest(name):
                self.assertEqual({item for step in config['pipeline'] for item in step.get('names', ())},
                                 set(config['filters']))

    def test_subsonic_highpass_of_the_rig(self):
        self.assertEqual(self.configs[WORKSHOP]['filters']['sub_subsonic']['parameters']['freq'], 21)
        self.assertIn('sub_subsonic', self.configs[WORKSHOP]['pipeline'][3]['names'])

    def test_tweeters_have_the_highpass_of_the_rig(self):
        config = self.configs[STUDIO]
        self.assertEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 1800)
        for step in config['pipeline'][1:3]:
            self.assertIn('tweeter_highpass', step['names'])

    def test_biamp_without_a_sub_is_clean_too(self):
        rig = self.changed(STUDIO, sub='none', channels_used=4)
        report = kit.lint(rig, kit.build_config(rig))
        self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_devices_are_placeholders(self):
        for name, config in self.configs.items():
            for side in ('capture', 'playback'):
                with self.subTest(name, side=side):
                    self.assertEqual(config['devices'][side]['device'], 'hw:AudioInterface,0')


class Yaml(Case):
    def test_round_trip(self):
        for name in SAFE:
            config = kit.build_config(self.rigs[name])
            with self.subTest(name):
                parsed, _ = presets.reader.parse_config(kit.render_yaml(config), '.yml')
                self.assertEqual(parsed, config)

    def test_emitted_files_pass_the_preset_validator(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in SAFE:
                path = Path(directory) / f'{name}.yml'
                path.write_text(call('--sample', name, '--emit-safe-yaml')[1])
                with self.subTest(name), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(presets.main([str(path)]), 0)

    def test_words_that_yaml_reads_as_something_else_are_quoted(self):
        self.assertEqual(kit.render_yaml({'a': 'yes', 'b': '2.1', 'c': True}), 'a: "yes"\nb: "2.1"\nc: true\n')

    def test_what_yaml_cannot_hold_is_an_error(self):
        for value in (None, math.nan, object()):
            with self.subTest(value), self.assertRaises(kit.RigError):
                kit.render_yaml({'a': value})

    def test_header_is_a_comment(self):
        self.assertEqual(kit.render_yaml({'a': 1}, ['one', '']), '# one\n#\na: 1\n')

    def test_all_emits_four_documents(self):
        status, out, _ = call('--all', '--emit-safe-yaml')
        self.assertEqual((status, len(out.split('---\n')), out.count('devices:\n')), (0, 4, 4))


class Cli(Case):
    def test_no_arguments_is_all(self):
        self.assertEqual(call(), call('--all'))

    def test_all_shows_the_tiers_and_the_refusals(self):
        status, out, err = call('--all')
        self.assertEqual((status, err), (0, ''))
        safe, _, unsafe = out.partition('Refused')
        for name in SAFE:
            self.assertIn(f'== {name}', safe)
        for name in UNSAFE:
            self.assertNotIn(name, safe)
            self.assertIn(name, unsafe)

    def test_every_safe_sample(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertEqual(call('--sample', name)[0], 0)

    def refusal(self, *arguments, text):
        status, out, err = call(*arguments)
        self.assertEqual((status, out), (2, ''))
        self.assertIn(text, err)

    def test_dac_sample_is_refused(self):
        self.refusal('--sample', DAC, text='REFUSED: ' + DAC)

    def test_tweeter_sample_is_refused(self):
        self.refusal('--sample', TWEETER, text='REFUSED: ' + TWEETER)

    def test_play_cap_sample_is_refused(self):
        self.refusal('--sample', PLAY_CAP, text='REFUSED: ' + PLAY_CAP)

    def test_unsafe_samples_are_refused_in_every_format(self):
        for name in UNSAFE:
            for option in ('--json', '--emit-safe-yaml'):
                with self.subTest(name, option=option):
                    self.refusal('--sample', name, option, text='REFUSED')

    def test_positive_eq_is_refused(self):
        self.refusal('--allow-positive-eq', text='cut-only')

    def test_exceeding_the_play_cap_is_refused(self):
        self.refusal('--allow-exceed-play-cap', text='240 minutes')

    def test_bypassing_the_limiter_is_refused(self):
        self.refusal('--bypass-limiter', text='limiter stays')

    def test_unsafe_flags_are_refused_with_every_action(self):
        for action in (['--list'], ['--all'], ['--sample', WEEKEND], ['--sample', WEEKEND, '--emit-safe-yaml']):
            with self.subTest(action):
                self.refusal(*action, '--bypass-limiter', text='REFUSED')

    def test_unknown_sample_is_refused(self):
        self.refusal('--sample', 'nope', text="unknown sample 'nope'")

    def test_wrong_options_exit_with_2(self):
        for arguments in (['--nope'], ['--sample'], ['--all', '--list'], ['--max-budget-usd', 'x'],
                          ['--max-budget-usd', 'nan'], ['--max-budget-usd', 'inf'], ['--max-budget-usd=-1']):
            with self.subTest(arguments):
                self.assertEqual(call(*arguments)[:2], (2, ''))

    def test_list(self):
        status, out, _ = call('--list')
        rows = out.splitlines()
        self.assertEqual((status, len(rows)), (0, 7))
        self.assertEqual(sum(row.startswith('UNSAFE') for row in rows), 3)

    def test_list_as_json(self):
        rows = json.loads(call('--list', '--json')[1])['rigs']
        self.assertEqual([row['name'] for row in rows if row['safe']], list(SAFE))

    def test_json_of_all(self):
        data = json.loads(call('--all', '--json')[1])
        self.assertEqual([rig['name'] for rig in data['rigs']], list(SAFE))
        self.assertEqual([rig['name'] for rig in data['refused']], list(UNSAFE))
        self.assertIn('not live quotes', data['pricing_note'])

    def test_json_of_one(self):
        rig, = json.loads(call('--sample', WORKSHOP, '--json')[1])['rigs']
        self.assertEqual((rig['bom']['total_usd'], rig['channels']['spare'], rig['linter']['verdict']), (905, 1, 'pass'))
        self.assertNotIn('camilladsp_yaml', rig)

    def test_json_with_yaml(self):
        rig, = json.loads(call('--sample', WORKSHOP, '--json', '--emit-safe-yaml')[1])['rigs']
        self.assertEqual(rig['camilladsp_yaml'], call('--sample', WORKSHOP, '--emit-safe-yaml')[1])

    def test_over_budget_is_a_note_and_not_a_refusal(self):
        status, out, _ = call('--sample', WORKSHOP, '--max-budget-usd', '850')
        self.assertEqual(status, 0)
        self.assertIn('OVER BUDGET: $55.00 too much of $850.00', out)

    def test_within_budget(self):
        self.assertIn('WITHIN BUDGET: $95.00 left', call('--sample', WORKSHOP, '--max-budget-usd', '1000')[1])

    def test_as_a_program_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            for arguments, status in (([], 0), (['--sample', DAC], 2), (['--bypass-limiter'], 2)):
                with self.subTest(arguments):
                    done = subprocess.run([sys.executable, '-B', str(SCRIPT), *arguments], cwd=directory,
                                          capture_output=True, text=True, timeout=60)
                    self.assertEqual(done.returncode, status, done.stderr)
                    self.assertNotIn('Traceback', done.stderr)


class Guide(Case):
    def setUp(self):
        super().setUp()
        self.text = DOC.read_text(encoding='utf-8')

    def row(self, title):
        line, = [line for line in self.text.splitlines() if line.startswith(f'| **{title}')]
        return [cell.strip() for cell in line.strip('|').split('|')][1:]

    def test_no_link_to_discussions(self):
        for path in (DOC, SCRIPT, kit.RIGS_FILE):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8'))

    def test_mcp_counts(self):
        for text in ('116 Garage Audio MCP tools', '197 Ops MCP tools, 136 of them read-only', '3 Remote MCP tools'):
            self.assertIn(text, self.text)

    def test_no_other_mcp_count(self):
        self.assertLessEqual(set(re.findall(r'(\d+) (?:\w+ )*MCP tools', self.text)), {'116', '197', '3'})

    def test_calls_to_action(self):
        for link in ('(https://github.com/blankenshipz/garage-audio/issues)',
                     '(https://github.com/blankenshipz/garage-audio/pulls)', '(../CONTRIBUTING.md)'):
            self.assertIn(link, self.text)

    def test_decision_tree(self):
        tree = re.search(r'```mermaid\nflowchart TD\n(.*?)```', self.text, re.S)[1]
        for text in ('$350', '$900', '$1,800', '$3,200', 'UAC2 DAC', 'cut-only safety stack'):
            self.assertIn(text, tree)

    def test_pricing_label(self):
        self.assertGreaterEqual(self.text.lower().count('illustrative example pricing, not live quotes'), 2)

    def test_table_has_the_computed_values(self):
        reports = [kit.evaluate(name, self.rigs[name]) for name in SAFE]
        for title, cells in (
                ('Example BOM total', [f"${report['bom']['total_usd']:,.2f}" for report in reports]),
                ('Cost per used channel', [f"${report['bom']['cost_per_channel_usd']:.2f}" for report in reports]),
                ('DAC channels', ['{channels_used} of {dac_output_channels}'.format(**report['channels'])
                                  for report in reports]),
                ('Clean SPL at the 2.5 m workbench, one', [f"{report['spl']['single_db']:.1f} dB" for report in reports]),
                ('Clean SPL at the 2.5 m workbench, stereo',
                 [f"{report['spl']['stereo_db']:.1f} dB" for report in reports]),
                ('AC draw', [f"{report['ac']['amps']:.2f} A" for report in reports]),
                ('Play cap', [f"{report['safety']['max_play_minutes']} min" for report in reports])):
            with self.subTest(title):
                self.assertEqual(self.row(title), cells)

    def test_bass_extension_and_breakers_in_the_table(self):
        for cell, breaker, name in zip(self.row('Bass extension'), self.row('Breaker'), SAFE):
            with self.subTest(name):
                self.assertTrue(cell.startswith(f"{self.rigs[name]['sub_extension_hz']} Hz"))
                self.assertTrue(breaker.startswith(f"{self.rigs[name]['breaker_amps']} A"))

    def test_quoted_output_is_real(self):
        block = re.search(r'```text\n(Illustrative.*?)```', self.text, re.S)[1]
        real = call('--all')[1].splitlines()
        for line in block.splitlines():
            self.assertIn(line, real)

    def test_quoted_refusals_are_real(self):
        for name in UNSAFE:
            with self.subTest(name):
                self.assertIn(call('--sample', name)[2] + 'exit 2\n', self.text)

    def test_every_option_in_the_guide_exists(self):
        known = set(re.findall(r'--[a-z-]+', kit.parser().format_help()))
        self.assertLessEqual(set(re.findall(r'(?<![\w-])--[a-z][a-z-]+', self.text)), known)

    def test_no_host_specific_values(self):
        for path in (DOC, SCRIPT, kit.RIGS_FILE):
            text = path.read_text(encoding='utf-8')
            with self.subTest(path.name):
                self.assertNotRegex(text, r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/(?:home|Users)/|\.ts\.net')

    def test_relative_links_exist(self):
        for target in re.findall(r'\]\((?!https?:|#)([^)#]+)', self.text):
            with self.subTest(target):
                self.assertTrue((DOC.parent / target).exists())


class Registration(unittest.TestCase):
    def test_registered_once(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests, = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == 'TESTS' for target in node.targets)]
        self.assertIn('rig_bom_kit.py', tests)
        self.assertEqual(tests.count('rig_bom_kit.py'), 1)


if __name__ == '__main__':
    unittest.main()
