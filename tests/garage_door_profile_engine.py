"""Garage door profile engine. Synthetic: no audio device, sensor, network or host is used."""
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import garage_door_profile_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.garage_door_profile_engine'
GUIDE = ROOT / 'docs/garage-door-profile-engine.md'
SAFE = ('closed_insulated_2car_daytime', 'open_door_evening_neighbor_trim', 'partial_door_quiet_hours_bass_cut',
        'brief_door_crack_debouncing')
UNSAFE = ('unsafe_boost_open_door_bass', 'unsafe_ordinance_override')


def door(fraction=1.0, **values):
    return {'door_open_fraction': fraction, 'door_state_duration_sec': 60.0, **values}


def evaluate(fraction=1.0, **values):
    return engine.evaluate(door(fraction, **values))


def codes(report):
    return [item['code'] for item in report['warnings']]


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


class Transmission(unittest.TestCase):
    # Hand-computed: Ad 10, Af 20, TL_door 20 dB (tau 0.01), wall 30 dB (tau 0.001).
    def tl(self, fraction):
        return engine.effective_tl_db(fraction, 20.0, 10.0, 20.0)

    def test_closed(self):                  # tau (0.1 + 0.01) / 20 = 0.0055
        self.assertAlmostEqual(self.tl(0.0), 22.5964, places=4)

    def test_quarter_open(self):            # tau (10 * 0.2575 + 0.01) / 20 = 0.12925
        self.assertAlmostEqual(self.tl(0.25), 8.8857, places=4)

    def test_half_open(self):               # tau (10 * 0.505 + 0.01) / 20 = 0.253
        self.assertAlmostEqual(self.tl(0.5), 5.9688, places=4)

    def test_fully_open(self):              # tau (10 + 0.01) / 20 = 0.5005
        self.assertAlmostEqual(self.tl(1.0), 3.0060, places=4)

    def test_monotonic_for_every_construction(self):
        for name, loss in engine.DOOR_TL_DB.items():
            with self.subTest(name):
                curve = [engine.effective_tl_db(step / 100, loss) for step in range(101)]
                self.assertTrue(all(a > b for a, b in zip(curve, curve[1:])))

    def test_large_drop_when_open(self):
        for name in engine.DOOR_TL_DB:
            with self.subTest(name):
                self.assertTrue(15 <= evaluate(door_construction=name)['tl_drop_db'] <= 25)

    def test_door_as_whole_facade(self):
        self.assertAlmostEqual(engine.effective_tl_db(0.0, 26.0, 10.0, 10.0), 26.0)
        self.assertEqual(str(engine.effective_tl_db(1.0, 26.0, 10.0, 10.0)), '0.0')

    def test_first_crack_dominates(self):
        self.assertGreater(evaluate(0.05)['tl_drop_db'], 10)

    def test_default_closed_composite(self):
        self.assertAlmostEqual(evaluate(0.0)['tl_effective_db'], 27.2229, places=3)

    def test_constructions_are_ordered(self):
        closed = {name: evaluate(0.0, door_construction=name)['tl_effective_db'] for name in engine.DOOR_TL_DB}
        self.assertGreater(closed['insulated_steel_r16'], closed['solid_wood'])
        self.assertGreater(closed['solid_wood'], closed['uninsulated_steel'])


