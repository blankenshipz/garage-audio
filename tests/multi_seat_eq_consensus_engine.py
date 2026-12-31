"""Tests of the multi-seat listening-zone and cut-only EQ consensus engine. Synthetic: no sound, no device."""
import ast
import contextlib
import copy
import io
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import multi_seat_eq_consensus_engine as eq

NAME = 'garage_audio.multi_seat_eq_consensus_engine'
MODULE = ROOT / 'garage_audio' / 'multi_seat_eq_consensus_engine.py'
DOC = ROOT / 'docs' / 'multi-seat-eq-consensus-engine.md'
AT_100 = eq.BANDS_HZ.index(100.0)
VERDICTS = {
    'two-bay-workbench-and-hood': 'pass', 'three-zone-shop-uniform': 'pass', 'corner-boom-all-seats': 'pass',
    'localized-toolchest-peak-warn': 'warn', 'severe-seat-null-divergence-warn': 'warn',
    'weighted-workbench-priority': 'pass', 'single-seat-degenerate-warn': 'warn', 'unsafe-null-boost-fail': 'fail'}
EXIT = {'pass': 0, 'warn': 1, 'fail': 2}


def levels(changes=None, base=80.0):
    return [base + (changes or {}).get(freq, 0.0) for freq in eq.BANDS_HZ]


def seat(name, changes=None, weight=1.0):
    return {'name': name, 'weight': weight, 'spl_db': levels(changes)}


def setup_of(*seats, **more):
    return {'seats': list(seats or (seat('a', {63: 6, 80: 6}), seat('b', {63: 5, 80: 5}))), **more}


def absolute(*seats, **more):
    return setup_of(*seats, target_db=levels(), alignment='absolute', **more)


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = eq.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


@contextlib.contextmanager
def input_file(value):
    with tempfile.TemporaryDirectory(prefix='.mseq-', dir=ROOT) as folder:
        path = Path(folder) / 'setup.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        yield str(path)


class FormulaTests(unittest.TestCase):
    def test_band_figures_by_hand(self):
        found = eq.band_statistics([86.0, 78.0], [3.0, 1.0], 80.0)
        self.assertAlmostEqual(found['mean_db'], 0.75 * 86 + 0.25 * 78)
        self.assertAlmostEqual(found['power_mean_db'], 10 * math.log10(0.75 * 10 ** 8.6 + 0.25 * 10 ** 7.8))
        self.assertAlmostEqual(found['std_db'], math.sqrt(0.75 * 2 ** 2 + 0.25 * 6 ** 2))
        self.assertAlmostEqual(found['spread_db'], 8.0)
        self.assertAlmostEqual(found['worst_deviation_db'], 6.0)

    def test_a_seat_without_weight_is_left_out(self):
        self.assertEqual(eq.band_statistics([86.0, 20.0], [1.0, 0.0], 80.0),
                         eq.band_statistics([86.0], [1.0], 80.0))

    def test_analysis_uses_the_formulas(self):
        row = eq.analyze(absolute(seat('a', {100: 6}, 3), seat('b', {100: -2}, 1)))['bands'][AT_100]
        self.assertEqual((row['mean_db'], row['spread_db'], row['worst_deviation_db']), (84.0, 8.0, 6.0))
        self.assertEqual(row['std_db'], round(math.sqrt(12), 4))
        self.assertEqual(row['power_mean_db'], round(10 * math.log10(0.75 * 10 ** 8.6 + 0.25 * 10 ** 7.8), 4))

    def test_seat_error_by_hand(self):
        row = eq.seats(absolute(seat('a', {100: 6}), seat('b')))['seats'][0]
        self.assertEqual(row['rms_error_db'], round(math.sqrt(36 / 29), 4))
        self.assertEqual((row['highest_db'], row['highest_hz']), (6.0, 100.0))

    def test_score_by_hand(self):
        self.assertAlmostEqual(eq.score([0.0], [1.0]), 100.0)
        self.assertAlmostEqual(eq.score([8.0], [1.0]), 100 * math.exp(-1))
        low = math.exp(-1)
        self.assertAlmostEqual(eq.score([0.0, 8.0], [1.0, 1.0]), 100 * (0.75 * (1 + low) / 2 + 0.25 * low))
        self.assertAlmostEqual(eq.score([0.0, 8.0], [1.0, 0.0]), 100.0)

    def test_one_global_offset_and_no_alignment_per_seat(self):
        seats = ({'name': 'a', 'weight': 3, 'spl_db': levels(base=90)},
                 {'name': 'b', 'weight': 1, 'spl_db': levels(base=82)})
        target, offset = eq.aligned_target(setup_of(*seats))
        self.assertAlmostEqual(offset, 0.75 * 90 + 0.25 * 82)
        self.assertEqual(set(target), {offset})
        rows = eq.seats(setup_of(*seats))['seats']
        self.assertEqual([row['highest_db'] for row in rows], [2.0, -6.0])
        self.assertEqual(eq.aligned_target(absolute())[1], 0.0)

    def test_offset_uses_the_reference_bands_only(self):
        changes = {freq: 10 for freq in eq.BANDS_HZ if not 200 <= freq <= 2000}
        self.assertAlmostEqual(eq.aligned_target(setup_of(seat('a', changes)))[1], 80.0)


