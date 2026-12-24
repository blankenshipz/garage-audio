#!/usr/bin/env python3
"""Tests of plan_garage_zones.py. Standard library only.

  python3 -m unittest examples/zone-climate/test_garage_zones.py -v

What the script prints is compared with what the advisors return for the same inputs. All values are made up.
"""
import ast
import contextlib
import functools
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'zone-climate' / 'plan_garage_zones.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import environment_advisor as climate  # noqa: E402
from garage_audio import open_door_advisor as door  # noqa: E402
from garage_audio import zone_sync as sync  # noqa: E402

MILD, OPEN, WINTER, SUMMER = PRESETS = (
    'closed-garage-mild', 'open-bay-driveway-sync', 'winter-condensation-fail', 'summer-attic-heat-warn')
EXPECTED = {MILD: 'PASS', OPEN: 'WARN', WINTER: 'FAIL', SUMMER: 'WARN'}
SECTIONS = ('zone_sync', 'open_door', 'climate')
RANK = ('PASS', 'WARN', 'FAIL')
ZONES = [{'zone_id': 'bay', 'preset': 'airplay2'}, {'zone_id': 'patio', 'preset': 'usb_dac_direct'}]
BARRIER = ('barrier_height_m', 'source_height_m', 'receiver_height_m', 'source_to_barrier_m')

spec = importlib.util.spec_from_file_location('plan_garage_zones', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@functools.cache
def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = json.loads(out, parse_constant=refuse_constant)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def zones(*items, **more):
    return ('--zones-json', json.dumps({'zones': list(items) or ZONES, **more}))


def plain(value):
    return json.loads(json.dumps(value))


def words(text):
    return ' '.join(text.split())


def option(name):
    return '--' + name.replace('_', '-')


def messages(result, part):
    return ' '.join(item['message'] for item in result['findings'] if item['part'] == part)


class Case(unittest.TestCase):
    def assert_refused(self, *args, text=''):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(text, err)

    def assert_part(self, section, part, status, *args):
        result = data(*args)
        self.assertEqual(result[section]['parts'][part], status, result['findings'])
        return result


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), PRESETS)

    def test_closed_garage_passes(self):
        result = data('--preset', MILD)
        self.assertEqual(result['section_status'], {'zone_sync': 'PASS', 'open_door': 'SKIPPED', 'climate': 'PASS'})
        self.assertEqual(result['findings'], [])
        self.assertIsNone(result['open_door'])

    def test_open_bay_warns(self):
        result = data('--preset', OPEN)
        self.assertEqual(result['section_status'], {'zone_sync': 'WARN', 'open_door': 'WARN', 'climate': 'PASS'})
        self.assertTrue(result['open_door']['spill']['compliance']['compliant'])
        self.assertGreater(result['open_door']['coverage']['headroom_margin_db'], 3)

    def test_winter_fails_for_condensation(self):
        result = data('--preset', WINTER)
        report = result['climate']['environment']
        self.assertEqual(result['section_status']['climate'], 'FAIL')
        self.assertLess(report['inputs']['equipment_surface_temp_c'], report['frost_point_c'])
        self.assertLess(report['dew_point_margin_c'], 0)
        self.assertFalse(report['power_on_allowed'])
        self.assertEqual([item['name'] for item in report['checks'] if item['status'] == 'fail'], ['condensation'])

    def test_summer_warns_for_heat(self):
        result = data('--preset', SUMMER)
        report = result['climate']['environment']
        self.assertEqual(result['section_status']['climate'], 'WARN')
        self.assertTrue(report['power_on_allowed'])
        self.assertLess(report['thermal_trim_db'], 0)
        self.assertIn('thermal headroom', messages(result, 'environment'))

    def test_exit_codes_and_status_line(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                code, out, err = call('--preset', name)
                self.assertEqual((code, err), (int(status == 'FAIL'), ''))
                self.assertIn(f'OVERALL STATUS: {status}\n', out)

    def test_exit_codes_as_a_command(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                done = run('--preset', name)
                self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))

    def test_default_has_every_section(self):
        self.assertEqual(call(), call('--preset', OPEN))
        self.assertNotIn('SKIPPED', data()['section_status'].values())

    def test_labelled_as_made_up(self):
        self.assertTrue(data()['illustrative_assumptions'])
        self.assertIn('MADE-UP EXAMPLE VALUES', call()[1])

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in PRESETS:
            self.assertIn(f'{name}: ', out)

    def test_list_presets_json(self):
        listing = json.loads(call('--list-presets', '--json')[1], parse_constant=refuse_constant)
        self.assertEqual(tuple(listing['presets']), PRESETS)
        self.assertEqual(listing['default'], OPEN)

    def test_a_run_leaves_the_presets_alone(self):
        before = plain(planner.PRESETS)
        planner.build_report(OPEN, {'no_barrier': True, 'mode': 'music', 'sample_rate_hz': 44100.0,
                                    'summer_temp_c': 30.0, 'indoor_spl_dba': 90.0, 'has_fan_or_filter': False})
        self.assertEqual(plain(planner.PRESETS), before)