class PropertyLine(unittest.TestCase):
    def test_distance_loss(self):
        self.assertAlmostEqual(engine.propagation_loss_db(10.0), 20.0)
        self.assertAlmostEqual(engine.propagation_loss_db(2.0), 6.0206, places=4)

    def test_near_distance_is_no_gain(self):
        for distance in (1e-300, 0.5, 1.0):
            self.assertEqual(engine.propagation_loss_db(distance), 0.0)

    def test_level_is_the_sum(self):
        report = evaluate(indoor_spl_dba=90.0, property_line_m=10.0)
        self.assertAlmostEqual(report['spl_property_line_dba'], 90 - 2.2718 - 20, places=3)

    def test_trim_value(self):
        report = evaluate(indoor_spl_dba=90.0, property_line_m=10.0, neighbor_limit_dba=50.0)
        self.assertAlmostEqual(report['door_open_trim_db'], -17.7282, places=3)
        self.assertEqual(report['dsp']['master_gain_db'], report['door_open_trim_db'])

    def test_no_trim_below_the_limit(self):
        self.assertEqual(evaluate(indoor_spl_dba=50.0)['door_open_trim_db'], 0.0)

    def test_trim_is_zero_at_the_limit(self):
        self.assertEqual(engine.neighbor_trim_db(50.0, 50.0), 0.0)

    def test_trim_rounds_towards_more_cut(self):
        self.assertEqual(engine.neighbor_trim_db(50.0, 50.00001), -0.0001)

    def test_sweep_is_cut_only_and_meets_the_limit(self):
        for fraction in (0.0, 0.01, 0.3, 0.9, 1.0):
            for spl in (30.0, 77.7, 125.0):
                for distance in (0.3, 7.3, 200.0):
                    for limit in (25.0, 45.123456, 90.0):
                        report = evaluate(fraction, indoor_spl_dba=spl, property_line_m=distance,
                                          neighbor_limit_dba=limit)
                        with self.subTest(fraction=fraction, spl=spl, distance=distance, limit=limit):
                            self.assertLessEqual(report['door_open_trim_db'], 0)
                            self.assertLessEqual(report['spl_property_line_after_trim_dba'], limit + 1e-4)

    def test_closed_door_can_need_a_trim(self):
        report = evaluate(0.0, indoor_spl_dba=110.0)
        self.assertEqual(report['switch_decision'], engine.STAY)
        self.assertLess(report['applied_trim_db'], 0)

    def test_user_gain_adds_to_the_trim(self):
        report = evaluate(master_gain_db=-5.0)
        self.assertAlmostEqual(report['dsp']['master_gain_db'], -5 + report['door_open_trim_db'])

    def test_trim_warning(self):
        self.assertIn('NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED', codes(evaluate()))
        self.assertNotIn('NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED', codes(evaluate(indoor_spl_dba=50.0)))


