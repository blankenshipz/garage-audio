"""Group delay and phase alignment engine: filter math, alignment, limits, CamillaDSP output, command line. Synthetic, stdlib only."""
import cmath
import contextlib
import copy
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from garage_audio import group_delay_advisor as gd
from garage_audio import group_delay_phase_alignment_engine as engine
from garage_audio.dsp_linter import analyze_chain_response

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'garage_audio.group_delay_phase_alignment_engine'
PAGE = ROOT / 'docs/group-delay-phase-alignment-engine.md'
UNSAFE = {'unsafe-delay-refused': 'low_delay_ms', 'unsafe-limiter-refused': 'limiter_dbfs',
          'unsafe-subsonic-refused': 'subsonic_hz'}
EMITTING = [name for name in engine.PRESETS if name not in UNSAFE]
RATE = 48000
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, '5', [5], 10 ** 400)


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def response(sections, freq, rate=RATE):
    """The complex response from the coefficients, written out here and independent of the engine."""
    z = cmath.exp(-2j * math.pi * freq / rate)
    value = 1
    for b0, b1, b2, a0, a1, a2 in sections:
        value *= (b0 + b1 * z + b2 * z * z) / (a0 + a1 * z + a2 * z * z)
    return value


def slope_ms(sections, freq, rate=RATE):
    """-dphi/domega in ms as a central difference."""
    step = freq * 1e-4
    turn = cmath.phase(response(sections, freq + step, rate) / response(sections, freq - step, rate))
    return -1000 * turn / (4 * math.pi * step)


def degrees(sections, freq):
    return math.degrees(cmath.phase(response(sections, freq)))


class Case(unittest.TestCase):
    def refused(self, text, function, *args, **values):
        with self.assertRaisesRegex(engine.PhaseAlignmentError, text) as caught:
            function(*args, **values)
        return caught.exception

    def check(self, report, name):
        item, = (item for item in report['findings'] if item['check'] == name)
        return item['verdict']


class FilterTests(Case):
    def test_first_order_allpass(self):
        section = engine.allpass_biquad(1, 100.0)
        self.assertAlmostEqual(degrees([section], 100.0), -90.0, places=6)
        self.assertAlmostEqual(degrees([section], 0.01), 0.0, delta=0.05)
        self.assertAlmostEqual(slope_ms([section], 1.0), 2000 / (2 * math.pi * 100), delta=0.01)
        self.assertAlmostEqual(slope_ms([section], 100.0), 1000 / (2 * math.pi * 100), delta=0.01)

    def test_second_order_allpass(self):
        for q in (0.5, 0.7071, 1.0, 2.0):
            with self.subTest(q=q):
                section = engine.allpass_biquad(2, 100.0, q)
                self.assertAlmostEqual(abs(degrees([section], 100.0)), 180.0, places=4)
                self.assertAlmostEqual(slope_ms([section], 100.0), 4000 * q / (2 * math.pi * 100), delta=0.02)

    def test_allpass_never_changes_the_level(self):
        for order in (1, 2):
            for freq in engine.CURVE_HZ:
                self.assertAlmostEqual(abs(response([engine.allpass_biquad(order, 315.0, 1.0)], freq)), 1.0, places=9)

    def test_allpass_refuses_bad_values(self):
        for order in (0, 3, True, 1.0, '1'):
            self.refused('order', engine.allpass_biquad, order, 100.0)
        for freq in (0, -1, 24000, *NOT_NUMBERS):
            self.refused('freq_hz', engine.allpass_biquad, 1, freq)
        for q in (0, -1, math.nan):
            self.refused('freq_hz', engine.allpass_biquad, 2, 100.0, q)

    def test_butterworth_phase_and_level_at_the_corner(self):
        for topology, turn in (('BW2', 90.0), ('BW4', 180.0)):
            for kind, sign in (('lowpass', -1), ('highpass', 1)):
                with self.subTest(topology=topology, kind=kind):
                    sections = gd.crossover_biquads(topology, kind, 80.0, RATE)
                    value = response(sections, 80.0)
                    self.assertAlmostEqual(20 * math.log10(abs(value)), -3.0103, places=3)
                    self.assertAlmostEqual(abs(value - cmath.rect(abs(value), math.radians(sign * turn))), 0, places=6)

    def test_linkwitz_riley_is_minus_six_db_at_the_corner(self):
        for topology in ('LR2', 'LR4', 'LR8'):
            for kind in ('lowpass', 'highpass'):
                with self.subTest(topology=topology, kind=kind):
                    value = response(gd.crossover_biquads(topology, kind, 80.0, RATE), 80.0)
                    self.assertAlmostEqual(20 * math.log10(abs(value)), -6.0206, places=3)

    def test_linkwitz_riley_4_group_delay_far_below_the_corner(self):
        sections = gd.crossover_biquads('LR4', 'lowpass', 80.0, RATE)
        self.assertAlmostEqual(slope_ms(sections, 1.0), 2000 * math.sqrt(2) / (2 * math.pi * 80), delta=0.01)

    def test_linkwitz_riley_4_ways_sum_flat_and_in_phase(self):
        low, high = (gd.crossover_biquads('LR4', kind, 80.0, RATE) for kind in ('lowpass', 'highpass'))
        for freq in engine.CURVE_HZ[:-2]:
            with self.subTest(freq=freq):
                self.assertAlmostEqual(abs(response(low, freq) + response(high, freq)), 1.0, places=5)

    def test_model_matches_the_coefficients(self):
        """Phase and -dphi/domega of every filter type, against the difference quotient of this file."""
        for topology in engine.CHOICES['crossover_topology']:
            setup = engine._setup(None, {
                'crossover_topology': topology, 'subsonic_hz': 20.0, 'eq_gain_db': -6.0, 'eq_q': 2.0, 'shelf_gain_db': -4.0})
            for way in ('low', 'high'):
                sections = engine._sections(setup, way, {'way': way, 'order': 2, 'freq_hz': 90.0, 'q': 0.7071})
                for freq in (20.0, 50.0, 80.0, 200.0, 1000.0):
                    with self.subTest(topology=topology, way=way, freq=freq):
                        found = gd.cascade_response(sections, freq, RATE)
                        wanted = response(sections, freq)
                        self.assertAlmostEqual(abs(engine._complex(found) / wanted - 1), 0, places=6)
                        self.assertAlmostEqual(found.group_delay_ms, slope_ms(sections, freq), delta=0.002)

    def test_low_shelf_only_cuts(self):
        section = engine.lowshelf_biquad(60.0, 0.7071, -6.0)
        self.assertAlmostEqual(20 * math.log10(abs(response([section], 0.5))), -6.0, places=2)
        for freq in engine.CURVE_HZ:
            self.assertLessEqual(abs(response([section], freq)), 1 + 1e-9)
        self.refused('shelf_gain_db', engine.lowshelf_biquad, 60.0, 0.7071, 0.1)
        self.refused('shelf_q', engine.lowshelf_biquad, 60.0, 0.71, -3.0)


