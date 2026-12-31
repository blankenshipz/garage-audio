"""The loudness normalization engine: trims, headroom, exposure, property line, hard bounds, CamillaDSP output and page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up.
Run with PYTHONPATH=. python3 -B tests/loudness_normalization_dynamics_engine.py.
"""
import contextlib
import io
import json
import math
import random
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import loudness_normalization_dynamics_engine as engine

DOC = ROOT / 'docs/loudness-normalization-dynamics-engine.md'
MODULE = 'garage_audio.loudness_normalization_dynamics_engine'
SAFE = {'mixed_spotify_workshop': 0, 'late_night_door_closed_suburban': 0, 'weekend_party_door_open_check': 1,
        'dynamic_vinyl_and_edm_playlist': 0}
UNSAFE = {'unsafe_positive_gain_boost': 'positive_gain', 'unsafe_play_cap_exceeded': 'play_cap_exceeded'}
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, None, '80', [80], {}, 1j, 10 ** 400)


def source(name='a', lufs=-10.0, peak=-1.0, lra=6.0, crest=10.0):
    return {'name': name, 'lufs': lufs, 'true_peak_dbtp': peak, 'lra_lu': lra, 'crest_db': crest}


LOUD, DYNAMIC = source('loud', -7.0, 0.5, 3.0, 7.0), source('dynamic', -18.0, -2.0, 12.0, 16.0)


def run(*argv):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def codes(report, severity):
    return {item['code'] for item in report['findings'] if item['severity'] == severity}


def _read_back(text):
    """The mapping that the YAML of the module says: nested blocks, with values and list entries as JSON."""
    root = {}
    stack = [(-1, root, None, None)]        # indent, mapping, its parent and its key there
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        indent, body = len(line) - len(line.lstrip()), line.strip()
        while indent <= stack[-1][0]:
            stack.pop()
        _, mapping, parent, key = stack[-1]
        if body.startswith('- '):
            if not isinstance(parent[key], list):
                parent[key] = []
            parent[key].append(json.loads(body[2:]))
        elif body.endswith(':'):
            mapping[body[:-1]] = {}
            stack.append((indent, mapping[body[:-1]], mapping, body[:-1]))
        else:
            name, value = body.split(': ', 1)
            mapping[name] = json.loads(value)
    return root


class Case(unittest.TestCase):
    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(engine.LoudnessNormalizationError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)

    def lint_clean(self, config, layout='stereo'):
        lint = dsp_linter.lint_dsp_config(config, **engine.lint_options(layout))
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))