class Switching(unittest.TestCase):
    def test_closed_stays(self):
        for duration in (0.0, 1000.0):
            self.assertEqual(evaluate(0.0, door_state_duration_sec=duration)['switch_decision'], engine.STAY)

    def test_just_before_the_boundary(self):
        self.assertEqual(evaluate(door_state_duration_sec=14.999)['switch_decision'], engine.HOLD)

    def test_at_the_boundary(self):
        self.assertEqual(evaluate(door_state_duration_sec=15.0)['switch_decision'], engine.TO_OPEN)

    def test_partial_boundary(self):
        self.assertEqual(evaluate(0.3, door_state_duration_sec=14.999)['switch_decision'], engine.HOLD)
        self.assertEqual(evaluate(0.3, door_state_duration_sec=15.0)['switch_decision'], engine.TO_PARTIAL)

    def test_zero_debounce_switches_at_once(self):
        report = evaluate(debounce_sec=0.0, door_state_duration_sec=0.0)
        self.assertEqual(report['switch_decision'], engine.TO_OPEN)

    def test_custom_debounce(self):
        self.assertEqual(evaluate(debounce_sec=30.0, door_state_duration_sec=20.0)['switch_decision'], engine.HOLD)

    def test_critical_spike_bypasses(self):
        report = evaluate(indoor_spl_dba=95.0, door_state_duration_sec=0.0)
        self.assertEqual((report['switch_decision'], report['switch_reason']), (engine.TO_OPEN, 'critical_spike'))
        self.assertIn('CRITICAL_SPIKE_DEBOUNCE_BYPASSED', codes(report))
        self.assertEqual(report['applied_trim_db'], report['door_open_trim_db'])

    def test_critical_threshold_is_exclusive(self):
        self.assertEqual(engine.switch_decision('DOOR_OPEN', 0, 15, 56.0, 50.0)[0], engine.HOLD)
        self.assertEqual(engine.switch_decision('DOOR_OPEN', 0, 15, 56.001, 50.0)[0], engine.TO_OPEN)

    def test_critical_spike_of_a_partial_door(self):
        spike = evaluate(0.5, indoor_spl_dba=100.0, door_state_duration_sec=0.0)
        later = evaluate(0.5, indoor_spl_dba=100.0)
        self.assertEqual((spike['switch_decision'], later['switch_decision']), (engine.TO_OPEN, engine.TO_PARTIAL))
        self.assertEqual(spike['dsp'], later['dsp'])        # no audible step when the debounce ends

    def test_hold_keeps_the_closed_profile(self):
        held = evaluate(door_state_duration_sec=1.0, quiet_hours_active=True)
        closed = evaluate(0.0, quiet_hours_active=True)
        self.assertEqual(held['active_profile'], 'closed')
        self.assertEqual(held['dsp'], closed['dsp'])
        self.assertLess(held['door_open_trim_db'], 0)

    def test_hold_reports_an_excess(self):
        report = evaluate(door_state_duration_sec=1.0)
        self.assertIn('NEIGHBOR_LIMIT_EXCEEDED_WHILE_DEBOUNCING', codes(report))
        self.assertNotIn('NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED', codes(report))
        self.assertGreater(report['spl_property_line_after_trim_dba'], report['neighbor_limit_dba'])

    def test_brief_opening_never_switches(self):
        steps = [(0.0, 100.0), (1.0, 0.0), (1.0, 5.0), (0.0, 0.0), (1.0, 14.0), (0.0, 0.0)]
        profiles = {evaluate(f, door_state_duration_sec=t)['active_profile'] for f, t in steps}
        self.assertEqual(profiles, {'closed'})

    def test_long_debounce_warns(self):
        self.assertIn('LONG_DEBOUNCE', codes(evaluate(debounce_sec=61.0)))
        self.assertNotIn('LONG_DEBOUNCE', codes(evaluate(debounce_sec=60.0)))


class DoorState(unittest.TestCase):
    def test_state_from_fraction(self):
        for fraction, state in ((0.0, 'DOOR_CLOSED'), (0.001, 'DOOR_PARTIAL'), (0.899, 'DOOR_PARTIAL'),
                                (0.9, 'DOOR_OPEN'), (1.0, 'DOOR_OPEN')):
            self.assertEqual(evaluate(fraction)['door_state'], state)

    def test_fraction_from_state(self):
        for state, fraction in engine.DOOR_STATES.items():
            self.assertEqual(engine.evaluate({'door_state': state})['door_open_fraction'], fraction)

    def test_matching_state_is_accepted(self):
        self.assertEqual(evaluate(0.4, door_state='DOOR_PARTIAL')['door_state'], 'DOOR_PARTIAL')

    def test_empty_profile_is_a_closed_door(self):
        self.assertEqual(engine.evaluate({})['switch_decision'], engine.STAY)


class Bass(unittest.TestCase):
    def test_loss_values(self):
        for fraction, loss in ((0.0, 0.0), (0.5, -4.5), (1.0, -6.0)):
            self.assertEqual(evaluate(fraction)['cabin_bass_loss_db'], loss)

    def test_warning_whenever_open(self):
        for fraction in (0.01, 0.5, 1.0):
            for duration in (0.0, 60.0):
                self.assertIn('CABIN_BASS_LOSS_DO_NOT_BOOST',
                              codes(evaluate(fraction, door_state_duration_sec=duration)))

    def test_no_warning_when_closed(self):
        self.assertEqual(evaluate(0.0)['warnings'], [])

    def test_loss_is_never_compensated(self):
        self.assertEqual(evaluate()['dsp']['bass_shelf_gain_db'], 0.0)

    def test_quiet_hours_cut(self):
        report = evaluate(quiet_hours_active=True, bass_shelf_gain_db=-2.0)
        self.assertEqual(report['quiet_hours_bass_cut_db'], -3.0)
        self.assertEqual(report['dsp']['bass_shelf_gain_db'], -5.0)
        self.assertIn('QUIET_HOURS_BASS_CUT', codes(report))

    def test_no_quiet_hours_cut_when_closed(self):
        self.assertEqual(evaluate(0.0, quiet_hours_active=True)['quiet_hours_bass_cut_db'], 0.0)


