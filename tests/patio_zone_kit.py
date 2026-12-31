"""Patio zone kit: the layouts, the planner and the guide. Synthetic, standard library only."""
import ast
import copy
import importlib.util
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
KIT = ROOT / 'examples' / 'patio-zone-kit'
SCRIPT, LAYOUTS = KIT / 'plan_garage_zones.py', KIT / 'sample_layouts.json'
DOC = ROOT / 'docs' / 'MULTI_ROOM_AND_PATIO_GUIDE.md'
TWO_BAY, SUB_PATIO, THREE_ZONE, CURFEW = SAFE = (
    'two_bay_plus_driveway_4ch', 'workbench_bay_sub_patio_5ch', 'three_zone_shop_woodbay_patio_6ch',
    'evening_curfew_patio_quiet_4ch')
BOOST, LONG_DELAY, LONG_PLAY = UNSAFE = (
    'unsafe_patio_positive_boost', 'unsafe_delay_over_20ms', 'unsafe_play_cap_over_240min')

_spec = importlib.util.spec_from_file_location('plan_garage_zones', SCRIPT)
kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kit)


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *arguments], cwd=cwd, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layouts = kit.load_layouts()
        cls.plans = {name: kit.plan_layout(cls.layouts[name]) for name in SAFE}

    def layout(self, name=TWO_BAY, zone=None, /, **changes):
        """A copy of a layout. ``changes`` go to the zone with that index, or to the layout itself."""
        layout = copy.deepcopy(self.layouts[name])
        (layout if zone is None else layout['zones'][zone]).update(changes)
        return layout

    def refused(self, layout, text):
        with self.assertRaisesRegex(kit.PlanError, text):
            kit.plan_layout(layout)

    def zone(self, name, index):
        return self.plans[name]['zones'][index]


class Samples(Case):
    def test_names_and_order(self):
        self.assertEqual(list(self.layouts), [*SAFE, *UNSAFE])

    def test_names_are_unique(self):
        raw = json.loads(LAYOUTS.read_text(encoding='utf-8'))['layouts']
        self.assertEqual(len(raw), len({layout['name'] for layout in raw}))

    def test_safe_marks(self):
        self.assertEqual([name for name, layout in self.layouts.items() if layout['safe'] is True], list(SAFE))
        self.assertEqual([name for name, layout in self.layouts.items() if layout['safe'] is False], list(UNSAFE))

    def test_speed_of_sound(self):
        self.assertEqual({layout['speed_of_sound_mps'] for layout in self.layouts.values()}, {343.0})

    def test_two_bay_values(self):
        layout = self.layouts[TWO_BAY]
        patio = layout['zones'][1]
        self.assertEqual([zone['channels'] for zone in layout['zones']], [[0, 1], [2, 3]])
        self.assertEqual((patio['distance_offset_m'], patio['trim_db'], patio['boundary_distance_m']), (4.5, -4.0, 18.0))
        self.assertEqual(layout['max_play_minutes'], 180)

    def test_sub_patio_values(self):
        bay, patio = self.layouts[SUB_PATIO]['zones']
        self.assertEqual((bay['channels'], bay['roles']), ([0, 1, 2], ['left', 'right', 'sub']))
        self.assertEqual(bay['sub'], {'ported': True, 'fb_hz': 28.0, 'subsonic_hpf_hz': 21.0})
        self.assertEqual((patio['channels'], patio['distance_offset_m'], patio['trim_db']), ([3, 4], 5.2, -6.0))

    def test_three_zone_values(self):
        zones = self.layouts[THREE_ZONE]['zones']
        self.assertEqual([zone['channels'] for zone in zones], [[0, 1], [2, 3], [4, 5]])
        self.assertEqual([zone['distance_offset_m'] for zone in zones], [0.0, 3.2, 5.8])

    def test_curfew_values(self):
        layout = self.layouts[CURFEW]
        patio = layout['zones'][1]
        self.assertEqual((patio['trim_db'], patio['outdoor_highpass_hz'], patio['boundary_limit_dba']), (-9.0, 80.0, 55.0))
        self.assertEqual(layout['max_play_minutes'], 120)

    def test_unsafe_values(self):
        self.assertEqual(self.layouts[BOOST]['zones'][1]['trim_db'], 3.5)
        self.assertEqual(self.layouts[LONG_DELAY]['zones'][1]['delay_ms'], 28.0)
        self.assertEqual(self.layouts[LONG_PLAY]['max_play_minutes'], 360)

    def test_each_unsafe_layout_has_only_its_one_fault(self):
        fixed = (self.layout(BOOST, 1, trim_db=-3.5), self.layout(LONG_DELAY, 1, delay_ms=None),
                 self.layout(LONG_PLAY, max_play_minutes=240))
        for layout in fixed:
            with self.subTest(layout['name']):
                self.assertEqual(kit.plan_layout(layout)['lint']['verdict'], 'pass')