class Normalization(Case):
    def trims(self, *sources, target=-23.0, matching='inventory'):
        return [row['trim_db'] for row in engine.normalize(list(sources), target, matching)['sources']]

    def test_trim_is_target_less_loudness(self):
        self.assertEqual(self.trims(LOUD, DYNAMIC), [-16.0, -5.0])

    def test_loud_and_dynamic_sources_play_equally_loud(self):
        rows = engine.normalize([LOUD, DYNAMIC], -23)['sources']
        self.assertEqual([row['result_lufs'] for row in rows], [-23.0, -23.0])

    def test_source_at_the_target_is_not_touched(self):
        self.assertEqual(self.trims(source(lufs=-23.0, peak=-5.0)), [0.0])

    def test_a_quiet_source_is_never_boosted(self):
        self.assertEqual(self.trims(source(lufs=-30.0, peak=-12.0)), [0.0])

    def test_the_inventory_follows_the_quietest_source(self):
        report = engine.normalize([LOUD, source('quiet', -30.0, -12.0)], -23)
        self.assertEqual(report['matched_lufs'], -30.0)
        self.assertEqual([row['trim_db'] for row in report['sources']], [-23.0, 0.0])

    def test_independent_matching_leaves_the_others_at_the_target(self):
        self.assertEqual(self.trims(LOUD, source('quiet', -30.0, -12.0), matching='independent'), [-16.0, 0.0])

    def test_headroom_limits_the_trim(self):
        row = engine.normalize([source(lufs=-18.0, peak=0.5)], -18)['sources'][0]
        self.assertEqual((row['trim_db'], row['result_true_peak_dbtp'], row['headroom_db']), (-1.5, -1.0, 1.0))
        self.assertEqual((row['target_reachable'], row['limited_by']), (False, 'true_peak'))

    def test_headroom_limit_lowers_the_inventory(self):
        report = engine.normalize([LOUD, source('peaky', -18.0, 1.0)], -18)
        self.assertEqual(report['matched_lufs'], -20.0)
        self.assertEqual({row['result_lufs'] for row in report['sources']}, {-20.0})

    def test_cut_only_reason_is_named(self):
        row = engine.normalize([source(lufs=-30.0, peak=-12.0)], -23)['sources'][0]
        self.assertEqual((row['target_reachable'], row['limited_by'], row['reachable_lufs']),
                         (False, 'cut_only', -30.0))

    def test_reachable_target_has_no_reason(self):
        self.assertEqual({(row['target_reachable'], row['limited_by'])
                          for row in engine.normalize([LOUD, DYNAMIC], -23)['sources']}, {(True, None)})

    def test_rounding_goes_down(self):
        row = engine.normalize([source(lufs=-18.0, peak=-0.996)], -14)['sources'][0]
        self.assertEqual(row['trim_db'], -0.01)

    def test_random_inventories_hold_both_rules(self):
        rng = random.Random(7)
        for _ in range(300):
            items = []
            for index in range(rng.randint(1, 6)):
                lufs = rng.uniform(-70, 0)
                items.append(source(f's{index}', lufs, rng.uniform(lufs, 12)))
            target = rng.uniform(-40, 0)
            for matching in engine.MATCHING:
                report = engine.normalize(items, target, matching)
                for row in report['sources']:
                    self.assertLessEqual(row['trim_db'], 0.0)
                    self.assertLessEqual(row['true_peak_dbtp'] + row['trim_db'], -1.0 + 1e-6)
                    self.assertLessEqual(row['lufs'] + row['trim_db'], target + 1e-6)
                if matching == 'inventory':
                    levels = [row['lufs'] + row['trim_db'] for row in report['sources']]
                    self.assertLess(max(levels) - min(levels), 0.011)

    def test_inputs_are_not_changed(self):
        item = source()
        engine.normalize([item], -23)
        self.assertEqual(item, source())


class Levels(Case):
    def test_level_at_one_meter(self):
        self.assertAlmostEqual(engine.listening_spl(-10, -13, 105, 1), 82.0)

    def test_doubling_the_distance_costs_six_db(self):
        near, far = (engine.listening_spl(-23, 0, 105, distance) for distance in (2, 4))
        self.assertAlmostEqual(near - far, 6.0206, places=4)

    def test_report_uses_the_formula(self):
        report = engine.analyze([LOUD], sensitivity_db=105, listening_distance_m=2.5)
        self.assertAlmostEqual(report['listening']['spl_dba'], -23 + 105 - 20 * math.log10(2.5), places=2)

    def test_master_gain_lowers_the_level(self):
        plain, cut = (engine.analyze([LOUD], master_gain_db=gain)['listening']['spl_dba'] for gain in (0, -5))
        self.assertAlmostEqual(plain - cut, 5.0, places=2)

    def test_c_offset(self):
        self.assertEqual([engine.c_offset_db(crest) for crest in (0, 8, 10, 14, 40)], [12.0, 9.0, 8.0, 6.0, 4.0])

    def test_dbc_is_dba_and_the_offset(self):
        row = engine.analyze([DYNAMIC])['normalization']['sources'][0]
        self.assertAlmostEqual(row['spl_dbc'] - row['spl_dba'], 5.0, places=2)

    def test_the_loudest_source_counts(self):
        report = engine.analyze([LOUD, source('quiet', -30.0, -12.0)], matching='independent')
        rows = report['normalization']['sources']
        self.assertGreater(rows[0]['spl_dba'], rows[1]['spl_dba'])
        self.assertEqual(report['listening']['spl_dba'], rows[0]['spl_dba'])

    def test_loud_passages_are_half_the_range_higher(self):
        row = engine.analyze([DYNAMIC])['normalization']['sources'][0]
        self.assertAlmostEqual(row['loud_passage_dba'] - row['spl_dba'], 6.0, places=2)