class ZoneSync(Case):
    def test_plan_equals_the_advisor(self):
        for name in PRESETS:
            with self.subTest(name):
                values = dict(planner.PRESETS[name]['zone_sync'])
                values.pop('calibration', None)
                self.assertEqual(data('--preset', name)['zone_sync']['plan'],
                                 plain(sync.plan_zone_sync(values.pop('zones'), **values)))

    def test_latency_of_every_zone(self):
        for zone, planned in zip(planner.PRESETS[OPEN]['zone_sync']['zones'], data()['zone_sync']['plan']['zones']):
            expected = sync.compute_zone_latency_ms(zone, default_sample_rate_hz=48000)
            self.assertEqual({key: planned[key] for key in expected}, expected)

    def test_calibration_equals_the_advisor(self):
        given = planner.PRESETS[OPEN]['zone_sync']['calibration']
        self.assertEqual(data()['zone_sync']['calibration'],
                         plain(sync.calibrate_zone_offsets(**given, sample_rate_hz=48000)))

    def test_audits_equal_the_advisor(self):
        section = data()['zone_sync']
        for name in ('plan', 'calibration'):
            self.assertEqual(section['audits'][name], sync.audit_zone_sync_plan(section[name]))
            self.assertTrue(section['audits'][name]['ok'])

    def test_every_mode(self):
        for mode in sync.SYNC_MODES:
            with self.subTest(mode):
                plan = data('--mode', mode)['zone_sync']['plan']
                self.assertEqual((plan['mode'], plan['group_latency_limit_ms']),
                                 (mode, sync.GROUP_LATENCY_LIMIT_MS[mode]))

    def test_lipsync_warns_about_the_latency(self):
        result = self.assert_part('zone_sync', 'plan', 'WARN', '--preset', MILD, '--mode', 'video_lipsync')
        self.assertIn('picture', messages(result, 'plan'))
        self.assertEqual(result['status'], 'WARN')

    def test_sample_rate(self):
        section = data('--sample-rate-hz', '96000')['zone_sync']
        self.assertEqual({zone['sample_rate_hz'] for zone in section['plan']['zones']}, {96000})
        self.assertEqual(section['calibration']['sample_rate_hz'], 96000)

    def test_zones_json(self):
        plan = data('--mode', 'music', *zones())['zone_sync']['plan']
        self.assertEqual(plan, plain(sync.plan_zone_sync(ZONES, mode='music')))

    def test_zones_json_list(self):
        self.assertEqual(data('--zones-json', json.dumps(ZONES))['zone_sync'], data(*zones())['zone_sync'])

    def test_zones_json_with_every_key(self):
        pairs = [{'zone_a': 'bay', 'zone_b': 'patio', 'doorway_distance_m': 4}]
        plan = data(*zones(adjacent_pairs=pairs, mode='open_doorway', sample_rate_hz=44100))['zone_sync']['plan']
        self.assertEqual(plan, plain(sync.plan_zone_sync(ZONES, adjacent_pairs=pairs, mode='open_doorway',
                                                         sample_rate_hz=44100)))

    def test_options_win_over_the_json(self):
        plan = data(*zones(mode='music', sample_rate_hz=44100), '--mode', 'open_doorway', '--sample-rate-hz',
                    '96000')['zone_sync']['plan']
        self.assertEqual((plan['mode'], plan['sample_rate_hz']), ('open_doorway', 96000))

    def test_zones_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'zones.json')
            path.write_text(json.dumps({'zones': ZONES}))
            result = data('--zones-file', str(path))
            self.assertNotIn(folder, call('--json', '--zones-file', str(path))[1])
        self.assertEqual(result['zone_sync'], data(*zones())['zone_sync'])
        self.assertEqual(result['overrides'], {'zones_file': '(given)'})

    def test_other_zones_drop_the_example_calibration(self):
        section = data(*zones())['zone_sync']
        self.assertNotIn('calibration', section)
        self.assertIn('calibration', ' '.join(section['notes']))

    def test_calibration_json(self):
        given = {'reference_zone': 'garage', 'measurements': {'kitchen': [48, 48, 96]}, 'unit': 'samples'}
        section = data('--preset', MILD, '--calibration-json', json.dumps(given))['zone_sync']
        self.assertEqual(section['calibration'], plain(sync.calibrate_zone_offsets(**given)))

    def test_calibration_drift_warns(self):
        given = {'reference_zone': 'garage', 'measurements': {'kitchen': [0, 20, 40, 60]}}
        result = self.assert_part('zone_sync', 'calibration', 'WARN', '--preset', MILD, '--calibration-json',
                                  json.dumps(given))
        self.assertIn('clock drift', messages(result, 'calibration'))

    def test_number_of_zones(self):
        many = [{'zone_id': f'zone {index}'} for index in range(17)]
        self.assertEqual(data(*zones(*many[:16]))['zone_sync']['plan']['zone_count'], 16)
        self.assert_refused(*zones(*many), text='2 to 16 zones')
        self.assert_refused(*zones(many[0]), text='2 to 16 zones')

    def test_longest_delay(self):
        self.assertEqual(data(*zones({'zone_id': 'a', 'dac_latency_ms': 1000}, {'zone_id': 'b'}))
                         ['zone_sync']['plan']['max_compensation_delay_ms'], 1000)
        self.assert_refused(*zones({'zone_id': 'a', 'dac_latency_ms': 1000.1}, {'zone_id': 'b'}), text='at most 1000')

    def test_refused_zones(self):
        for text in ('', '{', 'zones', '3', 'null', '{}', '[]', '{"zones": 1}', '{"zones": [], "extra": 1}',
                     '[' * 100_000, '[{"zone_id":"a"},{"zone_id":"a"}]', '[{"zone_id":"a"},{}]',
                     '[{"zone_id":"a"},{"zone_id":"b","dac_latency_ms":NaN}]',
                     '[{"zone_id":"a"},{"zone_id":"b","dac_latency":3}]',
                     '[{"zone_id":"a"},{"zone_id":"b\\n"}]', '[{"zone_id":"a"},{"zone_id":"b","preset":"x"}]'):
            with self.subTest(text[:60]):
                self.assert_refused('--zones-json', text)

    def test_refused_calibration(self):
        for text in ('[]', '{', '{"reference_zone":"garage"}', '{"reference_zone":"garage","measurements":{}}',
                     '{"reference_zone":"garage","measurements":{"kitchen":[]}}',
                     '{"reference_zone":"garage","measurements":{"kitchen":[1]},"extra":1}'):
            with self.subTest(text):
                self.assert_refused('--calibration-json', text)
        self.assert_refused('--calibration-json', '{"reference_zone":"garage","measurements":{"cellar":[1,1,1]}}',
                            text='only zones of the plan')

    def test_refused_files(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder, 'bad.json')
            bad.write_bytes(b'\xff{')
            for path in (Path(folder, 'missing.json'), folder, bad):
                with self.subTest(path):
                    self.assert_refused('--zones-file', str(path), text='--zones-file')
        self.assert_refused('--zones-file', '')

    def test_names_the_terminal_cannot_show(self):
        code = ('import runpy, sys; sys.stdout.reconfigure(encoding="ascii"); '
                'sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name="__main__")')
        done = subprocess.run([sys.executable, '-c', code, str(SCRIPT),
                               *zones({'zone_id': 'K\u00fcche'}, {'zone_id': 'bay'})],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('K\\xfcche', done.stdout)


class OpenDoor(Case):
    def test_coverage_equals_the_advisor(self):
        self.assertEqual(data()['open_door']['coverage'],
                         plain(door.evaluate_open_door_coverage(**planner.PRESETS[OPEN]['open_door']['coverage'])))

    def test_spill_equals_the_advisor(self):
        section = data()['open_door']
        coverage = planner.PRESETS[OPEN]['open_door']['coverage']
        level = door.evaluate_open_door_coverage(**{
            **coverage, 'indoor_spl_dba': section['coverage']['indoor_spl_at_target_dba'],
            'driveway_distance_m': door.BAY_REFERENCE_M})['predicted_driveway_spl_dba']
        self.assertEqual(section['spill'], plain(door.evaluate_driveway_spill(
            source_spl_dba=level, **planner.PRESETS[OPEN]['open_door']['spill'])))

    def test_audits_equal_the_advisor(self):
        section = data()['open_door']
        for name in ('coverage', 'spill'):
            audit = door.audit_open_door_plan(section[name]['inputs'], section[name])
            self.assertEqual(section['audits'][name], audit)
            self.assertTrue(audit['ok'])

    def test_every_coverage_option(self):
        for name, value in (('length_m', 7), ('width_m', 7), ('height_m', 3), ('door_width_m', 3),
                            ('door_height_m', 2), ('indoor_spl_dba', 78), ('driveway_distance_m', 7),
                            ('target_driveway_spl_dba', 60), ('headroom_db', 20)):
            with self.subTest(name):
                values = {**planner.PRESETS[OPEN]['open_door']['coverage'], name: value}
                self.assertEqual(data(option(name), str(value))['open_door']['coverage'],
                                 plain(door.evaluate_open_door_coverage(**values)))

    def test_every_spill_option(self):
        for name, value in (('neighbor_distance_m', 40), ('source_spl_dba', 70), ('bass_offset_db', 15),
                            ('ordinance_limit_dba', 50), ('barrier_height_m', 2.5), ('source_height_m', 1),
                            ('receiver_height_m', 1), ('source_to_barrier_m', 6)):
            with self.subTest(name):
                field = 'bass_offset_dbc_minus_dba' if name == 'bass_offset_db' else name
                report = data(option(name), str(value))['open_door']['spill']
                self.assertEqual(report['inputs'][field], value)
                self.assertEqual(report, plain(door.evaluate_driveway_spill(**report['inputs'])))

    def test_every_orientation(self):
        for name, loss in door.AIM_LOSS_DB.items():
            with self.subTest(name):
                section = data('--speaker-orientation', name)['open_door']
                self.assertEqual(section['coverage']['aim_loss_db'], loss)
                self.assertEqual('--bass-offset-db' in ' '.join(section['notes']), loss > 0)

    def test_every_time_of_day(self):
        for name, limit in door.ORDINANCE_DBA.items():
            with self.subTest(name):
                self.assertEqual(data('--time-of-day', name)['open_door']['spill']['compliance']['limit_dba'], limit)

    def test_measured_source(self):
        section = data('--source-spl-dba', '80', '--source-reference-distance-m', '2')['open_door']
        self.assertEqual([section['spill']['inputs'][name] for name in ('source_spl_dba',
                                                                       'source_reference_distance_m')], [80, 2])
        self.assertEqual(section['notes'], [])

    def test_source_distance_needs_a_level(self):
        self.assert_refused('--source-reference-distance-m', '2', text='needs --source-spl-dba')

    def test_level_for_the_target_reaches_the_neighbor(self):
        near, far = (data('--target-driveway-spl-dba', level)['open_door']['spill']['neighbor_spl_dba']
                     for level in ('68', '72'))
        self.assertAlmostEqual(far - near, 4)

    def test_unreachable_target_fails_and_counts_the_present_level(self):
        result = self.assert_part('open_door', 'coverage', 'FAIL', '--target-driveway-spl-dba', '90')
        self.assertEqual(result['open_door']['spill']['inputs']['source_spl_dba'], 80)
        self.assertIn('out of reach', ' '.join(result['notes']))
        self.assertEqual(result['status'], 'FAIL')

    def test_headroom_boundary(self):
        need = data()['open_door']['coverage']['required_gain_db']
        self.assert_part('open_door', 'coverage', 'WARN', '--headroom-db', f'{need:.6f}')
        self.assert_part('open_door', 'coverage', 'FAIL', '--headroom-db', f'{need - 0.0001:.6f}')

    def test_noise_limit_boundary(self):
        base = ('--no-barrier', '--source-spl-dba', '80', '--neighbor-distance-m', '10', '--ordinance-limit-dba')
        self.assert_part('open_door', 'spill', 'WARN', *base, '60')
        result = self.assert_part('open_door', 'spill', 'FAIL', *base, '59.9')
        self.assertLess(result['open_door']['spill']['dsp_cuts']['master_trim_db'], 0)

    def test_no_barrier(self):
        report = data('--no-barrier')['open_door']['spill']
        self.assertIsNone(report['barrier'])
        self.assertGreater(report['neighbor_spl_dba'], data()['open_door']['spill']['neighbor_spl_dba'])

    def test_no_barrier_conflicts_with_its_sizes(self):
        for name in BARRIER:
            with self.subTest(name):
                self.assert_refused('--no-barrier', option(name), '1', text='cannot be combined')

    def test_level_outside_the_range_of_the_advisor(self):
        for args in (('--indoor-spl-dba', '139', '--target-driveway-spl-dba', '130', '--headroom-db', '60'),
                     ('--indoor-spl-dba', '30', '--target-driveway-spl-dba', '60', '--headroom-db', '0',
                      '--speaker-orientation', 'facing_inward')):
            with self.subTest(args):
                self.assert_refused(*args, text='--source-spl-dba: is needed')
                self.assertEqual(call(*args, '--source-spl-dba', '70')[2], '')

    def test_sizes_that_do_not_fit(self):
        self.assert_refused('--door-width-m', '7', text='door_width_m')
        self.assert_refused('--door-height-m', '3', text='door_height_m')
        self.assert_refused('--source-to-barrier-m', '25', text='nearer than the neighbor')
        self.assert_refused('--neighbor-distance-m', '0.5', '--no-barrier', text='neighbor_distance_m')

    def test_closed_door_refuses_every_door_option(self):
        for name in sorted(planner.DOOR_OPTIONS):
            value = {'speaker_orientation': ['side_wall'], 'time_of_day': ['evening'],
                     'no_barrier': []}.get(name, ['2'])
            if name in ('indoor_spl_dba', 'target_driveway_spl_dba', 'source_spl_dba', 'ordinance_limit_dba'):
                value = ['60']
            with self.subTest(name):
                self.assert_refused('--preset', MILD, option(name), *value, text='door is closed')


class Climate(Case):
    def environment(self, preset, season, **changes):
        values = planner.PRESETS[preset]['climate']
        return plain(climate.evaluate_environment({**values[season], **values['air'], **values['equipment'],
                                                   **changes}))

    def condensation(self, *args):
        checks = data(*args)['climate']['environment']['checks']
        return next(item['status'] for item in checks if item['name'] == 'condensation')

    def test_environment_equals_the_advisor(self):
        for name in PRESETS:
            with self.subTest(name):
                season = planner.PRESETS[name]['climate']['season']
                self.assertEqual(data('--preset', name)['climate']['environment'], self.environment(name, season))

    def test_air_equals_the_advisor(self):
        values = planner.PRESETS[MILD]['climate']
        self.assertEqual(data('--preset', MILD)['climate']['air_acoustics'], plain(climate.compute_air_acoustics({
            'ambient_temp_c': 18.0, 'relative_humidity_pct': 50.0, **values['air'], **values['tuning']})))

    def test_seasons_equal_the_advisor(self):
        for name in (MILD, WINTER, SUMMER):
            with self.subTest(name):
                values = planner.PRESETS[name]['climate']
                winter = climate.compute_air_acoustics({
                    **{key: values['winter'][key] for key in ('ambient_temp_c', 'relative_humidity_pct')},
                    **values['air'], **values['tuning']})
                self.assertEqual(data('--preset', name)['climate']['seasons'], plain(climate.compare_seasons({
                    'winter': values['winter'], 'summer': values['summer'], **values['air'], **values['equipment'],
                    'room_modes_hz': [mode['shifted_hz'] for mode in winter['room_modes']],
                    'port_tuning_hz': winter['port_tuning']['shifted_hz']})))

    def test_audits_equal_the_advisor(self):
        for name in PRESETS:
            section = data('--preset', name)['climate']
            for part in section['parts']:
                with self.subTest(name, part=part):
                    self.assertEqual(section['audits'][part], plain(climate.audit_environment_plan(section[part])))
                    self.assertTrue(section['audits'][part]['ok'])

    def test_season_frequencies_agree_with_the_present_air(self):
        section = data('--preset', SUMMER)['climate']
        self.assertAlmostEqual(section['seasons']['port_tuning']['shifted_hz'],
                               section['air_acoustics']['port_tuning']['shifted_hz'], places=4)

    def test_every_present_option(self):
        for name, value in (('ambient_temp_c', 25), ('relative_humidity_pct', 40), ('equipment_surface_temp_c', 21)):
            with self.subTest(name):
                self.assertEqual(data(option(name), str(value))['climate']['environment'],
                                 self.environment(OPEN, 'summer', **{name: value}))

    def test_every_equipment_and_air_option(self):
        for name, value in (('amp_max_ambient_c', 50), ('amp_min_operating_c', 0), ('ventilation_clearance_cm', 4),
                            ('duty_hours', 9), ('baseline_temp_c', 15), ('baseline_humidity_pct', 30),
                            ('pressure_kpa', 95), ('amp_topology', 'class_a'), ('enclosure_type', 'sealed'),
                            ('surround_material', 'foam'), ('dust_class', 'woodshop'), ('equipment_ip_rating', 'IP65')):
            with self.subTest(name):
                self.assertEqual(data('--preset', SUMMER, option(name), str(value))['climate']['environment'],
                                 self.environment(SUMMER, 'summer', **{name: value}))

    def test_listening_distance(self):
        self.assertEqual(data('--listening-distance-m', '9')['climate']['air_acoustics'],
                         plain(climate.compute_air_acoustics({
                             'ambient_temp_c': 24.0, 'relative_humidity_pct': 55.0, **planner.AIR, **planner.TUNING,
                             'distance_m': 9})))

    def test_tuning_options(self):
        air = data('--room-modes-hz', '30, 60.5', '--port-tuning-hz', '40')['climate']['air_acoustics']
        self.assertEqual(air['inputs']['room_modes_hz'], [30, 60.5])
        self.assertEqual(air['port_tuning']['reference_hz'], 40)

    def test_fan_option(self):
        for args, value in ((('--has-fan-or-filter',), True), (('--no-has-fan-or-filter',), False)):
            self.assertIs(data(*args)['climate']['environment']['inputs']['has_fan_or_filter'], value)

    def test_every_choice_of_the_equipment(self):
        for name in ('amp_topology', 'enclosure_type', 'surround_material', 'dust_class'):
            for value in planner.CHOICES[name][1]:
                with self.subTest(name, value=value):
                    self.assertEqual(data(option(name), value)['climate']['environment']['inputs'][name], value)

    def test_ip_ratings(self):
        for text, rating in (('IP54', 'IP54'), ('ip5x', 'IP5X'), ('54', 'IP54')):
            with self.subTest(text):
                self.assertEqual(data('--equipment-ip-rating', text)['climate']['environment']['inputs'][
                    'equipment_ip_rating'], rating)
        for text in ('', '5', '99', '05', 'IP99', 'IPX', 'waterproof'):
            with self.subTest(text):
                self.assert_refused('--equipment-ip-rating', text, text='equipment_ip_rating')

    def test_metal_dust_fails(self):
        self.assert_part('climate', 'environment', 'FAIL', '--dust-class', 'metalshop')
        self.assert_part('climate', 'environment', 'PASS', '--dust-class', 'metalshop', '--equipment-ip-rating', 'IP65')

    def test_dew_point_boundary(self):
        # At 100 % humidity the dew point is the air temperature.
        base = ('--ambient-temp-c', '20', '--relative-humidity-pct', '100', '--equipment-surface-temp-c')
        for surface, status in (('19.9', 'fail'), ('20', 'fail'), ('20.1', 'fail')):
            # Warmer equipment does not help: the coldest of air and surface counts.
            with self.subTest(surface):
                self.assertEqual(self.condensation(*base, surface), status)
        dew_point = data()['climate']['environment']['dew_point_c']
        for above, status in ((0, 'fail'), (0.01, 'warn'), (2.99, 'warn'), (3.01, 'pass')):
            with self.subTest(above=above):
                self.assertEqual(self.condensation('--equipment-surface-temp-c', f'{dew_point + above:.6f}'), status)

    def test_heat_boundary(self):
        self.assert_part('climate', 'environment', 'WARN', '--preset', SUMMER, '--ambient-temp-c', '40')
        self.assert_part('climate', 'environment', 'FAIL', '--preset', SUMMER, '--ambient-temp-c', '40.1')

    def test_warmed_up_equipment_no_longer_fails(self):
        self.assertEqual(data('--preset', WINTER, '--equipment-surface-temp-c', '10')['status'], 'WARN')

    def test_second_season(self):
        self.assertNotIn('seasons', data()['climate'])
        section = data('--winter-temp-c', '2', '--winter-humidity-pct', '60')['climate']
        self.assertEqual(section['seasons']['inputs']['winter']['ambient_temp_c'], 2)
        self.assertEqual(section['parts']['seasons'], 'WARN')
        self.assertEqual(section['environment'], data()['climate']['environment'])

    def test_trouble_in_the_other_season_counts(self):
        result = data('--preset', MILD, '--summer-temp-c', '45')
        self.assertEqual(result['climate']['parts'], {'air_acoustics': 'PASS', 'environment': 'PASS',
                                                      'seasons': 'FAIL'})
        self.assertEqual(result['status'], 'FAIL')

    def test_option_of_the_present_season(self):
        self.assertEqual(data('--summer-temp-c', '30', '--summer-humidity-pct', '40')['climate'],
                         data('--ambient-temp-c', '30', '--relative-humidity-pct', '40')['climate'])
        self.assert_refused('--summer-temp-c', '30', '--ambient-temp-c', '31', text='cannot be combined')
        self.assert_refused('--summer-humidity-pct', '30', '--relative-humidity-pct', '31', text='cannot be combined')

    def test_season_option(self):
        section = data('--preset', MILD, '--season', 'summer')['climate']
        self.assertEqual(section['present_season'], 'summer')
        self.assertEqual(section['environment'], self.environment(MILD, 'summer'))

    def test_half_a_season_is_refused(self):
        self.assert_refused('--winter-temp-c', '2', text='--winter-humidity-pct: is needed')
        self.assert_refused('--winter-humidity-pct', '50', text='--winter-temp-c: is needed')
        self.assert_refused('--season', 'winter', text='--winter-temp-c: is needed')

    def test_values_the_advisor_refuses(self):
        self.assert_refused('--relative-humidity-pct', '0', text='dew point')
        self.assert_refused('--amp-max-ambient-c', '30', '--amp-min-operating-c', '30', text='amp_max_ambient_c')
        self.assert_refused('--ambient-temp-c', '80', '--relative-humidity-pct', '100', '--pressure-kpa', '30',
                            text='impossible')

    def test_present_findings_are_not_repeated(self):
        texts = [item['message'] for item in data('--preset', WINTER)['findings']]
        self.assertEqual(sum('Condensation' in text for text in texts), 1)
        self.assertFalse(any(text.startswith('winter: ') for text in texts))


class Combination(Case):
    def test_statuses_are_the_worst(self):
        for args in (*(('--preset', name) for name in PRESETS), ('--headroom-db', '0'), ('--dust-class', 'metalshop')):
            with self.subTest(args):
                result = data(*args)
                for name in SECTIONS:
                    if result[name]:
                        self.assertEqual(result[name]['status'], max(result[name]['parts'].values(), key=RANK.index))
                self.assertEqual(result['status'], max(
                    (status for status in result['section_status'].values() if status != 'SKIPPED'), key=RANK.index))

    def test_a_failed_audit_fails_the_plan(self):
        for module, name, audit in (
                (sync, 'audit_zone_sync_plan', {'ok': False, 'errors': ['tampered'], 'warnings': []}),
                (door, 'audit_open_door_plan', {'ok': False, 'errors': ['tampered'], 'warnings': []}),
                (climate, 'audit_environment_plan', {'ok': False, 'violations': ['tampered']})):
            with self.subTest(name), mock.patch.object(module, name, return_value=audit):
                result = planner.build_report(OPEN, {})
                self.assertEqual((result['status'], result['exit_code'], result['audits_ok']), ('FAIL', 1, False))
                self.assertIn('tampered', planner.render_text(result))

    def test_no_math_of_its_own(self):
        tree = ast.parse(SCRIPT.read_text())
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                    for alias in node.names}
        self.assertFalse(imported & {'math', 'cmath', 'numpy', 'statistics', 'socket', 'subprocess'})
        arithmetic = [node for node in ast.walk(tree) if isinstance(node, ast.BinOp)
                      and isinstance(node.op, (ast.Sub, ast.Div, ast.Pow, ast.FloorDiv, ast.Mod))]
        self.assertEqual(arithmetic, [])

    def test_no_private_names_of_the_advisors(self):
        for node in ast.walk(ast.parse(SCRIPT.read_text())):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and node.value.id in ('sync', 'door', 'climate'):
                self.assertFalse(node.attr.startswith('_'), node.attr)


