"""Tests of check_av_chain.py. No network, no audio, no file writes, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/latency-codec/test_av_chain.py -v
"""
import ast
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'check_av_chain.py'

spec = importlib.util.spec_from_file_location('check_av_chain', SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)    # also puts the root of the repository on sys.path

from garage_audio import latency_codec_advisor as advisor  # noqa: E402

TV, PROJECTOR, LIVE, PARTY = ('garage-tv-wired', 'projector-bluetooth-sbc', 'live-instrument-monitor',
                              'airplay-music-party')
EXPECTED = {TV: ('PASS', 0), PROJECTOR: ('FAIL', 1), LIVE: ('PASS', 0), PARTY: ('WARN', 0)}
SECTION_STATUS = {TV: ('PASS', 'PASS', 'PASS'), PROJECTOR: ('FAIL', 'WARN', 'FAIL'),
                  LIVE: ('PASS', 'PASS', 'SKIPPED'), PARTY: ('PASS', 'WARN', 'SKIPPED')}

# The specs are written out here, so that a change of a preset is noticed.
LATENCY = {
    TV: {'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 256, 'alsa_periods': 3,
         'dsp_chunksize': 256, 'fir_taps': 513, 'dac_group_delay_ms': 1, 'listener_distance_m': 3,
         'use_case': 'tv_video'},
    PROJECTOR: {'transport': 'bt_sbc', 'sample_rate_hz': 48000, 'alsa_period_frames': 512, 'alsa_periods': 3,
                'dsp_chunksize': 512, 'fir_taps': 0, 'dac_group_delay_ms': 1, 'listener_distance_m': 4,
                'use_case': 'tv_video'},
    LIVE: {'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 64, 'alsa_periods': 2,
           'dsp_chunksize': 64, 'fir_taps': 0, 'dac_group_delay_ms': 0.5, 'listener_distance_m': 0.8,
           'use_case': 'live_monitor'},
    PARTY: {'transport': 'airplay2', 'sample_rate_hz': 48000, 'alsa_period_frames': 1024, 'alsa_periods': 4,
            'dsp_chunksize': 1024, 'fir_taps': 4097, 'dac_group_delay_ms': 1, 'listener_distance_m': 5,
            'use_case': 'music'}}
CODEC = {
    TV: {'codec': 'pcm_48k_24', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'moderate'},
    PROJECTOR: {'codec': 'bt_sbc', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'moderate'},
    LIVE: {'codec': 'pcm_48k_24', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'clean'},
    PARTY: {'codec': 'alac_airplay', 'pipeline_sample_rate_hz': 48000, 'rf_environment': 'moderate'}}
PICTURE_MS = {TV: 85, PROJECTOR: 60}

# 1 ms of ALSA buffer and 1 ms of CamillaDSP; --extra-buffer-ms N makes a total of exactly N + 2 ms.
TWO_MS = ('--sample-rate', 48000, '--alsa-period-frames', 48, '--alsa-periods', 1, '--chunksize', 24, '--fir-taps', 0,
          '--dac-group-delay-ms', 0, '--listener-distance-m', 0)
NUMBERS = ('--dac-group-delay-ms', '--listener-distance-m', '--extra-buffer-ms', '--display-video-latency-ms',
           '--tolerance-ms')
COUNTS = ('--sample-rate', '--alsa-period-frames', '--alsa-periods', '--chunksize', '--fir-taps')


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = checker.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    """The script in a process of its own, without -B, so that it has to keep bytecode away itself."""
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None):
        """The JSON report, after the checks that hold for every report."""
        code, out, err = call('--preset', preset, '--json', *arguments)
        self.assertEqual(err, '')
        report = json.loads(out, parse_constant=no_constants)
        self.assertEqual(code, 1 if report['overall_status'] == 'FAIL' else 0)
        self.assertEqual(report['exit_code'], code)
        self.assertIs(report['audit_agrees'], True)
        if status:
            self.assertEqual(report['overall_status'], status)
        return report

    def section(self, name, preset, *arguments, status=None):
        """The advisor's report of one section, with the status of that section checked."""
        section = self.report(preset, *arguments)['sections'][name]
        if status:
            self.assertEqual(section['status'], status)
        return section['report']

    def table(self, preset, *arguments, code=0):
        actual, out, err = call('--preset', preset, *arguments)
        self.assertEqual((actual, err), (code, ''))
        return out

    def refused(self, *arguments, naming=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)
        self.assertNotIn('spec.', err)
        self.assertNotIn('Traceback', err)