class Channels(Case):
    def test_no_overlap_in_safe_layouts(self):
        for name, plan in self.plans.items():
            used = [channel for zone in plan['zones'] for channel in zone['channels']]
            with self.subTest(name):
                self.assertEqual(len(used), len(set(used)))
                self.assertLess(max(used), plan['dac_channels'])

    def test_used_counts(self):
        self.assertEqual([self.plans[name]['channels_used'] for name in SAFE], [4, 5, 6, 4])

    def test_spare_channels(self):
        self.assertEqual([self.plans[name]['spare_channels'] for name in SAFE], [[], [5, 6, 7], [6, 7], []])

    def test_overlap_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, channels=[1, 2]), 'output 1 is already used by Main Bay')

    def test_repeat_within_a_zone_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, channels=[2, 2]), 'already used')

    def test_output_beyond_the_dac_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, channels=[3, 4]), 'output 4 is not within 0 to 3')

    def test_negative_output_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, channels=[-1, 2]), 'not within')

    def test_non_integer_outputs_are_refused(self):
        for bad in (2.0, '2', True, None):
            with self.subTest(bad=bad):
                self.refused(self.layout(TWO_BAY, 1, channels=[bad, 3]), 'not within')

    def test_too_small_dac_is_refused(self):
        self.refused(self.layout(THREE_ZONE, dac_channels=4), 'need 6 outputs, but the DAC has 4')

    def test_bad_dac_channels_are_refused(self):
        for bad in (0, 1, 65, 8.0, True, '8'):
            with self.subTest(bad=bad):
                self.refused(self.layout(dac_channels=bad), 'dac_channels')

    def test_roles_must_match_the_outputs(self):
        self.refused(self.layout(TWO_BAY, 1, roles=['left']), 'one role for each output')

    def test_unknown_and_repeated_roles_are_refused(self):
        self.refused(self.layout(TWO_BAY, 1, roles=['left', 'center']), 'one role')
        self.refused(self.layout(TWO_BAY, 1, roles=['left', 'left']), 'used twice')


class Delay(Case):
    def test_formula(self):
        for distance in (0.0, 1.0, 3.2, 4.5, 5.2, 5.8):
            with self.subTest(distance):
                self.assertAlmostEqual(kit.haas_delay_ms(distance), 1000 * distance / 343.0, places=9)

    def test_known_value(self):
        self.assertAlmostEqual(kit.haas_delay_ms(3.43), 10.0, places=9)

    def test_speed_of_sound_counts(self):
        self.assertAlmostEqual(kit.haas_delay_ms(3.5, 350.0), 10.0, places=9)

    def test_exactly_20_ms_is_allowed(self):
        self.assertEqual(kit.check_delay(20.0), 20.0)
        self.assertLessEqual(kit.haas_delay_ms(6.86), 20.0)

    def test_just_over_20_ms_is_refused(self):
        with self.assertRaisesRegex(kit.PlanError, 'exceeds'):
            kit.check_delay(20.001)

    def test_far_distance_is_refused_as_haas(self):
        with self.assertRaisesRegex(kit.PlanError, 'exceeds'):
            kit.haas_delay_ms(6.9)

    def test_negative_delay_is_refused(self):
        with self.assertRaisesRegex(kit.PlanError, 'negative'):
            kit.check_delay(-0.001)

    def test_negative_offset_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, distance_offset_m=-1.0), 'negative')

    def test_negative_override_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, delay_ms=-2.0), 'negative')

    def test_not_a_number_is_refused(self):
        for bad in (math.nan, math.inf, '5', True):
            with self.subTest(bad=bad):
                self.refused(self.layout(TWO_BAY, 1, delay_ms=bad), 'finite number')

    def test_safe_layouts_follow_the_formula(self):
        for name, plan in self.plans.items():
            for zone in plan['zones']:
                with self.subTest(name, zone=zone['name']):
                    self.assertAlmostEqual(zone['delay_ms'], 1000 * zone['distance_offset_m'] / 343, places=3)
                    self.assertTrue(0 <= zone['delay_ms'] <= 20 and zone['coherent'])

    def test_override_wins(self):
        plan = kit.plan_layout(self.layout(TWO_BAY, 1, delay_ms=7.5))
        self.assertEqual(plan['zones'][1]['delay_ms'], 7.5)

    def test_far_zone_is_independent_with_no_delay(self):
        plan = kit.plan_layout(self.layout(TWO_BAY, 1, distance_offset_m=12.0))
        self.assertEqual((plan['zones'][1]['coherent'], plan['zones'][1]['delay_ms']), (False, 0.0))
        self.assertNotIn('zone2_delay', plan['camilladsp']['filters'])
        self.assertIn('independent zone', kit.as_text(plan))

    def test_far_zone_with_a_long_delay_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, distance_offset_m=12.0, delay_ms=35.0), 'exceeds')


