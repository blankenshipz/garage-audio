"""Tests of audit_latency_chain.py. Standard library only: no network, no audio, no file writes.

Run from the root of the repository:
    python3 -m unittest examples/latency-codec/test_latency_chain.py
"""
import ast
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'audit_latency_chain.py'

_spec = importlib.util.spec_from_file_location('audit_latency_chain', SCRIPT)
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)       # also puts the root of the repository on sys.path

from garage_audio import latency_codec_advisor as advisor  # noqa: E402

TV, DJ, DJ_FIR = 'tv-spdif-usb-dac', 'dj-cue-iir-low-chunk', 'dj-cue-linear-phase-fir'
# Preset: overall status, then those of latency, codec and lip-sync. Written out, so that a changed preset is noticed.
EXPECTED = {
    TV: ('PASS', 'PASS', 'PASS', 'PASS'),
    'projector-usb-cinema-fir': ('WARN', 'WARN', 'PASS', 'PASS'),
    'aptx-ll-projector': ('WARN', 'WARN', 'PASS', 'PASS'),
    'aptx-measured-gaming': ('WARN', 'WARN', 'PASS', 'WARN'),
    'aac-tablet-video': ('FAIL', 'FAIL', 'PASS', 'FAIL'),
    'sbc-tv-huge-chunks': ('FAIL', 'FAIL', 'PASS', 'FAIL'),
    'airplay2-bench-music': ('PASS', 'PASS', 'PASS', 'SKIPPED'),
    'airplay-2s-buffer-music': ('WARN', 'WARN', 'PASS', 'SKIPPED'),
    'ldac330-bench-music': ('PASS', 'PASS', 'PASS', 'SKIPPED'),
    'ldac990-congested-garage': ('FAIL', 'PASS', 'FAIL', 'SKIPPED'),
    DJ: ('PASS', 'PASS', 'PASS', 'SKIPPED'),
    'guitar-iir-relaxed-buffers': ('WARN', 'WARN', 'PASS', 'SKIPPED'),
    DJ_FIR: ('FAIL', 'FAIL', 'PASS', 'SKIPPED')}

# 1 ms of ALSA buffer and 1 ms of CamillaDSP, so --extra-buffer-ms N makes a total of exactly N + 2 ms.
TWO_MS = ('--transport', 'wired_pcm', '--sample-rate', 48000, '--alsa-period-frames', 48, '--alsa-periods', 1,
          '--chunksize', 24, '--fir-taps', 0, '--dac-group-delay-ms', 0, '--listener-distance-m', 0)
# Option: (section, field, limits) of the advisor.
COUNTS = {
    '--sample-rate': ('latency', 'sample_rate_hz', advisor.LATENCY_LIMITS['sample_rate_hz']),
    '--alsa-period-frames': ('latency', 'alsa_period_frames', advisor.LATENCY_LIMITS['alsa_period_frames']),
    '--alsa-periods': ('latency', 'alsa_periods', advisor.LATENCY_LIMITS['alsa_periods']),
    '--chunksize': ('latency', 'dsp_chunksize', advisor.LATENCY_LIMITS['dsp_chunksize']),
    '--fir-taps': ('latency', 'fir_taps', advisor.LATENCY_LIMITS['fir_taps'])}
NUMBERS = {
    '--dac-group-delay-ms': ('latency', 'dac_group_delay_ms', advisor.LATENCY_LIMITS['dac_group_delay_ms']),
    '--listener-distance-m': ('latency', 'listener_distance_m', advisor.LATENCY_LIMITS['listener_distance_m']),
    '--extra-buffer-ms': ('latency', 'extra_buffer_ms', advisor.LATENCY_LIMITS['extra_buffer_ms']),
    '--display-video-latency-ms': ('lip_sync', 'tv_video_delay_ms', advisor.LIP_SYNC_LIMITS['tv_video_delay_ms']),
    '--tolerance-ms': ('lip_sync', 'tolerance_ms', advisor.LIP_SYNC_LIMITS['tolerance_ms'])}
CHOICES = {
    '--transport': ('latency', 'transport', advisor.TRANSPORTS), '--codec': ('codec', 'codec', tuple(advisor.CODECS)),
    '--use-case': ('latency', 'use_case', advisor.USE_CASES),
    '--rf-environment': ('codec', 'rf_environment', advisor.RF_ENVIRONMENTS)}


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    """The script in a process of its own."""
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constant(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, *arguments, status=None):
        code, out, err = call('--json', *arguments)
        self.assertEqual(err, '')
        report = json.loads(out, parse_constant=no_constant)
        self.assertEqual(report['exit_code'], code)
        self.assertEqual(code, 1 if report['overall_status'] == 'FAIL' else 0)
        if status:
            self.assertEqual(report['overall_status'], status)
        return report

    def text(self, *arguments, code=0):
        actual, out, err = call(*arguments)
        self.assertEqual((actual, err), (code, ''))
        return out

    def refused(self, *arguments, naming=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)
        for unwanted in ('usage:', 'Traceback', 'spec.'):
            self.assertNotIn(unwanted, err)