class SumTests(Case):
    def test_two_equal_ways(self):
        for phase, wanted in ((0, 6.0206), (90, 3.0103), (120, 0.0), (-120, 0.0), (180, engine.SILENCE_DB)):
            with self.subTest(phase=phase):
                self.assertAlmostEqual(engine.sum_level_db(phase), wanted, places=3)

    def test_unequal_ways_cannot_cancel(self):
        self.assertAlmostEqual(engine.sum_level_db(180, 6.0206), -6.0206, places=3)
        self.assertAlmostEqual(engine.sum_level_db(180, -10), 20 * math.log10(1 - 10 ** -0.5), places=6)

    def test_refuses_what_is_no_number(self):
        for value in NOT_NUMBERS:
            self.refused('finite', engine.sum_level_db, value)
            self.refused('finite', engine.sum_level_db, 0, value)

    def test_model_sums_in_phase_ways_6_db_above_each(self):
        point, = (item for item in engine.curve(crossover_hz=80.0)['points'] if item['freq_hz'] == 80.0)
        self.assertAlmostEqual(point['sum_db'] - point['low_db'], 6.0206, places=3)
        self.assertAlmostEqual(point['low_db'], point['high_db'], places=3)

    def test_lr2_cancels_without_an_inversion(self):
        report = engine.analyze('biamp-lr2-polarity')
        self.assertEqual(report['before']['state_at_crossover'], 'null')
        self.assertGreater(report['before']['loss_at_crossover_db'], 60)
        self.assertEqual(report['alignment']['low_polarity'], 'inverted')
        self.assertEqual(report['after']['state_at_crossover'], 'in_phase')
        self.assertAlmostEqual(report['after']['sum_at_crossover_db'], 0.0, places=3)

    def test_states(self):
        for loss, wanted in ((0, 'in_phase'), (1.5, 'in_phase'), (1.6, 'dip'), (11.9, 'dip'), (12, 'null'), (120, 'null')):
            self.assertEqual(engine._state(loss), wanted)


class AudibilityTests(Case):
    def test_known_points(self):
        for freq, wanted in ((50, 8.0), (100, 3.2), (500, 2.0), (1000, 1.5), (2000, 1.0)):
            self.assertAlmostEqual(engine.audibility_threshold_ms(freq), wanted, places=9)

    def test_held_outside_and_falling_between(self):
        self.assertAlmostEqual(engine.audibility_threshold_ms(20), 8.0)
        self.assertAlmostEqual(engine.audibility_threshold_ms(20000), 1.0)
        values = [engine.audibility_threshold_ms(freq) for freq in engine.CURVE_HZ]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertAlmostEqual(engine.audibility_threshold_ms(math.sqrt(50 * 100)), math.sqrt(8 * 3.2))

    def test_refused_frequencies(self):
        for freq in (19.9, 20001, 0, -50, *NOT_NUMBERS):
            self.refused('freq_hz', engine.audibility_threshold_ms, freq)

    def test_margin_is_threshold_minus_mismatch(self):
        for name in EMITTING:
            after = engine.analyze(name)['after']
            with self.subTest(name=name):
                self.assertAlmostEqual(after['group_delay_margin_ms'],
                                       after['group_delay_threshold_ms'] - after['group_delay_mismatch_ms'], places=5)
                self.assertAlmostEqual(after['group_delay_threshold_ms'],
                                       engine.audibility_threshold_ms(after['group_delay_mismatch_hz']), places=4)

    def test_mismatch_above_the_threshold_warns_and_twice_fails(self):
        threshold = engine.audibility_threshold_ms(80.0)
        for share, wanted in ((0.5, 'pass'), (1.2, 'warn'), (2.6, 'fail')):
            report = engine.analyze(crossover_hz=80.0, low_delay_ms=round(threshold * share, 2))
            with self.subTest(share=share):
                self.assertEqual(self.check(report, 'group_delay'), wanted)


