"""Tests of optimize_garage_subs.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/multi-sub/test_multi_sub_example.py -v
"""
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
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / 'optimize_garage_subs.py'
EXAMPLE = HERE / 'example-dual-sub-measurements.json'

spec = importlib.util.spec_from_file_location('optimize_garage_subs', SCRIPT)
subs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(subs)       # also puts the root of the repository on sys.path

from garage_audio import multisub_optimizer  # noqa: E402

DATA = json.loads(EXAMPLE.read_text(encoding='utf-8'))
_REPORT = subs.evaluate(copy.deepcopy(DATA))    # takes a moment, so it is calculated once


def report():
    return copy.deepcopy(_REPORT)


def run(*arguments, cwd=None):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


class Example(unittest.TestCase):
    """The example file and the plan for it."""

    def test_the_data_is_labelled_synthetic(self):
        self.assertTrue(DATA['description'].startswith('SYNTHETIC'))
        self.assertEqual(DATA['measurement']['source'], 'synthetic')

    def test_the_curves_are_complex_and_cover_the_band(self):
        measurement = DATA['measurement']
        freqs = measurement['freqs_hz']
        self.assertEqual((freqs[0], freqs[-1]), (20, 120))
        self.assertEqual((len(measurement['sub_names']), len(measurement['seat_names'])), (2, 2))
        for row in measurement['responses']:
            self.assertEqual(len(row), 2)
            for curve in row:
                self.assertEqual(set(curve), {'re', 'im'})
                self.assertEqual({len(values) for values in curve.values()}, {len(freqs)})

    def test_the_curves_are_those_of_the_stated_room(self):
        room = DATA['measurement']['room']
        fresh = multisub_optimizer.generate_synthetic_room_responses(**room, freqs_hz=DATA['measurement']['freqs_hz'])
        for old_row, new_row in zip(DATA['measurement']['responses'], fresh['responses']):
            for old, new in zip(old_row, new_row):
                for part in ('re', 'im'):
                    for a, b in zip(old[part], new[part]):
                        self.assertAlmostEqual(a, b, delta=1e-4)

    def test_every_setting_is_within_the_limits(self):
        plan = report()['plan']
        bands = list(plan['shared_peq'])
        for sub in plan['subwoofers']:
            self.assertGreaterEqual(sub['delay_ms'], 0)
            self.assertLessEqual(sub['delay_ms'], 25)
            self.assertLessEqual(sub['trim_db'], 0)
            bands += sub['peq']
        self.assertTrue(plan['shared_peq'])
        for band in bands:
            self.assertLessEqual(band['gain_db'], 0)
        for item in plan['camilladsp']['filters'].values():
            self.assertLessEqual(item['parameters'].get('gain', 0), 0)
            self.assertGreaterEqual(item['parameters'].get('delay', 0), 0)

    def test_every_ported_sub_has_its_subsonic_filter(self):
        plan = report()['plan']
        for index, (sub, given) in enumerate(zip(plan['subwoofers'], DATA['subs']), 1):
            self.assertEqual(given['enclosure'], 'ported')
            self.assertEqual(sub['subsonic_hpf'], multisub_optimizer.subsonic_highpass(given['port_tuning_hz']))
            self.assertIn(f'multisub_{index}_subsonic', plan['camilladsp']['filters'])

    def test_the_seats_get_more_alike(self):
        result = report()
        before, after = (result['plan'][when]['seat_std_db'] for when in ('before', 'after'))
        change = result['seat_to_seat']
        self.assertLess(after, before)
        self.assertEqual((change['before_db'], change['after_db']), (before, after))
        self.assertAlmostEqual(change['reduction_db'], before - after, places=3)
        self.assertAlmostEqual(change['reduction_pct'], 100 * (1 - after / before), delta=0.06)
        self.assertGreater(change['reduction_pct'], 25)

    def test_an_independent_simulation_agrees(self):
        plan = report()['plan']
        simulated = multisub_optimizer.simulate_multisub_response(DATA['measurement'], plan)
        self.assertAlmostEqual(simulated['seat_std_db'], plan['after']['seat_std_db'], places=3)

    def test_the_checks_pass(self):
        result = report()
        self.assertTrue(result['ok'])
        self.assertEqual(result['violations'], [])
        self.assertTrue(result['checks']['multisub_audit']['safe'])
        for cabinet in result['checks']['enclosures']:
            self.assertIn(cabinet['verdict'], ('pass', 'warn'))
            self.assertTrue(cabinet['safe'] and cabinet['audit_safe'])

    def test_a_rattle_is_advice_and_not_a_violation(self):
        result = report()
        self.assertEqual(result['checks']['rattle']['severity'], 'action_required')
        self.assertTrue(result['checks']['rattle']['audit_ok'] and result['checks']['isolation_mounts']['audit_ok'])
        self.assertTrue(result['ok'])

    def test_the_rattle_check_uses_the_mounts_and_the_filter(self):
        checks = report()['checks']
        inputs = checks['rattle']['inputs']
        self.assertEqual(inputs['natural_frequency_hz'], checks['isolation_mounts']['natural_frequency_hz'])
        self.assertEqual(inputs['high_pass_hz'], 19.6)