class Exposure(Case):
    def test_85_dba_is_eight_hours(self):
        self.assertAlmostEqual(engine.niosh_hours(85), 8.0)

    def test_88_dba_is_four_hours(self):
        self.assertAlmostEqual(engine.niosh_hours(88), 4.0)

    def test_91_dba_is_two_hours(self):
        self.assertAlmostEqual(engine.niosh_hours(91), 2.0)

    def test_82_and_100_dba(self):
        self.assertAlmostEqual(engine.niosh_hours(82), 16.0)
        self.assertAlmostEqual(engine.niosh_hours(100), 0.25)

    def test_the_play_cap_limits_a_quiet_session(self):
        for level in (40, 85, 88):
            self.assertEqual(engine.exposure(level, 240)['allowed_minutes'], 240.0)

    def test_above_88_dba_niosh_limits(self):
        result = engine.exposure(91, 120)
        self.assertEqual((result['allowed_minutes'], result['dose_pct'], result['exceeded']), (120.0, 100.0, False))

    def test_a_longer_session_is_exceeded(self):
        self.assertTrue(engine.exposure(91, 121)['exceeded'])

    def test_report_flags_the_exposure(self):
        report = engine.analyze([LOUD], 'weekend_party', sensitivity_db=120, property_line_m=2000)
        self.assertIn('HEARING_EXPOSURE', codes(report, 'warn'))
        self.assertFalse(report['ok'])
        self.assertLess(report['exposure']['allowed_minutes'], 240)

    def test_play_cap(self):
        self.refused('play_cap_exceeded', engine.exposure, 60, 240.1)
        self.refused('play_cap_exceeded', engine.analyze, [LOUD], play_minutes=241)
        self.assertEqual(engine.analyze([LOUD], play_minutes=240)['exposure']['requested_minutes'], 240.0)

    def test_the_profile_gives_the_default_duration(self):
        for name, limits in engine.PROFILES.items():
            self.assertEqual(engine.analyze([LOUD], name)['exposure']['requested_minutes'], limits['max_minutes'])
            self.assertLessEqual(limits['max_minutes'], 240)

    def test_profile_duration_and_level_are_flagged(self):
        report = engine.analyze([LOUD], 'late_night_quiet', play_minutes=121, sensitivity_db=110)
        self.assertLessEqual({'PROFILE_DURATION', 'PROFILE_LEVEL'}, codes(report, 'warn'))