class Refusals(unittest.TestCase):
    def refuse(self, code, **values):
        with self.subTest(values=str(values)[:80]), self.assertRaises(engine.DoorProfileError) as caught:
            engine.evaluate(values)
        self.assertEqual(caught.exception.code, code)

    def test_bass_boost_when_open(self):
        for fraction in (0.0, 1.0):
            self.refuse('BASS_BOOST_WHEN_OPEN_REFUSED', door_open_fraction=fraction, allow_bass_boost_when_open=True)

    def test_ordinance_violation(self):
        self.refuse('ORDINANCE_VIOLATION_REFUSED', allow_ordinance_violation=True)

    def test_fraction(self):
        for value in (-0.001, 1.001):
            self.refuse('DOOR_OPEN_FRACTION_OUT_OF_RANGE', door_open_fraction=value)

    def test_property_line(self):
        for value in (0.0, -1.0):
            self.refuse('PROPERTY_LINE_NOT_POSITIVE', property_line_m=value)

    def test_indoor_spl(self):
        for value in (29.99, 125.01):
            self.refuse('INDOOR_SPL_OUT_OF_RANGE', indoor_spl_dba=value)

    def test_neighbor_limit(self):
        for value in (24.99, 90.01):
            self.refuse('NEIGHBOR_LIMIT_OUT_OF_RANGE', neighbor_limit_dba=value)

    def test_debounce(self):
        self.refuse('DEBOUNCE_NEGATIVE', debounce_sec=-0.01)

    def test_duration(self):
        self.refuse('DOOR_STATE_DURATION_NEGATIVE', door_state_duration_sec=-0.01)

    def test_positive_gain(self):
        for name in ('master_gain_db', 'bass_shelf_gain_db'):
            self.refuse('POSITIVE_GAIN_REFUSED', **{name: 0.01})

    def test_gain_floor(self):
        self.refuse('GAIN_OUT_OF_RANGE', master_gain_db=-40.1)

    def test_shelf_q(self):
        for value in (0.7072, 0.0, -0.5):
            self.refuse('SHELF_Q_OUT_OF_RANGE', bass_shelf_q=value)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0.0):
            self.refuse('LIMITER_OUT_OF_RANGE', limiter_dbfs=value)

    def test_areas(self):
        self.refuse('AREA_OUT_OF_RANGE', door_area_m2=0.0)
        self.refuse('AREA_OUT_OF_RANGE', door_area_m2=20.0, facade_area_m2=10.0)

    def test_not_finite(self):
        for name in engine.RANGES:
            for value in (math.nan, math.inf, -math.inf, 10 ** 400):
                self.refuse('NOT_FINITE', **{name: value})

    def test_not_a_number(self):
        for name in engine.RANGES:
            for value in (True, '1', []):
                self.refuse('NOT_A_NUMBER', **{name: value})

    def test_not_a_boolean(self):
        for name in engine.FLAGS:
            for value in (1, 'true', None):
                self.refuse('NOT_A_BOOLEAN', **{name: value})

    def test_unknown_names(self):
        self.refuse('UNKNOWN_DOOR_STATE', door_state='AJAR')
        self.refuse('UNKNOWN_DOOR_STATE', door_state=[])
        self.refuse('UNKNOWN_DOOR_CONSTRUCTION', door_construction='glass')
        self.refuse('UNKNOWN_FIELD', volume=1)

    def test_state_mismatch(self):
        self.refuse('DOOR_STATE_MISMATCH', door_state='DOOR_CLOSED', door_open_fraction=0.5)

    def test_not_a_dict(self):
        with self.assertRaises(engine.DoorProfileError):
            engine.evaluate([])

    def test_limits_themselves_are_accepted(self):
        for values in ({'indoor_spl_dba': 30.0}, {'indoor_spl_dba': 125.0}, {'neighbor_limit_dba': 25.0},
                       {'neighbor_limit_dba': 90.0}, {'limiter_dbfs': -12.0}, {'limiter_dbfs': -0.1},
                       {'bass_shelf_q': 0.7071}, {'debounce_sec': 0.0}):
            with self.subTest(values):
                engine.emit_yaml(evaluate(**values))