class ClassTests(unittest.TestCase):
    def test_classes(self):
        for excess, weights, expected in (
                ((6, 6), (1, 1), 'consistent_peak'), ((10, 0), (1, 1), 'localized_peak'),
                ((10, 0), (4, 1), 'localized_peak'), ((-16, 0), (1, 1), 'cancellation_null'),
                ((11, -9), (1, 1), 'cancellation_null'), ((4, 0), (1, 1), 'minor_peak'),
                ((2, -2), (1, 1), 'ok'), ((9, 3), (1, 1), 'consistent_peak'), ((-8, 0), (1, 1), 'cancellation_null'),
                ((-7.9, 0), (1, 1), 'ok'), ((0, -30), (1, 0), 'ok')):
            with self.subTest(excess=excess, weights=weights):
                self.assertEqual(eq.classify([80 + value for value in excess], weights, 80.0), expected)

    def test_null_advice_and_no_cut_for_a_null(self):
        report = eq.consensus(absolute(seat('a', {80: -16}), seat('b', {80: 4})))
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('No boost: move the seat or the speaker', report['warnings'][0])
        self.assertEqual(report['consensus']['filters'], [])

    def test_wanted_cuts(self):
        rows = [{'mean_db': 86.0, 'target_db': 80.0, 'class': kind}
                for kind in ('consistent_peak', 'localized_peak', 'cancellation_null')]
        self.assertEqual(eq.wanted_cuts(rows), [6.0, 6.0 * eq.LOCAL_DAMPING, 0.0])