class PropertyLine(Case):
    def at(self, door, line=15.0, listening=2.5):
        return engine.property_line_spl(80, 90, listening, line, door)

    def test_formula(self):
        result = engine.property_line_spl(80, 90, 1, 10, 'door_closed_insulated')
        self.assertEqual((result['dba'], result['dbc'], result['spreading_loss_db']), (35.0, 52.0, 20.0))

    def test_a_closed_door_attenuates_more_than_an_open_one(self):
        for key in ('dba', 'dbc'):
            insulated, steel, opened = (self.at(door)[key] for door in (
                'door_closed_insulated', 'door_closed_single_steel', 'door_open'))
            self.assertLess(insulated, steel)
            self.assertLess(steel, opened)

    def test_low_frequencies_leak_more(self):
        for door, loss in engine.DOOR_STATES.items():
            self.assertLess(loss['dbc'], loss['dba'], door)
            result = self.at(door)
            self.assertGreater(result['dbc'] - result['dba'], 10)

    def test_farther_is_quieter(self):
        self.assertAlmostEqual(self.at('door_open', 10)['dba'] - self.at('door_open', 20)['dba'], 6.02, places=2)

    def test_the_listening_position_does_not_change_the_neighbor_level(self):
        near, far = (engine.analyze([LOUD], listening_distance_m=distance)['property_line']['dba']
                     for distance in (1, 4))
        self.assertAlmostEqual(near, far, delta=0.02)

    def test_day_and_night_come_from_the_profile(self):
        for profile, period, limit in (('weekend_party', 'day', 55.0), ('late_night_quiet', 'night', 45.0)):
            result = engine.analyze([LOUD], profile)['property_line']
            self.assertEqual((result['period'], result['limit_dba']), (period, limit))

    def test_period_can_be_stated(self):
        result = engine.analyze([LOUD], 'weekend_party', period='night', nighttime_limit_dba=40)['property_line']
        self.assertEqual((result['period'], result['limit_dba']), ('night', 40.0))

    def test_limits_decide_the_flag(self):
        level = engine.analyze([LOUD])['property_line']['dba']
        for limit, flagged in ((level, False), (level - 0.01, True)):
            report = engine.analyze([LOUD], daytime_limit_dba=limit)
            self.assertEqual(report['property_line']['exceeded'], flagged)
            self.assertEqual('PROPERTY_LINE' in codes(report, 'warn'), flagged)

    def test_line_closer_than_the_listener(self):
        self.refused('invalid_argument', self.at, 'door_open', 2.0, 2.5)
        self.refused('invalid_argument', engine.analyze, [LOUD], property_line_m=2, listening_distance_m=3)


class Refusals(Case):
    def test_not_numbers_in_a_source(self):
        for key in ('lufs', 'true_peak_dbtp', 'lra_lu', 'crest_db'):
            for bad in NOT_NUMBERS:
                self.refused('invalid_argument', engine.analyze, [{**source(), key: bad}])

    def test_not_numbers_in_the_options(self):
        for key in ('sensitivity_db', 'listening_distance_m', 'property_line_m', 'daytime_limit_dba',
                    'nighttime_limit_dba'):
            for bad in NOT_NUMBERS:
                self.refused('invalid_argument', engine.analyze, [LOUD], **{key: bad})

    def test_not_numbers_never_pass_a_hard_bound(self):
        for key in ('play_minutes', 'limiter_dbfs', 'master_gain_db', 'target_lufs'):
            for bad in NOT_NUMBERS:
                if bad is None and key in ('play_minutes', 'target_lufs'):      # the default of the profile
                    continue
                with self.assertRaises(engine.LoudnessNormalizationError, msg=(key, bad)):
                    engine.analyze([LOUD], **{key: bad})

    def test_loudness_range(self):
        for lufs in (0.1, -70.1):
            self.refused('invalid_argument', engine.analyze, [source(lufs=lufs, peak=5)])

    def test_true_peak_below_loudness(self):
        self.refused('invalid_argument', engine.analyze, [source(lufs=-10, peak=-10.1)])

    def test_distances(self):
        for key in ('listening_distance_m', 'property_line_m'):
            for bad in (0, -1):
                self.refused('invalid_argument', engine.analyze, [LOUD], **{key: bad})

    def test_unknown_names(self):
        for key in ('profile', 'door_state', 'period', 'matching', 'layout', 'config_source'):
            for bad in ('nope', 5, ['day']):
                self.refused('invalid_argument', engine.analyze, [LOUD], **{key: bad})
        for bad in ('nope', None, 5):
            self.refused('invalid_argument', engine.preset_settings, bad)

    def test_bad_inventories(self):
        for bad in (None, [], 'x', [5], [{}], [{**source(), 'extra': 1}], [source(), source()], [source('')],
                    [source('a\nb')], [source('a:b')], [source(5)], [source(str(i)) for i in range(65)]):
            self.refused('invalid_argument', engine.analyze, bad)

    def test_positive_gain(self):
        for change in ({'master_gain_db': 0.1}, {'eq': [(100, 1, 0.1)]}, {'shelves': [('low', 80, 0.1)]}):
            self.refused('positive_gain', engine.analyze, [LOUD], **change)
        self.refused('positive_gain', engine.build_dsp_config, 0.1)
        self.refused('positive_gain', engine.listening_spl, -20, 0.1, 100, 1)

    def test_shelf_q(self):
        self.refused('unsafe_q', engine.analyze, [LOUD], shelves=[('low', 80, -3, 0.7072)])
        engine.analyze([LOUD], shelves=[('low', 80, -3, engine.SHELF_MAX_Q)])

    def test_limiter_bounds(self):
        for bad in (0.0, -0.09, -12.1):
            self.refused('limiter_out_of_bounds', engine.analyze, [LOUD], limiter_dbfs=bad)
        for good in (-0.1, -12.0):
            self.assertEqual(engine.analyze([LOUD], limiter_dbfs=good)['limiter_dbfs'], good)

    def test_malformed_filters(self):
        for change in ({'eq': 5}, {'eq': [5]}, {'eq': [(1, 2)]}, {'eq': [(100, 1, -1)] * 9},
                       {'shelves': [('mid', 80, -1)]}, {'shelves': [('low', 80)]}):
            self.refused('invalid_argument', engine.analyze, [LOUD], **change)

    def test_tweeter_highpass(self):
        self.refused('tweeter_unprotected', engine.analyze, [LOUD], layout='biamp', tweeter_hpf_hz=799)
        self.refused('conflict', engine.analyze, [LOUD], tweeter_hpf_hz=2000)