class Boundary(Case):
    def test_reference_distance(self):
        self.assertEqual(kit.boundary_spl_dba(88.0, 1.0), 88.0)

    def test_ten_meters_is_20_db(self):
        self.assertAlmostEqual(kit.boundary_spl_dba(90.0, 10.0), 70.0)

    def test_doubling_is_6_db(self):
        self.assertAlmostEqual(kit.boundary_spl_dba(90, 8) - kit.boundary_spl_dba(90, 16), 6.0206, places=4)

    def test_barrier_is_subtracted(self):
        self.assertAlmostEqual(kit.boundary_spl_dba(90.0, 10.0, 5.0), 65.0)

    def test_closer_than_1_m_is_refused(self):
        with self.assertRaises(kit.PlanError):
            kit.boundary_spl_dba(90.0, 0.5)

    def test_safe_layouts_meet_their_limits(self):
        for name, plan in self.plans.items():
            with self.subTest(name):
                self.assertLessEqual(plan['boundary']['spl_dba'], plan['boundary']['limit_dba'])
                self.assertGreaterEqual(plan['boundary']['margin_db'], 0)

    def test_two_bay_value(self):
        self.assertAlmostEqual(self.zone(TWO_BAY, 1)['boundary']['spl_dba'], 88 - 20 * math.log10(18), places=2)

    def test_curfew_is_at_most_55_dba(self):
        self.assertLessEqual(self.plans[CURFEW]['boundary']['spl_dba'], 55.0)

    def test_too_loud_is_refused(self):
        self.refused(self.layout(CURFEW, 1, zone_spl_1m_dba=85.0), 'above the limit of 55 dBA')

    def test_a_barrier_can_make_it_fit(self):
        layout = self.layout(CURFEW, 1, zone_spl_1m_dba=82.0, barrier_attenuation_db=5.0)
        self.assertLessEqual(kit.plan_layout(layout)['boundary']['spl_dba'], 55.0)

    def test_negative_barrier_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, barrier_attenuation_db=-3.0), 'barrier_attenuation_db')

    def test_outdoor_zone_needs_its_budget(self):
        for key in ('zone_spl_1m_dba', 'boundary_distance_m', 'boundary_limit_dba'):
            with self.subTest(key):
                self.refused(self.layout(TWO_BAY, 1, **{key: None}), key)

    def test_two_outdoor_zones_add_up(self):
        layout = self.layout(THREE_ZONE)
        layout['zones'][2].update(boundary_limit_dba=62.0)
        layout['zones'][1] = {**layout['zones'][2], 'name': 'Second Patio', 'channels': [2, 3]}
        self.refused(layout, 'together')