class SolverTests(unittest.TestCase):
    def test_true_biquad_magnitude(self):
        response = eq.eq_response((eq.Filter('peaking', 1000.0, 2.0, -6.0),))
        self.assertAlmostEqual(response[eq.BANDS_HZ.index(1000.0)], -6.0, places=6)
        w0 = 2 * math.pi * 1000 / eq.SAMPLE_RATE_HZ
        w = 2 * math.pi * 500 / eq.SAMPLE_RATE_HZ
        a, alpha = 10 ** (-6 / 40), math.sin(w0) / 4
        z = complex(math.cos(w), -math.sin(w))
        top = (1 + alpha * a) - 2 * math.cos(w0) * z + (1 - alpha * a) * z * z
        bottom = (1 + alpha / a) - 2 * math.cos(w0) * z + (1 - alpha / a) * z * z
        self.assertAlmostEqual(response[eq.BANDS_HZ.index(500.0)], 20 * math.log10(abs(top / bottom)), places=6)

    def test_shelf_magnitude(self):
        response = eq.eq_response((eq.Filter('lowshelf', 200.0, 0.7, -6.0),))
        self.assertAlmostEqual(response[0], -6.0, delta=0.1)
        self.assertAlmostEqual(response[-1], 0.0, delta=0.1)

    def test_cuts_stay_in_bounds(self):
        for name in VERDICTS:
            setup = eq.parse_setup(name)
            for item in eq.solve_consensus(setup):
                self.assertLess(item.gain_db, 0)
                self.assertGreaterEqual(item.gain_db, -setup.solver.max_cut_db)
                self.assertLessEqual(item.q, setup.solver.max_q)
            self.assertLessEqual(len(eq.solve_consensus(setup)), setup.solver.max_filters)

    def test_solver_options(self):
        boom = absolute(seat('a', {63: 12, 80: 12}), seat('b', {63: 12, 80: 12}),
                        solver={'max_filters': 1, 'max_cut_db': 3, 'max_q': 1.0})
        found = eq.solve_consensus(boom)
        self.assertEqual(len(found), 1)
        self.assertGreaterEqual(found[0].gain_db, -3)
        self.assertLessEqual(found[0].q, 1.0)
        boom['solver']['max_filters'] = 0
        self.assertEqual(eq.solve_consensus(boom), ())

    def test_deterministic(self):
        first = eq.consensus('corner-boom-all-seats')
        eq._solve.cache_clear()
        self.assertEqual(eq.consensus('corner-boom-all-seats'), first)

    def test_guard_holds_on_the_emitted_filters(self):
        for guard in (0.0, 0.2, 0.5):
            value = absolute(seat('big', {63: 9, 80: 9, 100: 9}, 10), seat('small', {63: 3, 80: 3, 100: 3}),
                             seat('flat', {63: 3, 80: 3, 100: 3}, 0.1), solver={'guard_db': guard})
            before = eq.seats(value)['seats']
            report = eq.dsp_config(value)
            emitted = [eq.Filter('peaking', item['parameters']['freq'], item['parameters']['q'],
                                 item['parameters']['gain'])
                       for name, item in eq.parse_emitted_yaml(report['yaml'])['filters'].items()
                       if name.startswith('consensus_')]
            self.assertEqual(eq.guard_violations(value, emitted), [])
            after = eq.consensus(value)['consensus']['after']['seats']
            for old, new in zip(before, after):
                self.assertLessEqual(new['rms_error_db'], old['rms_error_db'] + guard + 2e-4)

    def test_guard_names_the_seats(self):
        deep = [eq.Filter('peaking', 1000.0, 0.7, -12.0)]
        self.assertEqual(eq.guard_violations(absolute(seat('a'), seat('b', weight=0)), deep), ['a'])

    def test_sigma_and_spread_cannot_change(self):
        for name in VERDICTS:
            report = eq.consensus(name)
            if report['consensus'] is None:
                continue
            found = report['consensus']
            for old, new in zip(found['before']['bands'], found['after']['bands']):
                self.assertAlmostEqual(old['std_db'], new['std_db'], delta=2e-4)
                self.assertAlmostEqual(old['spread_db'], new['spread_db'], delta=2e-4)
            self.assertIn('spatial deviation and spread are unchanged', found['note'])

    def test_score_and_table(self):
        for name, verdict in VERDICTS.items():
            if verdict == 'fail':
                continue
            found = eq.consensus(name)['consensus']
            self.assertTrue(found['filters'], name)
            self.assertGreater(found['after']['score'], found['before']['score'])
            self.assertLess(found['after']['worst_seat_rms_db'], found['before']['worst_seat_rms_db'] + 0.5)
            self.assertEqual(len(found['seat_deltas']), len(found['before']['seats']))

    def test_no_useful_cut(self):
        value = absolute(seat('a'), seat('b'))
        report = eq.consensus(value)
        self.assertEqual(report['consensus']['filters'], [])
        with input_file(value) as path:
            code, out, _ = run_main('consensus', '--input', path)
        self.assertEqual(code, 0)
        self.assertIn('No useful cut was found: zero filters.', out)
        self.assertNotIn('consensus_', eq.dsp_config(value)['yaml'])

    def test_compare(self):
        value = absolute(eq=[{'freq_hz': 1000, 'q': 0.7, 'gain_db': -12}])
        columns = eq.compare(value)['columns']
        self.assertEqual(columns['stated']['guard_broken_at'], ['a', 'b'])
        self.assertEqual(columns['consensus']['guard_broken_at'], [])
        self.assertGreater(columns['consensus']['score'], columns['flat']['score'])


