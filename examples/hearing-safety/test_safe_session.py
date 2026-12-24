#!/usr/bin/env python3
"""Tests of plan_safe_session.py. Standard library only.

  python3 -m unittest examples/hearing-safety/test_safe_session.py -v

What the script prints is compared with what the advisor returns for the same inputs. All values are made up.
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
SCRIPT = ROOT / 'examples' / 'hearing-safety' / 'plan_safe_session.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import hearing_safety_advisor as advisor  # noqa: E402

EXPECTED = {'chill-4h-garage': 'PASS', 'woodshop-dust-collector-warn': 'WARN', 'loud-music-over-tools-fail': 'FAIL',
            'earmuffs-table-saw-then-music': 'WARN', 'impulse-peak-fail': 'FAIL', 'planer-dual-protection': 'PASS',
            'six-hour-radio-cap-warn': 'WARN'}
CHILL, DUST, LOUD, EARMUFFS, IMPULSE, DUAL, RADIO = EXPECTED
SAW = 'label=saw,duration=30,preset=table_saw,nrr=28,hpd=earmuff'
MUSIC = 'label=music,duration=180,music=78,preset=fan_hvac'
FLAGS = {'music_spl_dba': '--music-spl', 'ambient_spl_dba': '--ambient-spl', 'duration_min': '--duration',
         'peak_spl_db': '--peak', 'nrr': '--nrr', 'nrr_earplug': '--nrr-earplug', 'limiter_dbfs': '--limiter'}
ERROR = r'\Aerror: [^\n]+\n\Z'

spec = importlib.util.spec_from_file_location('plan_safe_session', SCRIPT)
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


def text(*args):
    code, out, err = call(*args)
    if err or code not in (0, 1):
        raise AssertionError((code, err))
    return out


def words(value):
    return ' '.join(value.split())


def checks(result):
    return {check['name']: check['status'] for check in result['report']['checks']}


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, message=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(message, err)

    def assert_session(self, args, **expected):
        """The options give the report of the advisor for exactly these values."""
        result = data(*args)
        self.assertEqual(result['report'], advisor.audit_hearing_safety(**expected).to_dict())
        return result

    def assert_check(self, name, status, *args):
        result = data(*args)
        self.assertEqual(checks(result)[name], status, result['report']['checks'])
        return result


class Presets(Case):
    def assert_preset(self, name):
        result = data('--preset', name)
        self.assertEqual(result['status'], EXPECTED[name])
        self.assertEqual(result['exit_code'], int(EXPECTED[name] == 'FAIL'))
        self.assertEqual(result['preset'], name)
        return result

    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), tuple(EXPECTED))

    def test_every_status_is_covered(self):
        self.assertEqual({data('--preset', name)['status'] for name in EXPECTED}, {'PASS', 'WARN', 'FAIL'})

    def test_chill_passes_at_the_play_cap(self):
        result = self.assert_preset(CHILL)
        self.assertEqual(set(checks(result).values()), {'pass'})
        self.assertEqual(result['report']['playback']['duration_min'], 240)
        self.assertFalse(result['report']['playback']['play_cap_exceeded'])

    def test_dust_collector_warns_for_the_dose(self):
        result = self.assert_preset(DUST)
        self.assertEqual(checks(result)['niosh_dose'], 'warn')
        self.assertGreater(result['report']['playback']['dose_without_music_pct'],
                           result['report']['totals']['niosh_dose_pct'] / 2)

    def test_loud_music_fails_for_the_dose(self):
        result = self.assert_preset(LOUD)
        self.assertEqual(checks(result)['niosh_dose'], 'fail')
        self.assertLess(result['report']['playback']['dose_100']['cut_db'], 0)

    def test_earmuffs_then_music(self):
        result = self.assert_preset(EARMUFFS)
        saw, music = result['report']['segments']
        self.assertEqual(saw['protection']['hpd_type'], 'earmuff')
        self.assertIsNone(saw['music_spl_dba'])
        self.assertIsNone(music['protection'])
        self.assertIsNotNone(music['music_spl_dba'])
        self.assertEqual([name for name, status in checks(result).items() if status != 'pass'], ['sustained_level'])
        self.assertLess(result['report']['totals']['niosh_dose_pct'], 50)

    def test_impulse_fails_only_for_the_peak(self):
        result = self.assert_preset(IMPULSE)
        self.assertEqual([name for name, status in checks(result).items() if status != 'pass'], ['peak'])
        self.assertGreaterEqual(result['report']['totals']['max_peak_spl_db'], 140)

    def test_dual_protection_passes(self):
        result = self.assert_preset(DUAL)
        self.assertEqual(result['report']['segments'][0]['protection']['hpd_type'], 'dual')
        self.assertIsNone(result['report']['playback'])

    def test_radio_warns_only_for_the_cap(self):
        result = self.assert_preset(RADIO)
        self.assertEqual([name for name, status in checks(result).items() if status != 'pass'], ['play_cap'])

    def test_default_preset(self):
        self.assertEqual(data(), data('--preset', planner.DEFAULT_PRESET))
        self.assertEqual(data()['preset'], CHILL)

    def test_reports_are_those_of_the_advisor(self):
        for name, preset in planner.PRESETS.items():
            with self.subTest(name):
                self.assertEqual(data('--preset', name)['report'],
                                 advisor.audit_hearing_safety(segments=preset['segments']).to_dict())

    def test_text_and_exit_status_in_a_process(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                done = run('--preset', name)
                self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
                self.assertIn(f'OVERALL STATUS: {status}\n', done.stdout)

    def test_overrides_do_not_change_the_preset(self):
        before = json.dumps(planner.PRESETS)
        data('--preset', DUAL, '--hpd-type', 'earmuff', '--ambient-spl', '90')
        self.assertEqual(json.dumps(planner.PRESETS), before)


class ListPresets(Case):
    def test_text(self):
        out = words(text('--list-presets'))
        for name, status in EXPECTED.items():
            self.assertIn(f'{name} [{status}]', out)
        for name in advisor.AMBIENT_PRESETS:
            self.assertIn(name, out)
        self.assertIn('not measurements', out)

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        result = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual({name: preset['status'] for name, preset in result['presets'].items()}, EXPECTED)
        self.assertEqual(result['ambient_presets'], advisor.list_presets())
        self.assertEqual(result['default'], CHILL)
        self.assertTrue(result['illustrative_assumptions'])

    def test_in_a_process(self):
        done = run('--list-presets')
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_goes_alone(self):
        for args in (('--preset', CHILL), ('--music-spl', '0'), ('--segment', MUSIC), ('--limiter', '-1'),
                     ('--compare-protection',)):
            with self.subTest(args):
                self.assert_refused('--list-presets', *args, message=args[0])


class SessionOptions(Case):
    CHILL = {'label': 'music and fan', 'duration_min': 240.0, 'music_spl_dba': 75.0, 'ambient_preset': 'fan_hvac'}

    def test_music_spl(self):
        result = self.assert_session(('--music-spl', '82.5'), **{**self.CHILL, 'music_spl_dba': 82.5})
        self.assertEqual(result['overrides'], {'music_spl_dba': 82.5})

    def test_music_of_zero_counts_as_given(self):
        self.assertEqual(data('--music-spl', '0')['overrides'], {'music_spl_dba': 0})

    def test_ambient_spl_replaces_the_ambient_preset(self):
        result = self.assert_session(('--ambient-spl', '70'), label='music and fan', duration_min=240.0,
                                     music_spl_dba=75.0, ambient_spl_dba=70.0)
        self.assertIsNone(result['report']['segments'][0]['ambient_preset'])

    def test_ambient_preset_replaces_the_level(self):
        self.assert_session(('--preset', IMPULSE, '--ambient-preset', 'drill_press'), label='framing nailer',
                            duration_min=30.0, ambient_preset='drill_press', peak_spl_db=141.0, nrr=25.0,
                            hpd_type='earmuff')

    def test_every_ambient_preset(self):
        for name in advisor.AMBIENT_PRESETS:
            with self.subTest(name):
                self.assert_session(('--ambient-preset', name), **{**self.CHILL, 'ambient_preset': name})

    def test_duration(self):
        self.assert_session(('--duration', '45'), **{**self.CHILL, 'duration_min': 45.0})

    def test_peak(self):
        result = self.assert_session(('--peak', '135'), **self.CHILL, peak_spl_db=135.0)
        self.assertEqual(result['report']['segments'][0]['peak_source'], 'stated')

    def test_nrr(self):
        result = self.assert_session(('--nrr', '27'), **self.CHILL, nrr=27.0)
        self.assertEqual(result['report']['segments'][0]['protection']['attenuation_db'], 10)

    def test_nrr_zero_removes_the_protection(self):
        result = data('--preset', IMPULSE, '--nrr', '0')['report']['segments'][0]
        self.assertIsNone(result['protection'])
        self.assertEqual(result['effective_spl_dba'], result['combined_spl_dba'])

    def test_nrr_zero_removes_dual_protection_of_preset(self):
        completed = run('--preset', DUAL, '--nrr', '0', '--json')
        self.assertEqual((completed.returncode, completed.stderr), (1, ''))
        parsed = json.loads(completed.stdout)
        segment = parsed['report']['segments'][0]
        self.assertEqual(parsed['status'], 'FAIL')
        self.assertIsNone(segment['protection'])
        self.assertEqual(segment['effective_spl_dba'], segment['combined_spl_dba'])

    def test_nrr_zero_with_explicit_earplug_keeps_dual_override(self):
        result = data('--preset', DUAL, '--nrr', '0', '--nrr-earplug', '33')['report']['segments'][0]
        self.assertEqual(result['protection']['hpd_type'], 'dual')
        self.assertEqual(result['protection']['nrr_earplug'], 33.0)

    def test_hpd_types_with_niosh(self):
        for kind in advisor.HPD_TYPES:
            with self.subTest(kind):
                self.assert_session(('--nrr', '30', '--derating', 'niosh', '--hpd-type', kind), **self.CHILL, nrr=30.0,
                                    derating='niosh', hpd_type=kind)

    def test_derating_keeps_the_rest_of_the_protection(self):
        result = data('--preset', IMPULSE, '--derating', 'niosh')['report']['segments'][0]['protection']
        self.assertEqual((result['nrr'], result['hpd_type'], result['derating']), (25, 'earmuff', 'niosh'))
        self.assertEqual(result['attenuation_db'], advisor.derate_nrr(25, 'niosh', 'earmuff'))

    def test_nrr_earplug(self):
        self.assert_session(('--nrr', '25', '--nrr-earplug', '33', '--hpd-type', 'dual'), **self.CHILL, nrr=25.0,
                            nrr_earplug=33.0, hpd_type='dual')

    def test_single_protection_drops_the_earplug_of_the_preset(self):
        result = data('--preset', DUAL, '--hpd-type', 'earmuff')['report']['segments'][0]['protection']
        self.assertEqual((result['hpd_type'], result['nrr'], result['nrr_earplug']), ('earmuff', 30, None))

    def test_limiter(self):
        result = self.assert_session(('--limiter', '-6'), **self.CHILL, limiter_dbfs=-6.0)
        self.assertEqual(result['report']['inputs'], {'limiter_dbfs': -6})
        self.assertEqual(result['overrides'], {'limiter_dbfs': -6})

    def test_limiter_goes_with_every_preset_and_changes_no_status(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(data('--preset', name, '--limiter', '-9')['status'], status)

    def test_overrides_can_change_the_status(self):
        self.assertEqual(data('--preset', LOUD, '--music-spl', '70', '--duration', '15')['status'], 'WARN')
        self.assertEqual(data('--preset', IMPULSE, '--peak', '120')['status'], 'PASS')
        self.assertEqual(data('--preset', CHILL, '--music-spl', '99')['status'], 'FAIL')

    def test_text_lists_the_overrides(self):
        out = words(text('--music-spl', '71.5', '--limiter', '-3'))
        self.assertIn('Overrides: --music-spl 71.5 --limiter -3', out)
        self.assertNotIn('Overrides', text())

    def test_refused_for_a_preset_with_segments(self):
        for args in (('--music-spl', '70'), ('--nrr', '20'), ('--duration', '10'), ('--ambient-preset', 'router')):
            with self.subTest(args):
                self.assert_refused('--preset', EARMUFFS, *args, message=f'{args[0]}: preset {EARMUFFS}')

    def test_two_kinds_of_ambient_noise(self):
        self.assert_refused('--ambient-spl', '70', '--ambient-preset', 'router', message='cannot be combined')

    def test_protection_without_nrr(self):
        for args in (('--hpd-type', 'earmuff'), ('--derating', 'osha'), ('--nrr-earplug', '20')):
            with self.subTest(args):
                self.assert_refused(*args, message='nrr: is required')

    def test_niosh_needs_the_type(self):
        self.assert_refused('--nrr', '30', '--derating', 'niosh', message='hpd_type: is required')

    def test_earplug_needs_dual(self):
        self.assert_refused('--nrr', '30', '--nrr-earplug', '30', '--hpd-type', 'earmuff', message='only for hpd_type')


class Segments(Case):
    def test_segments_equal_the_advisor(self):
        result = data('--segment', SAW, '--segment', MUSIC)
        expected = advisor.audit_hearing_safety(segments=[advisor.make_segment(**advisor.parse_segment(item))
                                                          for item in (SAW, MUSIC)])
        self.assertEqual(result['report'], expected.to_dict())
        self.assertEqual((result['preset'], result['segments_from']), (None, 'options'))

    def test_equal_to_the_command_line_of_the_advisor(self):
        args = ('--segment', SAW, '--segment', MUSIC, '--limiter', '-2', '--json')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = advisor.main(list(args))
        self.assertEqual(data(*args[:-1])['report'], json.loads(out.getvalue()))
        self.assertEqual(call(*args)[0], code)

    def test_segments_replace_those_of_the_preset(self):
        result = data('--preset', LOUD, '--segment', MUSIC)
        self.assertEqual(result['report'], data('--segment', MUSIC)['report'])
        self.assertEqual((result['status'], result['preset']), ('PASS', LOUD))
        self.assertIn(f'they replace those of preset {LOUD}', words(text('--preset', LOUD, '--segment', MUSIC)))

    def test_all_keys(self):
        result = data('--segment', 'label=a,duration=20,music=70,ambient=80,peak=120,nrr=25,hpd=dual,derating=niosh,'
                                   'earplug_nrr=30')['report']['segments'][0]
        self.assertEqual(result['protection'], {'nrr': 25, 'hpd_type': 'dual', 'derating': 'niosh', 'nrr_earplug': 30,
                                                'attenuation_db': advisor.derate_nrr(25, 'niosh', 'dual', 30)})
        self.assertEqual((result['label'], result['duration_min'], result['music_spl_dba'], result['ambient_spl_dba'],
                          result['peak_spl_db']), ('a', 20, 70, 80, 120))

    def test_default_labels(self):
        one = 'duration=5,music=60'
        self.assertEqual(data('--segment', one)['report']['segments'][0]['label'], 'segment 1')
        self.assertEqual([item['label'] for item in data('--segment', one, '--segment', one)['report']['segments']],
                         ['segment 1', 'segment 2'])

    def test_overrides_have_the_segments(self):
        self.assertEqual(data('--segment', MUSIC)['overrides'], {'segments': [advisor.parse_segment(MUSIC)]})

    def test_refused_with_session_options(self):
        for args in (('--music-spl', '0'), ('--duration', '10'), ('--peak', '100'), ('--nrr', '0'),
                     ('--hpd-type', 'dual'), ('--ambient-preset', 'router')):
            with self.subTest(args):
                self.assert_refused('--segment', MUSIC, *args, message=f'{args[0]}: cannot be combined with --segment')

    def test_bad_syntax(self):
        for value in ('', 'nope', 'duration', 'duration=10,', 'volume=3', 'duration=x', 'duration=5,duration=6',
                      'a\nb=1'):
            with self.subTest(value):
                self.assert_refused('--segment', value, message='--segment 1: ')

    def test_error_names_the_segment(self):
        self.assert_refused('--segment', MUSIC, '--segment', 'oops', message='--segment 2: ')
        self.assert_refused('--segment', MUSIC, '--segment', 'duration=0,music=70', message='segments[1].duration_min')

    def test_bad_values(self):
        for value in ('duration=10', 'music=70', 'duration=nan,music=70', 'duration=10,music=inf',
                      'duration=10,music=141', 'duration=10,preset=nope', 'duration=10,music=70,hpd=earmuff',
                      'duration=10,ambient=70,preset=router', 'duration=10,music=70,nrr=41',
                      'duration=10,music=70,nrr=20,derating=epa', 'label=,duration=10,music=70'):
            with self.subTest(value):
                self.assert_refused('--segment', value)

    def test_most_segments(self):
        one = ('--segment', 'duration=1,music=60')
        self.assertEqual(len(data(*one * advisor.MAX_SEGMENTS)['report']['segments']), advisor.MAX_SEGMENTS)
        self.assert_refused(*one * (advisor.MAX_SEGMENTS + 1), message='1 to 100 segments')

    def test_longest_day(self):
        half = ('--segment', 'duration=720,music=60')
        self.assertEqual(data(*half * 2)['report']['totals']['duration_min'], 1440)
        self.assert_refused(*half * 2, '--segment', 'duration=0.01,music=60', message='1440 min together')


class CompareProtection(Case):
    def test_values_are_those_of_the_advisor(self):
        compared, = data('--preset', EARMUFFS, '--compare-protection')['protection_comparison']
        self.assertEqual((compared['label'], compared['nrr']), ('table saw', 30))
        self.assertEqual(len(compared['methods']), 6)
        for row in compared['methods']:
            with self.subTest(row):
                cut = advisor.derate_nrr(30, row['derating'], row['hpd_type'])
                self.assertAlmostEqual(row['attenuation_db'], cut)
                self.assertAlmostEqual(row['effective_spl_dba'], 98 - cut)
                self.assertAlmostEqual(row['niosh_allowed_hours'], advisor.niosh_allowed_hours(98 - cut), places=5)
                self.assertAlmostEqual(row['niosh_dose_pct'], advisor.niosh_dose_pct(98 - cut, 0.75), places=5)

    def test_marks_the_one_in_the_plan(self):
        for args, used in (((), ('osha', None)), (('--hpd-type', 'dual'), ('osha', 'dual')),
                           (('--derating', 'niosh'), ('niosh', 'earmuff'))):
            with self.subTest(args):
                result = data('--preset', IMPULSE, '--compare-protection', *args)
                row, = (row for row in result['protection_comparison'][0]['methods'] if row['used_in_plan'])
                self.assertEqual((row['derating'], row['hpd_type']), used)
                self.assertEqual(row['effective_spl_dba'], result['report']['segments'][0]['effective_spl_dba'])

    def test_dual_uses_the_earplug(self):
        compared, = data('--preset', DUAL, '--compare-protection')['protection_comparison']
        dual = {row['derating']: row['attenuation_db'] for row in compared['methods'] if row['hpd_type'] == 'dual'}
        self.assertEqual(dual, {name: advisor.derate_nrr(30, name, 'dual', 33) for name in advisor.DERATINGS})

    def test_does_not_change_the_report(self):
        self.assertEqual(data('--preset', IMPULSE, '--compare-protection')['report'],
                         data('--preset', IMPULSE)['report'])
        self.assertIsNone(data('--preset', IMPULSE)['protection_comparison'])

    def test_text(self):
        out = text('--preset', EARMUFFS, '--compare-protection')
        self.assertIn('Hearing protection compared:', out)
        self.assertRegex(out, r'niosh, formable_earplug +-15\.0 +83\.0')
        self.assertIn('up to 7 dB less', words(out))
        self.assertNotIn('Hearing protection compared:', text('--preset', EARMUFFS))

    def test_needs_protection(self):
        self.assert_refused('--compare-protection', message='no segment has hearing protection')


class Boundaries(Case):
    def test_play_cap(self):
        self.assert_check('play_cap', 'pass', '--duration', '240')
        result = self.assert_check('play_cap', 'warn', '--duration', '240.01')
        self.assertEqual((result['status'], result['exit_code']), ('WARN', 0))
        self.assertEqual(result['report']['playback']['recommended_duration_min'], 240)
        self.assertIn('EXCEEDED', text('--duration', '240.01'))
        self.assertNotIn('EXCEEDED', text('--duration', '240'))

    def test_play_cap_adds_up_over_segments(self):
        half = ('--segment', 'duration=120,music=60')
        self.assert_check('play_cap', 'pass', *half * 2)
        self.assert_check('play_cap', 'warn', *half * 2, '--segment', 'duration=1,music=60')

    def test_play_cap_ignores_time_without_music(self):
        result = data('--segment', 'duration=240,music=60', '--segment', 'duration=300,ambient=60')
        self.assertEqual(checks(result)['play_cap'], 'pass')

    def test_dose_50(self):
        result = self.assert_check('niosh_dose', 'warn', '--segment', 'duration=240,ambient=85')
        self.assertEqual(result['report']['totals']['niosh_dose_pct'], 50)
        self.assert_check('niosh_dose', 'pass', '--segment', 'duration=239.9,ambient=85')

    def test_dose_100(self):
        result = self.assert_check('niosh_dose', 'fail', '--segment', 'duration=480,ambient=85')
        self.assertEqual((result['report']['totals']['niosh_dose_pct'], result['status']), (100, 'FAIL'))
        self.assert_check('niosh_dose', 'warn', '--segment', 'duration=479.9,ambient=85')

    def test_level_85(self):
        self.assertEqual(self.assert_check('sustained_level', 'pass', '--segment', 'duration=60,music=85')['status'],
                         'PASS')
        self.assert_check('sustained_level', 'warn', '--segment', 'duration=60,music=85.01')

    def test_level_100(self):
        self.assertEqual(self.assert_check('sustained_level', 'warn', '--segment', 'duration=5,music=100')['status'],
                         'WARN')
        self.assertEqual(self.assert_check('sustained_level', 'fail', '--segment', 'duration=5,music=100.01')['status'],
                         'FAIL')

    def test_peak_130(self):
        self.assert_check('peak', 'pass', '--peak', '129.99')
        self.assertEqual(self.assert_check('peak', 'warn', '--peak', '130')['status'], 'WARN')

    def test_peak_140(self):
        self.assertEqual(self.assert_check('peak', 'warn', '--peak', '139.99')['status'], 'WARN')
        self.assertEqual(self.assert_check('peak', 'fail', '--peak', '140')['status'], 'FAIL')

    def test_text_stays_on_its_side_of_the_limit(self):
        self.assertRegex(text('--peak', '139.99'), r'139\.99 +5\.')
        self.assertIn('85.01', text('--segment', 'duration=60,music=85.01'))
        self.assertEqual(planner.fixed(99.999, 50, 100), '99.999')
        self.assertEqual(planner.fixed(100.0, 50, 100), '100.0')
        self.assertEqual(planner.fixed(12.345, 50, 100), '12.3')

    def test_limits_are_accepted(self):
        for name, flag in FLAGS.items():
            for value in advisor.LIMITS[name][:2]:
                with self.subTest(flag, value=value):
                    more = {'nrr_earplug': ('--nrr', '20', '--hpd-type', 'dual')}.get(name, ())
                    self.assertEqual(data(f'{flag}={value}', *more)['overrides'][name], value)

    def test_just_over_the_limits(self):
        for name, flag in FLAGS.items():
            low, high, _ = advisor.LIMITS[name]
            for value in (low - 0.005, high + 0.005):
                with self.subTest(flag, value=value):
                    self.assert_refused(f'{flag}={value:.3f}', message=f'{flag}: ')


class Json(Case):
    def test_keys(self):
        keys = {'schema_version', 'kind', 'read_only', 'status', 'exit_code', 'preset', 'preset_description',
                'segments_from', 'overrides', 'protection_comparison', 'report', 'disclaimer'}
        for args in ((), ('--segment', MUSIC), ('--preset', EARMUFFS, '--compare-protection')):
            self.assertEqual(set(data(*args)), keys)

    def test_matches_the_text(self):
        for name in EXPECTED:
            with self.subTest(name):
                result, out = data('--preset', name), text('--preset', name)
                self.assertIn(f"OVERALL STATUS: {result['status']}\n", out)
                self.assertEqual(call('--preset', name)[0], result['exit_code'])
                for part in (*result['report']['recommendations'],
                             *(check['message'] for check in result['report']['checks'])):
                    self.assertIn(words(part), words(out).replace(' - ', ' '))

    def test_in_a_process(self):
        done = run('--json', '--preset', LOUD)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(json.loads(done.stdout), data('--preset', LOUD))

    def test_status_agrees_with_the_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['status'], result['report']['status'].upper())
            self.assertEqual(result['exit_code'] == 0, result['report']['ok'])

    def test_is_repeatable(self):
        self.assertEqual(run('--json').stdout, run('--json').stdout)


class Text(Case):
    def test_segment_table(self):
        out = text('--preset', EARMUFFS)
        self.assertRegex(out, r'\n  table saw +45 +- +98\.0 +98\.0 +-11\.5 +86\.5 +115\.0 +13\.3\n')
        self.assertRegex(out, r'\n  music and fan +150 +78\.0 +62\.0 +78\.1 +- +78\.1 +80\.0 +6\.4\n')
        self.assertIn('Protection, table saw: earmuff, NRR 30, osha derating.', out)

    def test_totals(self):
        totals, out = data('--preset', LOUD)['report']['totals'], text('--preset', LOUD)
        for title, name in (('NIOSH REL', 'niosh'), ('OSHA PEL', 'osha_pel'), ('OSHA action level', 'osha_al')):
            self.assertRegex(out, rf"{title} +{totals[f'{name}_dose_pct']:.1f} +{totals[f'{name}_twa_dba']:.1f}\n")

    def test_playback_advice(self):
        playback, out = data('--preset', LOUD)['report']['playback'], words(text('--preset', LOUD))
        full = playback['dose_100']
        self.assertIn(f"Dose below 100 % music at most {full['max_music_spl_dba']:.1f} dBA, cut {full['cut_db']:.1f} "
                      f"dB, limiter {full['limiter']['recommended_dbfs']:g} dBFS", out)
        self.assertIn(f"or without a cut at most {full['max_playback_min']:g} min of music", out)
        self.assertIn('Dose below 50 % not possible by any volume cut', out)

    def test_advised_level_is_safe(self):
        level = data('--preset', LOUD)['report']['playback']['dose_100']['max_music_spl_dba']
        self.assertLess(data('--preset', LOUD, '--music-spl', str(level))['report']['totals']['niosh_dose_pct'], 100)

    def test_unused_dose_is_no_invitation(self):
        self.assertIn('a limit and no target', text())
        self.assertEqual(data()['report']['playback']['dose_100']['cut_db'], 0)

    def test_limiter_that_cannot_follow(self):
        remaining = data('--music-spl', '110')['report']['playback']['dose_100']['limiter']['remaining_cut_db']
        self.assertLess(remaining, 0)
        self.assertIn(f'and {remaining:.1f} dB more at the amplifier', text('--music-spl', '110'))

    def test_without_music(self):
        self.assertIn('No music in this plan.', text('--preset', DUAL))

    def test_notes(self):
        for name in EXPECTED:
            out = words(text('--preset', name))
            self.assertIn('not a certified dosimeter, not a medical device', out)
            self.assertIn('MADE-UP EXAMPLE VALUES', out)

    def test_width(self):
        long = 'label=' + 'very long label ' * 4 + 'end,duration=20,ambient=95,nrr=30,hpd=earmuff'
        for args in (*(('--preset', name) for name in EXPECTED), ('--preset', DUAL, '--compare-protection'),
                     ('--segment', long, '--compare-protection')):
            with self.subTest(args):
                self.assertLessEqual(max(map(len, text(*args).splitlines())), planner.WIDTH)

    def test_label_that_the_terminal_cannot_show(self):
        out = io.TextIOWrapper(io.BytesIO(), encoding='ascii')
        with contextlib.redirect_stdout(out):
            self.assertEqual(planner.main(['--segment', 'label=S\u00e4ge,duration=5,music=60']), 0)
        out.seek(0)
        self.assertIn('S\\xe4ge', out.read())


class Invalid(Case):
    def test_in_a_process(self):
        for args in (('--preset', 'nope'), ('--music-spl', 'nan'), ('--segment', 'x'), ('--nrr', '41', '--json'),
                     ('--hpd-type', 'earmuff')):
            with self.subTest(args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)

    def test_not_finite(self):
        for flag in FLAGS.values():
            for value in ('nan', 'inf', '-inf', 'Infinity', '1e999'):
                with self.subTest(flag, value=value):
                    self.assert_refused(f'{flag}={value}', message=flag)

    def test_not_a_number(self):
        for flag in FLAGS.values():
            for value in ('', 'abc', '1_0', '0x10', '\u0663', 'a\nb'):
                with self.subTest(flag, value=value):
                    self.assert_refused(f'{flag}={value}', message=flag)

    def test_unknown_choices(self):
        for flag in ('--preset', '--ambient-preset', '--hpd-type', '--derating'):
            with self.subTest(flag):
                self.assert_refused(flag, 'nope', message='invalid choice')

    def test_unknown_arguments(self):
        for args in (('--nope',), ('extra',), ('--music', '70'), ('--music-spl',), ('--segment',), ('--jso',)):
            with self.subTest(args):
                self.assert_refused(*args)


class Help(Case):
    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for flag in (*FLAGS.values(), '--ambient-preset', '--hpd-type', '--derating', '--segment', '--json',
                     '--list-presets', '--compare-protection', *EXPECTED):
            self.assertIn(flag, out)
        for part in ('exit status', 'replaces one value of a preset', 'replace all segments of the preset',
                     'not a medical device'):
            self.assertIn(part, words(out))


class ReadOnly(Case):
    def test_imports(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module)
        self.assertEqual(found - {'garage_audio'}, {'argparse', 'dataclasses', 'json', 'pathlib', 're', 'sys',
                                                    'textwrap'})
        self.assertLessEqual(found - {'garage_audio'}, sys.stdlib_module_names)

    def test_no_math_of_its_own(self):
        """No logarithm, power or square root: levels and doses come from the advisor."""
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.Pow)])
        self.assertNotIn('log', {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)})

    def test_opens_nothing(self):
        refuse = mock.Mock(side_effect=AssertionError('not read-only'))
        with mock.patch('builtins.open', refuse), mock.patch('socket.socket', refuse), \
                mock.patch('subprocess.Popen', refuse), mock.patch.object(Path, 'write_text', refuse), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(planner.main(['--preset', EARMUFFS, '--compare-protection']), 0)

    def test_runs_elsewhere_and_leaves_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_report_applies_nothing(self):
        result = data()
        self.assertTrue(result['read_only'])
        self.assertFalse(result['report']['applied'])
        self.assertFalse(result['report']['live_sound_changed'])

    def test_every_audit_goes_through_the_advisor(self):
        with mock.patch.object(advisor, 'audit_hearing_safety', wraps=advisor.audit_hearing_safety) as audit, \
                contextlib.redirect_stdout(io.StringIO()):
            planner.main(['--preset', DUST])
        audit.assert_called_once()


if __name__ == '__main__':
    unittest.main()