class Configurations(Case):
    def test_linter_passes_every_safe_preset(self):
        for name in SAFE:
            for layout in engine.LAYOUTS:
                with self.subTest(name=name, layout=layout):
                    report = engine.analyze(**{**engine.preset_settings(name), 'layout': layout})
                    self.assertEqual(_read_back(report['yaml']), report['config'])
                    self.lint_clean(_read_back(report['yaml']), layout)
                    self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_linter_passes_the_ends_of_every_bound(self):
        for layout in engine.LAYOUTS:
            for end in (0, 1):
                extra = {'tweeter_hpf_hz': (800, 10000)[end]} if layout == 'biamp' else {}
                config = engine.build_dsp_config((-83, 0)[end], (-12, -0.1)[end], (-24, 0)[end],
                                                 [(20, 0.1, -24), (20000, 10, -0.00001)],
                                                 [('low', 20, -24, engine.SHELF_MAX_Q), ('high', 20000, 0, 0.1)],
                                                 layout, **extra)
                with self.subTest(layout=layout, end=end):
                    self.assertEqual(_read_back(engine.to_yaml(config)), config)
                    self.lint_clean(config, layout)

    def test_every_gain_is_a_cut_in_db(self):
        filters = engine.analyze([LOUD, DYNAMIC], master_gain_db=-2)['config']['filters']
        self.assertEqual(filters['loudness_trim']['parameters']['gain'], -16.0)
        self.assertEqual(filters['master_gain']['parameters']['gain'], -2.0)
        self.assertEqual({item['parameters']['scale'] for item in filters.values() if item['type'] == 'Gain'}, {'dB'})

    def test_every_output_ends_in_the_limiter(self):
        for layout, outputs in (('stereo', 2), ('biamp', 4)):
            config = engine.build_dsp_config(-3, layout=layout)
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertTrue(all(step['names'][-1] == 'limiter' for step in steps))
            self.assertEqual(sorted(channel for step in steps for channel in step['channels']), list(range(outputs)))

    def test_devices_are_placeholders(self):
        devices = engine.build_dsp_config(-3)['devices']
        self.assertEqual({devices[key]['device'] for key in ('capture', 'playback')},
                         {'hw:CHANGE_ME_CAPTURE', 'hw:CHANGE_ME_PLAYBACK'})

    def test_the_deepest_trim_is_the_default(self):
        self.assertEqual(engine.analyze([DYNAMIC, LOUD])['config_source'], 'loud')
        report = engine.analyze([DYNAMIC, LOUD], config_source='dynamic')
        self.assertEqual(report['config']['filters']['loudness_trim']['parameters']['gain'], -5.0)
        self.assertIn('CONFIG_TRIM', codes(report, 'pass'))

    def test_the_emitted_config_is_checked(self):
        def swap(kind, **parameters):
            return lambda c: c['filters']['loudness_trim'].update(type=kind, parameters=parameters)

        def values(name, **change):
            return lambda c: c['filters'][name]['parameters'].update(change)

        good = engine.build_dsp_config(-3, shelves=[('low', 80, -3)], layout='biamp')
        for code, change in (
                ('positive_gain', values('loudness_trim', gain=0.1)),
                ('positive_gain', values('loudness_trim', scale='linear')),
                ('invalid_argument', values('loudness_trim', gain=math.nan)),
                ('unsafe_q', values('shelf_1', q=0.8)),
                ('limiter_out_of_bounds', values('limiter', clip_limit=0)),
                ('tweeter_unprotected', values('tweeter_highpass', freq=500)),
                ('positive_gain', values('tweeter_highpass', order=2)),
                ('positive_gain', swap('Loudness', reference_level=0, low_boost=20)),
                ('positive_gain', swap('Biquad', type='Highpass', freq=100, q=10)),
                ('positive_gain', lambda c: c.update(processors={'x': {}})),
                ('positive_gain', lambda c: c['devices'].update(volume_limit=6)),
                ('positive_gain', lambda c: c['pipeline'][-1].update(bypassed=True)),
                ('positive_gain', lambda c: c['pipeline'].append({'type': 'Mixer', 'name': 'route'})),
                ('positive_gain', lambda c: c['mixers']['route']['mapping'][0]['sources'][0].update(gain=1)),
                ('limiter_out_of_bounds', lambda c: c['pipeline'][-1]['names'].pop()),
                ('tweeter_unprotected', lambda c: c['pipeline'][-1]['names'].remove('tweeter_highpass'))):
            broken = json.loads(json.dumps(good))
            change(broken)
            self.refused(code, engine.assert_safe_config, broken)
        self.assertTrue(engine.assert_safe_config(good))

    def test_a_low_limiter_is_mentioned(self):
        for limiter, there in ((-12, True), (-1, False)):
            report = engine.analyze([DYNAMIC], limiter_dbfs=limiter)
            self.assertEqual('LIMITER_WORKS' in codes(report, 'pass'), there)