class Presets(Case):
    def check(self, preset):
        report = self.report(preset, status=EXPECTED[preset][0])
        self.assertEqual(report['exit_code'], EXPECTED[preset][1])
        self.assertEqual(tuple(section['status'] for section in report['sections'].values()), SECTION_STATUS[preset])
        return report

    def test_garage_tv_wired_passes_and_needs_a_delay(self):
        result = self.check(TV)['sections']['lip_sync']['report']
        self.assertEqual((result['direction'], result['bt1359_status']), ('audio_early', 'undetectable'))
        self.assertAlmostEqual(result['recommended_dsp_delay_ms'], 43.25, places=1)

    def test_projector_bluetooth_fails(self):
        result = self.check(PROJECTOR)['sections']['lip_sync']['report']
        self.assertEqual((result['direction'], result['recommended_dsp_delay_ms'], result['bt1359_status']),
                         ('audio_late', 0, 'unacceptable'))

    def test_live_monitor_passes_below_10_ms(self):
        self.assertLess(self.check(LIVE)['sections']['latency']['report']['total_ms'], 10)

    def test_airplay_party_warns_for_the_resampling_only(self):
        report = self.check(PARTY)
        self.assertIs(report['sections']['codec']['report']['resampling_required'], True)
        self.report(PARTY, '--sample-rate', 44100, status='PASS')

    def test_all_presets_are_covered_and_documented(self):
        self.assertEqual(set(checker.PRESETS), set(EXPECTED))
        for preset, (status, _) in EXPECTED.items():
            self.assertIn(f'* {preset}: {status}.', checker.__doc__)

    def test_every_preset_fixes_every_latency_and_codec_field(self):
        for preset, (_, specs) in checker.PRESETS.items():
            with self.subTest(preset):
                self.assertEqual(set(specs['latency']), {'transport', 'use_case', *advisor.LATENCY_LIMITS})
                self.assertEqual(set(specs['codec']), {'codec', 'pipeline_sample_rate_hz', 'rf_environment'})

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for line, (preset, (status, _)) in zip(out.splitlines(), EXPECTED.items(), strict=True):
            self.assertEqual(line.split()[:2], [preset, status])

    def test_list_presets_json(self):
        code, out, _ = call('--list-presets', '--json')
        listed = {item['preset']: item['overall_status'] for item in json.loads(out)['presets']}
        self.assertEqual((code, listed), (0, {preset: status for preset, (status, _) in EXPECTED.items()}))

    def test_repeatable_and_presets_unchanged(self):
        before = call('--preset', LIVE, '--json')
        call('--preset', LIVE, '--display-video-latency-ms', 50, '--chunksize', 1024, '--codec', 'bt_sbc')
        self.assertEqual(call('--preset', LIVE, '--json'), before)