class PresetStatuses(Case):
    def check(self, preset):
        overall, *sections = EXPECTED[preset]
        code = 1 if overall == 'FAIL' else 0
        report = self.report('--preset', preset, status=overall)
        self.assertEqual(report['preset'], preset)
        self.assertEqual(list(report['section_status'].values()), sections)
        self.assertIs(report['cross_checks_agree'], True)
        text = self.text('--preset', preset, code=code)
        self.assertTrue(text.startswith(f'Latency Chain Audit: {preset}\n'))
        self.assertTrue(text.endswith(f'\nOverall: {overall}\n'))
        for title, status in zip(('Latency', 'Codec', 'Lip-sync'), sections):
            self.assertIn(f'\n{title}: {status}\n', text)
        self.assertIn(f"{report['sections']['latency']['total_ms']:.3f} ms", text)
        return report

    def test_tv_spdif(self):
        report = self.check(TV)
        self.assertEqual(report['specs']['latency']['transport'], 'wired_pcm')
        self.assertGreater(report['sections']['lip_sync']['recommended_dsp_delay_ms'], 0)

    def test_projector_usb(self):
        self.assertEqual(self.check('projector-usb-cinema-fir')['sections']['lip_sync']['direction'], 'audio_early')

    def test_aptx_ll_projector(self):
        self.assertEqual(self.check('aptx-ll-projector')['specs']['codec']['codec'], 'bt_aptx_ll')

    def test_aptx_gaming(self):
        report = self.check('aptx-measured-gaming')
        self.assertEqual(report['sections']['lip_sync']['direction'], 'audio_late')
        self.assertTrue(any('measured delay of the link' in note for note in report['notes']))

    def test_aac_video(self):
        self.assertEqual(self.check('aac-tablet-video')['specs']['latency']['transport'], 'bt_aac')

    def test_sbc_tv(self):
        report = self.check('sbc-tv-huge-chunks')
        self.assertEqual(report['specs']['latency']['transport'], 'bt_sbc')
        self.assertGreaterEqual(report['specs']['latency']['dsp_chunksize'], 4096)

    def test_airplay2_music(self):
        self.assertEqual(self.check('airplay2-bench-music')['specs']['latency']['use_case'], 'music')

    def test_airplay_buffered_music(self):
        self.assertEqual(self.check('airplay-2s-buffer-music')['specs']['latency']['transport'], 'airplay2_buffered')

    def test_ldac330(self):
        self.check('ldac330-bench-music')

    def test_ldac990(self):
        self.assertEqual(self.check('ldac990-congested-garage')['sections']['codec']['rf_risk'], 'high')

    def test_dj_iir(self):
        self.assertEqual(self.check(DJ)['specs']['latency']['fir_taps'], 0)

    def test_guitar(self):
        self.check('guitar-iir-relaxed-buffers')

    def test_dj_fir(self):
        self.assertGreater(self.check(DJ_FIR)['specs']['latency']['fir_taps'], 0)