class Bounds(Case):
    def test_boost_is_refused(self):
        self.refused(self.layouts[BOOST], r'\+3.5 dB is a boost')

    def test_tiny_boost_is_refused(self):
        self.refused(self.layout(TWO_BAY, 0, trim_db=0.01), 'boost')

    def test_zero_trim_is_allowed(self):
        self.assertEqual(kit.plan_layout(self.layout(TWO_BAY, 1, trim_db=0))['zones'][1]['trim_db'], 0)

    def test_limiter_edges_are_allowed(self):
        for clip in (-12.0, -0.1):
            with self.subTest(clip):
                self.assertEqual(kit.plan_layout(self.layout(TWO_BAY, 1, limiter_dbfs=clip))['lint']['verdict'], 'pass')

    def test_limiter_outside_the_range_is_refused(self):
        for clip in (-12.1, -0.05, 0, 3):
            with self.subTest(clip):
                self.refused(self.layout(TWO_BAY, 1, limiter_dbfs=clip), 'limiter_dbfs')

    def test_missing_limiter_is_refused(self):
        layout = self.layout()
        del layout['zones'][0]['limiter_dbfs']
        self.refused(layout, 'limiter_dbfs')

    def test_play_time_edges_are_allowed(self):
        for minutes in (1, 240):
            with self.subTest(minutes):
                self.assertEqual(kit.plan_layout(self.layout(max_play_minutes=minutes))['max_play_minutes'], minutes)

    def test_play_time_outside_the_cap_is_refused(self):
        for minutes in (0, -5, 240.5, 241, 360):
            with self.subTest(minutes):
                self.refused(self.layout(max_play_minutes=minutes), 'play cap')

    def test_subsonic_floor(self):
        self.assertEqual([kit.subsonic_floor_hz(fb) for fb in (20, 24, 28, 40)], [18.0, 18.0, 21.0, 30.0])

    def test_low_subsonic_filter_is_refused(self):
        sub = {'ported': True, 'fb_hz': 28.0, 'subsonic_hpf_hz': 20.9}
        self.refused(self.layout(SUB_PATIO, 0, sub=sub), 'below 21 Hz')

    def test_missing_subsonic_filter_or_tuning_is_refused(self):
        self.refused(self.layout(SUB_PATIO, 0, sub={'ported': True, 'fb_hz': 28.0}), 'subsonic_hpf_hz')
        self.refused(self.layout(SUB_PATIO, 0, sub={'ported': True, 'subsonic_hpf_hz': 25}), 'fb_hz')

    def test_sub_must_say_if_it_is_ported(self):
        self.refused(self.layout(SUB_PATIO, 0, sub=None), 'ported')

    def test_sealed_sub_needs_no_subsonic_filter(self):
        plan = kit.plan_layout(self.layout(SUB_PATIO, 0, sub={'ported': False}))
        self.assertNotIn('zone1_subsonic', plan['camilladsp']['filters'])

    def test_outdoor_highpass_is_mandatory(self):
        for bad in (None, 40.0):
            with self.subTest(bad=bad):
                self.refused(self.layout(TWO_BAY, 1, outdoor_highpass_hz=bad), 'outdoor_highpass_hz')

    def test_evening_needs_80_hz(self):
        self.refused(self.layout(CURFEW, 1, outdoor_highpass_hz=70.0), 'at least 80 Hz')

    def test_unknown_kind_is_refused(self):
        self.refused(self.layout(TWO_BAY, 1, kind='balcony'), 'indoor or outdoor')

    def test_incomplete_layouts_are_refused(self):
        self.refused({}, 'not complete')
        self.refused(self.layout(zones=[]), 'at least one')

    def test_safe_mark_does_not_skip_a_check(self):
        self.refused(self.layout(BOOST, safe=True), 'boost')