class AgainstAdvisor(Case):
    def test_latency_is_that_of_the_advisor(self):
        for preset, payload in LATENCY.items():
            with self.subTest(preset):
                self.assertEqual(self.section('latency', preset), advisor.budget_chain_latency(payload))

    def test_codec_is_that_of_the_advisor(self):
        for preset, payload in CODEC.items():
            with self.subTest(preset):
                self.assertEqual(self.section('codec', preset), advisor.evaluate_codec_quality(payload))

    def test_lip_sync_is_that_of_the_advisor_with_the_total(self):
        for preset, picture in PICTURE_MS.items():
            with self.subTest(preset):
                total = advisor.budget_chain_latency(LATENCY[preset])['total_ms']
                self.assertEqual(self.section('lip_sync', preset), advisor.plan_av_lip_sync_delay(
                    {'tv_video_delay_ms': picture, 'audio_chain_ms': total}))

    def test_audit_is_that_of_the_advisor(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                plan = {'latency': LATENCY[preset], 'codec': CODEC[preset]}
                if preset in PICTURE_MS:
                    total = advisor.budget_chain_latency(LATENCY[preset])['total_ms']
                    plan['lip_sync'] = {'tv_video_delay_ms': PICTURE_MS[preset], 'audio_chain_ms': total}
                audit, report = advisor.audit_latency_codec_plan(plan), self.report(preset)
                self.assertEqual({name: section['report'] for name, section in report['sections'].items()},
                                 audit['sections'])
                self.assertEqual(report['audit_status'], audit['status'].upper())
                self.assertEqual(report['recommendations'], audit['recommendations'])

    def test_advisor_functions_are_called(self):
        names = ('budget_chain_latency', 'evaluate_codec_quality', 'plan_av_lip_sync_delay',
                 'audit_latency_codec_plan')
        with contextlib.ExitStack() as stack:
            spies = {name: stack.enter_context(mock.patch.object(advisor, name, wraps=getattr(advisor, name)))
                     for name in names}
            self.report(TV)
        for name, spy in spies.items():
            with self.subTest(name):
                spy.assert_called_once()
        plan = spies['audit_latency_codec_plan'].call_args.args[0]
        self.assertEqual(set(plan), {'latency', 'codec', 'lip_sync'})
        self.assertEqual(plan['lip_sync']['audio_chain_ms'], advisor.budget_chain_latency(LATENCY[TV])['total_ms'])

    def test_lip_sync_is_not_called_without_a_picture(self):
        with (mock.patch.object(advisor, 'plan_av_lip_sync_delay') as lip_sync,
              mock.patch.object(advisor, 'audit_latency_codec_plan', wraps=advisor.audit_latency_codec_plan) as audit):
            self.report(PARTY)
        lip_sync.assert_not_called()
        self.assertEqual(set(audit.call_args.args[0]), {'latency', 'codec'})

    def test_choices_are_those_of_the_advisor(self):
        for name, choices in (('transport', advisor.TRANSPORTS), ('codec', tuple(advisor.CODECS)),
                              ('use_case', advisor.USE_CASES), ('rf_environment', advisor.RF_ENVIRONMENTS)):
            self.assertEqual(checker.OPTIONS[name][1]['choices'], choices)

    def test_stages_add_up_and_all_have_a_title(self):
        for preset in EXPECTED:
            result = self.section('latency', preset)
            self.assertAlmostEqual(sum(result['stages'].values()), result['total_ms'], places=4)
            self.assertEqual(set(result['stages']), set(checker.STAGE_TITLES))


class FailClosed(Case):
    def test_disagreeing_audit_fails(self):
        genuine = advisor.budget_chain_latency
        with mock.patch.object(advisor, 'budget_chain_latency', lambda given: {**genuine(given), 'total_ms': 1.0}):
            code, out, _ = call('--preset', TV)
        self.assertEqual(code, 1)
        self.assertIn('[FAIL] audit:', out)
        self.assertIn('\nOverall: FAIL\n', out)

    def test_worst(self):
        for statuses, expected in ((['PASS', 'WARN', 'FAIL'], 'FAIL'), (['PASS', 'WARN'], 'WARN'), (['PASS'], 'PASS'),
                                   (['PASS', 'SKIPPED'], 'PASS'), (['SKIPPED'], 'FAIL'), ([], 'FAIL'),
                                   (['PASS', None], 'FAIL'), (['PASS', 'odd'], 'FAIL')):
            with self.subTest(statuses):
                self.assertEqual(checker.worst(statuses), expected)

    def test_overall_is_the_worst_section(self):
        for preset in EXPECTED:
            for transport in advisor.TRANSPORTS:
                with self.subTest(preset, transport=transport):
                    report = self.report(preset, '--transport', transport)
                    statuses = [section['status'] for section in report['sections'].values()]
                    self.assertEqual(report['overall_status'], checker.worst(statuses))


class Overrides(Case):
    def same(self, option, value, field):
        """The option changes exactly this field of the latency."""
        self.assertNotEqual(LATENCY[LIVE].get(field), value)
        self.assertEqual(self.section('latency', LIVE, option, value),
                         advisor.budget_chain_latency({**LATENCY[LIVE], field: value}))

    def test_transport(self):
        for transport in advisor.TRANSPORTS[1:]:
            with self.subTest(transport):
                self.same('--transport', transport, 'transport')

    def test_use_case(self):
        self.same('--use-case', 'music', 'use_case')
        self.same('--use-case', 'tv_video', 'use_case')

    def test_alsa_period_frames(self):
        self.same('--alsa-period-frames', 128, 'alsa_period_frames')

    def test_alsa_periods(self):
        self.same('--alsa-periods', 4, 'alsa_periods')

    def test_chunksize(self):
        self.same('--chunksize', 256, 'dsp_chunksize')

    def test_fir_taps(self):
        self.same('--fir-taps', 1025, 'fir_taps')

    def test_dac_group_delay(self):
        self.same('--dac-group-delay-ms', 0.25, 'dac_group_delay_ms')

    def test_listener_distance(self):
        self.same('--listener-distance-m', 3.43, 'listener_distance_m')

    def test_extra_buffer(self):
        self.same('--extra-buffer-ms', 7.5, 'extra_buffer_ms')

    def test_sample_rate_reaches_the_buffers_and_the_codec(self):
        self.same('--sample-rate', 96000, 'sample_rate_hz')
        result = self.section('codec', LIVE, '--sample-rate', 96000, status='WARN')
        self.assertEqual(result, advisor.evaluate_codec_quality({**CODEC[LIVE], 'pipeline_sample_rate_hz': 96000}))

    def test_codec(self):
        for codec in advisor.CODECS:
            with self.subTest(codec):
                self.assertEqual(self.section('codec', TV, '--codec', codec),
                                 advisor.evaluate_codec_quality({**CODEC[TV], 'codec': codec}))

    def test_rf_environment(self):
        for environment, status in (('clean', 'PASS'), ('moderate', 'WARN'), ('congested', 'FAIL')):
            with self.subTest(environment):
                self.section('codec', TV, '--codec', 'bt_ldac_990', '--sample-rate', 96000, '--rf-environment',
                             environment, status=status)

    def test_display_video_latency_of_a_tv(self):
        result = self.section('lip_sync', TV, '--display-video-latency-ms', 25, status='WARN')
        self.assertEqual((result['inputs']['tv_video_delay_ms'], result['direction']), (25, 'audio_late'))

    def test_display_video_latency_turns_the_lip_sync_on(self):
        for preset in (LIVE, PARTY):
            with self.subTest(preset):
                self.assertIsNone(self.section('lip_sync', preset, status='SKIPPED'))
                result = self.section('lip_sync', preset, '--display-video-latency-ms', 1000, status='PASS')
                self.assertEqual(result['direction'], 'audio_early')

    def test_display_video_latency_of_zero_is_judged(self):
        self.assertEqual(self.section('lip_sync', LIVE, '--display-video-latency-ms', 0)['offset_ms'],
                         self.section('latency', LIVE)['total_ms'])

    def test_tolerance(self):
        self.section('lip_sync', TV, '--display-video-latency-ms', 20, status='WARN')
        result = self.section('lip_sync', TV, '--display-video-latency-ms', 20, '--tolerance-ms', 30, status='PASS')
        self.assertEqual((result['inputs']['tolerance_ms'], result['within_tolerance']), (30, True))

    def test_every_option_is_reported_as_an_override(self):
        values = {'transport': 'bt_aptx_ll', 'codec': 'bt_aptx_ll', 'use_case': 'music', 'sample_rate': 44100,
                  'alsa_period_frames': 128, 'alsa_periods': 2, 'chunksize': 128, 'fir_taps': 65,
                  'dac_group_delay_ms': 0.5, 'listener_distance_m': 2.5, 'extra_buffer_ms': 1.5,
                  'display_video_latency_ms': 70.0, 'tolerance_ms': 20.0, 'rf_environment': 'clean'}
        self.assertEqual(set(values), set(checker.OPTIONS))
        arguments = [part for name, value in values.items() for part in (checker.flag(name), value)]
        self.assertEqual(self.report(TV, *arguments)['overrides'], values)
        self.assertEqual(self.table(TV, *arguments).count('(given)'), len(values))

    def test_wired_projector_no_longer_fails(self):
        self.report(PROJECTOR, '--transport', 'wired_pcm', '--codec', 'pcm_48k_24', status='WARN')

    def test_mismatch_of_transport_and_codec_is_noted(self):
        self.assertEqual(self.report(PROJECTOR)['notes'], [])
        self.assertEqual(len(self.report(PROJECTOR, '--transport', 'wired_pcm')['notes']), 1)
        self.assertIn('\nNotes:\n', self.table(TV, '--transport', 'bt_sbc', code=1))


class Boundaries(Case):
    def test_exact_latency_limits(self):
        for use_case, (good, most) in {'live_monitor': (10, 20), 'tv_video': (45, 125), 'music': (500, 2500)}.items():
            for total, status in ((good, 'PASS'), (good + 0.00001, 'WARN'), (most, 'WARN'), (most + 0.00001, 'FAIL')):
                with self.subTest(use_case, total=total):
                    report = self.report(LIVE, *TWO_MS, '--use-case', use_case, '--extra-buffer-ms',
                                         round(total - 2, 6), status=status)
                    self.assertAlmostEqual(report['sections']['latency']['report']['total_ms'], total, places=6)

    def test_late_audio_warns_up_to_125_ms(self):
        for late, status in ((0, 'PASS'), (15, 'PASS'), (15.00001, 'WARN'), (125, 'WARN'), (125.00001, 'FAIL')):
            with self.subTest(late):
                # Judged as music, so that only the lip-sync decides.
                report = self.report(LIVE, *TWO_MS, '--use-case', 'music', '--display-video-latency-ms', 10,
                                     '--extra-buffer-ms', round(late + 8, 6), status=status)
                self.assertAlmostEqual(report['sections']['lip_sync']['report']['offset_ms'], late, places=6)

    def test_bt1359_classes(self):
        for offset, expected in ((-90.001, 'unacceptable'), (-90, 'acceptable'), (-45.001, 'acceptable'),
                                 (-45, 'undetectable'), (125, 'undetectable'), (125.001, 'acceptable'),
                                 (185, 'acceptable'), (185.001, 'unacceptable')):
            with self.subTest(offset):
                result = self.section('lip_sync', LIVE, *TWO_MS, '--display-video-latency-ms', 100,
                                      '--extra-buffer-ms', round(offset + 98, 6))
                self.assertEqual(result['bt1359_status'], expected)

    def test_early_audio_gets_the_whole_delay(self):
        result = self.section('lip_sync', LIVE, *TWO_MS, '--display-video-latency-ms', 85, status='PASS')
        self.assertEqual((result['offset_ms'], result['recommended_dsp_delay_ms'], result['residual_offset_ms']),
                         (-83, 83, 0))

    def test_recommended_delay_as_extra_buffer_aligns(self):
        delay = self.section('lip_sync', TV)['recommended_dsp_delay_ms']
        self.assertEqual(self.section('lip_sync', TV, '--extra-buffer-ms', delay)['direction'], 'aligned')

    def test_limits_of_the_numbers_are_allowed(self):
        for name, (fields, _, _) in checker.OPTIONS.items():
            for section, field in fields.items():
                limits = {**advisor.LATENCY_LIMITS, **advisor.CODEC_LIMITS, **advisor.LIP_SYNC_LIMITS}.get(field, ())
                for value in limits:
                    with self.subTest(name, value=value):
                        report = self.report(TV, checker.flag(name), value)
                        self.assertEqual(report['sections'][section]['inputs'][field], value)

    def test_chain_at_the_lip_sync_limit_is_judged(self):
        self.assertIsNotNone(self.section('lip_sync', LIVE, *TWO_MS, '--display-video-latency-ms', 5000,
                                          '--extra-buffer-ms', 9998, status='FAIL'))

    def test_chain_above_the_lip_sync_limit_fails_cleanly(self):
        arguments = (*TWO_MS, '--display-video-latency-ms', 5000, '--extra-buffer-ms', 9998.001)
        report = self.report(LIVE, *arguments, status='FAIL')
        section = report['sections']['lip_sync']
        self.assertEqual((section['status'], section['report']), ('FAIL', None))
        self.assertEqual(section['inputs'], {'tv_video_delay_ms': 5000, 'audio_chain_ms': 10000.001})
        self.assertIn('[FAIL] lip_sync: Not judged. The chain takes 10000.001 ms', self.table(LIVE, *arguments, code=1))

    def test_bad_picture_delay_is_refused_above_that_limit_too(self):
        self.refused('--preset', TV, '--extra-buffer-ms', 20000, '--display-video-latency-ms', -1,
                     naming='--display-video-latency-ms')


class Output(Case):
    def test_json_schema_is_stable(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                report = self.report(preset)
                self.assertEqual(list(report), [
                    'schema_version', 'preset', 'description', 'applied', 'live_sound_changed', 'overall_status',
                    'exit_code', 'overrides', 'audit_status', 'audit_agrees', 'sections', 'notes', 'recommendations',
                    'safety_note'])
                self.assertEqual(list(report['sections']), ['latency', 'codec', 'lip_sync'])
                for section in report['sections'].values():
                    self.assertEqual(list(section), ['status', 'message', 'inputs', 'report'])
                self.assertEqual((report['preset'], report['applied'], report['live_sound_changed'],
                                  report['overrides']), (preset, False, False, {}))

    def test_json_and_format_json_are_the_same(self):
        self.assertEqual(call('--preset', TV, '--json'), call('--preset', TV, '--format', 'json'))

    def test_table_is_the_default(self):
        self.assertEqual(call('--preset', TV), call('--preset', TV, '--format', 'table'))

    def test_table_has_the_verdicts_of_the_json(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                out, report = self.table(preset, code=code), self.report(preset)
                self.assertIn(f'\nOverall: {status}\n', out)
                for name, section in report['sections'].items():
                    self.assertIn(f"\n{checker.TITLES[name]}: {section['status']}\n", out)
                    for check in section['report']['checks'] if section['report'] else ():
                        self.assertIn(f"[{check['status'].upper()}] {check['name']}: {check['message']}", out)
                for advice in report['recommendations']:
                    self.assertIn(f'  - {advice}\n', out)

    def test_table_shows_the_chain(self):
        out = self.table(TV)
        for text in (TV, checker.PRESETS[TV][0], *checker.STAGE_TITLES.values(), '41.746 ms', 'PASS up to 45 ms',
                     'WARN up to 125 ms', '2304 kbps', 'the sound is early', '43.253644 ms', 'BT.1359', 'undetectable'):
            with self.subTest(text):
                self.assertIn(text, out)

    def test_skipped_lip_sync_is_explained(self):
        self.assertIn('[SKIPPED] lip_sync: No picture delay is given. Use --display-video-latency-ms', self.table(LIVE))

    def test_no_host_values(self):
        texts = [SCRIPT.read_text(encoding='utf-8')]
        for preset, (_, code) in EXPECTED.items():
            texts += [self.table(preset, code=code), json.dumps(self.report(preset))]
        for text in texts:
            self.assertNotRegex(text, r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
            self.assertNotRegex(text, r'(?i)/home/|/' + 'Users/|' + '.ts' + r'\.net|\.local\b|\bhw:|password|token|api.?key')
            self.assertNotIn(str(ROOT), text)

    def test_script_is_read_only(self):
        source = SCRIPT.read_text(encoding='utf-8')
        tree = ast.parse(source)
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})
        self.assertIsNone(re.search(r'\bopen\(|\bwrite_|\.write\(|\benviron\b|\beval\(|\bexec\(', source))


class Refused(Case):
    def test_not_finite(self):
        for option in NUMBERS:
            for value in ('nan', 'inf', '-inf', 'Infinity', '-NaN', '1e400', '-1e400'):
                with self.subTest(option, value=value):
                    self.refused('--preset', TV, f'{option}={value}', naming=option)

    def test_counts_must_be_whole(self):
        for option in COUNTS:
            for value in ('nan', 'inf', '1e400', '1.5', '256.0', 'many', ''):
                with self.subTest(option, value=value):
                    self.refused('--preset', TV, f'{option}={value}', naming=option)

    def test_no_numbers(self):
        for option in NUMBERS:
            for value in ('fast', '', '10ms', '1,5', 'None'):
                with self.subTest(option, value=value):
                    self.refused('--preset', TV, f'{option}={value}', naming=option)

    def test_negative(self):
        for option in (*NUMBERS, *COUNTS):
            with self.subTest(option):
                self.refused('--preset', TV, option, -5, naming=option)

    def test_zero_where_it_is_not_allowed(self):
        for option in ('--sample-rate', '--alsa-period-frames', '--alsa-periods', '--chunksize', '--tolerance-ms'):
            with self.subTest(option):
                self.refused('--preset', TV, option, 0, naming=option)

    def test_just_out_of_range(self):
        for option, value in (('--sample-rate', 7999), ('--sample-rate', 384001), ('--alsa-period-frames', 65537),
                              ('--alsa-periods', 65), ('--chunksize', 65537), ('--fir-taps', 1048577),
                              ('--dac-group-delay-ms', 100.1), ('--listener-distance-m', 1000.1),
                              ('--extra-buffer-ms', 60000.1), ('--display-video-latency-ms', 5000.1),
                              ('--tolerance-ms', 500.1), ('--fir-taps', 10 ** 30), ('--fir-taps', '9' * 5000)):
            with self.subTest(option, value=str(value)[:20]):
                self.refused('--preset', TV, option, value, naming=option)

    def test_unknown_choices(self):
        for option in ('--transport', '--codec', '--use-case', '--rf-environment', '--format'):
            with self.subTest(option):
                self.refused('--preset', TV, option, 'carrier_pigeon', naming=option)

    def test_unknown_preset(self):
        self.refused('--preset', 'garage-roof', naming='--preset')

    def test_missing_preset(self):
        self.refused(naming='--preset')
        self.refused('--json', naming='--preset')

    def test_unknown_abbreviated_and_incomplete_options(self):
        self.refused('--preset', TV, '--colour', 'red', naming='--colour')
        self.refused('--preset', TV, '--chunk', 256, naming='--chunk')
        self.refused('--preset', TV, '--chunksize', naming='--chunksize')
        self.refused('--preset', TV, 'extra', naming='extra')

    def test_line_break_in_a_value_stays_one_line(self):
        self.refused('--preset', TV, 'one\ntwo', naming='one two')

    def test_tolerance_without_a_picture(self):
        for preset in (LIVE, PARTY):
            self.refused('--preset', preset, '--tolerance-ms', 20, naming='--display-video-latency-ms')

    def test_contradicting_modes(self):
        self.refused('--preset', TV, '--list-presets', naming='--list-presets')
        self.refused('--list-presets', '--chunksize', 64, naming='--chunksize')
        self.refused('--preset', TV, '--json', '--format', 'table', naming='--format')


class Process(Case):
    def check_presets(self, folder):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = run('--preset', preset, cwd=folder)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertIn(f'\nOverall: {status}\n', done.stdout)
                done = run('--preset', preset, '--json', cwd=folder)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertEqual(json.loads(done.stdout, parse_constant=no_constants)['overall_status'], status)

    def test_from_the_root(self):
        self.check_presets(ROOT)

    def test_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            self.check_presets(folder)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_relative_path_from_the_root(self):
        done = subprocess.run([sys.executable, str(SCRIPT.relative_to(ROOT)), '--preset', TV], capture_output=True,
                              text=True, cwd=ROOT, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_invalid_input_has_no_traceback(self):
        for arguments in ((), ('--preset', 'x'), ('--preset', TV, '--extra-buffer-ms', 'nan'),
                          ('--preset', TV, '--extra-buffer-ms', '-inf'), ('--preset', TV, '--chunksize', '0'),
                          ('--preset', LIVE, '--tolerance-ms', '5'), ('--bogus',)):
            with self.subTest(arguments):
                done = run(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for name in checker.OPTIONS:
            self.assertIn(checker.flag(name), done.stdout)

    def test_no_bytecode_is_written(self):
        def compiled():
            return {path: path.stat().st_mtime_ns for path in (ROOT / 'garage_audio').rglob('*.pyc')}
        before = compiled()
        self.assertEqual(run('--preset', TV).returncode, 0)
        self.assertEqual(compiled(), before)


if __name__ == '__main__':
    unittest.main()