class SafetyTests(unittest.TestCase):
    def assert_safe(self, system, topology=None):
        value = setup_of(system=system)
        self.assertEqual(eq.check_safety(value), [], system)
        report = eq.dsp_config(value, topology)
        self.assertEqual((report['violations'], report['ok']), ([], True), system)
        self.assertEqual((report['lint']['verdict'], report['lint']['warnings']), ('pass', []))
        self.assertIsNotNone(report['yaml'])

    def assert_refused(self, value):
        self.assertTrue(eq.check_safety(value), value)
        report = eq.dsp_config(value)
        self.assertEqual((report['verdict'], report['yaml']), ('fail', None))
        self.assertIsNone(eq.consensus(value)['consensus'])
        self.assertIsNone(eq.compare(value)['columns'])
        with self.assertRaises(eq.UnsafeSetupError):
            eq.build_camilladsp_config(value)
        with input_file(value) as path:
            code, out, _ = run_main('dsp-config', '--input', path)
        self.assertEqual(code, 2)
        self.assertEqual([line for line in out.splitlines() if not line.startswith('#')], [])

    def test_bounds_at_the_limit(self):
        for system in ({'limiter_dbfs': -12}, {'limiter_dbfs': -0.1}, {'sweep_dbfs': -12}, {'identify_dbfs': -20},
                       {'play_minutes': 240}, {'topology': '2.1', 'sub_delay_ms': 0},
                       {'topology': '2.1', 'sub_delay_ms': 20}, {'topology': 'biamp', 'tweeter_hpf_hz': 800},
                       {'enclosure': 'ported', 'port_tuning_hz': 30, 'subsonic_hpf_hz': 21},
                       {'enclosure': 'ported', 'port_tuning_hz': 20, 'subsonic_hpf_hz': 18}):
            with self.subTest(system=system):
                self.assert_safe(system)

    def test_bounds_just_outside(self):
        for system in ({'limiter_dbfs': -12.01}, {'limiter_dbfs': -0.09}, {'limiter_dbfs': 0},
                       {'sweep_dbfs': -11.99}, {'identify_dbfs': -19.99}, {'play_minutes': 240.01},
                       {'play_minutes': 0}, {'topology': '2.1', 'sub_delay_ms': -0.01},
                       {'topology': '2.1', 'sub_delay_ms': 20.01}, {'topology': 'biamp'},
                       {'topology': 'biamp', 'tweeter_hpf_hz': 799.99}, {'tweeter_hpf_hz': 799.99},
                       {'enclosure': 'ported'}, {'enclosure': 'ported', 'port_tuning_hz': 30},
                       {'enclosure': 'ported', 'port_tuning_hz': 30, 'subsonic_hpf_hz': 20.99},
                       {'enclosure': 'ported', 'port_tuning_hz': 20, 'subsonic_hpf_hz': 17.99}):
            with self.subTest(system=system):
                self.assert_refused(setup_of(system=system))

    def test_stated_filters(self):
        for item in ({'freq_hz': 1000, 'q': 1, 'gain_db': 0},
                     {'type': 'lowshelf', 'freq_hz': 100, 'q': 0.7071, 'gain_db': -3},
                     {'type': 'highshelf', 'freq_hz': 8000, 'q': 0.7071, 'gain_db': 0}):
            self.assertEqual(eq.check_safety(setup_of(eq=[item])), [], item)
        for item in ({'freq_hz': 1000, 'q': 1, 'gain_db': 0.01},
                     {'type': 'lowshelf', 'freq_hz': 100, 'q': 0.7072, 'gain_db': -3},
                     {'type': 'highshelf', 'freq_hz': 8000, 'q': 0.5, 'gain_db': 0.01}):
            with self.subTest(item=item):
                self.assert_refused(setup_of(eq=[item]))

    def test_header_names_the_levels_of_the_setup_and_the_hard_ceilings(self):
        for system, sweep, identify in (({}, -20, -30), ({'sweep_dbfs': -12, 'identify_dbfs': -20}, -12, -20)):
            text = eq.dsp_config(setup_of(system=system))['yaml']
            self.assertIn(f"This setup's levels: sweeps at most {sweep} dBFS (hard ceiling -12), identify at most "
                          f'{identify} dBFS (hard ceiling -20).', text)

    def test_header_says_that_stated_filters_are_left_out(self):
        value = setup_of(eq=[{'freq_hz': 1000, 'q': 1, 'gain_db': -3},
                             {'type': 'lowshelf', 'freq_hz': 100, 'q': 0.7, 'gain_db': -2}])
        note = '# NOT INCLUDED: the filters stated in "eq" of this setup (2). This configuration has the consensus'
        with input_file(value) as path:
            self.assertIn(note, run_main('dsp-config', '--input', path)[1])
            self.assertIn(note, json.loads(run_main('dsp-config', '--input', path, '--json')[1])['yaml'])
        self.assertEqual(eq.parse_emitted_yaml(eq.dsp_config(value)['yaml']), eq.build_camilladsp_config(setup_of()))
        self.assertNotIn('NOT INCLUDED', eq.dsp_config(setup_of())['yaml'])

    def test_biamp_refusal_says_what_to_add(self):
        code, out, _ = run_main('dsp-config', '--preset', 'two-bay-workbench-and-hood', '--topology', 'biamp')
        self.assertEqual(code, 2)
        self.assertIn('Add "tweeter_hpf_hz" under "system" in a JSON file given with --input: at least 800 Hz', out)

    def test_null_boost_is_named(self):
        report = eq.dsp_config('unsafe-null-boost-fail')
        self.assertIsNone(report['yaml'])
        self.assertTrue(any('null boost refused' in text for text in report['violations']))

    def test_filters_handed_in_are_checked(self):
        with self.assertRaises(eq.UnsafeSetupError):
            eq.build_camilladsp_config(setup_of(), [eq.Filter('peaking', 100.0, 1.0, 1.0)])

    def test_setup_objects_are_checked_again(self):
        setup = eq.Setup('x', (eq.Seat('a', float('nan'), tuple(levels())),))
        with self.assertRaises(eq.ConsensusError):
            eq.analyze(setup)