class AlignmentTests(Case):
    def test_equal_distances_need_nothing(self):
        align = engine.analyze()['alignment']
        self.assertEqual((align['low_delay_ms'], align['high_delay_ms'], align['low_polarity']), (0.0, 0.0, 'normal'))

    def test_late_low_way_delays_the_high_way(self):
        report = engine.analyze(low_distance_m=3.52, high_distance_m=2.5)
        travel = 1.02 / engine.SPEED_OF_SOUND_MPS * 1000
        self.assertEqual(report['alignment']['low_delay_ms'], 0.0)
        self.assertAlmostEqual(report['alignment']['high_delay_ms'], travel, delta=0.5)
        self.assertEqual(report['alignment']['delayed_way'], 'mains')

    def test_late_high_way_delays_the_low_way(self):
        report = engine.analyze(low_distance_m=2.5, high_distance_m=3.52)
        self.assertEqual(report['alignment']['high_delay_ms'], 0.0)
        self.assertAlmostEqual(report['alignment']['low_delay_ms'], 1.02 / engine.SPEED_OF_SOUND_MPS * 1000, delta=0.5)
        self.assertEqual(report['alignment']['delayed_way'], 'sub')

    def test_delays_are_never_negative_nor_above_20_ms(self):
        for low in (0.3, 2.0, 6.0, 9.0, 15.0):
            for high in (0.3, 3.0, 15.0):
                for polarity in ('auto', 'inverted'):
                    align = engine.analyze(low_distance_m=low, high_distance_m=high, polarity=polarity)['alignment']
                    with self.subTest(low=low, high=high, polarity=polarity):
                        for way in ('low', 'high'):
                            self.assertTrue(0.0 <= align[way + '_delay_ms'] <= 20.0)
                            self.assertEqual(math.copysign(1, align[way + '_delay_ms']), 1)
                        self.assertEqual(min(align['low_delay_ms'], align['high_delay_ms']), 0.0)

    def test_delays_are_whole_samples(self):
        for rate in engine.SAMPLE_RATES:
            align = engine.analyze('corner-sub-misaligned', sample_rate_hz=rate)['alignment']
            with self.subTest(rate=rate):
                self.assertIs(type(align['high_delay_samples']), int)
                self.assertAlmostEqual(align['high_delay_ms'], 1000 * align['high_delay_samples'] / rate, places=5)
                self.assertAlmostEqual(align['high_delay_ms'], 5.94, delta=0.05)

    def test_more_than_20_ms_fails_and_stays_near_the_limit(self):
        report = engine.analyze(low_distance_m=15.0, high_distance_m=1.0)
        self.assertEqual((report['verdict'], self.check(report, 'delay_range')), ('fail', 'fail'))
        self.assertEqual(report['alignment']['source'], 'limited')
        self.assertEqual(report['alignment']['low_delay_ms'], 0.0)
        self.assertTrue(20 - 1000 / 80 <= report['alignment']['high_delay_ms'] <= 20)
        self.assertLess(report['after']['group_delay_mismatch_ms'], report['before']['group_delay_mismatch_ms'])

    def test_misaligned_corner_sub_is_repaired(self):
        report = engine.analyze('corner-sub-misaligned')
        self.assertEqual(report['before']['state_at_crossover'], 'null')
        self.assertEqual(report['after']['state_at_crossover'], 'in_phase')
        self.assertLess(report['after']['worst_phase_error_deg'], 20)
        self.assertLess(report['after']['ripple_db'], report['before']['ripple_db'] - 10)

    def test_no_whole_sample_nearby_is_clearly_better(self):
        """The recommended delay against its neighbors, judged as stated delays."""
        best = engine.analyze('corner-sub-misaligned')
        samples = best['alignment']['high_delay_samples']
        for other in (samples - 60, samples - 30, samples + 30, samples + 60):
            stated = engine.analyze('corner-sub-misaligned', high_delay_ms=1000 * other / RATE)
            with self.subTest(other=other):
                self.assertGreater(stated['after']['worst_phase_error_deg'], best['after']['worst_phase_error_deg'])

    def test_stated_delay_is_judged_and_not_replaced(self):
        report = engine.analyze('corner-sub-misaligned', high_delay_ms=0.0)
        self.assertEqual((report['verdict'], report['alignment']['source']), ('fail', 'stated'))
        self.assertEqual(report['alignment']['high_delay_ms'], 0.0)
        self.assertIn('Leave the delays', report['recommendations'][0])

    def test_stated_polarity_is_kept(self):
        for polarity in ('normal', 'inverted'):
            for values in ({}, {'low_delay_ms': 1.0}):
                self.assertEqual(engine.analyze(polarity=polarity, **values)['alignment']['low_polarity'], polarity)

    def test_wrong_polarity_is_a_null(self):
        report = engine.analyze(polarity='inverted', low_delay_ms=0.0)
        self.assertEqual((report['verdict'], report['after']['state_at_crossover']), ('fail', 'null'))
        self.assertAlmostEqual(report['after']['worst_phase_error_deg'], 180.0, places=3)

    def test_presets(self):
        for item in engine.list_presets()['presets']:
            with self.subTest(name=item['name']):
                self.assertEqual(item['verdict'], 'refused' if item['name'] in UNSAFE else 'pass')