class Config(Case):
    def configs(self):
        for name, plan in self.plans.items():
            yield name, plan, kit.READER.parse_config(kit.to_yaml(plan), '.yml')[0]

    def test_yaml_reads_back_as_the_same_configuration(self):
        for name, plan, config in self.configs():
            with self.subTest(name):
                self.assertEqual(config, plan['camilladsp'])

    def test_every_output_ends_with_its_only_limiter(self):
        for name, plan, config in self.configs():
            for step in config['pipeline'][1:]:
                kinds = [config['filters'][item]['type'] for item in step['names']]
                with self.subTest(name, channels=step['channels']):
                    self.assertEqual((kinds[-1], kinds.count('Limiter')), ('Limiter', 1))

    def test_every_filter_is_used(self):
        for name, plan, config in self.configs():
            used = {item for step in config['pipeline'][1:] for item in step['names']}
            with self.subTest(name):
                self.assertEqual(used, set(config['filters']))

    def test_every_zone_output_is_routed_once(self):
        for name, plan, config in self.configs():
            routed = [row['dest'] for row in config['mixers'][kit.MIXER]['mapping']]
            wanted = sorted(channel for zone in plan['zones'] for channel in zone['channels'])
            with self.subTest(name):
                self.assertEqual(routed, wanted)
                self.assertEqual(sorted(step['channels'][0] for step in config['pipeline'][1:]), wanted)

    def test_mixer_matches_the_dac(self):
        for name, plan, config in self.configs():
            mixer = config['mixers'][kit.MIXER]
            with self.subTest(name):
                self.assertEqual(mixer['channels'], {'in': 2, 'out': plan['dac_channels']})
                self.assertEqual(config['devices']['playback']['channels'], plan['dac_channels'])
                self.assertEqual(len(mixer['labels']), plan['dac_channels'])

    def test_left_and_right_sources(self):
        mapping = self.plans[TWO_BAY]['camilladsp']['mixers'][kit.MIXER]['mapping']
        self.assertEqual([row['sources'] for row in mapping], [[{'channel': index % 2, 'gain': 0}] for index in range(4)])

    def test_sub_gets_half_of_each_side(self):
        row = self.plans[SUB_PATIO]['camilladsp']['mixers'][kit.MIXER]['mapping'][2]
        self.assertEqual(row, {'dest': 2, 'sources': [{'channel': 0, 'gain': -6.02}, {'channel': 1, 'gain': -6.02}]})

    def test_sub_chain(self):
        config = self.plans[SUB_PATIO]['camilladsp']
        names = config['pipeline'][3]['names']
        self.assertEqual(names, ['zone1_subsonic', 'zone1_sub_lowpass', 'zone1_limiter'])
        self.assertEqual(config['filters']['zone1_subsonic']['parameters']['freq'], 21.0)

    def test_patio_chain(self):
        config = self.plans[CURFEW]['camilladsp']
        self.assertEqual(config['pipeline'][3]['names'],
                         ['zone2_outdoor_highpass', 'zone2_trim', 'zone2_delay', 'zone2_limiter'])
        self.assertEqual(config['filters']['zone2_outdoor_highpass']['parameters']['freq'], 80.0)
        self.assertEqual(config['filters']['zone2_trim']['parameters']['gain'], -9.0)

    def test_no_gain_is_positive(self):
        for name, plan, config in self.configs():
            gains = [item['parameters'].get('gain', 0) for item in config['filters'].values()]
            gains += [source['gain'] for row in config['mixers'][kit.MIXER]['mapping'] for source in row['sources']]
            with self.subTest(name):
                self.assertLessEqual(max(gains), 0)

    def test_devices_are_placeholders(self):
        for name, plan, config in self.configs():
            with self.subTest(name):
                self.assertEqual(config['devices']['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
                self.assertEqual(config['devices']['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_hostile_names_stay_text(self):
        layout = self.layout(TWO_BAY, 1, name='Patio: "x"\nfilters: {} # y')
        layout['name'] = 'a\ndevices: {}'
        plan = kit.plan_layout(layout)
        self.assertEqual(kit.READER.parse_config(kit.to_yaml(plan), '.yml')[0], plan['camilladsp'])

    def test_linter_problems_are_a_refusal(self):
        plan = copy.deepcopy(self.plans[TWO_BAY])
        plan['camilladsp']['pipeline'][1]['names'].remove('zone1_limiter')
        with self.assertRaisesRegex(kit.PlanError, 'linter'):
            kit.lint_yaml(kit.to_yaml(plan), plan)


class Command(Case):
    def emitted(self, name):
        result = run('--sample', name, '--emit-safe-yaml')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return kit.READER.parse_config(result.stdout, '.yml')[0]

    def clean(self, name, **options):
        report = kit.dsp_linter.lint_dsp_config(self.emitted(name), **options)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_two_bay_yaml_is_clean(self):
        self.clean(TWO_BAY, speaker_mode='stereo')

    def test_sub_patio_yaml_is_clean(self):
        self.clean(SUB_PATIO, speaker_mode='2.1', ported_sub_channels=[2], port_tuning_hz=28.0)

    def test_three_zone_yaml_is_clean(self):
        self.clean(THREE_ZONE, speaker_mode='stereo')

    def test_curfew_yaml_is_clean(self):
        self.clean(CURFEW, speaker_mode='stereo')

    def test_planner_lints_the_sub_as_ported(self):
        self.assertEqual(self.plans[SUB_PATIO]['lint']['options'], {'ported_sub_channels': [2], 'port_tuning_hz': 28.0})

    def test_each_safe_sample_exits_0(self):
        for name in SAFE:
            with self.subTest(name):
                result = run('--sample', name)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'PASS  {name}', result.stdout)

    def test_all(self):
        result = run('--all')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PASS: 4 of 4 layouts', result.stdout)

    def test_default_is_all(self):
        self.assertEqual(run().stdout, run('--all').stdout)

    def refused_sample(self, name, reason):
        for extra in ((), ('--json',), ('--emit-safe-yaml',)):
            with self.subTest(extra=extra):
                result = run('--sample', name, *extra)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('REFUSED', result.stderr)
                self.assertIn(reason, result.stderr)

    def test_boost_sample_exits_2(self):
        self.refused_sample(BOOST, 'cut-only')

    def test_long_delay_sample_exits_2(self):
        self.refused_sample(LONG_DELAY, '20 ms')

    def test_long_play_sample_exits_2(self):
        self.refused_sample(LONG_PLAY, '240')

    def refused_flag(self, flag):
        for arguments in ((flag,), ('--sample', TWO_BAY, flag), (flag, '--list')):
            with self.subTest(arguments):
                result = run(*arguments)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn(f'REFUSED {flag}', result.stderr)

    def test_positive_trim_flag_exits_2(self):
        self.refused_flag('--allow-positive-trim')

    def test_delay_flag_exits_2(self):
        self.refused_flag('--allow-delay-over-20ms')

    def test_play_cap_flag_exits_2(self):
        self.refused_flag('--allow-exceed-play-cap')

    def test_limiter_flag_exits_2(self):
        self.refused_flag('--bypass-limiter')

    def test_unknown_sample_exits_2(self):
        result = run('--sample', 'no_such_layout')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('unknown layout', result.stderr)

    def test_unknown_option_exits_2(self):
        self.assertEqual(run('--louder').returncode, 2)

    def test_list(self):
        result = run('--list')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], [*SAFE, *UNSAFE])

    def test_list_json(self):
        layouts = json.loads(run('--list', '--json').stdout)['layouts']
        self.assertEqual({layout['name']: layout['safe'] for layout in layouts},
                         {**dict.fromkeys(SAFE, True), **dict.fromkeys(UNSAFE, False)})

    def test_json(self):
        data = json.loads(run('--json').stdout)
        self.assertEqual((data['ok'], data['applied'], data['count']), (True, False, 4))
        self.assertEqual([plan['name'] for plan in data['plans']], list(SAFE))
        self.assertNotIn('yaml', data['plans'][0])

    def test_json_with_yaml(self):
        plan, = json.loads(run('--sample', CURFEW, '--json', '--emit-safe-yaml').stdout)['plans']
        self.assertEqual(kit.READER.parse_config(plan['yaml'], '.yml')[0], plan['camilladsp'])

    def test_emit_all_gives_four_documents(self):
        documents = run('--emit-safe-yaml').stdout.split('---\n')[1:]
        self.assertEqual(len(documents), 4)
        for name, document in zip(SAFE, documents):
            with self.subTest(name):
                self.assertEqual(kit.READER.parse_config(document, '.yml')[0], self.plans[name]['camilladsp'])

    def test_other_directory_and_no_files_written(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run('--all', cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = DOC.read_text(encoding='utf-8')

    def test_no_link_to_the_disabled_forum(self):
        for path in (DOC, SCRIPT, LAYOUTS):
            with self.subTest(path.name):
                self.assertNotIn('/' + 'discussions', path.read_text(encoding='utf-8').lower())

    def test_calls_to_action(self):
        for target in ('https://github.com/blankenshipz/garage-audio/issues',
                       'https://github.com/blankenshipz/garage-audio/pulls', '../CONTRIBUTING.md'):
            with self.subTest(target):
                self.assertIn(f']({target})', self.doc)

    def test_kit_is_linked(self):
        for name in (SCRIPT.name, LAYOUTS.name):
            with self.subTest(name):
                self.assertIn(f'](../examples/patio-zone-kit/{name})', self.doc)

    def test_relative_links_resolve(self):
        links = [link for link in re.findall(r'\]\(([^)\s]+)\)', self.doc) if not link.startswith(('http', '#'))]
        self.assertGreater(len(links), 5)
        for link in links:
            with self.subTest(link):
                self.assertTrue((DOC.parent / link.split('#')[0]).is_file())

    def test_mcp_tool_counts(self):
        self.assertIn('| Garage Audio MCP | 116 |', self.doc)
        self.assertIn('| 197, of which 136 read-only |', self.doc)
        self.assertRegex(self.doc, r'\[Remote MCP\]\(remote-mcp\.md\) \| 3 \|')

    def test_named_tools_exist(self):
        from garage_audio.capability_registry import REGISTRY
        from garage_audio.ops_mcp.tools import TOOL_NAMES
        named = set(re.findall(r'`((?:audio|dsp|scene|schedule)_[a-z_]+)`', self.doc))
        self.assertGreaterEqual(len(named), 6)
        self.assertEqual(named - set(REGISTRY.names()) - set(TOOL_NAMES), set())

    def test_every_layout_and_option_is_described(self):
        for name in (*SAFE, *UNSAFE, *kit.REFUSED_FLAGS, '--all', '--list', '--sample', '--json', '--emit-safe-yaml'):
            with self.subTest(name):
                self.assertIn(name, self.doc)

    def test_numbers_match_the_planner(self):
        layouts = kit.load_layouts()
        for name in SAFE:
            patio = kit.plan_layout(layouts[name])['zones'][-1]
            row = next(line for line in self.doc.splitlines() if line.startswith(f'| `{name}`'))
            with self.subTest(name):
                self.assertIn(f"{patio['delay_ms']:.2f} ms", row)
                self.assertIn(f"{patio['boundary']['spl_dba']:.1f} dBA", row)

    def test_formulas_and_diagram(self):
        for text in ('```mermaid', '1000 * distance_offset_m / 343', '20 * log10(boundary_distance_m)', '6.86 m'):
            with self.subTest(text):
                self.assertIn(text, self.doc)

    def test_wiring_and_safety_topics(self):
        for text in ('IP65', '12 AWG', 'direct-burial', 'CL3', '80 Hz high-pass', 'Never boost', '-12 to -0.1 dBFS',
                     '240 minutes', 'can just make changes'):
            with self.subTest(text):
                self.assertIn(text, self.doc)

    def test_says_that_the_play_cap_does_not_reach_your_own_camilladsp(self):
        self.assertIn('**Not enforced: add your own stop**', self.doc)


class Repository(unittest.TestCase):
    def test_registered_in_the_runner(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests, = (ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == 'TESTS' for target in node.targets))
        self.assertIn('patio_zone_kit.py', tests)

    def test_no_host_values(self):
        # Assembled here, so that this file does not contain what it looks for.
        banned = re.compile('|'.join(('za' + 'ch', 'garage-' + 'server', r'192\.168\.', '/ho' + 'me/', '/Us' + 'ers/',
                                      r'\.ts\.' + 'net')), re.I)
        for path in (SCRIPT, LAYOUTS, DOC, Path(__file__)):
            with self.subTest(path.name):
                text = path.read_text(encoding='utf-8').replace(r"192\.168\.", '')
                self.assertIsNone(banned.search(text))

    def test_planner_imports_only_the_standard_library_and_the_linter(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual({name for name in modules if name.split('.')[0] not in sys.stdlib_module_names}, {'garage_audio'})


if __name__ == '__main__':
    unittest.main()