class CamillaTests(unittest.TestCase):
    SYSTEMS = {'stereo': {}, '2.1': {'topology': '2.1', 'sub_delay_ms': 4},
               'biamp': {'topology': 'biamp', 'tweeter_hpf_hz': 2000}}

    def config(self, system):
        value = setup_of(system=system)
        report = eq.dsp_config(value)
        self.assertEqual(report['violations'], [])
        return value, eq.parse_emitted_yaml(report['yaml'])

    def test_every_topology_lints_without_a_warning(self):
        for name, system in self.SYSTEMS.items():
            for enclosure in ({}, {'enclosure': 'ported', 'port_tuning_hz': 30, 'subsonic_hpf_hz': 22}):
                with self.subTest(name=name, enclosure=enclosure):
                    value, config = self.config({**system, **enclosure})
                    lint = eq.lint_config(value, config)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                    self.assertEqual(eq.audit_config(config, value), [])
                    self.assertEqual(config, eq.build_camilladsp_config(value))
                    self.assertEqual(config['devices']['volume_limit'], 0)
                    self.assertEqual(config['devices']['playback']['channels'], {'stereo': 2, '2.1': 3, 'biamp': 4}[name])

    def test_every_preset(self):
        for name, verdict in VERDICTS.items():
            report = eq.dsp_config(name)
            self.assertEqual(report['verdict'], verdict, name)
            self.assertEqual(report['yaml'] is None, verdict == 'fail')
            if verdict != 'fail':
                self.assertEqual((report['lint']['verdict'], report['lint']['warnings']), ('pass', []))

    def test_topology_argument(self):
        self.assertEqual(eq.dsp_config('two-bay-workbench-and-hood', '2.1')['topology'], '2.1')
        self.assertIsNone(eq.dsp_config('two-bay-workbench-and-hood', 'biamp')['yaml'])
        with self.assertRaises(eq.ConsensusError):
            eq.dsp_config('two-bay-workbench-and-hood', 'mono')

    def test_audit_finds_every_added_gain_or_removed_protection(self):
        value, good = self.config({'topology': 'biamp', 'tweeter_hpf_hz': 2000, 'enclosure': 'ported',
                                   'port_tuning_hz': 30, 'subsonic_hpf_hz': 22})

        def biquad(config):
            return next(item for name, item in config['filters'].items() if name.startswith('consensus_'))

        def drop(config, name):
            for step in config['pipeline']:
                if name in step.get('names', []):
                    step['names'] = [item for item in step['names'] if item != name]

        changes = {
            'processor': lambda c: c.update(processors={'c': {'type': 'Compressor', 'parameters': {
                'makeup_gain': 12}}}),
            'processor_step': lambda c: c['pipeline'].insert(0, {'type': 'Processor', 'name': 'c'}),
            'gain_filter': lambda c: c['filters'].update(g={'type': 'Gain', 'parameters': {'gain': 6}}),
            'boost': lambda c: biquad(c)['parameters'].update(gain=1.0),
            'mixer_gain': lambda c: c['mixers']['split']['mapping'][0]['sources'][0].update(gain=3),
            'mixer_sum': lambda c: c['mixers']['split']['mapping'][0]['sources'].append(
                {'channel': 1, 'gain': 0.0, 'inverted': False}),
            'mixer_dest_twice': lambda c: c['mixers']['split']['mapping'].append(
                copy.deepcopy(c['mixers']['split']['mapping'][0])),
            'volume_limit': lambda c: c['devices'].update(volume_limit=10.0),
            'no_limiter': lambda c: drop(c, 'limiter'),
            'hot_limiter': lambda c: c['filters']['limiter']['parameters'].update(clip_limit=0.0),
            'no_tweeter_highpass': lambda c: drop(c, 'tweeter_highpass'),
            'no_subsonic': lambda c: drop(c, 'subsonic_highpass'),
            'bypass': lambda c: c['pipeline'][0].update(bypassed=True),
            'mixer_after_limiter': lambda c: c['pipeline'].append({'type': 'Mixer', 'name': 'split'}),
            'unreadable': lambda c: c.pop('pipeline')}
        for name, change in changes.items():
            with self.subTest(name=name):
                config = copy.deepcopy(good)
                change(config)
                self.assertTrue(eq.audit_config(config, value))

    def test_the_emitted_text_is_what_is_checked(self):
        value = setup_of()
        config = eq.build_camilladsp_config(value)
        config['filters']['consensus_1']['parameters']['gain'] = 6.0
        with mock.patch.object(eq, 'emit_camilladsp_yaml', return_value=eq.to_yaml(config)):
            report = eq.dsp_config(value)
        self.assertEqual((report['verdict'], report['ok'], report['yaml']), ('fail', False, None))

    def test_yaml_reader_refuses_other_texts(self):
        for text in ('a:\n  b: {', 'a:\na:', 'a:\n  b: 1\n  b: 2', 'a:\n  nothing'):
            with self.subTest(text=text), self.assertRaises(eq.ConsensusError):
                eq.parse_emitted_yaml(text)

    @unittest.skipUnless(shutil.which('camilladsp'), 'camilladsp is not on PATH: camilladsp --check is unrun')
    def test_camilladsp_check(self):
        for system in self.SYSTEMS.values():
            with input_file(eq.dsp_config(setup_of(system=system))['yaml']) as path:
                done = subprocess.run(['camilladsp', '--check', path], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class InputTests(unittest.TestCase):
    def test_refused(self):
        short = {'name': 'a', 'spl_db': levels()[:-1]}
        bad = {
            'no_seat': {'seats': []}, 'nine_seats': setup_of(*(seat(f's{i}') for i in range(9))),
            'short': setup_of(short), 'long': setup_of({'name': 'a', 'spl_db': [*levels(), 80]}),
            'nan': setup_of(seat('a', {100: float('nan')})), 'infinite': setup_of(seat('a', weight=float('inf'))),
            'huge': setup_of(seat('a', weight=10 ** 400)), 'boolean': setup_of(seat('a', weight=True)),
            'same_name': setup_of(seat('a'), seat('A')), 'negative': setup_of(seat('a', weight=-1), seat('b')),
            'zero_sum': setup_of(seat('a', weight=0), seat('b', weight=0)),
            'target': setup_of(target_db=[0.0]), 'alignment': setup_of(alignment='per_seat'),
            'unknown': setup_of(gain=3), 'sealed_port': setup_of(system={'port_tuning_hz': 30}),
            'count': setup_of(solver={'max_filters': 1.5}), 'cut': setup_of(solver={'max_cut_db': 13}),
            'guard': setup_of(solver={'guard_db': 3.1}), 'seats_missing': {}}
        for name, value in bad.items():
            with self.subTest(name=name):
                with self.assertRaises(eq.ConsensusError):
                    eq.parse_setup(value)
                with input_file(value) as path:
                    code, out, _ = run_main('analyze', '--input', path, '--json')
                self.assertEqual(code, 2)
                self.assertFalse(json.loads(out)['ok'])

    def test_two_and_eight_seats(self):
        for count in (2, 8):
            self.assertEqual(eq.analyze(setup_of(*(seat(f's{i}') for i in range(count))))['verdict'], 'pass')

    def test_one_seat_warns(self):
        report = eq.analyze(setup_of(seat('a')))
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('One seat', report['warnings'][0])
        self.assertEqual(eq.analyze(setup_of(seat('a'), seat('b', weight=0)))['verdict'], 'warn')

    def test_unreadable_files(self):
        for text in ('', '[1]', '"two-bay-workbench-and-hood"', '{'):
            with self.subTest(text=text), input_file(text) as path:
                self.assertEqual(run_main('analyze', '--input', path)[0], 2)
        self.assertEqual(run_main('analyze', '--input', str(ROOT))[0], 2)


class CliTests(unittest.TestCase):
    def test_eight_presets_and_their_verdicts(self):
        self.assertEqual({item['name']: item['verdict'] for item in eq.list_presets()}, VERDICTS)
        for name, verdict in VERDICTS.items():
            for command in ('analyze', 'seats', 'consensus', 'compare', 'dsp-config'):
                with self.subTest(name=name, command=command):
                    code, out, err = run_main(command, '--preset', name, '--json')
                    self.assertEqual((code, err), (EXIT[verdict], ''))
                    self.assertEqual(json.loads(out)['verdict'], verdict)
                    self.assertEqual(run_main(command, '--preset', name)[0], EXIT[verdict])

    def test_presets_store_no_verdict(self):
        for values in eq.PRESETS.values():
            self.assertLessEqual(set(values), {'description', 'seats', 'system', 'eq'})

    def test_listings(self):
        self.assertEqual(run_main('presets')[0], 0)
        self.assertEqual(len(json.loads(run_main('presets', '--json')[1])['presets']), 8)
        found = json.loads(run_main('thresholds', '--json')[1])['thresholds']
        for name in ('peak_db', 'low_spread_db', 'most_weight', 'null_db', 'null_bleed_db', 'local_damping',
                     'default_guard_db', 'tweeter_hpf_min_hz'):
            self.assertIn(name, found)
            self.assertIn(name, run_main('thresholds')[1])

    def test_wrong_arguments(self):
        for args in ((), ('play',), ('analyze',), ('analyze', '--preset', 'x'),
                     ('analyze', '--preset', 'x', '--input', 'y')):
            with self.subTest(args=args):
                code, out, err = run_main(*args)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))