class AllpassTests(Case):
    def test_only_on_request(self):
        report = engine.analyze('sealed-mains-ported-sub')
        self.assertEqual(report['allpass'], {'used': False, 'filter': None, 'reason': 'Not requested.'})

    def test_used_one_keeps_the_rules(self):
        base, better = engine.analyze('sealed-mains-ported-sub'), engine.analyze('sealed-mains-ported-sub-allpass')
        self.assertTrue(better['allpass']['used'])
        before, after = base['after'], better['after']
        self.assertLessEqual(after['worst_phase_error_deg'], before['worst_phase_error_deg'] - engine.ALLPASS_GAIN_DEG)
        self.assertLessEqual(after['group_delay_mismatch_ms'] / after['group_delay_threshold_ms'],
                             before['group_delay_mismatch_ms'] / before['group_delay_threshold_ms'])
        self.assertLessEqual(after['system_excess_ms'] / after['system_threshold_ms'],
                             max(1, before['system_excess_ms'] / before['system_threshold_ms']))

    def test_order_as_requested(self):
        for wanted, order in (('first', 1), ('second', 2)):
            report = engine.dsp_config('sealed-mains-ported-sub', allpass=wanted)
            with self.subTest(wanted=wanted):
                if report['allpass']['used']:
                    self.assertEqual(report['allpass']['filter']['order'], order)
                kinds = [item['parameters'].get('type') for item in report['camilladsp_config']['filters'].values()]
                self.assertEqual(sum(kind in ('Allpass', 'AllpassFO') for kind in kinds), report['allpass']['used'])

    def test_none_where_nothing_can_be_better(self):
        report = engine.analyze(allpass='auto')
        self.assertFalse(report['allpass']['used'])
        self.assertIn('No all-pass', report['allpass']['reason'])

    def test_cannot_hide_that_more_than_20_ms_are_needed(self):
        """21 ms are needed here. With an all-pass 19.7 ms would do, but that must not turn the FAIL into a PASS."""
        values = {'crossover_hz': 120.0, 'low_distance_m': 2.5, 'high_distance_m': 9.7}
        options = [f"--{name.replace('_', '-')}={value}" for name, value in values.items()]
        plain = engine.analyze(**values)
        self.assertEqual(self.check(plain, 'delay_range'), 'fail')
        for wanted in ('first', 'second', 'auto'):
            with self.subTest(wanted=wanted), tempfile.TemporaryDirectory() as folder:
                report = engine.analyze(**values, allpass=wanted)
                for key in ('verdict', 'alignment', 'after', 'findings', 'recommendations'):
                    self.assertEqual(report[key], plain[key])
                self.assertEqual((report['verdict'], report['alignment']['source']), ('fail', 'limited'))
                self.assertFalse(report['allpass']['used'])
                self.assertIn('Not searched', report['allpass']['reason'])
                status, out, _ = run('analyze', *options, '--allpass', wanted, '--json')
                self.assertEqual((status, json.loads(out)), (1, json.loads(json.dumps(report))))
                status, out, _ = run('analyze', *options, '--allpass', wanted)
                self.assertEqual(status, 1)
                self.assertIn('[FAIL] delay_range: The alignment needs 21.000 ms', out)
                path = os.path.join(folder, 'new.yml')
                status, out, _ = run('dsp-config', *options, '--allpass', wanted, '--output', path, '--json')
                self.assertEqual((status, json.loads(out)['camilladsp_yaml'], os.listdir(folder)), (1, None, []))

    def test_not_with_a_stated_delay(self):
        self.refused('allpass', engine.analyze, allpass='auto', low_delay_ms=1.0)