class Config(unittest.TestCase):
    def clean(self, config):
        lint = lint_dsp_config(config)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_presets_lint_clean(self):
        for name in SAFE:
            with self.subTest(name):
                self.clean(engine.camilladsp_config(engine.evaluate(engine.get_preset(name))))

    def test_extremes_lint_clean(self):
        self.clean(engine.camilladsp_config(evaluate(
            indoor_spl_dba=125.0, neighbor_limit_dba=25.0, property_line_m=1.0, quiet_hours_active=True,
            master_gain_db=-40.0, bass_shelf_gain_db=-24.0)))

    def test_values_reach_the_filters(self):
        report = evaluate(quiet_hours_active=True, limiter_dbfs=-3.0)
        filters = engine.camilladsp_config(report)['filters']
        self.assertEqual(filters['door_profile_trim']['parameters']['gain'], report['applied_trim_db'])
        self.assertEqual(filters['bass_shelf_cut']['parameters']['gain'], -3.0)
        self.assertLessEqual(filters['bass_shelf_cut']['parameters']['q'], 0.7071)
        self.assertEqual(filters['output_limiter']['parameters']['clip_limit'], -3.0)

    def test_limiter_is_last(self):
        config = engine.camilladsp_config(evaluate(quiet_hours_active=True))
        self.assertEqual(config['pipeline'][-1]['names'][-1], 'output_limiter')

    def test_tampered_report_is_refused(self):
        for name, value in (('master_gain_db', 1.0), ('bass_shelf_gain_db', 1.0), ('bass_shelf_q', 2.0),
                            ('limiter_dbfs', 0.0)):
            report = evaluate(quiet_hours_active=True)
            report['dsp'][name] = value
            with self.subTest(name), self.assertRaises(engine.DoorProfileError):
                engine.camilladsp_config(report)

    def test_yaml_text_matches_the_config(self):
        # Every leaf of the config, in order, is what the text says. The scalars are JSON.
        def leaves(value):
            if isinstance(value, dict):
                return [leaf for item in value.values() for leaf in leaves(item)]
            if isinstance(value, list) and any(isinstance(item, dict) for item in value):
                return [leaf for item in value for leaf in leaves(item)]
            return [value]
        for name in SAFE:
            report = engine.evaluate(engine.get_preset(name))
            body = engine.emit_yaml(report).split('---\n', 1)[1]
            found = [json.loads(text) for text in re.findall(r': (.+)$', body, re.M)]
            self.assertEqual(found, leaves(engine.camilladsp_config(report)))

    def test_only_placeholder_devices(self):
        devices = re.findall(r'device: "(.*)"', engine.emit_yaml(evaluate()))
        self.assertEqual(devices, ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])