class CommandLine(unittest.TestCase):
    def test_text(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run(cwd=folder)        # the default file, from another directory
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for text in ('SYNTHETIC', 'front_left_sub', 'rear_right_sub', 'workbench', 'delay_ms', 'polarity', 'trim_db',
                     'subsonic HPF', 'Seat to seat', 'Flatness', 'multisub_2_delay', 'action_required',
                     multisub_optimizer.SAFETY_RULE, 'PASS'):
            self.assertIn(text, result.stdout)

    def test_json(self):
        result = run(EXAMPLE, '--json')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(json.loads(result.stdout), json.loads(json.dumps(report())))

    def test_max_peq(self):
        result = run('--max-peq', 0, '--json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['plan']['shared_peq'], [])
        for value in ('7', '-1', 'x'):
            result = run('--max-peq', value)
            self.assertEqual((result.returncode, result.stdout), (2, ''))
            self.assertNotIn('Traceback', result.stderr)

    def test_a_violation_ends_with_1(self):
        bad = {**report(), 'ok': False, 'violations': ['sub: the trim is above 0 dB']}
        for options in ([], ['--json']):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(subs, 'evaluate', return_value=bad), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                self.assertEqual(subs.main(options), 1)
            self.assertIn('Safety violation: sub', err.getvalue())
            if options:
                self.assertIs(json.loads(out.getvalue())['ok'], False)
            else:
                self.assertIn('FAIL: do not use this plan', out.getvalue())


class BadInput(unittest.TestCase):
    """Exit status 2, a short message and no traceback."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'input.json'

    def refused(self, content, words=''):
        self.path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(subs.main([str(self.path)]), 2)
        self.assertEqual(out.getvalue(), '')
        self.assertIn(words, err.getvalue())
        self.assertEqual(err.getvalue().count('\n'), 1)

    def changed(self, change):
        data = copy.deepcopy(DATA)
        change(data)
        return data

    def test_from_the_command_line(self):
        self.path.write_text('{"measurement": ', encoding='utf-8')
        for path in (self.path, self.path.parent / 'missing.json', self.path.parent):
            for options in ([], ['--json']):
                result = run(path, *options)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('Cannot use the input', result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_not_an_object(self):
        for content in ([], [DATA], 'null', '3', '"text"', ''):
            with self.subTest(str(content)[:20]):
                self.refused(content)

    def test_missing_keys(self):
        for key in ('measurement', 'subs'):
            self.refused(self.changed(lambda data: data.pop(key)), f'{key} is missing')
        for key in ('freqs_hz', 'sub_names', 'responses'):
            self.refused(self.changed(lambda data: data['measurement'].pop(key)), f'{key} is missing')
        for key in ('name', 'enclosure'):
            self.refused(self.changed(lambda data: data['subs'][1].pop(key)), f'{key} is missing')
        self.refused(self.changed(lambda data: data['mains_alignment'].pop('crossover_hz')), 'crossover_hz is missing')

    def test_unknown_keys(self):
        for place in (lambda data: data, lambda data: data['subs'][0], lambda data: data['subs'][0]['cabinet'],
                      lambda data: data['mains_alignment'], lambda data: data['measurement'],
                      lambda data: data['garage'], lambda data: data['isolation_mounts']):
            self.refused(self.changed(lambda data: place(data).update(surprise=1)), 'unknown')

    def test_wrong_types(self):
        for key in ('measurement', 'subs', 'garage', 'isolation_mounts', 'mains_alignment', 'description'):
            for value in (None, 5, ['x']):
                with self.subTest(key, value=value):
                    self.refused(self.changed(lambda data: data.update({key: value})), key)
        self.refused(self.changed(lambda data: data.update(description='two\nlines')), 'description')

    def test_malformed_responses(self):
        curve = DATA['measurement']['responses'][0][0]
        for responses in ([], 'text', [[curve]], [[curve, curve], [curve]], [[curve, {'re': curve['re']}]] * 2,
                          [[curve, {**curve, 'im': curve['im'][:-1]}]] * 2,
                          [[curve, {**curve, 'im': ['x', *curve['im'][1:]]}]] * 2,
                          [[curve, {**curve, 'im': [math.nan, *curve['im'][1:]]}]] * 2,
                          [[curve, {'mag_db': curve['re']}]] * 2):
            with self.subTest(str(responses)[:30]):
                self.refused(self.changed(lambda data: data['measurement'].update(responses=responses)), 'responses')

    def test_the_subs_must_match_the_measurement(self):
        self.refused(self.changed(lambda data: data['subs'].reverse()), 'same order')
        self.refused(self.changed(lambda data: data['subs'].pop()), 'same order')

    def test_enclosure_and_tuning_must_agree(self):
        self.refused(self.changed(lambda data: data['subs'][0].pop('port_tuning_hz')), 'needs port_tuning_hz')
        self.refused(self.changed(lambda data: data['subs'][0].update(enclosure='sealed')), 'sealed sub')
        self.refused(self.changed(lambda data: data['subs'][0].update(enclosure='horn')), 'ported or sealed')
        for value in (5, 500, 'x', True):
            self.refused(self.changed(lambda data: data['subs'][0].update(port_tuning_hz=value)), 'ported_tuning_hz')

    def test_values_that_an_advisor_refuses(self):
        self.refused(self.changed(lambda data: data['subs'][0]['cabinet'].update(vb_liters=-1)), 'vb_liters')
        self.refused(self.changed(lambda data: data['garage'].update(sub_peak_spl_db=500)), 'sub_peak_spl_db')
        self.refused(self.changed(lambda data: data['mains_alignment'].update(main_distance_m=0)), 'main_distance_m')


class OtherSystems(unittest.TestCase):
    def test_only_the_required_parts(self):
        data = {'measurement': DATA['measurement'], 'subs': [
            {'name': 'front_left_sub', 'enclosure': 'ported', 'port_tuning_hz': 30},
            {'name': 'rear_right_sub', 'enclosure': 'sealed'}]}
        result = subs.evaluate(data, 0)
        self.assertTrue(result['ok'], result['violations'])
        self.assertEqual([sub['subsonic_hpf'] and sub['subsonic_hpf']['freq_hz'] for sub in result['plan']['subwoofers']],
                         [21.0, None])
        self.assertEqual([item['verdict'] for item in result['checks']['enclosures']], ['skipped'] * 2)
        self.assertEqual(result['checks']['multisub_audit']['warnings'], [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            subs.print_report(result)
        self.assertIn('no cabinet data', out.getvalue())

    def test_an_unsafe_cabinet_is_a_violation(self):
        data = copy.deepcopy(DATA)
        data['subs'][1]['cabinet']['input_power_watts'] = 5000
        result = subs.evaluate(data, 0)
        self.assertFalse(result['ok'])
        self.assertTrue(all(re.match('rear_right_sub: enclosure: ', text) for text in result['violations']))


class Enforcement(unittest.TestCase):
    """The optimizer never makes such plans, so they are made here."""

    def violations(self, change):
        plan = report()['plan']
        change(plan)
        return ' | '.join(subs.safety_violations(plan, DATA['subs']))

    def test_the_real_plan_has_none(self):
        self.assertEqual(self.violations(lambda plan: None), '')

    def test_delay(self):
        for value in (-0.01, 25.01, math.nan, math.inf, None, '1', True, 10 ** 400):
            with self.subTest(str(value)[:10]):
                found = self.violations(lambda plan: plan['subwoofers'][1].update(delay_ms=value))
                self.assertIn('rear_right_sub: the delay is not from 0 to 25 ms', found)

    def test_trim(self):
        for value in (0.01, 6, math.nan, None):
            found = self.violations(lambda plan: plan['subwoofers'][0].update(trim_db=value))
            self.assertIn('front_left_sub: the trim is above 0 dB', found)

    def test_eq_gain(self):
        found = self.violations(lambda plan: plan['shared_peq'][0].update(gain_db=3))
        self.assertIn('shared EQ: a gain is above 0 dB', found)
        boost = {'type': 'Peaking', 'freq_hz': 40, 'gain_db': 1, 'q': 2}
        found = self.violations(lambda plan: plan['subwoofers'][0].update(peq=[boost]))
        self.assertIn('front_left_sub: EQ: a gain is above 0 dB', found)

    def test_missing_subsonic_filter(self):
        found = self.violations(lambda plan: plan['subwoofers'][0].update(subsonic_hpf=None))
        self.assertIn('front_left_sub: a ported sub without a subsonic high-pass', found)

    def test_a_plan_cannot_hide_the_port(self):
        found = self.violations(lambda plan: plan['subwoofers'][0].update(
            subsonic_hpf=None, enclosure='sealed', port_tuning_hz=None))
        self.assertIn('front_left_sub: a ported sub without a subsonic high-pass', found)

    def test_a_filter_that_is_too_low(self):
        found = self.violations(lambda plan: plan['subwoofers'][0]['subsonic_hpf'].update(freq_hz=15))
        self.assertIn('too low', found)

    def test_a_changed_preview(self):
        found = self.violations(
            lambda plan: plan['camilladsp']['filters']['multisub_1_trim']['parameters'].update(gain=6))
        self.assertIn('multisub audit', found)

    def test_what_is_not_a_plan(self):
        for plan in (None, [], {}, {'subwoofers': 5}, {'subwoofers': [1, 2]}, {**report()['plan'], 'shared_peq': 5}):
            self.assertTrue(subs.safety_violations(plan, DATA['subs']))

    def test_the_total_delay_with_the_mains(self):
        data = copy.deepcopy(DATA)
        data['mains_alignment'].update(main_distance_m=9, sub_distance_m=2)     # 20.4 ms more for every sub
        found = subs.safety_violations(report()['plan'], data['subs'], mains=subs.align_with_mains(data, report()['plan']))
        self.assertEqual(len(found), 1)
        self.assertIn('rear_right_sub: with the alignment to the mains', found[0])


if __name__ == '__main__':
    unittest.main()