class LimitTests(Case):
    def test_delay(self):
        for name in ('low_delay_ms', 'high_delay_ms'):
            for value in (0, 0.0, 20, 20.0):
                self.assertFalse(engine.analyze(**{name: value})['refused'])
            for value in (-0.001, 20.001, 25, -1):
                self.refused(name, engine.analyze, **{name: value})

    def test_eq_and_shelf_are_cut_only(self):
        for name in ('eq_gain_db', 'shelf_gain_db'):
            for value in (0.0, -0.1, -24.0):
                self.assertFalse(engine.analyze(**{name: value})['refused'])
            for value in (0.001, 3.0, -24.1):
                self.refused(name, engine.analyze, **{name: value})

    def test_shelf_q(self):
        engine.analyze(shelf_gain_db=-3.0, shelf_q=0.7071)
        for value in (0.70711, 1.0, 0.0, -0.5):
            self.refused('shelf_q', engine.analyze, shelf_gain_db=-3.0, shelf_q=value)

    def test_limiter(self):
        for value in (-12.0, -0.1):
            self.assertEqual(engine.dsp_config(limiter_dbfs=value)['camilladsp_config']['filters']['output_limiter'][
                'parameters']['clip_limit'], value)
        for value in (0.0, -0.09, 1.0, -12.01):
            self.refused('limiter_dbfs', engine.dsp_config, limiter_dbfs=value)

    def test_subsonic_floor(self):
        for tuning, wanted in ((15, 18.0), (20, 18.0), (25.714, 18.0), (30, 21.0), (40, 28.0), (60, 42.0)):
            self.assertAlmostEqual(engine.subsonic_floor_hz(tuning), wanted, places=3)

    def test_port_needs_the_subsonic_filter(self):
        self.refused('subsonic_hz', engine.analyze, port_tuning_hz=30.0)
        for tuning, low, good in ((35.0, 24.4, 24.5), (20.0, 17.9, 18.0)):
            self.refused('subsonic_hz', engine.analyze, port_tuning_hz=tuning, subsonic_hz=low)
            self.assertFalse(engine.analyze(port_tuning_hz=tuning, subsonic_hz=good)['refused'])

    def test_undeclared_port_is_said_everywhere(self):
        cases = (({}, 'No subsonic high-pass is applied to the sub (output 2)'),
                 ({'low_box_hz': 35.0}, 'No subsonic high-pass is applied to the sub (output 2)'),
                 ({'system': 'biamp'}, 'No subsonic high-pass is applied to the woofer (output 0 and 1)'),
                 ({'subsonic_hz': 10.0}, 'The subsonic high-pass at 10 Hz on the sub (output 2) was not checked'))
        for values, wanted in cases:
            options = [f"--{name.replace('_', '-')}={value}" for name, value in values.items()]
            with self.subTest(values=values), tempfile.TemporaryDirectory() as folder:
                note, = (text for text in engine.analyze(**values)['notes'] if text.startswith(wanted))
                self.assertIn('state --port-tuning-hz and --subsonic-hz', note)
                self.assertIn(f'\nNote: {note}\n', run('analyze', *options)[1])
                for command in engine.ACTIONS:
                    self.assertIn(note, json.loads(run(command, *options, '--json')[1])['notes'])
                path = Path(folder, 'new.yml')
                self.assertEqual(run('dsp-config', *options, '--output', str(path))[0], 0)
                for text in (run('dsp-config', *options)[1], path.read_text(encoding='utf-8')):
                    self.assertIn(f'\n# Note: {note}\n', text.split('\ndevices:')[0] + '\n')

    def test_declared_port_needs_no_note(self):
        report = engine.dsp_config('corner-sub-misaligned')
        self.assertFalse([text for text in report['notes'] if 'subsonic high-pass' in text])

    def test_subsonic_stays_below_the_crossover(self):
        self.refused('subsonic_hz', engine.analyze, crossover_hz=60.0, subsonic_hz=50.0)

    def test_tweeter_crossover(self):
        self.refused('crossover_hz', engine.analyze, system='biamp', crossover_hz=799.0)
        self.refused('crossover_hz', engine.analyze, system='2.1', crossover_hz=201.0)

    def test_every_number_refuses_what_is_no_number(self):
        for name in engine.NUMBERS:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.assertEqual(self.refused(name, engine.analyze, **{name: value}).code, 'invalid_argument')

    def test_every_number_has_its_range(self):
        for name, (low, high, _) in engine.NUMBERS.items():
            for value in (low - 0.01, high + 0.01):
                with self.subTest(name=name, value=value):
                    self.refused(name, engine.analyze, **{name: value})

    def test_choices_and_sample_rates(self):
        for name in engine.CHOICES:
            for value in ('nope', 1, ['auto']):
                self.refused(name, engine.analyze, **{name: value})
        for value in (48000.0, 47999, True, '48000'):
            self.refused('sample_rate_hz', engine.analyze, sample_rate_hz=value)

    def test_unknown_field_and_preset(self):
        self.refused('makeup_gain_db', engine.analyze, makeup_gain_db=0.0)
        self.refused('preset', engine.analyze, 'nope')

    def test_box_is_sealed_or_ported(self):
        self.refused('low_box_hz', engine.analyze, port_tuning_hz=30.0, subsonic_hz=22.0, low_box_hz=40.0)