class CommandLine(unittest.TestCase):
    def test_list_presets(self):
        status, out, _ = cli('--list-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])

    def test_json_of_safe_presets(self):
        expected = dict(zip(SAFE, (engine.STAY, engine.TO_OPEN, engine.TO_PARTIAL, engine.HOLD)))
        for name, decision in expected.items():
            with self.subTest(name):
                status, out, err = cli('--preset', name, '--json')
                report = json.loads(out)
                self.assertEqual((status, err, report['preset'], report['switch_decision']), (0, '', name, decision))

    def test_json_keys(self):
        report = json.loads(cli('--json')[1])
        for key in ('schema_version', 'preset', 'door_state', 'door_open_fraction', 'tl_effective_db',
                    'spl_property_line_dba', 'door_open_trim_db', 'applied_trim_db', 'quiet_hours_bass_cut_db',
                    'cabin_bass_loss_db', 'switch_decision', 'dsp', 'warnings'):
            self.assertIn(key, report)

    def test_open_preset_has_a_negative_trim(self):
        self.assertLess(engine.evaluate(engine.get_preset(SAFE[1]))['applied_trim_db'], 0)

    def test_unsafe_presets_exit_2(self):
        for name, code in zip(UNSAFE, ('BASS_BOOST_WHEN_OPEN_REFUSED', 'ORDINANCE_VIOLATION_REFUSED')):
            for output in ((), ('--json',), ('--emit-yaml',)):
                with self.subTest(name, output=output):
                    status, out, err = cli('--preset', name, *output)
                    self.assertEqual(status, 2)
                    self.assertIn(code, err)
                    if output == ('--json',):
                        self.assertEqual(json.loads(out)['error']['code'], code)
                    else:
                        self.assertEqual(out, '')

    def test_emit_yaml(self):
        for name in SAFE:
            status, out, _ = cli('--preset', name, '--emit-yaml')
            self.assertEqual((status, out), (0, engine.emit_yaml(engine.evaluate(engine.get_preset(name)))))

    def test_refused_values_exit_2(self):
        for option, value in (('door-open-fraction', '1.5'), ('property-line-m', '0'), ('indoor-spl-dba', '126'),
                              ('neighbor-limit-dba', '20'), ('debounce-sec', '-1'),
                              ('door-state-duration-sec', '-1'), ('master-gain-db', '1'), ('bass-shelf-q', '1'),
                              ('limiter-dbfs', '0'), ('indoor-spl-dba', 'nan')):
            with self.subTest(option):
                status, out, err = cli(f'--{option}={value}')
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_invalid_arguments_exit_2(self):
        for args in (('--nope',), ('--preset',), ('--preset', 'nope'), ('--indoor-spl-dba', 'loud'),
                     ('--json', '--emit-yaml'), ('extra',), ('--allow-ordinance-violation',),
                     ('--allow-bass-boost-when-open',)):
            with self.subTest(args):
                status, _, err = cli(*args)
                self.assertEqual(status, 2)
                self.assertNotIn('Traceback', err)

    def test_door_state_replaces_the_fraction_of_the_preset(self):
        report = json.loads(cli('--door-state', 'DOOR_OPEN', '--json')[1])
        self.assertEqual(report['door_open_fraction'], 1.0)

    def test_output_is_deterministic(self):
        self.assertEqual(cli('--json'), cli('--json'))


class Repository(unittest.TestCase):
    def test_runner_lists_the_test_once_and_last(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text()
        self.assertEqual(text.count("'garage_door_profile_engine.py'"), 1)

    def test_guide_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)[^)]*\)', GUIDE.read_text())
        self.assertTrue(links)
        for link in links:
            self.assertTrue((GUIDE.parent / link).is_file(), link)

    def test_guide_examples_are_verbatim(self):
        examples = re.findall(r'```sh\n(python3 -m .+?)\n```\n+```(?:text|json|yaml)\n(.*?)```', GUIDE.read_text(), re.S)
        self.assertGreaterEqual(len(examples), 5)
        for command, expected in examples:
            with self.subTest(command):
                words = shlex.split(command.replace('; echo "exit $?"', ''))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = cli(*words[3:])
                if 'echo' in command:
                    out = f'{out}{err}exit {status}\n'
                self.assertEqual(out, expected)

    def test_guide_names_every_code_and_decision(self):
        text = GUIDE.read_text()
        source = (ROOT / 'garage_audio/garage_door_profile_engine.py').read_text()
        for name in [*engine.ACTIVE_PROFILE, *re.findall(r"warn\('(\w+)'", source)]:
            self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
