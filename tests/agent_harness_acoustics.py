"""The crossover and room operations of the agent harness, called as the application calls them.

Standard library only, on temporary directories. No device, sound or network. Every value is synthetic.
"""
import copy
import json
import math
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import crossover_advisor, room_acoustics
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

OPERATIONS = {'crossover.topologies', 'crossover.design', 'crossover.audit', 'room.modes', 'room.sbir', 'room.classify'}
ROOM = {'length_m': 6, 'width_m': 4, 'height_m': 3}
GRID = [10 * 2 ** (i / 24) for i in range(240)]  # 10 Hz to about 9.9 kHz
MODE_HZ, NULL_HZ = 343 / 12, 343 / (4 * 0.6)  # (1,0,0) of ROOM, and a front wall at 0.6 m


def measurement(*bumps):
    """80 dB with Gaussian bumps in log frequency: (centre Hz, height dB)."""
    return {'freqs_hz': GRID, 'db': [80 + sum(height * math.exp(-.5 * (math.log2(freq / centre) / .08) ** 2)
                                              for centre, height in bumps) for freq in GRID]}


def numbers(value, keys):
    """Every number below a key of ``keys``, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in keys:
                yield from (leaf for _, leaf in crossover_advisor._leaves(item, key))
            else:
                yield from numbers(item, keys)
    elif isinstance(value, list):
        for item in value:
            yield from numbers(item, keys)


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-acoustics-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)

    def run_op(self, operation, **args):
        before = copy.deepcopy(args)
        result = self.store.execute(operation, args, None)
        self.assertEqual(args, before)
        text = json.dumps(result, allow_nan=False)
        self.assertEqual(json.dumps(self.store.execute(operation, args, None)), text)  # the same every time
        self.assertEqual(os.listdir(self.root), ['agent-sessions'])  # nothing was stored
        return result

    def failure(self, code, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:100]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, code)
        self.assertTrue(caught.exception.message)
        return caught.exception.message

    def invalid(self, operation, **args):
        """Refused by the schema, before any domain code runs."""
        with self.subTest(operation=operation, args=str(args)[:100]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')


class Surface(Case):
    def test_exactly_the_documented_operations(self):
        self.assertEqual({name for name in SCHEMAS if name.split('.')[0] in ('crossover', 'room')}, OPERATIONS)
        contract = (Path(__file__).resolve().parents[1] / 'API_CONTRACT.md').read_text()
        for name in OPERATIONS:
            with self.subTest(name):
                check_schema(OPERATION_SCHEMAS[name])
                self.assertIs(OPERATION_SCHEMAS[name]['additionalProperties'], False)
                self.assertIn(f'`{name}`', contract)

    def test_every_operation_is_dispatched(self):
        plan = self.run_op('crossover.design', topology='2.0')
        for name, args in {'crossover.topologies': {}, 'crossover.design': {'topology': '2.0'},
                           'crossover.audit': {'plan': plan}, 'room.modes': ROOM, 'room.sbir': {'front_wall_m': 1},
                           'room.classify': {'measurement': measurement()}}.items():
            with self.subTest(name):
                self.assertIsInstance(self.run_op(name, **args), dict)
                self.invalid(name, **args, unknown=1)

    def test_other_operations_keep_their_argument_types(self):
        self.assertNotIn('enum', OPERATION_SCHEMAS['acoustic.record']['properties']['topology'])
        self.assertEqual(OPERATION_SCHEMAS['target.synthesize']['properties']['max_freq_hz']['maximum'], 20000)


class Design(Case):
    def design(self, topology='biamp-2way-sub', **args):
        plan = self.run_op('crossover.design', topology=topology, **args)
        self.assertIs(plan['applied'], False)
        self.assertEqual([plan['audit'][key] for key in ('status', 'safe', 'violations')], ['pass', True, []])
        self.assertTrue(all(gain <= 0 for gain in numbers(plan, ('gain', 'trims_db'))))
        self.assertTrue(all(delay >= 0 for delay in numbers(plan, crossover_advisor.DELAY_KEYS)))
        if topology in crossover_advisor.BIAMP_TOPOLOGIES:
            floor = max(800, 2 * (plan['drivers']['tweeter']['fs_hz'] or 0))
            corner = plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq']
            self.assertEqual(corner, plan['crossovers']['tweeter_hz'])
            self.assertGreaterEqual(corner, floor)
        return plan

    def test_topologies(self):
        result = self.run_op('crossover.topologies')
        self.assertEqual([item['id'] for item in result['topologies']], list(crossover_advisor.TOPOLOGIES))
        self.assertEqual(result['topologies'][-1]['crossovers'], ['main_sub_hz', 'tweeter_hz'])
        self.assertEqual({item['id']: item['db_per_octave'] for item in result['slopes']},
                         {'LR2': 12, 'LR4': 24, 'LR8': 48, 'BW2': 12, 'BW4': 24})
        self.assertEqual({item['name'] for item in result['driver_presets']}, set(crossover_advisor.DRIVER_PRESETS))
        bounds = result['safety_bounds']
        self.assertEqual((bounds['tweeter_hpf_floor_hz'], bounds['tweeter_fs_factor']), (800, 2))
        self.assertEqual((bounds['max_trim_db'], bounds['min_delay_ms'], bounds['limiter_required']), (0, 0, True))
        self.assertEqual(bounds['ported_sub_subsonic_hpf'], {'port_tuning_factor': 0.7, 'slope': 'BW4'})
        # The defaults are the ones that a design uses, and the result is a copy.
        plan = self.design()
        self.assertEqual({band: driver['name'] for band, driver in plan['drivers'].items()},
                         result['defaults']['drivers'])
        self.assertEqual((plan['slope'], plan['sample_rate_hz'], plan['crossovers']['main_sub_hz']),
                         tuple(result['defaults'][key] for key in ('slope', 'sample_rate_hz', 'main_sub_hz')))
        result['driver_presets'][0]['fs_hz'] = result['topologies'][0]['channels']['main'] = None
        self.assertIsNotNone(self.run_op('crossover.topologies')['driver_presets'][0]['fs_hz'])

    def test_every_topology_and_slope(self):
        for topology in crossover_advisor.TOPOLOGIES:
            for slope in crossover_advisor.SLOPES:
                with self.subTest(topology=topology, slope=slope):
                    plan = self.design(topology, slope=slope)
                    self.assertIsNone(plan['sub_alignment'])
                    self.assertEqual(set(plan['polarity']), set(plan['bands']))
                    self.assertEqual(plan['polarity']['main'], 'normal')
                    for junction in plan['junctions'].values():
                        self.assertEqual(plan['polarity'][junction['polarity_band']], junction['recommended_polarity'])
        self.assertEqual(self.design('biamp-2way', slope='LR2')['polarity']['tweeter'], 'inverted')

    def test_a_low_tweeter_corner_is_raised_to_the_floor(self):
        specs = {'sensitivity_db': 100, 'f_low_hz': 500, 'f_high_hz': 20000}
        for fs, requested, expected in ((300, 1, 800), (300, 799.9, 800), (300, 800, 800), (700, 900, 1400),
                                        (None, 200, 800)):
            with self.subTest(fs=fs, requested=requested):
                driver = {**specs, **({'fs_hz': fs} if fs else {})}
                plan = self.design('biamp-2way', tweeter_driver=driver, requested_tweeter_hz=requested)
                self.assertEqual(plan['crossovers']['tweeter_hz'], expected)
                self.assertEqual(plan['safety_checks']['tweeter_hpf_floor_hz'], expected)
                self.assertEqual(bool(plan['safety_enforced']), requested < expected)

    def test_trims_and_subsonic_filter(self):
        plan = self.design(main_driver='garage-pa-10', tweeter_driver='compression-driver-1in',
                           sub_driver='ported-sub-15')
        self.assertEqual(plan['trims_db'], {'main': 0, 'tweeter': -12, 'sub': 0})
        self.assertEqual(plan['subsonic_hpf_hz'], 24.5)
        self.assertEqual(plan['bands']['sub'][0], 'sub_subsonic')

    def test_sub_alignment(self):
        for main, sub, source in ((3, 2, 'sub'), (2, 3, 'main'), (3, 3, 'none')):
            with self.subTest(source=source):
                alignment = self.design('2.1', main_distance_m=main, sub_distance_m=sub)['sub_alignment']
                self.assertEqual(alignment['delay_source'], source)
                self.assertAlmostEqual(alignment['delay_ms'], abs(main - sub) / 343 * 1000, 3)
                self.assertEqual(alignment['crossover_hz'], 80)
        for phase in (-360, -170, -30, 0, 45, 180, 360):
            with self.subTest(phase=phase):
                alignment = self.design(main_distance_m=2.5, sub_distance_m=4, speed_of_sound_mps=340,
                                        measured_phase_diff_deg=phase)['sub_alignment']
                self.assertEqual(alignment['recommended_polarity'], 'inverted' if 90 < abs(phase) < 270 else 'normal')
                self.assertAlmostEqual(alignment['phase_error_after_deg'], 0, 0)

    def test_refused_values(self):
        for args in ({}, {'topology': '3.1'}, {'topology': '2.1', 'slope': 'LR3'}, {'topology': '2.1', 'slope': 'BW1'},
                     {'topology': 'biamp-2way', 'requested_tweeter_hz': 0},
                     {'topology': 'biamp-2way', 'requested_tweeter_hz': math.nan},
                     {'topology': 'biamp-2way', 'tweeter_driver': 'bookshelf-6.5'},
                     {'topology': 'biamp-2way', 'tweeter_driver': {'fs': 900}},
                     {'topology': '2.1', 'sub_driver': {'fs_hz': 30}}, {'topology': '2.1', 'sample_rate_hz': 48000.5},
                     {'topology': '2.1', 'main_distance_m': -1, 'sub_distance_m': 2},
                     {'topology': '2.1', 'main_distance_m': 101, 'sub_distance_m': 2}):
            self.invalid('crossover.design', **args)
        both = {'main_distance_m': 3, 'sub_distance_m': 2}
        for topology, args in (('2.1', {'main_distance_m': 3}), ('2.1', {'sub_distance_m': 3}),
                               ('2.1', {'measured_phase_diff_deg': 5}), ('2.1', {'speed_of_sound_mps': 340}),
                               ('2.0', both), ('biamp-2way', both), ('2.0', {'requested_tweeter_hz': 2000}),
                               ('2.1', {'tweeter_driver': 'dome-tweeter-1in'}),
                               ('2.1', {'sub_driver': {'enclosure': 'ported'}}),
                               ('biamp-2way', {'tweeter_driver': {'fs_hz': 5000}}),
                               ('biamp-2way', {'requested_tweeter_hz': 9000})):
            self.failure('invalid_request', 'crossover.design', topology=topology, **args)

    def test_a_plan_that_fails_its_audit_is_not_returned(self):
        real = crossover_advisor.advise_crossover

        def broken(*args, **options):
            plan = real(*args, **options)
            plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = 400.0
            return plan
        with mock.patch.object(crossover_advisor, 'advise_crossover', broken):
            self.failure('safety_violation', 'crossover.design', topology='biamp-2way')
        with mock.patch.object(crossover_advisor, 'advise_crossover', side_effect=TypeError('unusable')):
            self.failure('invalid_request', 'crossover.design', topology='biamp-2way')


class Audit(Case):
    def setUp(self):
        super().setUp()
        self.plan = self.run_op('crossover.design', topology='biamp-2way-sub', main_distance_m=3, sub_distance_m=2)

    def violations(self, text, plan):
        result = self.run_op('crossover.audit', plan=plan)
        self.assertEqual((result['status'], result['safe']), ('fail', False))
        self.assertTrue(any(text in item for item in result['violations']), result['violations'])

    def test_a_designed_plan_passes(self):
        self.assertEqual(self.run_op('crossover.audit', plan=self.plan), self.plan['audit'])

    def test_unsafe_changes(self):
        def corner(plan): plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = 799.9
        def stated(plan): plan['crossovers']['tweeter_hz'] = 500
        def below_twice_fs(plan): plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = 1500
        def missing(plan): plan['bands']['tweeter'].remove('tweeter_highpass')
        def shallow(plan):
            plan['camilladsp_filters']['tweeter_highpass']['parameters'].update(type='ButterworthHighpass', order=1)
        def trim(plan): plan['trims_db']['tweeter'] = 0.1
        def gain(plan): plan['camilladsp_filters']['main_trim']['parameters']['gain'] = 3
        def nan(plan): plan['camilladsp_filters']['main_trim']['parameters']['gain'] = math.nan
        def slope(plan): plan['slope'] = 'LR3'
        def topology(plan): plan['topology'] = '5.1'
        def delay(plan): plan['sub_alignment']['total_delay_ms']['sub'] = -1
        def limiter(plan): plan['safety_checks']['limiter_required'] = False
        for change, text in ((corner, 'not at or above 1800 Hz'), (stated, 'below the tweeter protection floor'),
                             (below_twice_fs, 'not at or above 1800 Hz'), (missing, 'no high-pass filter'),
                             (shallow, '12 dB/octave'), (trim, 'is a boost'), (gain, 'is a boost'),
                             (nan, 'finite number'), (slope, 'slope must be'), (topology, 'topology must be'),
                             (delay, 'delay of 0 or more'), (limiter, 'limiter_required')):
            with self.subTest(change.__name__):
                plan = copy.deepcopy(self.plan)
                change(plan)
                self.violations(text, plan)

    def test_the_policy_floor_without_a_known_resonance(self):
        plan = copy.deepcopy(self.plan)
        plan['drivers']['tweeter']['fs_hz'] = None
        for freq, safe in ((799, False), (800, True)):
            plan['crossovers']['tweeter_hz'] = plan['safety_checks']['tweeter_hpf_hz'] = freq
            plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = freq
            self.assertIs(self.run_op('crossover.audit', plan=plan)['safe'], safe)

    def test_a_tweeter_cannot_hide_in_another_topology(self):
        base = {'slope': 'LR4', 'crossovers': {'main_sub_hz': 80}}
        for topology in ('2.0', '2.1', '2.2'):
            self.assertTrue(self.run_op('crossover.audit', plan={**base, 'topology': topology})['safe'])
            for section, value in (('bands', {'tweeter': []}), ('drivers', {'tweeter': {'fs_hz': 900}}),
                                   ('channels', {'tweeter': ['left']}), ('crossovers', {'tweeter_hz': 300,
                                                                                        'main_sub_hz': 80})):
                with self.subTest(topology=topology, section=section):
                    self.violations('has no tweeter output', {**base, 'topology': topology, section: value})

    def test_unreadable_plans(self):
        for plan in ({}, {'topology': [], 'slope': {}}, {'topology': 'biamp-2way', 'bands': 5}):
            self.violations('must be', plan)
        for plan in (None, [], 'plan', 5):
            self.invalid('crossover.audit', plan=plan)
        self.invalid('crossover.audit')


class Room(Case):
    def test_modes(self):
        result = self.run_op('room.modes', **ROOM)
        self.assertEqual(result, {**room_acoustics.analyze_room_modes(6, 4, 3), 'placement': None})
        self.assertEqual((result['modes'][0]['label'], result['lowest_mode_hz']), ('(1,0,0)', 28.58))
        self.assertTrue(all(result['mode_counts'][kind] for kind in ('axial', 'tangential', 'oblique')))
        self.assertIsInstance(result['ratios']['in_bolt_area'], bool)
        self.assertIn('passes', result['bonello'])
        self.assertEqual(result['schroeder']['rt60_source'], 'default_estimate')
        given = self.run_op('room.modes', **ROOM, rt60_s=0.4, max_freq_hz=100, speed_of_sound_mps=340)
        self.assertEqual(given['schroeder'], {'frequency_hz': 149.07, 'rt60_s': 0.4, 'rt60_source': 'given'})
        self.assertLess(given['mode_count'], result['mode_count'])
        self.assertEqual(given['lowest_mode_hz'], 28.33)

    def test_placement(self):
        for args in ({'include_placement': True}, {'sub_count': 2}, {'front_wall_m': 0.6, 'side_wall_m': 1.0},
                     {'listener_from_front_m': 3, 'include_placement': True}):
            with self.subTest(args=args):
                placement = self.run_op('room.modes', **ROOM, **args)['placement']
                self.assertEqual(placement['sub_count'], args.get('sub_count', 1))
                self.assertEqual(len(placement['suggestions']), 4)
                self.assertIn('must not be boosted', placement['summary_markdown'])
        self.assertIsNone(self.run_op('room.modes', **ROOM, include_placement=False)['placement'])

    def test_sbir_is_reposition_only(self):
        for args in ({'front_wall_m': 0.6}, {'front_wall_m': 0.6, 'side_wall_m': 0.6},
                     {'front_wall_m': 0.05, 'side_wall_m': 50},
                     {'front_wall_m': 0.6, 'side_wall_m': 0.62, 'floor_m': 0.9, 'ceiling_m': 1.5}):
            with self.subTest(args=args):
                result = self.run_op('room.sbir', **args)
                self.assertIn('Never boost a null', result['safety_rule'])
                self.assertEqual([item['null_hz'] for item in result['repositioning']],
                                 [item['null_hz'] for item in result['boundaries']])
                self.assertEqual(len(result['repositioning']), len(args))
                for item in result['repositioning']:
                    self.assertEqual((item['action'], item['do_not_boost']), ('reposition_only', True))
                    self.assertIn('Do not boost', item['guidance'])
                    self.assertTrue(item['options'])
                    for option in item['options']:
                        changed = {**args, item['boundary'] + '_m': option['distance_m']}
                        if {'floor_m', 'ceiling_m'} <= set(args) and item['boundary'] in ('floor', 'ceiling'):
                            other = {'floor': 'ceiling_m', 'ceiling': 'floor_m'}[item['boundary']]
                            changed[other] += item['distance_m'] - option['distance_m']
                        moved = self.run_op('room.sbir', **changed)  # still a valid position
                        self.assertNotEqual(option['null_hz'], item['null_hz'])
                        self.assertIn(option['null_hz'], [entry['null_hz'] for entry in moved['boundaries']])
                        self.assertFalse([pair for pair in moved['coincidences']
                                          if item['boundary'] in pair['boundaries']])
        self.assertEqual(len(self.run_op('room.sbir', front_wall_m=0.6, side_wall_m=0.6)['coincidences']), 1)

    def test_classify(self):
        measured = measurement((MODE_HZ, 9), (NULL_HZ, -12))
        result = self.run_op('room.classify', measurement=measured, **ROOM, front_wall_m=0.6, side_wall_m=1.0)
        self.assertEqual([item['classification'] for item in result['features']], ['room_mode_peak', 'sbir_null'])
        cut, null = result['cut_only_candidates'][0], result['do_not_boost'][0]
        self.assertEqual((len(result['cut_only_candidates']), len(result['do_not_boost'])), (1, 1))
        self.assertEqual((cut['action'], cut['max_gain_db']), ('cut_only_peq_candidate', 0))
        self.assertAlmostEqual(cut['frequency_hz'], MODE_HZ, delta=1)
        self.assertEqual((null['action'], null['do_not_boost']), ('reposition_only', True))
        self.assertAlmostEqual(null['frequency_hz'], NULL_HZ, delta=5)

        modal = self.run_op('room.classify', measurement=measurement((MODE_HZ, -12)), **ROOM)
        self.assertEqual([(item['classification'], item['action']) for item in modal['do_not_boost']],
                         [('modal_null', 'reposition_only')])
        self.assertEqual(modal['cut_only_candidates'], [])
        # Nothing to compare with: no peak becomes an EQ candidate, and a dip still must not be boosted.
        bare = self.run_op('room.classify', measurement=measured)
        self.assertEqual(bare['cut_only_candidates'], [])
        self.assertEqual([(item['classification'], item['action'], item['do_not_boost'])
                          for item in bare['do_not_boost']], [('unexplained_dip', 'investigate_or_reposition', True)])
        self.assertEqual(self.run_op('room.classify', measurement=measured, peak_threshold_db=20,
                                     dip_threshold_db=-30)['features'], [])

    def test_no_dip_is_ever_an_eq_candidate(self):
        for centre in (30, 43, 57, 86, 120, 143, 200, 500, 1500):
            measured = measurement((centre, -15), (centre * 1.6, 10))
            result = self.run_op('room.classify', measurement=measured, **ROOM, front_wall_m=0.6, floor_m=1)
            dips = [item for item in result['features'] if item['kind'] == 'dip']
            self.assertTrue(dips)
            self.assertEqual([item['frequency_hz'] for item in result['do_not_boost']],
                             [item['frequency_hz'] for item in dips])
            self.assertTrue(all(item['do_not_boost'] is True for item in dips))
            self.assertTrue(all(item['relative_db'] > 0 for item in result['cut_only_candidates']))
        with mock.patch.dict(room_acoustics.CLASSES, unexplained_dip=('cut_only_peq_candidate', False)):
            self.failure('safety_violation', 'room.classify', measurement=measurement((500, -15)))

    def test_a_stored_snapshot_is_a_measurement(self):
        measured = measurement((MODE_HZ, 9))
        bands = [{'freq_hz': freq, 'db': level} for freq, level in zip(measured['freqs_hz'], measured['db'])]
        self.assertEqual(self.run_op('room.classify', measurement={'id': 'x', 'label': 'y', 'bands': bands}, **ROOM),
                         self.run_op('room.classify', measurement=measured, **ROOM))

    def test_refused_values(self):
        for args in ({}, {'length_m': 6}, {**ROOM, 'height_m': 0.5}, {**ROOM, 'length_m': '6'},
                     {**ROOM, 'sub_count': 5}, {**ROOM, 'sub_count': True}, {**ROOM, 'rt60_s': 0},
                     {**ROOM, 'max_freq_hz': 2000},
                     {**ROOM, 'length_m': math.inf}):
            self.invalid('room.modes', **args)
        for args in ({'front_wall_m': 6}, {'side_wall_m': 4}, {'front_wall_m': 2, 'listener_from_front_m': 1},
                     {'include_placement': False, 'sub_count': 2}):
            self.failure('invalid_request', 'room.modes', **ROOM, **args)
        self.failure('invalid_request', 'room.modes', length_m=50, width_m=50, height_m=50, max_freq_hz=1000)
        for args in ({}, {'side_wall_m': 1}, {'front_wall_m': 0}, {'front_wall_m': 51}, {'front_wall_m': None}):
            self.invalid('room.sbir', **args)

        good = measurement()
        for args in ({}, {'measurement': []}, {'measurement': good, 'peak_threshold_db': 0},
                     {'measurement': good, 'dip_threshold_db': 4},
                     {'measurement': {'freqs_hz': [20, 30], 'db': [1, 2]}}):
            self.invalid('room.classify', **args)
        for args in ({'length_m': 6}, {'length_m': 6, 'width_m': 4}, {'rt60_s': 0.5}, {'max_freq_hz': 200},
                     {'side_wall_m': 1}, {'floor_m': 1}, {'speed_of_sound_mps': 340}):
            self.failure('invalid_request', 'room.classify', measurement=good, **args)
        for bad in ({}, {'bands': []}, {'freqs_hz': GRID, 'db': good['db'][1:]}, {**good, 'bands': []},
                    {'freqs_hz': [30, 20, 40], 'db': [1, 2, 3]}, {'freqs_hz': [5000, 6000, 7000], 'db': [1, 2, 3]}):
            self.failure('invalid_request', 'room.classify', measurement=bad)


if __name__ == '__main__':
    unittest.main()