class CamillaTests(Case):
    def setUp(self):
        self.report = engine.dsp_config('corner-sub-misaligned')
        self.config = copy.deepcopy(self.report['camilladsp_config'])

    def unsafe(self, text, system='2.1', port_tuning_hz=28.0):
        self.assertEqual(self.refused(text, engine.assert_safe_config, self.config, system, port_tuning_hz).code,
                         'unsafe_config')

    def parameters(self, name):
        return self.config['filters'][name]['parameters']

    def test_linter_finds_nothing(self):
        cases = [(name, {}) for name in EMITTING]
        cases += [(None, {'crossover_topology': topology, 'shelf_gain_db': -3.0, 'eq_gain_db': -2.0, 'system': system})
                  for topology in engine.CHOICES['crossover_topology'] for system in ('2.1', 'biamp')]
        for preset, values in cases:
            with self.subTest(preset=preset, values=values):
                report = engine.dsp_config(preset, **values)
                self.assertTrue(report['ok'])
                self.assertEqual(report['linter'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_text_is_the_configuration(self):
        for name in EMITTING:
            report = engine.dsp_config(name)
            self.assertEqual(engine.parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])

    def test_says_what_was_reported(self):
        self.assertAlmostEqual(self.parameters('mains_delay')['delay'], self.report['alignment']['high_delay_ms'], places=6)
        self.assertEqual(self.parameters('sub_delay')['delay'], 0.0)
        self.assertEqual(self.parameters('output_limiter'), {'clip_limit': -3.0, 'soft_clip': False})
        self.assertEqual(self.parameters('sub_subsonic_highpass')['freq'], 20.0)
        self.assertEqual(self.parameters('sub_eq_cut')['gain'], -5.0)
        for step in self.config['pipeline'][1:]:
            self.assertEqual(step['names'][-1], 'output_limiter')

    def test_polarity_is_in_the_mixer(self):
        config = engine.dsp_config('biamp-lr2-polarity')['camilladsp_config']
        flags = [source['inverted'] for output in config['mixers']['split']['mapping'] for source in output['sources']]
        self.assertEqual(flags, [True, True, False, False])

    def test_configuration_removes_the_null(self):
        """Both outputs added up at the listener, only from the YAML and the distances, through the model of the linter."""
        config = engine.parse_yaml(engine.dsp_config(low_distance_m=4.6, high_distance_m=2.4)['camilladsp_yaml'])
        freqs = [60.0, 80.0, 105.0]
        channels = analyze_chain_response(config, frequencies_hz=freqs)['channels']
        for index, freq in enumerate(freqs):
            ways = []
            for channel, distance in ((0, 2.4), (2, 4.6)):
                item, = (item for item in channels if item['channel'] == channel)
                ways.append(cmath.rect(10 ** (item['magnitude_db'][index] / 20), math.radians(
                    item['phase_deg'][index]) - 2 * math.pi * freq * distance / engine.SPEED_OF_SOUND_MPS))
            with self.subTest(freq=freq):
                self.assertAlmostEqual(20 * math.log10(abs(sum(ways))), 0.0, delta=0.1)

    def test_no_output_is_ever_above_its_input(self):
        for name in EMITTING:
            config = engine.dsp_config(name)['camilladsp_config']
            for item in analyze_chain_response(config, frequencies_hz=list(engine.CURVE_HZ))['channels']:
                with self.subTest(name=name, channel=item['channel']):
                    self.assertLessEqual(max(item['magnitude_db']), 1e-3)

    def test_other_response_than_reported_is_found(self):
        setup, _, plan, _ = engine._judge('corner-sub-misaligned', {})
        engine._assert_implements(self.config, setup, plan)
        for change in (lambda config: config['filters']['mains_delay']['parameters'].update(delay=0.0),
                       lambda config: config['filters']['sub_lowpass']['parameters'].update(freq=90.0),
                       lambda config: config['filters']['sub_eq_cut']['parameters'].update(gain=-1.0),
                       lambda config: [source.update(inverted=True) for source in
                                       config['mixers']['split']['mapping'][2]['sources']]):
            config = copy.deepcopy(self.config)
            change(config)
            self.refused('does not do what was reported', engine._assert_implements, config, setup, plan)

    def test_gain_is_refused_everywhere(self):
        for name, value in (('mixer', 0.1), ('mixer', math.nan), ('volume', 1.0), ('volume', None), ('eq', 0.5)):
            self.setUp()
            if name == 'mixer':
                self.config['mixers']['split']['mapping'][0]['sources'][0]['gain'] = value
            elif name == 'volume':
                self.config['devices']['volume_limit'] = value
            else:
                self.parameters('sub_eq_cut')['gain'] = value
            with self.subTest(name=name, value=value):
                self.unsafe('gain|volume_limit')

    def test_two_sources_together_cannot_add_gain(self):
        for source in self.config['mixers']['split']['mapping'][2]['sources']:
            source['gain'] = -3.0
        self.unsafe('mixer can add gain')

    def test_other_filters_and_steps_are_refused(self):
        for item in ({'type': 'Gain', 'parameters': {'gain': 0.0}}, {'type': 'Conv', 'parameters': {}},
                     {'type': 'BiquadCombo', 'parameters': {'type': 'GraphicEqualizer', 'gains': [3.0]}},
                     {'type': 'Biquad', 'parameters': {'type': 'Highshelf', 'freq': 90.0, 'gain': -1.0, 'q': 0.7}}):
            self.setUp()
            self.config['filters']['extra'] = item
            with self.subTest(item=item):
                self.unsafe('extra')
        self.setUp()
        self.config['processors'] = {'loud': {'type': 'Compressor', 'parameters': {'makeup_gain': 6.0}}}
        self.unsafe('unknown or missing part')
        self.setUp()
        self.config['pipeline'][1]['bypassed'] = True
        self.unsafe('exactly one step')

    def test_limiter_is_mandatory_and_last(self):
        self.config['pipeline'][3]['names'].remove('output_limiter')
        self.unsafe('Limiter must be the last')
        self.setUp()
        self.config['pipeline'][1]['names'].reverse()
        self.unsafe('Limiter must be the last')
        for value in (0.0, -12.5, math.nan):
            self.setUp()
            self.parameters('output_limiter')['clip_limit'] = value
            self.unsafe('output_limiter')

    def test_delay_shelf_and_subsonic_of_a_finished_configuration(self):
        for value in (-0.1, 20.1, math.inf):
            self.setUp()
            self.parameters('mains_delay')['delay'] = value
            self.unsafe('mains_delay')
        self.setUp()
        self.parameters('mains_delay')['delay'] = 15.0
        self.config['pipeline'][1]['names'].insert(0, 'mains_delay')
        self.unsafe('above 20 ms in all')
        self.setUp()
        self.config['filters']['sub_eq_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': 60.0, 'gain': -3.0, 'q': 0.8}}
        self.unsafe('the Q is wrong')
        self.setUp()
        self.parameters('sub_subsonic_highpass')['freq'] = 17.0
        self.unsafe('ported box')

    def test_incomplete_configurations_are_refused(self):
        for config in (None, {}, [], 'text', {'devices': {}, 'filters': {}, 'mixers': {}, 'pipeline': []}):
            self.config = config
            with self.subTest(config=config):
                self.unsafe('')

    def test_failed_verdict_has_no_configuration(self):
        report = engine.dsp_config('corner-sub-misaligned', high_delay_ms=0.0)
        self.assertEqual(report['verdict'], 'fail')
        self.assertIsNone(report['camilladsp_yaml'])
        self.assertIsNone(report['camilladsp_config'])

    def test_camilladsp_missing_passed_failed_and_stuck(self):
        with mock.patch.object(engine.shutil, 'which', return_value=None):
            self.assertEqual(engine.camilladsp_check('x')['status'], 'skipped')
        with mock.patch.object(engine.shutil, 'which', return_value='camilladsp'):
            for code, wanted in ((0, 'passed'), (101, 'failed')):
                with mock.patch.object(engine.subprocess, 'run', return_value=mock.Mock(returncode=code)) as call:
                    self.assertEqual(engine.camilladsp_check('x')['status'], wanted)
                    self.assertEqual(call.call_args.args[0][:2], ['camilladsp', '--check'])
            with mock.patch.object(engine.subprocess, 'run', side_effect=subprocess.TimeoutExpired('camilladsp', 20)):
                self.assertEqual(engine.camilladsp_check('x')['status'], 'failed')
                self.refused('--check did not pass', engine.dsp_config)

    def test_camilladsp_without_a_temporary_file(self):
        error = FileNotFoundError(2, 'No usable temporary directory found')
        with (mock.patch.object(engine.shutil, 'which', return_value='camilladsp'),
              mock.patch.object(engine.tempfile, 'TemporaryDirectory', side_effect=error),
              tempfile.NamedTemporaryFile() as taken):
            path = taken.name + '.yml'
            status, out, err = run('dsp-config', '--output', path)
            self.assertEqual((status, out, os.path.exists(path)), (2, '', False))
            self.assertRegex(err, r'\Aerror: camilladsp: [^\n]*temporary file[^\n]+\n\Z')
            status, out, err = run('dsp-config', '--json')
            self.assertEqual((status, err, json.loads(out)['refused']), (2, '', True))
            self.assertNotIn('camilladsp_yaml', json.loads(out))

    @unittest.skipUnless(shutil.which('camilladsp'), 'needs camilladsp')
    def test_real_camilladsp_accepts_every_preset(self):
        for name in EMITTING:
            self.assertEqual(engine.dsp_config(name)['camilladsp_check']['status'], 'passed')