class PresetTable(Case):
    def test_all_are_covered(self):
        self.assertEqual(list(cli.PRESETS), list(EXPECTED))

    def test_at_least_eight_with_every_status(self):
        self.assertGreaterEqual(len(EXPECTED), 8)
        self.assertEqual({statuses[0] for statuses in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_default_is_the_first(self):
        self.assertEqual(cli.DEFAULT_PRESET, next(iter(cli.PRESETS)))
        self.assertEqual(call('--json'), call('--json', '--preset', TV))
        self.assertEqual(call(), call('--preset', TV))

    def test_only_the_fir_makes_dj_cueing_fail(self):
        fixed = self.report('--preset', DJ_FIR, '--fir-taps', 0, status='PASS')
        self.assertEqual(fixed['specs'], self.report('--preset', DJ)['specs'])

    def test_docstring_lists_each_preset_with_its_status(self):
        for preset, (overall, *_) in EXPECTED.items():
            self.assertRegex(cli.__doc__, rf'\n  {preset} (\(default\))? +{overall} ')

    def test_names_differ_from_the_other_example(self):
        other = (HERE / 'check_av_chain.py').read_text(encoding='utf-8')
        for preset in cli.PRESETS:
            self.assertNotIn(f"'{preset}'", other)

    def test_presets_are_called_illustrative(self):
        self.assertIn('ILLUSTRATIVE', cli.__doc__)
        self.assertIn('llustrative', self.text('--list-presets'))
        self.assertIn('illustrative', self.text())

    def test_presets_are_not_changed_by_a_run(self):
        before = copy.deepcopy(cli.PRESETS)
        self.report('--fir-taps', 0, '--display-video-latency-ms', 10)
        self.assertEqual(cli.PRESETS, before)

    def test_unfitting_notes_only_where_expected(self):
        noted = [preset for preset in cli.PRESETS if len(self.report('--preset', preset)['notes']) > 1]
        self.assertEqual(noted, ['aptx-measured-gaming'])


class Overrides(Case):
    def field(self, option, value, section, field):
        report = self.report(option, value)
        self.assertEqual(report['overrides'], {option[2:].replace('-', '_'): value})
        self.assertEqual(report['specs'][section][field], value)
        self.assertEqual(report['sections'][section]['inputs'][field], value)
        self.assertRegex(self.text(option, value, code=report['exit_code']), rf'{option} +\S+  \(given\)\n')
        return report

    def test_transport(self):
        for transport in advisor.TRANSPORTS:
            with self.subTest(transport):
                report = self.field('--transport', transport, 'latency', 'transport')
                self.assertEqual(report['sections']['latency']['stages']['transport'],
                                 advisor.TRANSPORT_LATENCY_MS[transport])

    def test_codec(self):
        for codec, (bitrate, lossless, rate, tier) in advisor.CODECS.items():
            with self.subTest(codec):
                result = self.field('--codec', codec, 'codec', 'codec')['sections']['codec']
                self.assertEqual((result['bitrate_kbps'], result['lossless'], result['source_sample_rate_hz'],
                                  result['quality_tier']), (bitrate, lossless, rate, tier))

    def test_use_case(self):
        for use_case, limits in advisor.USE_CASE_LIMITS_MS.items():
            with self.subTest(use_case):
                thresholds = self.field('--use-case', use_case, 'latency', 'use_case')['sections']['latency'][
                    'thresholds']
                self.assertEqual((thresholds['pass_ms'], thresholds['warn_ms']), limits)

    def test_sample_rate_goes_to_both_sections(self):
        report = self.field('--sample-rate', 96000, 'latency', 'sample_rate_hz')
        self.assertEqual(report['specs']['codec']['pipeline_sample_rate_hz'], 96000)
        self.assertEqual(report['section_status']['codec'], 'WARN')

    def test_alsa_period_frames(self):
        self.field('--alsa-period-frames', 333, 'latency', 'alsa_period_frames')

    def test_alsa_periods(self):
        self.field('--alsa-periods', 7, 'latency', 'alsa_periods')

    def test_chunksize(self):
        self.field('--chunksize', 640, 'latency', 'dsp_chunksize')

    def test_fir_taps(self):
        self.field('--fir-taps', 2047, 'latency', 'fir_taps')

    def test_dac_group_delay(self):
        self.field('--dac-group-delay-ms', 2.25, 'latency', 'dac_group_delay_ms')

    def test_listener_distance(self):
        self.field('--listener-distance-m', 6.5, 'latency', 'listener_distance_m')

    def test_extra_buffer(self):
        self.field('--extra-buffer-ms', 12.5, 'latency', 'extra_buffer_ms')

    def test_rf_environment(self):
        for environment in advisor.RF_ENVIRONMENTS:
            with self.subTest(environment):
                self.field('--rf-environment', environment, 'codec', 'rf_environment')

    def test_display_video_latency(self):
        self.field('--display-video-latency-ms', 61.5, 'lip_sync', 'tv_video_delay_ms')

    def test_tolerance(self):
        self.field('--tolerance-ms', 7.5, 'lip_sync', 'tolerance_ms')

    def test_picture_delay_turns_the_lip_sync_on(self):
        self.assertIsNone(self.report('--preset', DJ)['specs']['lip_sync'])
        report = self.report('--preset', DJ, '--display-video-latency-ms', 40, '--tolerance-ms', 5)
        self.assertEqual(report['section_status']['lip_sync'], 'PASS')
        self.assertEqual(report['sections']['lip_sync']['inputs']['tolerance_ms'], 5)

    def test_several_together(self):
        report = self.report('--preset', 'sbc-tv-huge-chunks', '--transport', 'wired_pcm', '--codec', 'pcm_48k_24',
                             '--sample-rate', 48000, '--chunksize', 256, '--alsa-period-frames', 128, status='PASS')
        self.assertEqual(set(report['overrides']),
                         {'transport', 'codec', 'sample_rate', 'chunksize', 'alsa_period_frames'})

    def test_repeated_option_takes_the_last(self):
        self.assertEqual(self.report('--chunksize', 64, '--chunksize', 128)['overrides'], {'chunksize': 128})

    def test_rest_of_the_preset_is_kept(self):
        before, after = self.report()['specs'], self.report('--chunksize', 256)['specs']
        before['latency']['dsp_chunksize'] = 256
        before['lip_sync']['audio_chain_ms'] = after['lip_sync']['audio_chain_ms']
        self.assertEqual(after, before)

    def test_every_option_has_a_test_table_entry(self):
        self.assertEqual({cli.flag(name) for name in cli.OPTIONS}, {*COUNTS, *NUMBERS, *CHOICES})


class ListPresets(Case):
    def test_text(self):
        lines = self.text('--list-presets').splitlines()
        self.assertEqual([line.split()[:2] for line in lines[:-1]],
                         [[name, item[0]] for name, item in EXPECTED.items()])
        for line, (description, _) in zip(lines, cli.PRESETS.values()):
            self.assertIn(description, line)

    def test_text_marks_the_default(self):
        marked = [line.split()[0] for line in self.text('--list-presets').splitlines() if '(default)' in line]
        self.assertEqual(marked, [TV])

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listing = json.loads(out, parse_constant=no_constant)
        self.assertEqual(listing['schema_version'], cli.SCHEMA_VERSION)
        self.assertEqual({item['preset']: item['overall_status'] for item in listing['presets']},
                         {name: item[0] for name, item in EXPECTED.items()})
        for item in listing['presets']:
            self.assertEqual(set(item), {'preset', 'overall_status', 'description', 'default'})

    def test_status_is_computed(self):
        with mock.patch.dict(advisor.USE_CASE_LIMITS_MS, {'live_monitor': (1.0, 2.0)}):
            lines = self.text('--list-presets').splitlines()
        self.assertIn([DJ, 'FAIL'], [line.split()[:2] for line in lines])

    def test_refuses_overrides(self):
        for option, value in (('--chunksize', 64), ('--transport', 'bt_sbc'), ('--tolerance-ms', 5)):
            with self.subTest(option):
                self.refused('--list-presets', option, value, naming=option)

    def test_refuses_preset(self):
        self.refused('--list-presets', '--preset', TV, naming='not allowed with')
        self.refused('--preset', DJ, '--list-presets', naming='not allowed with')


class Json(Case):
    def test_keys(self):
        self.assertEqual(set(self.report()), {
            'schema_version', 'preset', 'description', 'applied', 'live_sound_changed', 'overall_status', 'exit_code',
            'overrides', 'specs', 'section_status', 'sections', 'audit', 'cross_checks', 'cross_checks_agree', 'notes',
            'recommendations', 'safety_note'})

    def test_schema_version_and_read_only(self):
        report = self.report()
        self.assertEqual(report['schema_version'], 1)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_deterministic(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                self.assertEqual(call('--json', '--preset', preset), call('--json', '--preset', preset))

    def test_option_order_does_not_change_the_result(self):
        first = self.report('--chunksize', 64, '--fir-taps', 0)
        self.assertEqual(first, self.report('--fir-taps', 0, '--chunksize', 64))

    def test_one_object_and_one_newline(self):
        out = self.text('--json')
        self.assertTrue(out.startswith('{') and out.endswith('}\n'))
        self.assertEqual(json.JSONDecoder().raw_decode(out)[1], len(out) - 1)

    def test_no_overrides_is_empty(self):
        self.assertEqual(self.report()['overrides'], {})

    def test_lip_sync_is_null_without_a_picture(self):
        report = self.report('--preset', DJ)
        self.assertIsNone(report['specs']['lip_sync'])
        self.assertIsNone(report['sections']['lip_sync'])
        self.assertIsNone(report['audit']['sections']['lip_sync'])

    def test_nan_is_never_printed(self):
        with self.assertRaises(ValueError):
            cli.as_json({'value': float('nan')})

    def test_planning_note(self):
        self.assertIn('not measurements', self.report()['notes'][0])


class Text(Case):
    def test_stages_total_and_limits(self):
        text, latency = self.text(), self.report()['sections']['latency']
        for stage, delay in latency['stages'].items():
            self.assertRegex(text, rf'\n  {cli.STAGES[stage]} +{delay:.3f} ms\n')
        self.assertRegex(text, rf"\n  Total +{latency['total_ms']:.3f} ms\n")
        self.assertIn('tv_video: PASS up to 45 ms, WARN up to 125 ms', text)

    def test_every_stage_has_a_title(self):
        self.assertEqual(list(cli.STAGES), list(advisor.budget_chain_latency({'transport': 'wired_pcm'})['stages']))

    def test_codec(self):
        text = self.text('--preset', 'ldac990-congested-garage', code=1)
        for part in ('bt_ldac_990, lossy, quality tier high', '990 kbps', '96000 Hz, not resampled'):
            self.assertIn(part, text)
        self.assertRegex(text, r'Radio risk +high')

    def test_early_audio(self):
        text, plan = self.text(), self.report()['sections']['lip_sync']
        self.assertIn('the audio is early', text)
        self.assertRegex(text, rf"Recommended delay +{cli.exact(plan['recommended_dsp_delay_ms'])} ms")

    def test_late_audio(self):
        text = self.text('--preset', 'aptx-measured-gaming')
        self.assertIn('the audio is late', text)
        self.assertRegex(text, r'Recommended delay +0 ms')

    def test_no_picture(self):
        text = self.text('--preset', DJ)
        self.assertIn('Not checked: no picture delay', text)
        self.assertNotIn('Recommended delay', text)

    def test_recommendations_and_safety_note(self):
        for preset, (overall, *_) in EXPECTED.items():
            with self.subTest(preset):
                text = self.text('--preset', preset, code=1 if overall == 'FAIL' else 0)
                for advice in self.report('--preset', preset)['recommendations']:
                    self.assertIn(f'  - {advice}\n', text)
                self.assertIn(advisor.SAFETY_NOTE, text)
                self.assertIn('not measurements', text)

    def test_numbers_keep_their_decimals(self):
        self.assertEqual([cli.exact(value) for value in (45.000001, 45.0, 0.0, 100.0, 48000, 'music')],
                         ['45.000001', '45', '0', '100', '48000', 'music'])

    def test_defaults_of_the_advisor_are_shown(self):
        text = self.text()
        self.assertRegex(text, rf'--tolerance-ms +{advisor.DEFAULT_TOLERANCE_MS:g}\n')
        self.assertRegex(text, r'--extra-buffer-ms +0\n')

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for option in ('--preset', '--list-presets', '--json', *COUNTS, *NUMBERS, *CHOICES):
            self.assertIn(option, out)


class InvalidInput(Case):
    def test_unknown_flag(self):
        self.refused('--loudness', naming='--loudness')

    def test_positional_argument(self):
        self.refused('tv', naming='unrecognized')

    def test_abbreviated_flag(self):
        self.refused('--chunk', 64)
        self.refused('--js')

    def test_unknown_preset(self):
        self.refused('--preset', 'nope', naming='nope')
        self.refused('--preset', '', naming='--preset')

    def test_wrong_choices(self):
        for option in CHOICES:
            for value in ('nope', '', 'WIRED_PCM'):
                with self.subTest(option=option, value=value):
                    self.refused(option, value, naming=option)

    def test_missing_value(self):
        for option in ('--preset', *COUNTS, *NUMBERS, *CHOICES):
            with self.subTest(option):
                self.refused(option, naming=option)

    def test_not_a_number(self):
        for option in (*COUNTS, *NUMBERS):
            for value in ('abc', '', '1,5', '0x10', '1_0', '--'):
                with self.subTest(option=option, value=value):
                    self.refused(option, value, naming=option)

    def test_nan(self):
        for option in (*COUNTS, *NUMBERS):
            with self.subTest(option):
                self.refused(option, 'nan', naming=option)

    def test_infinity(self):
        for option in (*COUNTS, *NUMBERS):
            for value in ('inf', 'Infinity', '1e999'):
                with self.subTest(option=option, value=value):
                    self.refused(option, value, naming=option)
            self.refused(f'{option}=-inf', naming=option)

    def test_negative(self):
        for option in (*COUNTS, *NUMBERS):
            with self.subTest(option):
                self.refused(option, -1, naming=option)

    def test_fractions_where_whole_numbers_are_needed(self):
        for option in COUNTS:
            for value in ('64.5', '64.0', '1e3'):
                with self.subTest(option=option, value=value):
                    self.refused(option, value, naming='whole number')

    def test_above_the_range(self):
        for option, (_, _, limits) in {**COUNTS, **NUMBERS}.items():
            with self.subTest(option):
                self.refused(option, limits[1] + 1, naming=option)

    def test_below_the_range(self):
        for option, (_, _, limits) in COUNTS.items():
            with self.subTest(option):
                self.refused(option, limits[0] - 1, naming=option)
        self.refused('--tolerance-ms', 0, naming='--tolerance-ms')

    def test_huge_whole_numbers(self):
        self.refused('--chunksize', '9' * 25, naming='--chunksize')
        self.refused('--chunksize', '9' * 5000, naming='--chunksize')

    def test_tolerance_without_a_picture(self):
        self.refused('--preset', DJ, '--tolerance-ms', 10, naming='--display-video-latency-ms')

    def test_refused_with_json_too(self):
        self.refused('--json', '--chunksize', 0, naming='--chunksize')

    def test_line_breaks_stay_on_one_line(self):
        self.refused('--foo\nbar')
        self.refused('--codec', 'a\nb')

    def test_wrong_picture_delay_with_a_chain_too_long_for_the_plan(self):
        self.refused('--extra-buffer-ms', 20000, '--display-video-latency-ms', 5001,
                     naming='--display-video-latency-ms')
        self.refused('--extra-buffer-ms', 20000, '--tolerance-ms', 501, naming='--tolerance-ms')

    def test_process(self):
        result = run('--chunksize', 'many')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertRegex(result.stderr, r'\Aerror: [^\n]+\n\Z')


class Boundaries(Case):
    def total(self, use_case, total, latency_status):
        report = self.report('--preset', DJ, *TWO_MS, '--use-case', use_case, '--extra-buffer-ms',
                             f'{total - 2:.6f}')
        self.assertEqual(report['sections']['latency']['total_ms'], total)
        self.assertEqual(report['section_status']['latency'], latency_status)

    def test_exact_limits_of_each_use_case(self):
        for use_case, (good, most) in advisor.USE_CASE_LIMITS_MS.items():
            for total, status in ((good, 'PASS'), (good + 0.000001, 'WARN'), (most, 'WARN'),
                                  (most + 0.000001, 'FAIL')):
                with self.subTest(use_case=use_case, total=total):
                    self.total(use_case, round(total, 6), status)

    def test_limits_of_the_options_are_inclusive(self):
        for option, (section, field, limits) in {**COUNTS, **NUMBERS}.items():
            for value in limits:
                with self.subTest(option=option, value=value):
                    self.assertEqual(self.report(option, value)['specs'][section][field], value)

    def lip_sync(self, picture, audio, *arguments):
        return self.report('--preset', DJ, *TWO_MS, '--extra-buffer-ms', audio - 2, '--display-video-latency-ms',
                           picture, *arguments)

    def test_aligned(self):
        report = self.lip_sync(10, 10)
        plan = report['sections']['lip_sync']
        self.assertEqual((plan['direction'], plan['offset_ms'], plan['recommended_dsp_delay_ms']), ('aligned', 0, 0))

    def test_late_at_the_tolerance(self):
        for audio, status in ((25, 'PASS'), (25.000001, 'WARN')):
            with self.subTest(audio):
                self.assertEqual(self.lip_sync(10, audio)['section_status']['lip_sync'], status)

    def test_late_at_the_bt1359_limit(self):
        for audio, status in ((135, 'WARN'), (135.000001, 'FAIL')):
            with self.subTest(audio):
                self.assertEqual(self.lip_sync(10, audio)['section_status']['lip_sync'], status)

    def test_early_gets_the_whole_difference(self):
        plan = self.lip_sync(500, 10)['sections']['lip_sync']
        self.assertEqual((plan['status'], plan['recommended_dsp_delay_ms'], plan['residual_offset_ms']),
                         ('pass', 490, 0))

    def test_one_tap_is_no_filter(self):
        for taps, delay in ((0, 0), (1, 0)):
            with self.subTest(taps):
                self.assertEqual(self.report('--fir-taps', taps)['sections']['latency']['stages']['fir'], delay)
        self.assertGreater(self.report('--fir-taps', 2)['sections']['latency']['stages']['fir'], 0)

    def test_longest_chain_for_the_lip_sync_plan(self):
        self.assertIsNotNone(self.lip_sync(10, 10000)['sections']['lip_sync'])

    def test_chain_too_long_for_the_lip_sync_plan(self):
        report = self.lip_sync(10, 10000.5)
        self.assertEqual((report['overall_status'], report['section_status']['lip_sync']), ('FAIL', 'FAIL'))
        self.assertIsNone(report['sections']['lip_sync'])
        self.assertIs(report['cross_checks_agree'], True)
        self.assertIn('Not planned: the audio chain takes 10002.5 ms',
                      self.text('--preset', DJ, *TWO_MS, '--extra-buffer-ms', 10000.5, '--display-video-latency-ms', 10,
                                code=1))


class Notes(Case):
    def notes(self, transport, codec):
        return self.report('--transport', transport, '--codec', codec)['notes'][1:]

    def test_fitting(self):
        for transport, codec in (('wired_pcm', 'flac_44k_16'), ('snapcast', 'flac_44k_16'), ('bt_ldac', 'bt_ldac_990'),
                                 ('airplay2', 'aac_256'), ('spotify_connect', 'spotify_320_ogg')):
            with self.subTest(transport):
                self.assertEqual(self.notes(transport, codec), [])

    def test_unfitting(self):
        for transport, codec in (('bt_sbc', 'pcm_48k_24'), ('bt_aptx_ll', 'bt_aptx_hd'), ('snapcast', 'bt_sbc'),
                                 ('airplay2', 'bt_aac')):
            with self.subTest(transport):
                self.assertIn('does not carry', self.notes(transport, codec)[0])

    def test_every_named_transport_exists(self):
        self.assertLessEqual(set(cli.CARRIES), set(advisor.TRANSPORTS))


class AdvisorIntegration(Case):
    def test_sections_equal_the_functions(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                report = self.report('--preset', preset)
                specs, sections = report['specs'], report['sections']
                self.assertEqual(sections['latency'], advisor.budget_chain_latency(specs['latency']))
                self.assertEqual(sections['codec'], advisor.evaluate_codec_quality(specs['codec']))
                if specs['lip_sync']:
                    self.assertEqual(specs['lip_sync']['audio_chain_ms'], sections['latency']['total_ms'])
                    self.assertEqual(sections['lip_sync'], advisor.plan_av_lip_sync_delay(specs['lip_sync']))

    def test_audit_equals_the_function(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                report = self.report('--preset', preset)
                specs = {name: spec for name, spec in report['specs'].items() if spec}
                self.assertEqual(report['audit'], advisor.audit_latency_codec_plan(specs))
                self.assertEqual(report['recommendations'], report['audit']['recommendations'])
                self.assertEqual(report['safety_note'], advisor.SAFETY_NOTE)

    def test_overall_is_the_audit_status(self):
        for preset, (overall, *_) in EXPECTED.items():
            self.assertEqual(self.report('--preset', preset)['audit']['status'].upper(), overall)

    def test_each_function_is_called(self):
        with contextlib.ExitStack() as stack:
            spies = [stack.enter_context(mock.patch.object(advisor, name, wraps=getattr(advisor, name)))
                     for name in ('budget_chain_latency', 'evaluate_codec_quality', 'plan_av_lip_sync_delay',
                                  'audit_latency_codec_plan')]
            self.report()
            for spy in spies:
                spy.assert_called_once()

    def test_lip_sync_is_not_planned_without_a_picture(self):
        with mock.patch.object(advisor, 'plan_av_lip_sync_delay') as plan:
            self.report('--preset', DJ)
        plan.assert_not_called()

    def test_changed_transport_constant_changes_the_result(self):
        with mock.patch.dict(advisor.TRANSPORT_LATENCY_MS, {'bt_aptx_ll': 1000.0}):
            report = self.report('--preset', 'aptx-ll-projector', status='FAIL')
        self.assertEqual(report['sections']['latency']['stages']['transport'], 1000)
        self.assertIs(report['cross_checks_agree'], True)

    def test_changed_codec_constant_changes_the_result(self):
        with mock.patch.dict(advisor.CODECS, {'pcm_48k_24': (1, False, 44100, 'basic')}):
            report = self.report(status='WARN')
        self.assertEqual(report['sections']['codec']['bitrate_kbps'], 1)

    def test_changed_speed_of_sound_changes_the_result(self):
        before = self.report()['sections']['latency']['stages']['acoustic_flight']
        with mock.patch.object(advisor, 'SPEED_OF_SOUND_M_S', 343.0 / 2):
            after = self.report()['sections']['latency']['stages']['acoustic_flight']
        self.assertAlmostEqual(after, 2 * before, places=5)

    def test_numbers_of_a_faked_function_are_passed_on(self):
        """Invented stages that no formula gives appear as they are, and their total goes to the lip-sync plan."""
        faked = advisor.budget_chain_latency({'transport': 'wired_pcm', 'use_case': 'tv_video'})
        faked['stages'].update(alsa_buffer=1.111, camilladsp=2.222, fir=3.333)
        faked['total_ms'] = 44.444
        with mock.patch.object(advisor, 'budget_chain_latency', return_value=faked):
            report, text = self.report(), self.text(code=1)
        self.assertEqual(report['sections']['latency']['stages'], faked['stages'])
        self.assertEqual(report['specs']['lip_sync']['audio_chain_ms'], 44.444)
        for number in ('1.111 ms', '2.222 ms', '3.333 ms', '44.444 ms'):
            self.assertIn(number, text)

    def disagreement(self, change, name):
        """A changed audit is a FAIL that names the cross-check, although nothing else fails."""
        real = advisor.audit_latency_codec_plan

        def changed(spec):
            audit = copy.deepcopy(real(spec))
            change(audit)
            return audit

        with mock.patch.object(advisor, 'audit_latency_codec_plan', side_effect=changed):
            report, text = self.report(status='FAIL'), self.text(code=1)
        self.assertIs(report['cross_checks_agree'], False)
        self.assertEqual([check['name'] for check in report['cross_checks'] if not check['agrees']], [name])
        self.assertIn(f'Cross-checks: FAIL, the advisor disagrees with itself on {name}', text)

    def test_different_latency_is_a_fail(self):
        self.disagreement(lambda audit: audit['sections']['latency'].update(total_ms=1.0), 'latency_report')

    def test_different_codec_is_a_fail(self):
        self.disagreement(lambda audit: audit['sections']['codec'].update(bitrate_kbps=1), 'codec_report')

    def test_different_lip_sync_is_a_fail(self):
        self.disagreement(lambda audit: audit['sections'].update(lip_sync=None), 'lip_sync_report')

    def test_different_verdict_is_a_fail(self):
        self.disagreement(lambda audit: audit.update(status='warn'), 'verdict')

    def test_unknown_verdict_is_a_fail(self):
        self.disagreement(lambda audit: audit.update(status='great'), 'verdict')

    def test_different_transport_delay_is_a_fail(self):
        real = advisor.budget_chain_latency

        def shifted(spec):
            report = real(spec)
            report['stages']['transport'] += 1
            return report

        with mock.patch.object(advisor, 'budget_chain_latency', side_effect=shifted):
            report = self.report(status='FAIL')
        self.assertIn({'name': 'transport_delay', 'agrees': False}, report['cross_checks'])

    def test_worst(self):
        for statuses, expected in ((['pass'], 'pass'), (['pass', 'warn'], 'warn'), (['fail', 'warn'], 'fail'),
                                   ([], 'fail'), (['pass', 'odd'], 'fail'), ([None], 'fail')):
            with self.subTest(statuses):
                self.assertEqual(cli.worst(statuses), expected)

    def test_no_constants_of_the_formulas_in_the_source(self):
        numbers = {node.value for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8')))
                   if isinstance(node, ast.Constant) and type(node.value) in (int, float)}
        self.assertFalse(numbers & {343, 1000, 125, 45, 200, 220, 250, 2000, 2500, 328, 990})

    def test_no_arithmetic_in_the_source(self):
        """Only sums, which join texts and lists, and the one product that draws the rule above the total."""
        operators = [type(node.op).__name__ for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8')))
                     if isinstance(node, ast.BinOp)]
        self.assertEqual(set(operators) - {'Add', 'Mult'}, set())
        self.assertEqual(operators.count('Mult'), 1)


class Process(Case):
    def test_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run('--json', '--preset', DJ, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(result.stdout, call('--json', '--preset', DJ)[1])

    def test_exit_statuses(self):
        for arguments, code in (((), 0), (('--preset', 'aptx-ll-projector'), 0), (('--preset', DJ_FIR), 1),
                                (('--nope',), 2), (('--list-presets',), 0), (('--help',), 0)):
            with self.subTest(arguments):
                self.assertEqual(run(*arguments).returncode, code)

    def test_same_output_in_two_processes(self):
        self.assertEqual(run('--json').stdout, run('--json').stdout)

    def test_no_files_sockets_or_processes(self):
        """An audit hook sees every open, connection and process, also those of the libraries."""
        guard = ('import runpy, sys\n'
                 'def hook(event, args):\n'
                 '    writes = event == "open" and (set(str(args[1])) & set("wax+") if args[1] else args[2] & 3)\n'
                 '    changes = event.startswith(("socket.", "subprocess.", "shutil.")) or event in (\n'
                 '        "os.system", "os.mkdir", "os.rename", "os.remove", "os.rmdir")\n'
                 '    if writes or changes:\n'
                 '        sys.stderr.write(f"FORBIDDEN {event} {args}\\n")\n'
                 'sys.addaudithook(hook)\n'
                 f'sys.argv = [{str(SCRIPT)!r}] + sys.argv[1:]\n'
                 'runpy.run_path(sys.argv[0], run_name="__main__")\n')
        for arguments in ((), ('--json',), ('--list-presets',)):
            with self.subTest(arguments):
                result = subprocess.run([sys.executable, '-c', guard, *arguments], capture_output=True, text=True,
                                        cwd=ROOT, timeout=60)
                self.assertEqual((result.returncode, result.stderr), (0, ''))

    def test_imports_only_the_standard_library_and_the_advisor(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})

    def test_docstring_examples_run(self):
        joined = cli.__doc__.replace('\\\n', ' ')
        examples = [line.split()[2:] for line in joined.splitlines() if line.startswith('  python3 ')]
        self.assertGreaterEqual(len(examples), 4)
        for arguments in examples:
            with self.subTest(arguments):
                code, out, err = call(*arguments)
                self.assertIn(code, (0, 1))
                self.assertEqual(err, '')


if __name__ == '__main__':
    unittest.main()
