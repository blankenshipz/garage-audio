"""The crossover advisor: tweeter floor, polarity, cut-only trims, sub alignment and the plan audit.

Standard library only. No device, sound, file output or network.
"""
import ast
import copy
import json
import math
from pathlib import Path
import re
import unittest

from garage_audio import audio_config, crossover_advisor as ca
from garage_audio.audio_measure import HARD_CAP_DBFS, IDENTIFY_MAX_DBFS
from garage_audio.capability_registry import PLAY_CAP_SECONDS

ROOT = Path(__file__).resolve().parents[1]
MODULE, DOC = ROOT / 'garage_audio/crossover_advisor.py', ROOT / 'docs/crossover-advisor.md'
SUB = {'name': 'test sub', 'fs_hz': 30, 'sensitivity_db': 90, 'f_low_hz': 30, 'f_high_hz': 150}
NAN, INF = float('nan'), float('inf')


def tweeter(**changes):
    return {'fs_hz': 900, 'sensitivity_db': 90, 'f_low_hz': 800, 'f_high_hz': 20000, **changes}


def every_plan():
    for topology in ca.TOPOLOGIES:
        for slope in ca.SLOPES:
            for sub in ('sealed-sub-12', 'ported-sub-15') if topology in ca.SUB_TOPOLOGIES else (None,):
                yield (topology, slope, sub), ca.advise_crossover(topology, slope=slope, sub_driver=sub)