class CommandTests(Case):
    def test_json_of_every_command(self):
        for command in engine.ACTIONS:
            for name in EMITTING:
                status, out, err = run(command, '--preset', name, '--json')
                report = json.loads(out)
                with self.subTest(command=command, name=name):
                    self.assertEqual((status, err, report['ok'], report['synthetic']), (0, '', True, True))
                    self.assertEqual((report['kind'], report['preset']), (engine.KIND, name))
        for command in ('presets', 'thresholds'):
            self.assertEqual(run(command, '--json')[0], 0)
            json.loads(run(command, '--json')[1])

    def test_curve_covers_20_hz_to_20_khz(self):
        points = json.loads(run('curve', '--json')[1])['points']
        self.assertEqual((points[0]['freq_hz'], points[-1]['freq_hz']), (20.0, 20000.0))
        self.assertGreaterEqual(len(points), 31)

    def test_unsafe_presets_exit_2_without_a_file(self):
        for name, field in UNSAFE.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, 'new.yml')
                status, out, err = run('dsp-config', '--preset', name, '--output', path)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, rf'\Aerror: {field}: [^\n]+\n\Z')
                status, out, err = run('dsp-config', '--preset', name, '--output', path, '--json')
                report = json.loads(out)
                self.assertEqual((status, err, report['refused'], report['ok']), (2, '', True, False))
                self.assertNotIn('camilladsp_yaml', report)
                self.assertEqual(os.listdir(folder), [])

    def test_unsafe_options_exit_2(self):
        for option, value in (('--low-delay-ms', '-1'), ('--high-delay-ms', '20.5'), ('--eq-gain-db', '1'),
                              ('--shelf-q', '0.8'), ('--limiter-dbfs', '0'), ('--limiter-dbfs', '-13'),
                              ('--low-distance-m', 'nan'), ('--crossover-hz', 'inf'), ('--port-tuning-hz', '30')):
            with self.subTest(option=option, value=value):
                self.assertEqual(run('dsp-config', f'{option}={value}')[:2], (2, ''))

    def test_wrong_arguments_exit_2_with_one_line(self):
        for args in ((), ('nope',), ('analyze', '--nope'), ('analyze', '--crossover-hz', 'x'), ('analyze', '--cross', '80'),
                     ('analyze', '--preset', 'a\nb\x1b[31m')):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'\Aerror: [^\n\x1b]+\n\Z')

    def test_fail_exits_1_without_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            status, out, _ = run('dsp-config', '--preset', 'corner-sub-misaligned', '--high-delay-ms', '0', '--output',
                                 os.path.join(folder, 'new.yml'))
            self.assertEqual((status, os.listdir(folder)), (1, []))
            self.assertIn('There is no configuration', out)
            self.assertTrue(all(line.startswith('#') for line in out.splitlines()))

    def test_configuration_text_has_warnings_and_notes(self):
        args = ('--preset', 'corner-sub-misaligned', '--high-delay-ms', '2.5')
        for extra, verdict in ((args, 'warn'), (('--preset', 'corner-sub-misaligned'), 'pass'),
                               ((*args[:-1], '0'), 'fail')):
            report = json.loads(run('dsp-config', *extra, '--json')[1])
            header = run('dsp-config', *extra)[1].split('\ndevices:')[0].splitlines()
            with self.subTest(extra=extra):
                self.assertEqual(report['verdict'], verdict)
                self.assertTrue(any('whole system' in text for text in report['notes']))
                self.assertEqual([line for line in header if line.startswith('# Note: ')],
                                 [f'# Note: {text}' for text in report['notes']])
                self.assertEqual([line for line in header if re.match(r'#   \[(PASS|WARN|FAIL)\]', line)],
                                 [f"#   [{item['verdict'].upper()}] {item['check']}: {item['message']}"
                                  for item in report['findings'] if item['verdict'] != 'pass'])

    def test_output_is_new_and_never_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'new.yml')
            args = ('dsp-config', '--preset', 'corner-sub-misaligned')
            self.assertEqual(run(*args, '--output', str(path))[0], 0)
            text = path.read_text(encoding='utf-8')
            self.assertEqual(text, run(*args)[1])
            self.assertEqual(engine.parse_yaml(''.join(
                line for line in text.splitlines(True) if not line.startswith('#'))),
                engine.dsp_config('corner-sub-misaligned')['camilladsp_config'])
            status, _, err = run('dsp-config', '--output', str(path))
            self.assertEqual((status, path.read_text(encoding='utf-8')), (2, text))
            self.assertTrue(err.startswith('error: output: '))

    def test_no_minus_zero_and_no_trailing_space(self):
        for command in engine.ACTIONS:
            for name in EMITTING:
                out = run(command, '--preset', name)[1]
                with self.subTest(command=command, name=name):
                    self.assertNotRegex(out, r'-0\.0+\b(?!\d)|[ \t]\n')

    def test_closed_reader(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', MODULE, 'curve'], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=writer, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (0, b''))


class GuideTests(Case):
    """The guide says what the engine does. Every ``console`` block is a command and all that it prints."""

    TEXT = PAGE.read_text(encoding='utf-8')
    PREFIX = f'python3 -m {MODULE} '
    EXAMPLE = re.compile(r'^```console\n\$ ([^\n]+)\n(.*?)^```\n\nExit status: `(\d)`$', re.M | re.S)

    def test_outputs_are_verbatim(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertEqual(len(examples), self.TEXT.count('```console'))
        self.assertEqual({status for _, _, status in examples}, {'0', '1', '2'})
        shown = ' '.join(command for command, _, _ in examples)
        for name in (*engine.ACTIONS, *engine.PRESETS):
            self.assertIn(name, shown)
        for command, output, status in examples:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(self.PREFIX))
                # Without a PATH there is no camilladsp, as where the guide was written.
                done = subprocess.run([sys.executable, '-B', *shlex.split(command)[1:]], cwd=ROOT, timeout=60,
                                      env={**os.environ, 'PATH': ''}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT)
                self.assertEqual(done.stdout.decode(), output)
                self.assertEqual(done.returncode, int(status))

    def test_says_that_it_is_a_model(self):
        self.assertIn('synthetic model results, not measurements', self.TEXT)

    def test_table_of_limits(self):
        for name in ('low_delay_ms', 'eq_gain_db', 'shelf_gain_db', 'shelf_q', 'limiter_dbfs'):
            low, high, _ = engine.NUMBERS[name]
            row, = re.findall(rf'^\|[^|\n]*\| `[^|\n]*--{name.replace("_", "-")}`[^|\n]*\|([^|\n]*)\|', self.TEXT, re.M)
            with self.subTest(name=name):
                self.assertEqual([float(number) for number in re.findall(r'-?\d+(?:\.\d+)?', row)], [low, high])

    def test_table_of_audibility(self):
        rows = re.findall(r'^\| (\d+) Hz \| ([\d.]+) ms \|$', self.TEXT, re.M)
        self.assertEqual(tuple((float(freq), float(value)) for freq, value in rows), engine.AUDIBILITY_MS)

    def test_links_and_host_values(self):
        for target in re.findall(r'\]\(([^)#:]+)\)', self.TEXT):
            self.assertTrue((PAGE.parent / target).is_file(), target)
        for path in (PAGE, ROOT / 'garage_audio/group_delay_phase_alignment_engine.py'):
            self.assertNotRegex(path.read_text(encoding='utf-8'), r'/(home|Users|tmp)/|\d{4}-\d\d-\d\d')


if __name__ == '__main__':
    unittest.main()
