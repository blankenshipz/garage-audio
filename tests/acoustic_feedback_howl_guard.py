#!/usr/bin/env python3
import contextlib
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
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import acoustic_feedback_howl_guard as engine  # noqa: E402
from garage_audio import feedback_margin_advisor as advisor  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.acoustic_feedback_howl_guard'
GUIDE = ROOT / 'docs/acoustic-feedback-howl-guard.md'
ARCHIVE = ROOT / 'vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz'

# D0 8 m, D1 4 m, D2 4 m, Ds 0.5 m: 20 log10(8 * 4 / (0.5 * 4)) = 20 log10(16).
ROOMLESS = {'d0_m': 8.0, 'd1_m': 4.0, 'd2_m': 4.0, 'ds_m': 0.5}
SAFE_PRESETS = ('umik1-muted-sweep-safe', 'cardioid-shop-intercom-safe', 'supercardioid-workbench-pa')
WARN_PRESETS = ('omni-mic-near-speaker-warn', 'multi-mic-nom-penalty-warn')
FAIL_PRESETS = {'live-monitor-loopback-fail': 'live_loopback', 'sweep-over-minus12dbfs-fail': 'level_ceiling',
                'unsafe-positive-notch-fail': 'unsafe_filter'}


def run(*args):
    """(exit code, stdout, stderr) of the command line, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def stereo(**dsp):
    return {'dsp': {'layout': 'stereo', **dsp}}


def biamp(**dsp):
    return {'dsp': {'layout': 'biamp', 'tweeter_hpf_hz': 2200.0, **dsp}}


def sealed(**dsp):
    return {'dsp': {'layout': '2.1', 'sub_box': 'sealed', **dsp}}


def ported(**dsp):
    return {'dsp': {'layout': '2.1', 'sub_box': 'ported', 'port_fb_hz': 40.0, **dsp}}


LAYOUT_PROFILES = {'stereo': stereo(), 'sealed': sealed(), 'ported': ported(), 'biamp': biamp()}


def combos(config):
    return {name: item['parameters'] for name, item in config['filters'].items() if item['type'] == 'BiquadCombo'}


class Case(unittest.TestCase):
    def assert_refused(self, work, name, code='invalid_argument'):
        with self.assertRaises(engine.HowlGuardError) as caught:
            work()
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertIn(name, caught.exception.message)

    def assert_cli_refused(self, args, name, code='invalid_argument'):
        status, out, err = run(*args, '--json')
        self.assertEqual((status, err), (2, ''), out)
        payload = json.loads(out)
        self.assertEqual(set(payload), {'error'})           # no YAML and no configuration
        self.assertEqual(payload['error']['code'], code, payload)
        self.assertIn(name, payload['error']['message'])


class MarginTests(Case):
    def test_hand_worked_values(self):
        gain = engine.pag_nag(ROOMLESS)['gain']
        self.assertAlmostEqual(gain['pag_db'], 20 * math.log10(16) - 6, places=5)       # 18.08 dB
        self.assertAlmostEqual(gain['nag_db'], 20 * math.log10(8 / 1.2), places=5)      # 16.48 dB
        self.assertAlmostEqual(gain['margin_db'], 1.604225, places=5)
        self.assertAlmostEqual(gain['actual_fsm_db'], 7.604225, places=5)
        self.assertEqual((gain['fsm_db'], gain['verdict'], gain['judged_on']), (6.0, 'pass', 'free_field'))

    def test_nom_penalty(self):
        one, four = (engine.pag_nag({**ROOMLESS, 'nom': nom})['gain'] for nom in (1, 4))
        self.assertAlmostEqual(four['nom_penalty_db'], -10 * math.log10(4), places=5)
        self.assertAlmostEqual(four['pag_db'] - one['pag_db'], -10 * math.log10(4), places=5)
        self.assertEqual(four['verdict'], 'fail')

    def test_rejection_in_db(self):
        base = engine.pag_nag(ROOMLESS)['gain']['pag_db']
        for pattern in ('cardioid', 'supercardioid', 'hypercardioid'):
            for rejection in (0.0, 3.0, 6.0, 12.0):
                with self.subTest(pattern=pattern, rejection=rejection):
                    gain = engine.pag_nag({**ROOMLESS, 'polar_pattern': pattern, 'rejection_db': rejection})['gain']
                    self.assertAlmostEqual(gain['polar_rejection_db'], rejection, places=4)
                    self.assertAlmostEqual(gain['pag_db'] - base, rejection, places=4)

    def test_verdict_limits(self):
        # The actual margin of ROOMLESS is 7.60 dB; a longer Ds takes 20 log10 of the ratio from it.
        for actual, verdict in ((6.01, 'pass'), (5.99, 'warn'), (3.01, 'warn'), (2.99, 'fail')):
            with self.subTest(actual=actual):
                ds = 0.5 * 10 ** ((7.604225 - actual) / 20)
                self.assertEqual(engine.pag_nag({**ROOMLESS, 'ds_m': ds})['verdict'], verdict)

    def test_same_margin_as_the_advisor(self):
        layouts = [{key: value for key, value in preset.items() if key in (
            'd0_m', 'd1_m', 'd2_m', 'ds_m', 'nom', 'speaker_angle_deg', 'polar_pattern')}
            for preset in advisor.PRESETS.values()]
        layouts += [{**item, 'dc_m': 2.0} for item in layouts]
        for layout in layouts:
            with self.subTest(layout=layout):
                wanted = advisor.audit_feedback_margin(**layout).judged
                pattern = layout['polar_pattern']
                mine = engine.pag_nag({**layout, 'polar_pattern':
                                       'omnidirectional' if pattern == 'omni' else pattern})
                for name, value in (('pag_db', wanted.pag_db), ('nag_db', wanted.nag_db),
                                    ('margin_db', wanted.headroom_db)):
                    self.assertAlmostEqual(mine['gain'][name], value, places=5)
                self.assertEqual(mine['verdict'], wanted.verdict.lower())

    def test_distances_are_all_or_none(self):
        self.assert_refused(lambda: engine.pag_nag({}), 'd0_m', 'missing_field')
        for name in engine.GEOMETRY:
            with self.subTest(name=name):
                part = {key: value for key, value in ROOMLESS.items() if key != name}
                self.assert_refused(lambda: engine.analyze(part), name, 'missing_field')
                flags = [f"--{key.replace('_', '-')}={value}" for key, value in part.items()]
                self.assert_cli_refused(['pag-nag', *flags], name, 'missing_field')

    def test_compare(self):
        report = engine.compare({**ROOMLESS, 'nom': 4}, ROOMLESS)
        self.assertEqual((report['result'], report['verdict'], report['before']['verdict']), ('safer', 'pass', 'fail'))
        self.assertAlmostEqual(report['metrics']['margin_db']['change'], 10 * math.log10(4), places=5)
        self.assertEqual(engine.compare(ROOMLESS, ROOMLESS)['result'], 'same')
        roomless = engine.compare({'live_monitor': False}, {'live_monitor': False})
        self.assertIsNone(roomless['metrics']['pag_db']['change'])


class GuardTests(Case):
    def test_loopback(self):
        for mic in ('umik1', 'ecm8000'):
            report = engine.analyze({'mic_model': mic, 'live_monitor': True, 'sweep_dbfs': -18.0})
            self.assertEqual((report['verdict'], report['checks']['loopback']['status']), ('fail', 'fail'))
        for flags, status in (({'live_monitor': True, 'monitor_muted': True}, 'pass'),
                              ({'live_monitor': True, 'monitor_muted': False}, 'fail'),
                              ({'live_monitor': False}, 'pass'), ({}, 'warn')):
            with self.subTest(flags=flags):
                report = engine.notches({**flags, 'sweep_dbfs': -18.0})
                self.assertEqual((report['checks']['loopback']['status'], report['verdict']), (status, status))

    def test_unmuted_without_live_monitor_is_a_live_loopback(self):
        for level in (None, ('sweep_dbfs', -18.0), ('identify_dbfs', -24.0)):
            with self.subTest(level=level):
                profile = {'monitor_muted': False, **dict([level] if level else [])}
                flags = ['--no-monitor-muted', *([f"--{level[0].replace('_', '-')}={level[1]}"] if level else [])]
                for work in (engine.analyze, engine.notches):
                    report = work(profile)
                    self.assertEqual((report['verdict'], report['checks']['loopback']['status']), ('fail', 'fail'))
                    status, out, err = run(work.__name__, *flags, '--json')
                    self.assertEqual((status, err, json.loads(out)['verdict']), (2, '', 'fail'))
                self.assertEqual(engine.compare(ROOMLESS, profile)['verdict'], 'fail')
                self.assert_refused(lambda: engine.dsp_config(profile), 'loopback', 'live_loopback')
                self.assert_cli_refused(['dsp-config', *flags], 'loopback', 'live_loopback')
                self.assertEqual(run('dsp-config', *flags)[:2], (2, ''))

    def test_not_live_monitored_stays_allowed(self):
        profile = {'live_monitor': False, 'monitor_muted': False, 'sweep_dbfs': -18.0}
        flags = ['--no-live-monitor', '--no-monitor-muted', '--sweep-dbfs=-18']
        self.assertEqual(engine.analyze(profile)['checks']['loopback']['status'], 'pass')
        self.assertIn('yaml', engine.dsp_config(profile))
        self.assertEqual((run('analyze', *flags)[0], run('dsp-config', *flags)[0]), (0, 0))

    def test_nothing_to_judge_is_refused(self):
        for profile, flags in (({'nom': 4}, ['--nom=4']), ({'monitor_muted': True}, ['--monitor-muted']),
                               ({'mic_model': 'umik1'}, ['--mic-model=umik1'])):
            for work in (engine.analyze, engine.notches):
                with self.subTest(work=work.__name__, profile=profile):
                    self.assert_refused(lambda: work(profile), 'live_monitor', 'nothing_to_judge')
                    self.assert_cli_refused([work.__name__, *flags], 'live_monitor', 'nothing_to_judge')
                    self.assertEqual(run(work.__name__, *flags)[:2], (2, ''))
        for before, after, side in (({}, ROOMLESS, 'before'), (ROOMLESS, {}, 'after')):
            with self.subTest(side=side):
                self.assert_refused(lambda: engine.compare(before, after), f'{side}: ', 'nothing_to_judge')
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / 'both.json'
                    path.write_text(json.dumps({'before': before, 'after': after}), encoding='utf-8')
                    self.assert_cli_refused(['compare', '--input', str(path)], f'{side}: ', 'nothing_to_judge')

    def test_analyze_needs_more_than_candidates(self):
        self.assert_refused(lambda: engine.analyze({'measured_peaks': [{'freq_hz': 630.0}]}), 'd0_m',
                            'nothing_to_judge')
        self.assert_cli_refused(['analyze', '--measured-peak=630'], 'd0_m', 'nothing_to_judge')
        # notches has a result to give for a peak or a room, and analyze judges a requested cut.
        self.assertEqual(engine.notches({'measured_peaks': [{'freq_hz': 630.0}]})['verdict'], 'pass')
        self.assertEqual(run('notches', '--front-wall-m=0.6')[0], 0)
        self.assertEqual(engine.analyze({'notches': [{'freq_hz': 2500.0}]})['verdict'], 'pass')
        self.assertEqual(run('analyze', '--notch=2500')[0], 0)
        # notches does not judge distances, so they are not enough for it, and its message does not ask for them.
        self.assert_refused(lambda: engine.notches(ROOMLESS), 'measured_peaks', 'nothing_to_judge')
        status, out, err = run('notches', *[f"--{key.replace('_', '-')}={value}" for key, value in ROOMLESS.items()])
        self.assertEqual((status, out), (2, ''))
        self.assertNotIn('d0_m', err)

    def test_level_ceilings(self):
        for name, ceiling in (('sweep_dbfs', -12.0), ('identify_dbfs', -20.0)):
            for level, ok in ((ceiling - 0.01, True), (ceiling, True), (ceiling + 0.01, False)):
                with self.subTest(name=name, level=level):
                    profile = {'live_monitor': False, name: level}
                    flags = ['--no-live-monitor', f"--{name.replace('_', '-')}={level}"]
                    self.assertEqual(engine.analyze(profile)['verdict'], 'pass' if ok else 'fail')
                    self.assertEqual(run('analyze', *flags)[0], 0 if ok else 2)
                    if ok:
                        self.assertIn('yaml', engine.dsp_config(profile))
                        self.assertEqual(run('dsp-config', *flags)[0], 0)
                    else:
                        self.assert_refused(lambda: engine.dsp_config(profile), name, 'level_ceiling')
                        self.assert_cli_refused(['dsp-config', *flags], name, 'level_ceiling')

    def test_live_loopback_emits_no_yaml(self):
        flags = ['dsp-config', '--live-monitor', '--no-monitor-muted']
        self.assert_refused(lambda: engine.dsp_config({'live_monitor': True}), 'loopback', 'live_loopback')
        self.assert_cli_refused(flags, 'loopback', 'live_loopback')
        status, out, err = run(*flags)
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: loopback: '), err)

    def test_positive_notch_is_refused_not_clamped(self):
        for gain, ok in ((-0.01, True), (0.0, True), (0.01, False), (6.0, False)):
            with self.subTest(gain=gain):
                profile = {'notches': [{'freq_hz': 2500.0, 'gain_db': gain}]}
                report = engine.notches(profile)
                self.assertEqual(report['verdict'], 'pass' if ok else 'fail')
                self.assertEqual([item['gain_db'] for item in report['recommended_notches']], [gain] if ok else [])
                flags = [f'--notch=2500:12:{gain}']
                if ok:
                    self.assertEqual(run('dsp-config', *flags)[0], 0)
                else:
                    self.assert_refused(lambda: engine.dsp_config(profile), 'notches[0]', 'unsafe_filter')
                    self.assert_cli_refused(['dsp-config', *flags], 'notches[0]', 'unsafe_filter')

    def test_notch_q_and_depth(self):
        for name, value, ok in (('q', 7.99, False), ('q', 8.0, True), ('q', 16.0, True), ('q', 16.01, False),
                                ('gain_db', -12.0, True), ('gain_db', -12.01, False),
                                ('freq_hz', 99.9, False), ('freq_hz', 100.0, True), ('freq_hz', 12000.0, True),
                                ('freq_hz', 12000.1, False)):
            with self.subTest(name=name, value=value):
                notch = {'freq_hz': 2500.0, 'q': 12.0, 'gain_db': -6.0, name: value}
                flags = ['notches', f"--notch={notch['freq_hz']}:{notch['q']}:{notch['gain_db']}"]
                if ok:
                    self.assertEqual(engine.notches({'notches': [notch]})['recommended_notches'][0][name], value)
                    self.assertEqual(run(*flags)[0], 0)
                else:
                    self.assert_refused(lambda: engine.notches({'notches': [notch]}), name)
                    self.assert_cli_refused(flags, name)

    def test_measured_and_predicted_are_labelled(self):
        room = {'room_l_m': 6.5, 'room_w_m': 5.5, 'room_h_m': 2.7, 'front_wall_m': 0.6, 'side_wall_m': 0.9}
        report = engine.notches({**room, 'measured_peaks': [{'freq_hz': 630.0, 'level_db': 2.0},
                                                            {'freq_hz': 2500.0, 'level_db': 9.0}]})
        rows = report['candidates']
        self.assertEqual([(row['freq_hz'], row['source']) for row in rows[:2]],
                         [(2500.0, 'measured'), (630.0, 'measured')])
        self.assertEqual({row['source'] for row in rows[2:]}, {'predicted'})
        self.assertTrue(any('not a measurement' in step for step in report['physical_steps']))
        for item in report['recommended_notches']:
            self.assertLessEqual(item['gain_db'], 0)
            self.assertTrue(8 <= item['q'] <= 16)
        # A prediction never reaches a configuration; measured peaks do.
        emitted = engine.dsp_config({**room, 'measured_peaks': [{'freq_hz': 630.0}]})
        self.assertEqual([(item['freq_hz'], item['source']) for item in emitted['notches']], [(630.0, 'measured')])
        self.assertEqual(engine.dsp_config(room)['notches'], [])

    def test_notches_do_not_change_the_margin(self):
        plain = engine.analyze(ROOMLESS)['gain']
        self.assertEqual(engine.analyze({**ROOMLESS, 'notches': [{'freq_hz': 2500.0}]})['gain'], plain)


class ConfigTests(Case):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        binary = shutil.which('camilladsp') or os.environ.get('GARAGE_AUDIO_TEST_CAMILLADSP')
        if not binary and ARCHIVE.is_file() and sys.platform == 'linux' and os.uname().machine == 'x86_64':
            with tarfile.open(ARCHIVE) as archive:
                binary = Path(cls.folder.name) / 'camilladsp'
                binary.write_bytes(archive.extractfile('camilladsp').read())
                binary.chmod(0o755)
        cls.binary = binary

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def assert_safe(self, report):
        config = report['config']
        lint = lint_dsp_config(config, **report['lint']['options'])
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        for name, item in config['filters'].items():
            self.assertLessEqual(item['parameters'].get('gain', 0), 0, name)
        for mixer in config.get('mixers', {}).values():
            for output in mixer['mapping']:
                self.assertTrue(all(source['gain'] <= 0 for source in output['sources']))
        limiter = config['filters']['output_limiter']['parameters']['clip_limit']
        self.assertTrue(-12 <= limiter <= -0.1)
        last = [step['names'][-1] for step in config['pipeline'] if step['type'] == 'Filter'][-1]
        self.assertEqual(last, 'output_limiter')
        self.assertEqual(config['devices']['capture']['device'], 'hw:PROGRAM_PLACEHOLDER')
        self.assertNotRegex(json.dumps(config).lower(), 'umik|ecm8000|microphone')

    def test_every_layout_is_linted_and_safe(self):
        cuts = {'notches': [{'freq_hz': 2500.0}], 'measured_peaks': [{'freq_hz': 630.0}]}
        for name, profile in LAYOUT_PROFILES.items():
            with self.subTest(name=name):
                profile = {**cuts, 'dsp': {**profile['dsp'], 'peq': [
                    {'type': 'Highshelf', 'freq_hz': 6000.0, 'gain_db': -3.0},
                    {'freq_hz': 300.0, 'gain_db': -2.0}]}}
                report = engine.dsp_config(profile)
                self.assert_safe(report)
                self.assertEqual((report['verdict'], report['lint']['warnings']), ('pass', 0))
                self.assertEqual({item['freq_hz'] for item in report['notches']}, {630.0, 2500.0})

    def test_ported_and_sealed(self):
        for profile, corner in ((sealed(), 20.0), (ported(), 28.0),
                                (ported(port_fb_hz=20.0), 18.0)):
            report = engine.dsp_config(profile)
            self.assertAlmostEqual(combos(report['config'])['sub_subsonic']['freq'], corner)
        self.assertEqual(engine.dsp_config(ported())['lint']['options']['port_tuning_hz'], 40.0)
        self.assertNotIn('port_tuning_hz', engine.dsp_config(sealed())['lint']['options'])

    def check_bound(self, make, flags, name, inside, outside, code='invalid_argument'):
        for value in inside:
            with self.subTest(name=name, value=value):
                self.assert_safe(engine.dsp_config(make(value)))
                status, out, err = run('dsp-config', *flags(value))
                self.assertEqual((status, err), (0, ''), out)
                self.assertIn('pipeline:', out)
        for value in outside:
            with self.subTest(name=name, value=value):
                self.assert_refused(lambda: engine.dsp_config(make(value)), name, code)
                self.assert_cli_refused(['dsp-config', *flags(value)], name, code)
                self.assertEqual(run('dsp-config', *flags(value))[1], '')

    def test_limiter_bounds(self):
        self.check_bound(lambda v: stereo(limiter_dbfs=v), lambda v: [f'--limiter-dbfs={v}'], 'dsp.limiter_dbfs',
                         (-12.0, -11.99, -0.11, -0.1), (-12.01, -0.09, 0.0, 3.0))

    def test_eq_gain_bounds(self):
        for kind, q in (('Peaking', 2.0), ('Lowshelf', 0.7), ('Highshelf', 0.7)):
            self.check_bound(lambda v: stereo(peq=[{'type': kind, 'freq_hz': 500.0, 'q': q, 'gain_db': v}]),
                             lambda v: [f'--peq={kind}:500:{q}:{v}'], 'dsp.peq[0]', (-0.01, 0.0), (0.01,),
                             'unsafe_filter')

    def test_shelf_q_bounds(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.check_bound(lambda v: stereo(peq=[{'type': kind, 'freq_hz': 500.0, 'q': v, 'gain_db': -3.0}]),
                             lambda v: [f'--peq={kind}:500:{v}:-3'], 'dsp.peq[0].q', (0.707, 0.7071),
                             (0.7072, 1.0))

    def test_tweeter_highpass_bounds(self):
        self.check_bound(lambda v: biamp(tweeter_hpf_hz=v), lambda v: ['--layout=biamp', f'--tweeter-hpf-hz={v}'],
                         'dsp.tweeter_hpf_hz', (800.0, 800.01), (799.99, 80.0))
        self.assert_refused(lambda: engine.dsp_config({'dsp': {'layout': 'biamp'}}), 'dsp.tweeter_hpf_hz',
                            'missing_field')
        self.assert_cli_refused(['dsp-config', '--layout=biamp'], 'dsp.tweeter_hpf_hz', 'missing_field')

    def test_sub_delay_bounds(self):
        flags = ['--layout=2.1', '--sub-box=sealed']
        self.check_bound(lambda v: sealed(sub_delay_ms=v), lambda v: [*flags, f'--sub-delay-ms={v}'],
                         'dsp.sub_delay_ms', (0.0, 0.01, 19.99, 20.0), (-0.01, 20.01))

    def test_ported_subsonic_bounds(self):
        for tuning, floor in ((40.0, 28.0), (20.0, 18.0)):
            self.check_bound(
                lambda v: ported(port_fb_hz=tuning, subsonic_hz=v),
                lambda v: ['--layout=2.1', '--sub-box=ported', f'--port-fb-hz={tuning}', f'--subsonic-hz={v}'],
                'dsp.subsonic_hz', (floor, floor + 0.01), (floor - 0.01,))
        self.assert_refused(lambda: engine.dsp_config({'dsp': {'layout': '2.1', 'sub_box': 'ported'}}),
                            'dsp.port_fb_hz', 'missing_field')
        self.assert_refused(lambda: engine.dsp_config({'dsp': {'layout': '2.1'}}), 'dsp.sub_box', 'missing_field')

    def test_play_cap_bounds(self):
        self.check_bound(lambda v: {'play_cap_min': v}, lambda v: [f'--play-cap-min={v}'], 'play_cap_min',
                         (239.99, 240.0), (240.01,))

    def test_assert_cut_only(self):
        limiter = {'type': 'Limiter', 'parameters': {'clip_limit': -6.0}}
        self.assertEqual(engine.assert_cut_only({'a': limiter}), {'a': limiter})
        for bad in ({'type': 'Biquad', 'parameters': {'type': 'Peaking', 'gain': 0.1}},
                    {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'gain': math.nan}},
                    {'type': 'Biquad', 'parameters': {'type': 'Lowshelf', 'gain': -1.0, 'q': 0.8}},
                    {'type': 'Limiter', 'parameters': {'clip_limit': 0.0}}):
            self.assert_refused(lambda: engine.assert_cut_only({'a': bad}), 'filters[a]', 'unsafe_filter')

    def test_weak_margin_still_gets_the_protective_config(self):
        report = engine.dsp_config({**ROOMLESS, 'nom': 4})
        self.assertEqual((report['verdict'], report['scenario_verdict']), ('pass', 'fail'))
        self.assert_safe(report)

    def test_weak_scenario_is_a_yaml_comment(self):
        cases = (({**ROOMLESS, 'nom': 4}, 'fail', 'gain_margin'), ({**ROOMLESS, 'ds_m': 0.7}, 'warn', 'gain_margin'),
                 ({'sweep_dbfs': -18.0}, 'warn', 'loopback'))
        for profile, verdict, check in cases:
            with self.subTest(verdict=verdict, check=check):
                flags = [f"--{key.replace('_', '-')}={value}" for key, value in profile.items()]
                report = engine.dsp_config(profile)
                self.assertEqual(report['scenario_verdict'], verdict)
                status, out, err = run('dsp-config', *flags)
                self.assertEqual((status, err, out), (0, '', report['yaml']))
                comments, body = out.split('---\n')
                self.assertIn(f'# Scenario verdict: {verdict} ({check}).', comments)
                self.assertTrue(all(line.startswith('#') for line in comments.splitlines()), comments)
                self.assertNotIn('Scenario', body)
        for profile, verdict in ((ROOMLESS, 'pass'), ({}, 'skipped')):
            with self.subTest(verdict=verdict):
                report = engine.dsp_config(profile)
                self.assertEqual(report['scenario_verdict'], verdict)
                self.assertNotIn('Scenario', report['yaml'])
        self.assertNotIn('Scenario', run('dsp-config', '--layout=stereo')[1])

    def test_camilladsp_accepts_every_configuration(self):
        if not self.binary:
            self.skipTest('camilladsp is not available, so --check is not run')
        for name, profile in LAYOUT_PROFILES.items():
            with self.subTest(name=name):
                path = Path(self.folder.name) / f'{name}.yml'
                path.write_text(engine.dsp_config({**profile, 'notches': [{'freq_hz': 2500.0}]})['yaml'],
                                encoding='utf-8')
                done = subprocess.run([str(self.binary), '--check', str(path)], capture_output=True, timeout=60)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class InputTests(Case):
    def test_bad_numbers(self):
        for name in (*engine.GEOMETRY, 'sweep_dbfs', 'identify_dbfs', 'fsm_db', 'dc_m', 'play_cap_min'):
            for bad in (math.nan, math.inf, -math.inf, True, '1', 1e9):
                with self.subTest(name=name, bad=bad):
                    self.assert_refused(lambda: engine.analyze({**ROOMLESS, name: bad}), name)
            for bad in ('nan', 'inf', '-inf', '1e9'):
                with self.subTest(name=name, bad=bad):
                    self.assert_cli_refused(['analyze', f"--{name.replace('_', '-')}={bad}"], name)

    def test_bad_nested_values(self):
        for bad in (math.nan, math.inf, False):
            for profile, name in (({'notches': [{'freq_hz': bad}]}, 'notches[0].freq_hz'),
                                  ({'measured_peaks': [{'freq_hz': bad}]}, 'measured_peaks[0].freq_hz'),
                                  (stereo(limiter_dbfs=bad), 'dsp.limiter_dbfs'),
                                  (sealed(sub_delay_ms=bad), 'dsp.sub_delay_ms'),
                                  (biamp(tweeter_hpf_hz=bad), 'dsp.tweeter_hpf_hz'),
                                  ({'nom': bad}, 'nom')):
                with self.subTest(name=name, bad=bad):
                    self.assert_refused(lambda: engine.analyze(profile), name)

    def test_unknown_conflicting_and_close_values(self):
        for profile, name, code in (
                ({'gain': 1}, 'gain', 'unknown_field'), ([], 'profile', 'invalid_argument'),
                ({'live_monitor': 1}, 'live_monitor', 'invalid_argument'),
                ({'speaker_angle_deg': 90.0, 'rejection_db': 6.0}, 'rejection_db', 'conflict'),
                ({'rejection_db': 6.0}, 'rejection_db', 'invalid_argument'),
                ({'room_l_m': 5.0}, 'room_w_m', 'missing_field'), ({'floor_m': 1.0}, 'front_wall_m', 'missing_field'),
                (stereo(sub_delay_ms=1.0), 'dsp.sub_delay_ms', 'conflict'),
                (sealed(port_fb_hz=40.0), 'dsp.port_fb_hz', 'conflict'),
                ({'notches': [{'freq_hz': 1000.0}, {'freq_hz': 1040.0}]}, 'notches', 'unsafe_filter')):
            with self.subTest(profile=profile):
                self.assert_refused(lambda: engine.analyze(profile), name, code)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'setup.json'
            path.write_text(json.dumps(ROOMLESS), encoding='utf-8')
            status, out, _ = run('analyze', '--input', str(path), '--nom', '4', '--json')
            self.assertEqual((status, json.loads(out)['verdict']), (2, 'fail'))
            path.write_text(json.dumps({'before': ROOMLESS, 'after': ROOMLESS}), encoding='utf-8')
            self.assertEqual(run('compare', '--input', str(path))[0], 0)
            for text in ('{"d0_m": NaN}', '{"nom": 1, "nom": 2}', '[1]', '{'):
                path.write_text(text, encoding='utf-8')
                status, out, _ = run('analyze', '--input', str(path), '--json')
                self.assertEqual((status, set(json.loads(out))), (2, {'error'}), text)


class CommandTests(Case):
    def test_eight_presets(self):
        self.assertEqual(list(engine.PRESETS), [*SAFE_PRESETS, *WARN_PRESETS, *FAIL_PRESETS])
        verdicts = {**dict.fromkeys(SAFE_PRESETS, ('pass', 0)), **dict.fromkeys(WARN_PRESETS, ('warn', 1)),
                    **dict.fromkeys(FAIL_PRESETS, ('fail', 2))}
        for name, (verdict, status) in verdicts.items():
            with self.subTest(name=name):
                code, out, err = run('analyze', '--preset', name, '--json')
                self.assertEqual((code, err, json.loads(out)['verdict']), (status, '', verdict))
                if name in FAIL_PRESETS:
                    self.assert_cli_refused(['dsp-config', '--preset', name], '', FAIL_PRESETS[name])
                else:
                    self.assertEqual(run('dsp-config', '--preset', name)[0], 0)
        # The second warn is really the NOM penalty: with one open microphone the same layout passes.
        self.assertEqual(engine.analyze({**engine.get_preset(WARN_PRESETS[1]), 'nom': 1})['verdict'], 'pass')
        listed = json.loads(run('presets', '--json')[1])['presets']
        self.assertEqual({row['name']: row['verdict'] for row in listed},
                         {name: item[0] for name, item in verdicts.items()})
        one = json.loads(run('presets', '--preset', SAFE_PRESETS[0], '--json')[1])['presets']
        self.assertEqual(one[0]['profile'], engine.PRESETS[SAFE_PRESETS[0]])

    def test_json_shape(self):
        head = {'schema_version', 'engine', 'action', 'read_only', 'label'}
        for args, keys in (
                (('analyze', '--preset', WARN_PRESETS[0]), {'verdict', 'checks', 'gain', 'candidates',
                                                            'recommended_notches', 'physical_steps', 'note'}),
                (('pag-nag', '--preset', WARN_PRESETS[0]), {'verdict', 'gain', 'note'}),
                (('notches', '--preset', SAFE_PRESETS[0]), {'verdict', 'checks', 'candidates', 'recommended_notches',
                                                            'physical_steps', 'note'}),
                (('compare', '--preset', WARN_PRESETS[0], '--preset', SAFE_PRESETS[1]),
                 {'verdict', 'before', 'after', 'result', 'metrics', 'note'}),
                (('dsp-config', '--preset', SAFE_PRESETS[1]), {'verdict', 'scenario_verdict', 'layout', 'play_cap_min',
                                                               'notches', 'lint', 'config', 'yaml', 'note'}),
                (('presets',), {'presets'}), (('thresholds',), {'margin_db', 'safety', 'notch', 'input'})):
            with self.subTest(args=args):
                report = json.loads(run(*args, '--json')[1])
                self.assertEqual(set(report), head | keys)
                self.assertEqual((report['engine'], report['action'], report['read_only']),
                                 ('acoustic_feedback_howl_guard', args[0], True))
                code, out, err = run(*args)
                self.assertEqual(err, '')
                self.assertTrue(out)

    def test_usage_errors_are_one_line(self):
        for args in ((), ('dance',), ('analyze',), ('analyze', '--preset', 'nope'),
                     ('compare', '--preset', SAFE_PRESETS[0]), ('analyze', '--notch', 'loud')):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)


class ProcessTests(Case):
    """The command as its own process, with its real stdout."""

    def test_closed_pipe_keeps_the_exit_code(self):
        for args, status in ((('analyze', '--preset', SAFE_PRESETS[0]), 0),
                             (('analyze', '--preset', WARN_PRESETS[0], '--json'), 1),
                             (('analyze', '--preset', 'live-monitor-loopback-fail'), 2),
                             (('dsp-config', '--preset', SAFE_PRESETS[0]), 0), (('presets',), 0),
                             (('thresholds',), 0), (('--help',), 0), (('analyze', '--preset', 'nope', '--json'), 2)):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)            # nobody reads, from the start
                try:
                    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, stdout=writer,
                                          stderr=subprocess.PIPE, timeout=60)
                finally:
                    os.close(writer)
                self.assertEqual((done.returncode, done.stderr), (status, b''))


class GuideTests(Case):
    """Every output in the guide is what its command prints."""

    def test_outputs_are_verbatim(self):
        text = GUIDE.read_text(encoding='utf-8')
        examples = re.findall(rf'^```sh\npython3 -m {re.escape(MODULE)} ([^\n]*)\n```\n\n'
                              r'Exit code (\d)\.\n\n```(?:text|yaml|json)\n(.*?)^```$', text, re.M | re.S)
        self.assertGreaterEqual(len(examples), 5)
        self.assertEqual(len(examples), len(re.findall(r'^```sh$', text, re.M)))
        for command, status, output in examples:
            with self.subTest(command=command):
                done = subprocess.run([sys.executable, '-m', MODULE, *shlex.split(command)], cwd=ROOT,
                                      capture_output=True, timeout=60)
                self.assertEqual((done.returncode, done.stderr), (int(status), b''))
                self.assertEqual(done.stdout.decode(), output)

    def test_every_command_preset_and_error_code_is_there(self):
        text = GUIDE.read_text(encoding='utf-8')
        for action in ('analyze', 'pag-nag', 'notches', 'compare', 'dsp-config', 'presets', 'thresholds'):
            self.assertIn(f'| `{action}` |', text)
            for option in re.findall(r'--[a-z][a-z0-9-]+', run(action, '--help')[1]):
                with self.subTest(action=action, option=option):
                    self.assertIn(option, text)
        for name in engine.PRESETS:
            self.assertIn(f'`{name}`', text)
        for code in ('invalid_argument', 'unknown_field', 'missing_field', 'conflict', 'unsafe_filter',
                     'live_loopback', 'level_ceiling', 'nothing_to_judge', 'lint_failed', 'invalid_input',
                     'output_failed'):
            self.assertIn(f'`{code}`', text)


if __name__ == '__main__':
    unittest.main()