class PipeTests(unittest.TestCase):
    """In a process of its own, as the interpreter flushes stdout once more at its end."""

    def module(self, *args, **options):
        return subprocess.run([sys.executable, '-B', '-m', NAME, *args], text=True, cwd=ROOT, timeout=60, **options)

    def closed(self, args, stream):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            other = 'stderr' if stream == 'stdout' else 'stdout'
            return self.module(*args, **{stream: writer, other: subprocess.PIPE})
        finally:
            os.close(writer)

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_a_reader_that_left(self):
        for args, code in ((('analyze', '--preset', 'two-bay-workbench-and-hood'), 0),
                           (('seats', '--preset', 'single-seat-degenerate-warn', '--json'), 1),
                           (('consensus', '--preset', 'corner-boom-all-seats'), 0),
                           (('compare', '--preset', 'unsafe-null-boost-fail'), 2),
                           (('dsp-config', '--preset', 'three-zone-shop-uniform'), 0),
                           (('presets',), 0), (('thresholds', '--json'), 0), (('--help',), 0),
                           (('analyze', '--preset', 'x', '--json'), 2)):
            with self.subTest(args=args):
                done = self.closed(args, 'stdout')
                self.assertEqual((done.returncode, done.stderr), (code, ''))

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_nobody_reads_stderr(self):
        for args in ((), ('analyze', '--preset', 'x')):
            done = self.closed(args, 'stderr')
            self.assertEqual((done.returncode, done.stdout), (2, ''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_an_error(self):
        with open('/dev/full', 'w') as full:
            done = self.module('presets', stdout=full, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 2)
        self.assertTrue(done.stderr.startswith('error: output: '), done.stderr)


class DocTests(unittest.TestCase):
    BLOCK = re.compile(r'<!-- exit (\d) -->\n```sh\npython3 -m ' + re.escape(NAME)
                       + r' ([^\n]*)\n```\n\n```(?:text|yaml)\n(.*?)```\n', re.DOTALL)

    def test_every_console_block_is_real_output(self):
        text = DOC.read_text(encoding='utf-8')
        blocks = self.BLOCK.findall(text)
        self.assertEqual(len(blocks), len(re.findall(r'^```sh$', text, re.MULTILINE)))
        self.assertGreaterEqual(len(blocks), 6)
        for code, args, output in blocks:
            with self.subTest(args=args):
                found = run_main(*shlex.split(args))
                self.assertEqual((found[0], found[1], found[2]), (int(code), output, ''))


class ModuleTests(unittest.TestCase):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_standard_library_and_repository_only(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertLessEqual({item.name for item in node.names}, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 or node.module in sys.stdlib_module_names, node.module)

    def test_no_chance_clock_network_process_or_environment(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        names |= {item.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for item in node.names}
        self.assertEqual(names & {'random', 'time', 'socket', 'subprocess', 'environ', 'getenv'}, set())


if __name__ == '__main__':
    unittest.main()