class Output(Case):
    def test_json_fields(self):
        for name in PRESETS:
            result = data('--preset', name)
            self.assertLessEqual({'schema_version', 'kind', 'preset', 'status', 'section_status', 'overrides',
                                  'audits_ok', 'findings', 'recommendations', 'notes', *SECTIONS}, set(result))
            self.assertEqual(result['preset'], name)
            self.assertIs(result['applied'], False)
            self.assertIs(result['live_sound_changed'], False)
            self.assertIs(result['audits_ok'], True)

    def test_json_is_one_object(self):
        done = run('--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIsInstance(json.loads(done.stdout, parse_constant=refuse_constant), dict)

    def test_overrides_are_listed(self):
        self.assertEqual(data('--headroom-db', '12', '--no-barrier')['overrides'],
                         {'headroom_db': 12.0, 'no_barrier': True})
        self.assertIn('headroom_db = 12\n', call('--headroom-db', '12')[1])

    def test_text_has_the_figures(self):
        out, result = call()[1], data()
        for zone in result['zone_sync']['plan']['zones']:
            self.assertRegex(out, rf"{zone['zone_id']} .*{zone['compensation_delay_ms']:.2f} ms")
        coverage, spill = result['open_door']['coverage'], result['open_door']['spill']
        for text in (f"{coverage['bass_boundary_loss_db']:.1f} dB below 100 Hz",
                     f"{coverage['predicted_driveway_spl_dba']:.1f} dBA at 5 m", f"{spill['neighbor_spl_dba']:.1f} dBA",
                     'Zone sync: WARN', 'Open door: WARN', 'Climate: PASS'):
            self.assertIn(text, out)
        self.assertRegex(out, rf"Dew point margin +{result['climate']['environment']['dew_point_margin_c']:.1f} C")

    def test_text_says_when_to_stay_off(self):
        self.assertRegex(call('--preset', WINTER)[1], r'Power on allowed +NO\n')
        self.assertRegex(call('--preset', SUMMER)[1], r'Power on allowed +yes\n')

    def test_text_shows_every_finding_and_recommendation(self):
        for name in PRESETS:
            out, result = words(call('--preset', name)[1]), data('--preset', name)
            for text in [item['message'] for item in result['findings']] + result['recommendations']:
                self.assertIn(words(text), out)

    def test_text_width(self):
        for name in PRESETS:
            self.assertLessEqual(max(map(len, call('--preset', name)[1].splitlines())), 100)

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for text in (*PRESETS, '--zones-json', '--summer-temp-c', '--no-barrier', 'exit status'):
            self.assertIn(text, done.stdout)

    def test_deterministic(self):
        for args in ((), ('--json',)):
            self.assertEqual(run(*args).stdout, run(*args).stdout)

    def test_other_directory_and_nothing_written(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--preset', MILD, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((done.returncode, done.stdout), call('--preset', MILD)[:2])


class Refusals(Case):
    def test_as_a_command(self):
        for args in (('--preset', 'nope'), ('--headroom-db', 'nan'), ('--zones-file', '/nonexistent/zones.json')):
            with self.subTest(args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_not_finite(self):
        for name in (*planner.NUMBERS, 'sample_rate_hz', 'room_modes_hz'):
            for value in ('nan', 'inf', '-inf', 'Infinity', '1e999'):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{option(name)}={value}', text=option(name))

    def test_not_a_number(self):
        for name in (*planner.NUMBERS, 'sample_rate_hz', 'room_modes_hz'):
            for value in ('', 'abc', '1_0', '0x10', '\u0663', 'a\nb'):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{option(name)}={value}', text=option(name))

    def test_out_of_range(self):
        for name, (_, _, (low, high), *_) in planner.NUMBERS.items():
            for value in (low - 0.01, high + 0.01):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{option(name)}={value}', text='is not from')

    def test_limits_are_accepted_by_the_parser(self):
        parser = planner.build_parser()
        for name, (_, _, limits, *_) in planner.NUMBERS.items():
            for value in limits:
                with self.subTest(name, value=value):
                    self.assertEqual(getattr(parser.parse_args([f'{option(name)}={value}']), name), value)

    def test_sample_rate_limits(self):
        self.assertEqual(call('--sample-rate-hz', '8000')[2], '')
        self.assert_refused('--sample-rate-hz', '7999')
        self.assert_refused('--sample-rate-hz', '384001')

    def test_room_modes(self):
        self.assertEqual(call('--room-modes-hz', ','.join(['30'] * 32))[2], '')
        for value in (','.join(['30'] * 33), '30,', ',', '0'):
            self.assert_refused('--room-modes-hz', value)

    def test_unknown_choices(self):
        for name in ('mode', 'preset', *planner.CHOICES):
            with self.subTest(name):
                self.assert_refused(option(name), 'nope', text='invalid choice')

    def test_unknown_arguments(self):
        for args in (('--nope',), ('extra',), ('--format', 'json'), ('--headroom', '3'), ('--headroom-db',)):
            with self.subTest(args):
                self.assert_refused(*args)

    def test_conflicting_zones(self):
        self.assert_refused(*zones(), '--zones-file', 'zones.json', text='not allowed with')

    def test_list_presets_goes_alone(self):
        self.assert_refused('--list-presets', '--mode', 'music', text='cannot be combined')


if __name__ == '__main__':
    unittest.main()