class PolicyConstants(unittest.TestCase):
    def test_limits_equal_the_ones_the_project_enforces(self):
        self.assertEqual(ca.TWEETER_HPF_FLOOR_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual(ca.TWEETER_HPF_MAX_HZ, audio_config.TWEETER_HIGHPASS_MAX_HZ)
        self.assertEqual(ca.TRIM_FLOOR_DB, audio_config.ALIGNMENT_LIMITS['trim_db'][0])
        self.assertEqual(ca.MAX_STORED_DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'][1])
        self.assertEqual(ca.MEASUREMENT_CEILING_DBFS, HARD_CAP_DBFS)
        self.assertEqual(ca.IDENTIFY_CEILING_DBFS, IDENTIFY_MAX_DBFS)
        self.assertEqual(ca.MAX_PLAY_MINUTES * 60, PLAY_CAP_SECONDS)

    def test_module_imports_only_math(self):
        imported = [node for node in ast.walk(ast.parse(MODULE.read_text()))
                    if isinstance(node, (ast.Import, ast.ImportFrom))]
        self.assertEqual([alias.name for node in imported for alias in node.names], ['math'])


class Drivers(unittest.TestCase):
    def test_every_archetype_resolves_and_is_complete(self):
        roles = {kind: role for role, kind in ca.ROLE_KIND.items()}
        self.assertEqual(set(ca.DRIVER_PRESETS), {'bookshelf-6.5', 'garage-pa-10', 'dome-tweeter-1in',
                                                 'compression-driver-1in', 'sealed-sub-12', 'ported-sub-15'})
        for name, preset in ca.DRIVER_PRESETS.items():
            with self.subTest(name=name):
                specs = ca.resolve_driver(name, roles[preset['kind']])
                self.assertEqual(specs, {**preset, 'assumed': []})
                self.assertEqual(name, preset['name'])
                self.assertLess(specs['f_low_hz'], specs['f_high_hz'])
                self.assertEqual('port_tuning_hz' in preset, preset.get('enclosure') == 'ported')

    def test_every_combination_of_archetypes_gives_a_safe_plan(self):
        names = {kind: [n for n, p in ca.DRIVER_PRESETS.items() if p['kind'] == kind] for kind in ca.ROLE_KIND.values()}
        for main in names['woofer']:
            for high in names['tweeter']:
                for sub in names['sub']:
                    with self.subTest(main=main, tweeter=high, sub=sub):
                        plan = ca.advise_crossover('biamp-2way-sub', main_driver=main, tweeter_driver=high, sub_driver=sub)
                        self.assertEqual(plan['warnings'] and [w for w in plan['warnings'] if 'ripple' not in w], [])
                        self.assertTrue(ca.audit_crossover_plan(plan)['safe'])

    def test_none_is_the_default_of_the_role(self):
        for role, name in ca.ROLE_DEFAULT.items():
            self.assertEqual(ca.resolve_driver(None, role)['name'], name)

    def test_presets_cannot_be_changed_through_a_result(self):
        before = copy.deepcopy(ca.DRIVER_PRESETS)
        ca.resolve_driver('dome-tweeter-1in', 'tweeter')['fs_hz'] = 1
        ca.advise_crossover('biamp-2way')['drivers']['tweeter']['fs_hz'] = 1
        self.assertEqual(ca.DRIVER_PRESETS, before)

    def test_missing_values_are_assumed_and_reported(self):
        plan = ca.advise_crossover('2.0', main_driver={'sensitivity_db': 88})
        self.assertEqual(plan['drivers']['main']['assumed'], ['fs_hz', 'f_low_hz', 'f_high_hz'])
        self.assertIn('f_low_hz, f_high_hz', plan['warnings'][0])

    def test_a_missing_resonance_is_never_guessed(self):
        self.assertIsNone(ca.resolve_driver({}, 'tweeter')['fs_hz'])

    def test_a_misspelled_key_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'unknown key'):
            ca.resolve_driver({'fs': 900}, 'tweeter')

    def test_a_driver_of_the_wrong_kind_is_refused(self):
        for driver in ('sealed-sub-12', {'kind': 'sub'}):
            with self.subTest(driver=driver), self.assertRaises(ValueError):
                ca.resolve_driver(driver, 'tweeter')

    def test_a_custom_sub_must_state_its_enclosure(self):
        for extra in ({}, {'enclosure': 'horn'}, {'enclosure': 'ported'}, {'enclosure': 'sealed', 'port_tuning_hz': 30}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                ca.resolve_driver({**SUB, **extra}, 'sub')

    def test_invalid_specs(self):
        for driver in (5, ['x'], 'no-such-driver', {'fs_hz': True}, {'fs_hz': '900'}, {'fs_hz': NAN}, {'fs_hz': 0},
                       {'fs_hz': 10 ** 400}, {'sensitivity_db': -INF}, {'f_low_hz': 5000, 'f_high_hz': 3000},
                       {'name': ''}, {'name': 'x' * 65}, {'name': 'a\nb'}, {3: 4}):
            with self.subTest(driver=str(driver)[:40]), self.assertRaises(ValueError):
                ca.resolve_driver(driver, 'tweeter')


class Topologies(unittest.TestCase):
    def check(self, topology, bands, crossovers):
        plan = ca.advise_crossover(topology)
        self.assertEqual((plan['topology'], plan['slope']), (topology, 'LR4'))
        for key in ('bands', 'trims_db', 'channels', 'drivers'):
            self.assertEqual(set(plan[key]), bands)
        self.assertEqual(set(plan['crossovers']), crossovers)
        return plan

    def test_stereo_has_no_crossover(self):
        plan = self.check('2.0', {'main'}, set())
        self.assertEqual((plan['junctions'], plan['bands']['main']), ({}, ['main_trim']))
        self.assertEqual(set(plan['response']['sum_db']), {0.0})

    def test_one_sub(self):
        plan = self.check('2.1', {'main', 'sub'}, {'main_sub_hz'})
        self.assertEqual((plan['crossovers']['main_sub_hz'], plan['channels']['sub']), (80.0, ['mono']))

    def test_two_subs(self):
        self.assertEqual(self.check('2.2', {'main', 'sub'}, {'main_sub_hz'})['channels']['sub'], ['left', 'right'])

    def test_biamp(self):
        self.check('biamp-2way', {'main', 'tweeter'}, {'tweeter_hz'})

    def test_biamp_with_sub(self):
        plan = self.check('biamp-2way-sub', {'main', 'tweeter', 'sub'}, {'tweeter_hz', 'main_sub_hz'})
        self.assertEqual(plan['bands']['main'], ['main_highpass', 'main_lowpass', 'main_trim'])

    def test_drivers_a_topology_does_not_have_are_refused(self):
        for topology, arguments in (('2.1', {'tweeter_driver': 'dome-tweeter-1in'}), ('2.0', {'requested_tweeter_hz': 2000}),
                                    ('2.0', {'sub_driver': 'sealed-sub-12'}), ('biamp-2way', {'requested_main_sub_hz': 80})):
            with self.subTest(topology=topology), self.assertRaises(ValueError):
                ca.advise_crossover(topology, **arguments)

    def test_every_plan_is_json_and_passes_the_audit(self):
        for label, plan in every_plan():
            with self.subTest(label=label):
                self.assertEqual(json.loads(json.dumps(plan, allow_nan=False)), plan)
                self.assertEqual(ca.audit_crossover_plan(plan)['violations'], [])

    def test_same_input_gives_the_same_plan(self):
        self.assertEqual(ca.advise_crossover('biamp-2way-sub'), ca.advise_crossover('biamp-2way-sub'))


class TweeterProtection(unittest.TestCase):
    def advise(self, requested=None, driver=None, **options):
        return ca.advise_crossover('biamp-2way', requested_tweeter_hz=requested, tweeter_driver=driver, **options)

    def test_a_request_below_the_policy_floor_is_raised_and_recorded(self):
        plan = self.advise(500, tweeter(fs_hz=300))
        self.assertEqual(plan['crossovers']['tweeter_hz'], 800)
        self.assertEqual(len(plan['safety_enforced']), 1)
        self.assertIn('500 Hz', plan['safety_enforced'][0])
        self.assertIn(plan['safety_enforced'][0], plan['warnings'])

    def test_twice_the_resonance_wins_over_the_policy_floor(self):
        for fs, floor in ((800, 1600), (900, 1800), (400, 800), (400.5, 801), (1234.567, 2469.134)):
            with self.subTest(fs=fs):
                plan = self.advise(700, tweeter(fs_hz=fs))
                self.assertEqual(plan['safety_checks']['tweeter_hpf_floor_hz'], floor)
                self.assertEqual(plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'], floor)

    def test_no_request_ever_gives_a_corner_below_the_floor(self):
        for fs in (None, 100, 500, 900, 1300):
            for requested in (None, .001, 20, 799.999, 800, 1000, 1799.9, 1800, 2500, 8000):
                with self.subTest(fs=fs, requested=requested):
                    plan = self.advise(requested, tweeter(fs_hz=fs))
                    floor = max(800, 2 * (fs or 0))
                    self.assertGreaterEqual(plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'], floor)
                    self.assertEqual(plan['safety_checks']['tweeter_hpf_hz'], plan['crossovers']['tweeter_hz'])
                    self.assertEqual(bool(plan['safety_enforced']), requested is not None and requested < floor)

    def test_a_safe_request_is_kept(self):
        plan = self.advise(2222.5)
        self.assertEqual((plan['crossovers']['tweeter_hz'], plan['safety_enforced']), (2222.5, []))

    def test_unknown_resonance_warns(self):
        self.assertIn('fs_hz', self.advise(2000, tweeter(fs_hz=None))['warnings'][0])

    def test_less_driver_data_never_lowers_the_floor(self):
        for driver, floor in (({}, 1800), ({'f_low_hz': 2200}, 2200), ({'f_low_hz': 500}, 800), ({'fs_hz': None}, 1800)):
            for requested in (100, 800, None):
                with self.subTest(driver=driver, requested=requested):
                    plan = self.advise(requested, driver)
                    self.assertEqual(plan['safety_checks']['tweeter_hpf_floor_hz'], floor)
                    self.assertGreaterEqual(plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'], floor)
                    self.assertEqual(bool(plan['safety_enforced']), requested is not None and requested < floor)
                    self.assertTrue(ca.audit_crossover_plan(plan)['safe'])
        self.assertEqual(self.advise(100, {})['crossovers']['tweeter_hz'], 1800)

    def test_twelve_db_slopes_are_allowed_with_a_warning(self):
        for slope in ca.SLOPES:
            self.assertEqual(any('dB/octave' in text for text in self.advise(slope=slope)['warnings']),
                             slope in ('LR2', 'BW2'))
        self.assertGreaterEqual(min(6 * order for _, order in ca.SLOPES.values()), ca.MIN_TWEETER_SLOPE_DB)

    def test_a_corner_outside_the_usable_ranges_warns(self):
        self.assertIn('above the woofer', ' '.join(self.advise(5000)['warnings']))
        self.assertIn('below the tweeter', ' '.join(self.advise(2000, tweeter(f_low_hz=2500))['warnings']))

    def test_a_corner_above_the_limit_is_refused(self):
        for requested, driver in ((8001, None), (7000, tweeter(f_high_hz=6000)), (None, tweeter(fs_hz=4001))):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                self.advise(requested, driver)

    def test_drivers_that_cannot_meet_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'impossible overlap'):
            self.advise(None, tweeter(fs_hz=1600))

    def test_topologies_without_a_tweeter_output_report_the_policy_floor(self):
        for topology in ('2.0', '2.1', '2.2'):
            checks = ca.advise_crossover(topology)['safety_checks']
            self.assertEqual((checks['tweeter_hpf_floor_hz'], checks['tweeter_hpf_hz']), (800, None))

    def test_safety_checks(self):
        self.assertEqual(self.advise(2000)['safety_checks'], {
            'tweeter_hpf_floor_hz': 1800, 'tweeter_hpf_hz': 2000, 'cut_only_trims': True, 'limiter_required': True,
            'measurement_ceiling_dbfs': -12, 'identify_ceiling_dbfs': -20, 'max_play_minutes': 240})


class Summation(unittest.TestCase):
    def junction(self, slope, topology='biamp-2way'):
        plan = ca.advise_crossover(topology, slope=slope)
        return plan, next(iter(plan['junctions'].values()))

    def test_level_and_phase_at_the_corner(self):
        for slope, level in (('LR2', -6.02), ('LR4', -6.02), ('LR8', -6.02), ('BW2', -3.01), ('BW4', -3.01)):
            with self.subTest(slope=slope):
                low, high = (ca.filter_response(slope, kind, 1000, 1000) for kind in ('lowpass', 'highpass'))
                for value in (low, high):
                    self.assertAlmostEqual(20 * math.log10(abs(value)), level, 2)
                self.assertAlmostEqual((high / low).real, -1 if slope.endswith('2') else 1, 9)

    def test_filters_fall_at_their_nominal_slope(self):
        for slope, (_, order) in ca.SLOPES.items():
            drop = abs(ca.filter_response(slope, 'highpass', 1000, 10)) / abs(ca.filter_response(slope, 'highpass', 1000, 20))
            self.assertAlmostEqual(-20 * math.log10(drop), 6.02 * order, 1)

    def test_lr2_nulls_in_normal_and_is_flat_in_inverted_polarity(self):
        for topology in ('biamp-2way', '2.1'):
            plan, junction = self.junction('LR2', topology)
            self.assertEqual(junction['recommended_polarity'], 'inverted')
            self.assertGreater(junction['normal']['max_phase_dip_db'], 40)
            self.assertGreater(junction['normal']['summed_ripple_db'], 40)
            self.assertLess(junction['inverted']['summed_ripple_db'], .01)
            trim = plan['camilladsp_filters'][junction['polarity_band'] + '_trim']
            self.assertTrue(trim['parameters']['inverted'])

    def test_lr4_and_lr8_are_flat_in_normal_polarity(self):
        for slope in ('LR4', 'LR8'):
            plan, junction = self.junction(slope)
            self.assertEqual(junction['recommended_polarity'], 'normal')
            self.assertLess(junction['summed_ripple_db'], .01)
            self.assertGreater(junction['inverted']['max_phase_dip_db'], 40)
            self.assertFalse(plan['camilladsp_filters']['tweeter_trim']['parameters']['inverted'])

    def test_bw2_nulls_in_normal_and_has_a_3_db_bump_in_inverted_polarity(self):
        # s*s = -1 at the corner, so high-pass and low-pass cancel, exactly like LR2.
        plan, junction = self.junction('BW2')
        self.assertEqual(junction['recommended_polarity'], 'inverted')
        self.assertGreater(junction['normal']['max_phase_dip_db'], 40)
        self.assertAlmostEqual(junction['inverted']['sum_at_crossover_db'], 3.01, 2)
        self.assertIn('not flat', ' '.join(plan['warnings']))

    def test_bw4_has_a_3_db_bump_in_normal_polarity(self):
        _, junction = self.junction('BW4')
        self.assertEqual(junction['recommended_polarity'], 'normal')
        self.assertAlmostEqual(junction['normal']['sum_at_crossover_db'], 3.01, 2)

    def test_junction_reports_the_recommended_polarity(self):
        for label, plan in every_plan():
            for junction in plan['junctions'].values():
                best = junction[junction['recommended_polarity']]
                with self.subTest(label=label):
                    for key in ('summed_ripple_db', 'max_phase_dip_db'):
                        self.assertEqual(junction[key], best[key])

    def test_the_subsonic_filter_changes_the_sum(self):
        sealed, ported = (ca.advise_crossover('2.1', sub_driver=name)['junctions']['main_sub']
                          for name in ('sealed-sub-12', 'ported-sub-15'))
        self.assertGreater(ported['summed_ripple_db'], sealed['summed_ripple_db'] + .5)

    def test_response_grid(self):
        response = ca.advise_crossover('biamp-2way-sub')['response']
        self.assertEqual((response['freq_hz'][0], response['freq_hz'][-1]), (20, 20000))
        self.assertEqual({len(response['freq_hz']), len(response['sum_db'])}, {200})
        self.assertEqual({len(values) for values in response['bands_db'].values()}, {200})
        self.assertLess(max(map(abs, response['sum_db'])), .1)
        self.assertLess(response['bands_db']['tweeter'][0], -70)


class Trims(unittest.TestCase):
    def test_trims_never_boost(self):
        for main in (50, 80.04, 86, 99.96, 130):
            for high in (50, 86.05, 107, 130):
                for sub in (70, 86, 110):
                    plan = ca.advise_crossover('biamp-2way-sub', main_driver={'sensitivity_db': main},
                                               tweeter_driver=tweeter(sensitivity_db=high),
                                               sub_driver={**SUB, 'enclosure': 'sealed', 'sensitivity_db': sub})
                    with self.subTest(main=main, tweeter=high, sub=sub):
                        self.assertEqual(max(plan['trims_db'].values()), 0)
                        for band, trim in plan['trims_db'].items():
                            self.assertEqual(plan['camilladsp_filters'][band + '_trim']['parameters']['gain'], trim)
                            self.assertAlmostEqual(trim, min(main, high, sub) - {'main': main, 'tweeter': high, 'sub': sub}[band],
                                                   delta=.051)

    def test_louder_drivers_come_down_to_the_least_sensitive(self):
        plan = ca.advise_crossover('biamp-2way', main_driver='garage-pa-10', tweeter_driver='compression-driver-1in')
        self.assertEqual(plan['trims_db'], {'main': 0, 'tweeter': -12})

    def test_no_negative_zero(self):
        self.assertNotIn('-0.0', json.dumps(ca.advise_crossover('2.0')))

    def test_a_very_large_cut_warns(self):
        plan = ca.advise_crossover('biamp-2way', main_driver={'sensitivity_db': 80}, tweeter_driver=tweeter(sensitivity_db=110))
        self.assertIn('amplifier gain', ' '.join(plan['warnings']))


class Subwoofer(unittest.TestCase):
    def test_ported_sub_gets_a_subsonic_filter_below_the_port_tuning(self):
        for tuning in (10, 18.3, 35, 45):
            for topology in ca.SUB_TOPOLOGIES:
                with self.subTest(tuning=tuning, topology=topology):
                    plan = ca.advise_crossover(topology, sub_driver={**SUB, 'enclosure': 'ported', 'port_tuning_hz': tuning})
                    self.assertEqual(plan['bands']['sub'][0], 'sub_subsonic')
                    parameters = plan['camilladsp_filters']['sub_subsonic']['parameters']
                    self.assertEqual((parameters['type'], parameters['order']), ('ButterworthHighpass', 4))
                    self.assertLess(parameters['freq'], tuning)
                    self.assertAlmostEqual(parameters['freq'], .7 * tuning, delta=.11)
                    self.assertEqual(plan['subsonic_hpf_hz'], parameters['freq'])

    def test_sealed_sub_gets_none_and_an_explanation(self):
        plan = ca.advise_crossover('2.1')
        self.assertIsNone(plan['subsonic_hpf_hz'])
        self.assertNotIn('sub_subsonic', plan['camilladsp_filters'])
        self.assertIn('sealed', ' '.join(plan['notes']))

    def test_requests_are_bounded_by_both_drivers(self):
        for requested, expected in ((20, 60), (100, 100), (400, 150)):
            plan = ca.advise_crossover('2.1', main_driver='garage-pa-10', requested_main_sub_hz=requested)
            self.assertEqual(plan['crossovers']['main_sub_hz'], expected)
            self.assertEqual(bool(plan['warnings']), requested != expected)

    def test_a_small_main_raises_the_default(self):
        plan = ca.advise_crossover('2.1', main_driver={'f_low_hz': 110, 'f_high_hz': 3000})
        self.assertEqual(plan['crossovers']['main_sub_hz'], 110)

    def test_drivers_that_cannot_meet_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'impossible overlap'):
            ca.advise_crossover('2.1', main_driver={'f_low_hz': 200, 'f_high_hz': 3000})

    def test_a_woofer_band_under_one_octave_is_refused(self):
        sub = {**SUB, 'enclosure': 'sealed', 'f_high_hz': 1500}
        with self.assertRaisesRegex(ValueError, 'one octave'):
            ca.advise_crossover('biamp-2way-sub', sub_driver=sub, requested_main_sub_hz=1000, requested_tweeter_hz=1800)


class Payload(unittest.TestCase):
    def test_filters_have_the_camilladsp_form(self):
        for (topology, slope, sub), plan in every_plan():
            family, order = ca.SLOPES[slope]
            for name, entry in plan['camilladsp_filters'].items():
                with self.subTest(topology=topology, slope=slope, sub=sub, name=name):
                    self.assertEqual(set(entry), {'type', 'parameters'})
                    parameters = entry['parameters']
                    if entry['type'] == 'Gain':
                        self.assertEqual(set(parameters), {'gain', 'inverted', 'mute'})
                        self.assertIs(type(parameters['inverted']), bool)
                        self.assertIs(parameters['mute'], False)
                        self.assertLessEqual(parameters['gain'], 0)
                        continue
                    self.assertEqual((entry['type'], set(parameters)), ('BiquadCombo', {'type', 'freq', 'order'}))
                    if name != 'sub_subsonic':
                        kind = 'Highpass' if name.endswith('highpass') else 'Lowpass'
                        self.assertEqual((parameters['type'], parameters['order']), (family + kind, order))

    def test_bands_use_every_filter_once(self):
        for label, plan in every_plan():
            with self.subTest(label=label):
                used = [name for names in plan['bands'].values() for name in names]
                self.assertEqual(sorted(used), sorted(plan['camilladsp_filters']))

    def test_the_tweeter_band_starts_with_its_highpass(self):
        self.assertEqual(ca.advise_crossover('biamp-2way')['bands']['tweeter'], ['tweeter_highpass', 'tweeter_trim'])


class InvalidAdvice(unittest.TestCase):
    def test_topology_and_slope(self):
        for topology in ('5.1', '', None, 2.0, ['2.0']):
            with self.subTest(topology=topology), self.assertRaisesRegex(ValueError, 'topology'):
                ca.advise_crossover(topology)
        for slope in ('LR6', 'BW1', 'lr4', None, 4, ['LR4']):
            with self.subTest(slope=slope), self.assertRaisesRegex(ValueError, 'slope'):
                ca.advise_crossover('2.0', slope=slope)

    def test_frequencies(self):
        for value in (0, -80, NAN, INF, -INF, True, False, '80', [80], 1j, 10 ** 400):
            for key in ('requested_main_sub_hz', 'requested_tweeter_hz'):
                with self.subTest(key=key, value=str(value)[:20]), self.assertRaisesRegex(ValueError, key):
                    ca.advise_crossover('biamp-2way-sub', **{key: value})

    def test_sample_rate(self):
        for value in (0, -1, 7999, 768001, 44100.5, NAN, True, '48000', None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'sample_rate_hz'):
                ca.advise_crossover('2.0', sample_rate_hz=value)

    def test_corner_at_or_above_nyquist(self):
        with self.assertRaisesRegex(ValueError, 'half the sample rate'):
            ca.advise_crossover('biamp-2way', requested_tweeter_hz=4000, sample_rate_hz=8000)
        with self.assertRaisesRegex(ValueError, 'half the sample rate'):
            ca.advise_crossover('biamp-2way', main_driver={'f_high_hz': 8000}, sample_rate_hz=8000,
                                tweeter_driver=tweeter(f_low_hz=4500))


class Alignment(unittest.TestCase):
    def test_the_closer_source_is_delayed(self):
        for main, sub, source in ((3, 2, 'sub'), (2, 3, 'main'), (2, 2, 'none')):
            with self.subTest(main=main, sub=sub):
                result = ca.advise_subwoofer_alignment(main, sub, 80)
                self.assertEqual(result['delay_source'], source)
                self.assertAlmostEqual(result['delay_ms'], abs(main - sub) / 343 * 1000, 3)
                self.assertEqual(result['recommended_polarity'], 'normal')
                self.assertEqual(result['phase_error_after_deg'], 0)

    def test_flight_time_wavelength_and_phase(self):
        result = ca.advise_subwoofer_alignment(3.43, 1.715, 100)
        self.assertEqual((result['main_time_of_flight_ms'], result['sub_time_of_flight_ms']), (10, 5))
        self.assertEqual((result['wavelength_m'], result['path_phase_shift_deg']), (3.43, 180))
        self.assertEqual((result['phase_error_before_deg'], result['summation_loss_before_db']), (180, ca.SILENCE_DB))
        self.assertEqual(result['summation_loss_after_db'], 0)

    def test_speed_of_sound(self):
        self.assertEqual(ca.advise_subwoofer_alignment(4, 0.5, 80, speed_of_sound_mps=350)['delay_ms'], 10)

    def test_measured_phase_chooses_polarity_and_fine_delay(self):
        # phase of the sub relative to the main: polarity, who gets the fine delay, for how many degrees
        for measured, polarity, source, degrees in (
                (0, 'normal', 'none', 0), (45, 'normal', 'sub', 45), (-45, 'normal', 'main', 45), (90, 'normal', 'sub', 90),
                (180, 'inverted', 'none', 0), (-180, 'inverted', 'none', 0), (170, 'inverted', 'main', 10),
                (-170, 'inverted', 'sub', 10), (540, 'inverted', 'none', 0), (405, 'normal', 'sub', 45)):
            with self.subTest(measured=measured):
                result = ca.advise_subwoofer_alignment(3, 3, 100, measured_phase_diff_deg=measured)
                self.assertEqual((result['recommended_polarity'], result['fine_delay_source']), (polarity, source))
                self.assertAlmostEqual(result['fine_delay_trim_ms'], degrees / 36, 4)

    def test_the_advice_aligns_an_independent_phasor_sum(self):
        for main, sub in ((3, 2), (1.2, 4.9), (2, 2), (2, 2.01)):
            for measured in range(-180, 181, 15):
                result = ca.advise_subwoofer_alignment(main, sub, 73, measured_phase_diff_deg=measured)
                delays = result['total_delay_ms']
                turn = 2j * math.pi * 73
                phasors = [pow(math.e, -turn * (main / 343 + delays['main'] / 1000)),
                           pow(math.e, -turn * (sub / 343 + delays['sub'] / 1000) + 1j * math.radians(measured))]
                if result['recommended_polarity'] == 'inverted':
                    phasors[1] = -phasors[1]
                with self.subTest(main=main, sub=sub, measured=measured):
                    self.assertAlmostEqual(abs(sum(phasors)), 2, 5)
                    self.assertGreaterEqual(min(*delays.values(), result['delay_ms'], result['fine_delay_trim_ms']), 0)

    def test_filters(self):
        result = ca.advise_subwoofer_alignment(3, 2, 80, measured_phase_diff_deg=180)
        self.assertEqual(result['camilladsp_filters'], {
            'sub_delay': {'type': 'Delay', 'parameters': {'delay': 2.9155, 'unit': 'ms', 'subsample': True}},
            'sub_polarity': {'type': 'Gain', 'parameters': {'gain': 0, 'inverted': True, 'mute': False}}})
        self.assertEqual(ca.advise_subwoofer_alignment(3, 3, 80)['camilladsp_filters'], {})

    def test_result_is_json_and_explained(self):
        for measured in (None, 100):
            result = ca.advise_subwoofer_alignment(30, 2, 80, measured_phase_diff_deg=measured)
            self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
            self.assertIn('sub is closer', ' '.join(result['explanation']))
            self.assertIn('at most 20 ms', ' '.join(result['explanation']))

    def test_invalid_input(self):
        good = {'main_distance_m': 3, 'sub_distance_m': 2, 'crossover_hz': 80}
        for key, values in {'main_distance_m': (0, -1, 100.1, NAN, INF, True, '3', None),
                            'sub_distance_m': (0, -1, 100.1, NAN, INF, False, [2], None),
                            'crossover_hz': (0, -80, 19, 501, NAN, True, None),
                            'speed_of_sound_mps': (0, -343, 100, 1500, INF, True, None),
                            'measured_phase_diff_deg': (NAN, INF, True, '90')}.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    ca.advise_subwoofer_alignment(**{**good, key: value})


class Audit(unittest.TestCase):
    def setUp(self):
        self.plan = ca.advise_crossover('biamp-2way-sub', sub_driver='ported-sub-15')

    def unsafe(self, text, plan=None):
        result = ca.audit_crossover_plan(self.plan if plan is None else plan)
        self.assertIs(result['safe'], False)
        self.assertIn(text, ' | '.join(result['violations']))
        json.dumps(result)

    def test_good_plan(self):
        self.assertEqual(ca.audit_crossover_plan(self.plan), {'safe': True, 'violations': [], 'warnings': []})

    def test_audit_does_not_change_the_plan(self):
        before = copy.deepcopy(self.plan)
        ca.audit_crossover_plan(self.plan)
        self.assertEqual(self.plan, before)

    def test_small_hand_made_plan(self):
        plan = {'topology': 'biamp-2way', 'slope': 'LR4', 'tweeter_fs_hz': 900, 'crossovers': {'tweeter_hz': 1800},
                'bands': {'tweeter': ['hp']}, 'camilladsp_filters': {
                    'hp': {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': 1800, 'q': .7}}}}
        self.assertTrue(ca.audit_crossover_plan(plan)['safe'])
        plan['camilladsp_filters']['hp']['parameters']['type'] = 'HighpassFO'
        self.unsafe('12 dB/octave', plan)

    def test_tweeter_filter_below_the_floor(self):
        for freq in (100, 799.9, 1799):
            self.plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = freq
            self.unsafe('not at or above 1800 Hz')

    def test_stated_corner_below_the_floor(self):
        self.plan['crossovers']['tweeter_hz'] = 1700
        self.unsafe('crossovers.tweeter_hz of 1700 Hz is below')
        self.plan['crossovers']['tweeter_hz'] = 2000
        self.plan['safety_checks']['tweeter_hpf_hz'] = 500
        self.unsafe('safety_checks.tweeter_hpf_hz of 500 Hz is below')

    def test_the_highest_stated_resonance_counts(self):
        self.plan['tweeter_fs_hz'] = 1500
        self.unsafe('floor of 3000 Hz')

    def test_unusable_or_unknown_resonance(self):
        self.plan['drivers']['tweeter']['fs_hz'] = None
        self.assertIn('not known', ca.audit_crossover_plan(self.plan)['warnings'][0])
        self.plan['drivers']['tweeter']['fs_hz'] = -900
        self.unsafe('fs_hz')

    def test_tweeter_band_without_a_highpass(self):
        self.plan['bands']['tweeter'] = ['tweeter_trim']
        self.unsafe('no high-pass')

    def test_first_order_or_unknown_order_highpass(self):
        for order in (1, 0, -4, None, '4', True, 3):
            self.plan['camilladsp_filters']['tweeter_highpass']['parameters']['order'] = order
            with self.subTest(order=order):
                self.unsafe('12 dB/octave')

    def test_low_tweeter_filter_is_flagged_in_any_topology(self):
        plan = ca.advise_crossover('2.0')
        plan['camilladsp_filters']['tweeter_hp'] = ca._combo('LR4', 'highpass', 700)
        self.unsafe('below 800 Hz', plan)

    def test_boost_in_trims(self):
        for gain in (.1, 6, NAN, None, True, '0'):
            self.plan['trims_db']['main'] = gain
            with self.subTest(gain=gain):
                self.unsafe('trims_db.main')

    def test_boost_in_filters_also_nested(self):
        self.plan['camilladsp_filters']['tweeter_trim']['parameters']['gain'] = 3
        self.unsafe('tweeter_trim.parameters.gain is a boost')
        plan = ca.advise_crossover('2.0')
        plan['camilladsp_filters']['group'] = {'type': 'X', 'parameters': {'list': [{'type': 'Gain', 'parameters': {'gain': 1}}]}}
        self.unsafe('is a boost', plan)
        plan = ca.advise_crossover('2.0')
        plan['camilladsp_filters']['eq'] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 100, 'q': 1, 'gain': 2}}
        self.unsafe('is a boost', plan)

    def test_gain_must_exist_and_be_in_db(self):
        parameters = self.plan['camilladsp_filters']['main_trim']['parameters']
        parameters['scale'] = 'linear'
        self.unsafe('in dB')
        del parameters['gain']
        self.unsafe('without a gain')

    def test_delay_values(self):
        for delay in (-.1, NAN, INF, None, '1', True):
            self.plan['camilladsp_filters']['sub_delay'] = ca._delay(delay)
            with self.subTest(delay=delay):
                self.unsafe('finite delay')
        self.plan['camilladsp_filters'].update(ca.advise_subwoofer_alignment(3, 2, 80)['camilladsp_filters'])
        self.assertTrue(ca.audit_crossover_plan(self.plan)['safe'])

    def test_topology_and_slope(self):
        for key, values in (('topology', ('7.1', None, 2.1, [])), ('slope', ('LR1', 'BW1', None, 24, {}))):
            for value in values:
                with self.subTest(key=key, value=value):
                    self.unsafe(key + ' must be one of', {**self.plan, key: value})

    def test_crossover_values(self):
        for value in (0, -80, NAN, INF, None, '80', True, 24000, 10 ** 400):
            self.plan['crossovers']['main_sub_hz'] = value
            with self.subTest(value=str(value)[:20]):
                self.unsafe('crossovers.main_sub_hz must be')

    def test_missing_or_swapped_crossovers(self):
        self.plan['crossovers']['main_sub_hz'] = 5000
        self.unsafe('must be below crossovers.tweeter_hz')
        self.plan['crossovers'] = {}
        self.unsafe('crossovers.tweeter_hz is missing')
        self.unsafe('crossovers.main_sub_hz is missing')

    def test_filter_above_nyquist(self):
        self.plan['sample_rate_hz'] = 8000
        self.plan['camilladsp_filters']['main_lowpass']['parameters']['freq'] = 4000
        self.unsafe('main_lowpass.parameters.freq')

    def test_weakened_limits(self):
        for key, value in (('limiter_required', False), ('cut_only_trims', 1), ('measurement_ceiling_dbfs', -6),
                           ('identify_ceiling_dbfs', -12), ('max_play_minutes', 600), ('tweeter_hpf_floor_hz', 500)):
            with self.subTest(key=key):
                self.unsafe('safety_checks.' + key, {**self.plan, 'safety_checks': {**self.plan['safety_checks'], key: value}})

    def test_band_with_an_unknown_filter(self):
        self.plan['bands']['main'].append('missing')
        self.unsafe('bands.main')

    def test_ported_sub_without_subsonic_filter(self):
        self.plan['bands']['sub'].remove('sub_subsonic')
        self.unsafe('no subsonic high-pass')
        self.plan['drivers']['sub'] = {'enclosure': 'sealed'}
        self.assertTrue(ca.audit_crossover_plan(self.plan)['safe'])

    def test_subsonic_filter_must_fit_the_port(self):
        parameters = self.plan['camilladsp_filters']['sub_subsonic']['parameters']
        floor = .95 * .7 * 35
        for freq, safe in ((1, False), (floor - .1, False), (floor + .01, True), (24.5, True)):
            parameters['freq'] = freq
            with self.subTest(freq=freq):
                self.assertIs(ca.audit_crossover_plan(self.plan)['safe'], safe)
        for order in (1, None, '4'):
            parameters['order'] = order
            with self.subTest(order=order):
                self.unsafe('of order 2 or more')
        for kind, safe in (('HighpassFO', False), ('Highpass', True)):
            self.plan['camilladsp_filters']['sub_subsonic'] = {
                'type': 'Biquad', 'parameters': {'type': kind, 'freq': 24.5, 'q': .7}}
            with self.subTest(kind=kind):
                self.assertIs(ca.audit_crossover_plan(self.plan)['safe'], safe)

    def test_ported_sub_with_an_unknown_or_unusable_tuning(self):
        self.plan['drivers']['sub']['port_tuning_hz'] = None
        result = ca.audit_crossover_plan(self.plan)
        self.assertTrue(result['safe'])
        self.assertIn('port tuning', ' '.join(result['warnings']))
        self.plan['camilladsp_filters']['sub_subsonic']['parameters']['freq'] = 1
        self.unsafe('no subsonic high-pass of order')
        for tuning in (0, -35, NAN, '35', True):
            self.plan['drivers']['sub']['port_tuning_hz'] = tuning
            with self.subTest(tuning=tuning):
                self.unsafe('port_tuning_hz must be')

    def test_filters_that_cannot_be_verified(self):
        for kind, parameters in (
                ('Biquad', {'type': 'Free', 'b0': 10, 'b1': 0, 'b2': 0, 'a1': 0, 'a2': 0}),
                ('Biquad', {'type': 'LinkwitzTransform', 'freq_act': 50, 'q_act': .7, 'freq_target': 20, 'q_target': .7}),
                ('Biquad', {'type': 'Highshelf', 'freq': 5000, 'q': .7, 'gain': -3}), ('Biquad', {'freq': 100}),
                ('Biquad', {'type': [], 'freq': 100}), ('BiquadCombo', {'type': 'FivePointPeq', 'gp1': 10}),
                ('Loudness', {'fader': 'Main', 'reference_level': 0, 'high_boost': 20}),
                ('Conv', {'type': 'Values', 'values': [10]}), ('Unheard', {}), (None, {}), ([], {})):
            for nested in (False, True):
                plan = ca.advise_crossover('2.0')
                filters = {'extra': {'type': kind, 'parameters': parameters}}
                if nested:
                    plan['sub_alignment'] = {'camilladsp_filters': filters}
                else:
                    plan['camilladsp_filters'].update(filters)
                with self.subTest(kind=kind, parameters=parameters, nested=nested):
                    self.unsafe('cannot be verified as cut-only', plan)

    def test_resonant_pass_filters(self):
        for kind in ('Highpass', 'Lowpass'):
            for q, safe in ((.5, True), (.7071, True), (1.3066, True), (1.5, True), (1.51, False), (30, False),
                            (0, False), (-1, False), (NAN, False), (None, False), ('1', False), (True, False)):
                plan = ca.advise_crossover('2.0')
                plan['camilladsp_filters']['pass'] = {'type': 'Biquad', 'parameters': {'type': kind, 'freq': 2000, 'q': q}}
                with self.subTest(kind=kind, q=q):
                    self.assertIs(ca.audit_crossover_plan(plan)['safe'], safe)
                    if not safe:
                        self.unsafe('pass.parameters.q', plan)

    def test_other_auditable_filters(self):
        for parameters, safe in (({'type': 'Peaking', 'freq': 50, 'q': 5, 'gain': -6}, True),
                                 ({'type': 'Peaking', 'freq': 50, 'bandwidth': 1, 'gain': 0}, True),
                                 ({'type': 'Peaking', 'freq': 50, 'q': 5}, False),
                                 ({'type': 'Peaking', 'freq': 50, 'q': -5, 'gain': -6}, False),
                                 ({'type': 'HighpassFO', 'freq': 50}, True), ({'type': 'LowpassFO', 'freq': 50}, True)):
            plan = ca.advise_crossover('2.0')
            plan['camilladsp_filters']['eq'] = {'type': 'Biquad', 'parameters': parameters}
            with self.subTest(parameters=parameters):
                self.assertIs(ca.audit_crossover_plan(plan)['safe'], safe)

    def test_malformed_input_never_raises(self):
        class Hostile(dict):
            def get(self, *_):
                raise RuntimeError('planned')
        loop = {'topology': '2.0', 'slope': 'LR4', 'crossovers': {}}
        loop['self'] = loop
        for plan in (None, 5, 'plan', [], {}, {1: 2}, loop, Hostile(), b'x'):
            with self.subTest(kind=type(plan).__name__):
                result = ca.audit_crossover_plan(plan)
                self.assertIs(result['safe'], False)
                self.assertTrue(result['violations'])

    def test_any_damaged_section_never_raises(self):
        junk = (None, 5, 'text', [], [None], {}, {'x': None}, {None: {}}, {'tweeter': 5}, {'tweeter': [[]]},
                {'a': {'type': [], 'parameters': 3}}, NAN, 10 ** 5000)
        for key in self.plan:
            for value in junk:
                with self.subTest(key=key, value=type(value).__name__):
                    result = ca.audit_crossover_plan({**self.plan, key: value})
                    self.assertEqual(result['safe'], not result['violations'])
                    json.dumps(result)


class Hygiene(unittest.TestCase):
    def test_no_host_values(self):
        patterns = (r'\b\d{1,3}(?:\.\d{1,3}){3}\b', r'/dev/', r'/home/', r'/Us' + r'ers/', r'(?i)\b[\w-]+\.(?:local|lan)\b',
                    r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b', r'\bhw:', r'(?i)(?:token|password|api_key)\s*[=:]')
        texts = {'module': MODULE.read_text(), 'doc': DOC.read_text(), 'plan': json.dumps(ca.advise_crossover('biamp-2way-sub'))}
        for name, text in texts.items():
            for pattern in patterns:
                with self.subTest(name=name, pattern=pattern):
                    self.assertIsNone(re.search(pattern, text))

    def test_doc_examples_run(self):
        examples = re.findall(r'```python\n(.*?)```', DOC.read_text(), re.S)
        self.assertGreaterEqual(len(examples), 3)
        for example in examples:
            exec(compile(example, str(DOC), 'exec'), {'print': lambda *_: None})

    def test_doc_archetype_table_matches_the_code(self):
        rows = {row[0]: row[1:] for row in (
            [cell.strip(' `') for cell in line.strip('|').split('|')] for line in DOC.read_text().splitlines()
            if line.startswith('| `'))}
        for name, preset in ca.DRIVER_PRESETS.items():
            box = preset.get('enclosure', '-') + (f", {preset['port_tuning_hz']:g} Hz" if 'port_tuning_hz' in preset else '')
            self.assertEqual(rows[name], [preset['kind'], f"{preset['fs_hz']:g}", f"{preset['sensitivity_db']:g}",
                                          f"{preset['f_low_hz']:g} to {preset['f_high_hz']:g}", box])


if __name__ == '__main__':
    unittest.main()