class CommandLine(Case):
    def test_presets_are_all_covered(self):
        self.assertEqual(set(engine.PRESETS), {*SAFE, *UNSAFE})

    def test_safe_presets(self):
        for name, code in SAFE.items():
            done = run('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (code, ''), name)
            report = json.loads(done.stdout)
            self.assertEqual(report['ok'], code == 0)
            self.assertLessEqual(max(row['trim_db'] for row in report['normalization']['sources']), 0)
            self.assertGreaterEqual(min(row['headroom_db'] for row in report['normalization']['sources']), 1.0)

    def test_unsafe_presets_are_refused(self):
        for name, code in UNSAFE.items():
            done = run('--preset', name)
            self.assertEqual((done.returncode, done.stdout), (2, ''), name)
            self.assertRegex(done.stderr, rf'\Aerror: {code}: [^\n]+\n\Z')

    def test_a_refusal_in_json(self):
        code, out, err = main('--preset', 'unsafe_play_cap_exceeded', '--json')
        self.assertEqual((code, json.loads(out)['code']), (2, 'play_cap_exceeded'))
        self.assertEqual(err.count('\n'), 1)

    def test_hyphens_in_preset_names(self):
        self.assertEqual(main('--preset', 'mixed-spotify-workshop'), main('--preset', 'mixed_spotify_workshop'))

    def test_the_default_preset(self):
        self.assertEqual(main(), main('--preset', 'mixed_spotify_workshop'))

    def test_hard_bounds_exit_2(self):
        for argv, code in ((('--play-minutes', '240.5'), 'play_cap_exceeded'),
                           (('--limiter-dbfs', '0'), 'limiter_out_of_bounds'),
                           (('--limiter-dbfs', '-12.5'), 'limiter_out_of_bounds'),
                           (('--master-gain-db', '1'), 'positive_gain'), (('--eq', '100:1:2'), 'positive_gain'),
                           (('--shelf', 'low:80:2'), 'positive_gain'), (('--shelf', 'low:80:-2:1'), 'unsafe_q')):
            done, out, err = main(*argv)
            self.assertEqual((done, out), (2, ''), argv)
            self.assertTrue(err.startswith(f'error: {code}: '), err)

    def test_malformed_input_exits_2_with_one_line(self):
        for argv in (('--source', 'a:-7:0'), ('--source', 'a:x:0:1:1'), ('--source', 'a:nan:0:1:1'),
                     ('--source', 'a:-7:-8:1:1'), ('--eq', '1:2'), ('--shelf', 'low'), ('--preset', 'nope'),
                     ('--profile', 'nope'), ('--door-state', 'ajar'), ('--listening-distance-m', '0'),
                     ('--property-line-m', '1'), ('--sensitivity-db', 'inf'), ('--play-minutes', 'nan'), ('--nope',),
                     ('--json', '--yaml'), ('--preset',)):
            code, out, err = main(*argv)
            self.assertEqual((code, out, err.count('\n')), (2, '', 1), argv)
            self.assertTrue(err.startswith('error: '), err)

    def test_sources_and_options_reach_the_report(self):
        code, out, _ = main('--source', 'a:-7:0.5:3:7', '--source', 'b:-18:-2:12:16', '--profile',
                            'critical_listening', '--door-state', 'door_open', '--sensitivity-db', '90', '--json')
        report = json.loads(out)
        self.assertEqual([row['trim_db'] for row in report['normalization']['sources']], [-11.0, 0.0])
        self.assertEqual((code, report['inputs']['door_state'], report['inputs']['sensitivity_db']),
                         (0, 'door_open', 90.0))

    def test_yaml_output_is_the_configuration(self):
        done = run('--yaml', '--layout', 'biamp')
        self.assertEqual(done.returncode, 0, done.stderr)
        config = _read_back(done.stdout)
        self.assertEqual(config, json.loads(main('--layout', 'biamp', '--json')[1])['config'])
        self.lint_clean(config, 'biamp')

    def test_list_presets(self):
        code, out, _ = main('--list-presets')
        self.assertEqual(code, 0)
        self.assertTrue(all(name in out for name in engine.PRESETS))
        self.assertEqual(json.loads(main('--list-presets', '--json')[1]), engine.list_presets())

    def test_reports_are_read_only_and_strict_json(self):
        for extreme in (source(lufs=-70, peak=12), source(lufs=0, peak=0)):
            report = engine.analyze([extreme, LOUD], sensitivity_db=140)
            json.dumps(report, allow_nan=False)
            self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))


class Page(unittest.TestCase):
    def test_every_console_block_is_real(self):
        text = DOC.read_text()
        blocks = re.findall(r'^```sh\n(.*?)^```\n\n```text\n(.*?)^```$', text, re.M | re.S)
        self.assertEqual(len(blocks), text.count('```sh\n'))
        self.assertGreaterEqual(len(blocks), 5)
        for command, expected in blocks:
            command = command.strip()
            self.assertTrue(command.endswith('; echo "exit $?"'), command)
            argv = shlex.split(command.removesuffix('; echo "exit $?"'))
            self.assertEqual(argv[:3], ['python3', '-m', MODULE], command)
            done = run(*argv[3:])
            self.assertEqual(f'{done.stdout}{done.stderr}exit {done.returncode}\n', expected, command)


if __name__ == '__main__':
    unittest.main()
