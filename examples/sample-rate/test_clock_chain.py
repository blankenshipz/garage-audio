"""Tests of audit_clock_chain.py. No network, no audio, standard library only; only temporary files are written.

Run from the root of the repository:
    python3 -m unittest examples/sample-rate/test_clock_chain.py -v
"""
import ast
import contextlib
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
SCRIPT = HERE / 'audit_clock_chain.py'

sys.dont_write_bytecode = True     # before the script is loaded
module_spec = importlib.util.spec_from_file_location('audit_clock_chain', SCRIPT)
auditor = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(auditor)    # also puts the root of the repository on sys.path

from garage_audio import sample_rate_advisor as advisor  # noqa: E402

CLEAN, AIRPLAY, UNSYNCED, HIRES, LEGACY = (
    'usb-dac-48k-clean', 'airplay-44k1-to-48k-resample', 'unsynced-dual-clock-fail', 'hires-96k-camilladsp-budget',
    'legacy-16bit-no-dither')
EXPECTED = {CLEAN: ('PASS', 0), AIRPLAY: ('WARN', 0), UNSYNCED: ('FAIL', 1), HIRES: ('PASS', 0), LEGACY: ('WARN', 0)}
SECTIONS = ('sample_rates', 'clock_domains', 'resampler', 'usb_bandwidth', 'bit_depth')


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = auditor.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    """The script in a process of its own."""
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None, start='--preset'):
        """The JSON result, after the checks that hold for every result."""
        code, out, err = call(start, preset, '--json', *arguments)
        self.assertEqual(err, '')
        result = json.loads(out, parse_constant=no_constants)
        self.assertEqual(code, 1 if result['status'] == 'FAIL' else 0)
        self.assertEqual((result['exit_code'], result['ok']), (code, code == 0))
        self.assertEqual(result['status'], result['audit']['status'].upper())
        self.assertEqual(result['audit'], advisor.audit_sample_rate_chain(result['spec']))
        self.assertTrue(all(check['agrees'] is True for check in result['cross_checks'].values()))
        if status:
            self.assertEqual(result['status'], status)
        return result

    def sections(self, *arguments, **options):
        return self.report(*arguments, **options)['audit']['sections']

    def refused(self, *arguments, naming=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)

    def write(self, content):
        """The path of a temporary file."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'spec.json'
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        return path


class Presets(Case):
    def test_clean_passes_without_a_resampler(self):
        audit = self.report(CLEAN, status='PASS')['audit']
        self.assertEqual((audit['violations'], audit['warnings']), ([], []))
        settings = audit['recommended_camilladsp']
        self.assertEqual((settings['samplerate'], settings['chunksize'], settings['target_level']),
                         (48000, 1024, 1024))
        self.assertIsNone(settings['resampler'])
        self.assertIs(settings['enable_rate_adjust'], False)

    def test_clean_bandwidth_and_depth(self):
        audit = self.report(CLEAN)['audit']
        self.assertEqual((audit['bandwidth']['usb_mode'], audit['bandwidth']['total_mbps']), ('uac1', 2.304))
        self.assertEqual(audit['dynamic_range']['effective_snr_db'], 146.24)

    def test_airplay_warns_for_the_ratio_only(self):
        audit = self.report(AIRPLAY, status='WARN')['audit']
        self.assertEqual([issue['check'] for issue in audit['issues']], ['sample_rates'])
        self.assertEqual(len(audit['warnings']), 1)
        self.assertEqual(audit['sections']['sample_rates']['end_to_end']['ratio'], '160/147')
        self.assertEqual(audit['recommended_camilladsp']['resampler'], {'type': 'AsyncSinc', 'profile': 'Balanced'})
        self.assertEqual(audit['dynamic_range']['effective_snr_db'], 98.08)

    def test_airplay_passes_at_its_own_rate(self):
        self.assertIsNone(self.sections(AIRPLAY, '--dac-rate', 44100, status='PASS')['resampler']['resampler'])

    def test_unsynced_fails_for_the_clocks_only(self):
        audit = self.report(UNSYNCED, status='FAIL')['audit']
        self.assertEqual([(issue['check'], issue['severity']) for issue in audit['issues']],
                         [('clock_domains', 'fail')])
        self.assertIn('rate adjust is off', audit['violations'][0])
        clocks = audit['sections']['clock_domains']
        self.assertEqual((clocks['clock_domains'], clocks['enable_rate_adjust'], clocks['target_level'],
                          clocks['adjust_period']), (2, True, 2048, 5))

    def test_unsynced_passes_with_rate_adjust(self):
        resampler = self.sections(UNSYNCED, '--current-rate-adjust', 'on', status='PASS')['resampler']['resampler']
        self.assertEqual(resampler['type'], 'AsyncSinc')

    def test_hires_passes_with_a_tuned_loopback(self):
        audit = self.report(HIRES, status='PASS')['audit']
        settings = audit['recommended_camilladsp']
        self.assertEqual((settings['chunksize'], settings['target_level'], settings['resampler'],
                          settings['enable_rate_adjust']), (2048, 4096, None, True))
        self.assertEqual((audit['bandwidth']['usb_mode'], audit['bandwidth']['total_mbps']), ('uac2', 24.576))

    def test_hires_does_not_fit_uac1(self):
        audit = self.report(HIRES, '--usb-mode', 'uac1', status='FAIL')['audit']
        self.assertIsNone(audit['recommended_camilladsp'])
        self.assertIn('none, because the USB', call('--preset', HIRES, '--usb-mode', 'uac1')[1])

    def test_legacy_warns_for_dither_only(self):
        audit = self.report(LEGACY, status='WARN')['audit']
        self.assertEqual([issue['check'] for issue in audit['sections']['bit_depth']['issues']], ['dither'])
        self.assertEqual(audit['recommended_camilladsp']['dither'], advisor.DITHER_FILTER)

    def test_legacy_passes_with_dither(self):
        self.report(LEGACY, '--dither', 'yes', status='PASS')

    def test_default_preset(self):
        self.assertEqual(auditor.DEFAULT_PRESET, CLEAN)
        self.assertEqual(call(), call('--preset', CLEAN))
        self.assertEqual(call('--json'), call('--preset', CLEAN, '--json'))

    def test_presets_are_covered_and_documented(self):
        self.assertEqual(list(auditor.PRESETS), list(EXPECTED))
        for preset, (status, _) in EXPECTED.items():
            default = ' (default)' if preset == CLEAN else ''
            self.assertIn(f'* {preset}{default}: {status}.', auditor.__doc__)
            self.assertRegex(preset, r'\A[a-z0-9]+(-[a-z0-9]+)+\Z')

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for line, (preset, (status, _)) in zip(out.splitlines(), EXPECTED.items(), strict=True):
            self.assertEqual(line.split()[:2], [preset, status])
            self.assertEqual(line.endswith('(default)'), preset == CLEAN)

    def test_list_presets_json(self):
        code, out, _ = call('--list-presets', '--json')
        listed = {item['preset']: item['status'] for item in json.loads(out)['presets']}
        self.assertEqual((code, listed), (0, {preset: status for preset, (status, _) in EXPECTED.items()}))


class AgainstAdvisor(Case):
    def test_module_is_the_real_one(self):
        self.assertIs(auditor.advisor, advisor)
        self.assertEqual(Path(advisor.__file__).resolve(), ROOT / 'garage_audio' / 'sample_rate_advisor.py')

    def test_field_lists_have_not_drifted(self):
        self.assertEqual(auditor.SECTION_FIELDS, {name: fields for name, (_, fields) in advisor._SECTIONS.items()})

    def test_every_field_has_an_option(self):
        self.assertEqual(set(auditor.OPTIONS), set(advisor._AUDIT_FIELDS))

    def test_choices_are_those_of_the_advisor(self):
        for field, names in {'quality': advisor.QUALITIES, 'capture_type': advisor.CAPTURE_TYPES,
                             'clock_relation': advisor.CLOCK_RELATIONS, 'usb_mode': advisor.USB_MODES,
                             'playback_format': advisor.DEVICE_FORMATS, 'capture_format': advisor.DEVICE_FORMATS,
                             'source_format': advisor.FORMATS, 'internal_format': advisor.INTERNAL_FORMATS}.items():
            with self.subTest(field):
                self.assertEqual(auditor.OPTIONS[field][1]['choices'], tuple(names))

    def test_audit_is_that_of_the_advisor(self):
        for preset, (_, spec) in auditor.PRESETS.items():
            with self.subTest(preset):
                result = self.report(preset)
                self.assertEqual(result['spec'], spec)
                self.assertEqual(result['audit'], advisor.audit_sample_rate_chain(spec))

    def test_direct_calls_equal_the_sections(self):
        for preset, (_, spec) in auditor.PRESETS.items():
            with self.subTest(preset):
                self.assertEqual(auditor.call_directly(spec), advisor.audit_sample_rate_chain(spec)['sections'])

    def test_all_functions_are_called(self):
        names = ('audit_sample_rate_chain', 'analyze_sample_rates', 'plan_clock_domains', 'recommend_resampler',
                 'budget_usb_bandwidth', 'evaluate_bit_depth')
        with contextlib.ExitStack() as stack:
            spies = [stack.enter_context(mock.patch.object(advisor, name, wraps=getattr(advisor, name)))
                     for name in names]
            self.assertEqual(call()[0], 0)
        for name, spy in zip(names, spies, strict=True):
            with self.subTest(name):
                spy.assert_called_once()

    def test_cross_checks_agree_over_a_grid(self):
        seen = set()
        for capture in advisor.CAPTURE_TYPES:
            for source in (44100, 48000, 96000):
                for adjust in ('on', 'off'):
                    for processed in ('yes', 'no'):
                        with self.subTest(capture, source=source, adjust=adjust, processed=processed):
                            seen.add(self.report(LEGACY, '--capture-type', capture, '--source-rate', source,
                                                 '--current-rate-adjust', adjust, '--processed', processed)['status'])
        self.assertLessEqual({'WARN', 'FAIL'}, seen)

    def test_resampling_counts_as_processing(self):
        arguments = ('--processed', 'no', '--source-format', 'S16_LE', '--digital-volume-db', 0)
        self.report(LEGACY, *arguments, status='PASS')
        depth = self.sections(LEGACY, *arguments, '--source-rate', 96000, status='WARN')['bit_depth']
        self.assertIs(depth['inputs']['processed'], True)

    def test_rate_adjust_resampler_counts_as_processing(self):
        depth = self.sections(UNSYNCED, '--processed', 'no')['bit_depth']
        self.assertIs(depth['inputs']['processed'], True)

    def test_module_command_line_agrees_with_printed_spec(self):
        for preset, (_, code) in EXPECTED.items():
            with self.subTest(preset):
                path = self.write(call('--preset', preset, '--print-spec')[1])
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(advisor.main([str(path)]), code)
                self.assertEqual(json.loads(out.getvalue()), self.report(preset)['audit'])


class FailClosed(Case):
    def fails(self, function, change, check):
        genuine = getattr(advisor, function)
        with mock.patch.object(advisor, function, lambda spec: {**genuine(spec), **change}):
            code, out, err = call()
            result = json.loads(call('--json')[1])
        self.assertEqual((code, err), (1, ''))
        self.assertIn(f'[DIFFERS] {check}', out)
        self.assertTrue(out.endswith('\nResult: FAIL\n'))
        self.assertEqual((result['status'], result['ok'], result['exit_code']), ('FAIL', False, 1))
        self.assertIs(result['cross_checks'][check]['agrees'], False)

    def test_sample_rates_differ(self):
        self.fails('analyze_sample_rates', {'conversions': 7}, 'sample_rates')

    def test_clock_domains_differ(self):
        self.fails('plan_clock_domains', {'chunksize': 64}, 'clock_domains')

    def test_resampler_differs(self):
        self.fails('recommend_resampler', {'resampler': {'type': 'Synchronous'}}, 'resampler')

    def test_usb_differs(self):
        self.fails('budget_usb_bandwidth', {'total_mbps': 1.0}, 'usb_bandwidth')

    def test_bit_depth_differs(self):
        self.fails('evaluate_bit_depth', {'effective_snr_db': 1.0}, 'bit_depth')

    def test_verdict_differs(self):
        self.fails('audit_sample_rate_chain', {'status': 'warn'}, 'verdict')

    def test_settings_differ(self):
        self.fails('audit_sample_rate_chain', {'recommended_camilladsp': None}, 'recommended_camilladsp')

    def test_section_refused_by_the_audit_only(self):
        genuine = advisor.audit_sample_rate_chain
        with mock.patch.object(advisor, 'audit_sample_rate_chain', lambda spec: {
                **genuine(spec), 'sections': {**genuine(spec)['sections'], 'resampler': None}}):
            code, out, _ = call()
        self.assertEqual(code, 1)
        self.assertIn('No figures', out)


class Overrides(Case):
    def same(self, option, text, field, value, preset=CLEAN):
        """The option changes exactly this field of the spec."""
        spec = {**auditor.PRESETS[preset][1], field: value}
        self.assertNotEqual(auditor.PRESETS[preset][1].get(field), value)
        result = self.report(preset, option, text)
        self.assertEqual(result['spec'], spec)
        self.assertIs(type(result['spec'][field]), type(value))
        self.assertEqual(result['overrides'], {field: value})

    def test_source_rate(self):
        self.same('--source-rate', 96000, 'source_rate_hz', 96000)

    def test_dac_rate(self):
        self.same('--dac-rate', 96000, 'dac_rate_hz', 96000)

    def test_processing_rate(self):
        self.same('--processing-rate', 96000, 'processing_rate_hz', 96000)
        self.report(CLEAN, '--processing-rate', 96000, status='WARN')

    def test_processing_rate_follows_the_dac(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                rates = self.sections(preset, '--dac-rate', 192000)['sample_rates']
                self.assertEqual(rates['inputs']['processing_rate_hz'], 192000)

    def test_stage_rate(self):
        self.same('--stage-rate', 44100, 'stage_rates_hz', [44100])

    def test_stage_rates_keep_their_order(self):
        rates = self.sections(AIRPLAY, '--stage-rate', 48000, '--stage-rate', 44100, status='WARN')['sample_rates']
        self.assertEqual(rates['inputs']['stage_rates_hz'], [48000, 44100])
        self.assertEqual((rates['conversions'], rates['capture_rate_hz']), (3, 44100))

    def test_quality(self):
        self.same('--quality', 'fast', 'quality', 'fast')
        profile = self.sections(AIRPLAY, '--quality', 'accurate')['resampler']['resampler']['profile']
        self.assertEqual(profile, 'Accurate')

    def test_capture_type(self):
        for name in advisor.CAPTURE_TYPES:
            if name != 'streamer':
                with self.subTest(name):
                    self.same('--capture-type', name, 'capture_type', name)

    def test_same_device(self):
        self.same('--same-device', '--json', 'same_device', True)
        self.report(UNSYNCED, '--same-device', status='PASS')

    def test_no_same_device(self):
        self.same('--no-same-device', '--json', 'same_device', False)
        self.report(UNSYNCED, '--same-device', '--no-same-device', status='FAIL')

    def test_clock_relation(self):
        self.same('--clock-relation', 'independent', 'clock_relation', 'independent')
        self.report(UNSYNCED, '--clock-relation', 'shared', status='PASS')

    def test_current_rate_adjust(self):
        self.same('--current-rate-adjust', 'on', 'current_enable_rate_adjust', True)
        self.same('--current-rate-adjust', 'off', 'current_enable_rate_adjust', False, preset=HIRES)
        self.report(CLEAN, '--current-rate-adjust', 'on', status='WARN')
        self.report(HIRES, '--current-rate-adjust', 'off', status='FAIL')

    def test_base_chunksize(self):
        self.same('--base-chunksize', 512, 'base_chunksize', 512)
        self.assertEqual(self.sections(HIRES, '--base-chunksize', 512)['clock_domains']['chunksize'], 1024)

    def test_usb_mode(self):
        for name in ('uac1', 'uac2', 'none'):
            with self.subTest(name):
                self.same('--usb-mode', name, 'usb_mode', name)
        self.assertIn('Not judged: no USB.', call('--usb-mode', 'none')[1])

    def test_channels(self):
        self.same('--playback-channels', 8, 'playback_channels', 8)
        self.same('--capture-channels', 2, 'capture_channels', 2)

    def test_formats(self):
        self.same('--source-format', 'F64_LE', 'source_format', 'F64_LE')
        self.same('--internal-format', 'F32_LE', 'internal_format', 'F32_LE')
        self.same('--playback-format', 'S32_LE', 'playback_format', 'S32_LE')
        self.same('--capture-format', 'S16_LE', 'capture_format', 'S16_LE')

    def test_processed(self):
        self.same('--processed', 'no', 'processed', False)

    def test_dither(self):
        self.same('--dither', 'yes', 'dither', True)

    def test_digital_volume(self):
        self.same('--digital-volume-db', -20, 'digital_volume_db', -20.0)
        self.same('--digital-volume-db=-20', '--json', 'digital_volume_db', -20.0)
        depth = self.sections(LEGACY, '--digital-volume-db', -30)['bit_depth']
        self.assertEqual(depth['effective_snr_db'], 68.08)

    def test_presets_stay_unchanged(self):
        before = json.dumps(auditor.PRESETS)
        call('--stage-rate', 44100, '--dither', 'yes', '--dac-rate', 96000)
        self.assertEqual(json.dumps(auditor.PRESETS), before)


class SpecFile(Case):
    def test_spec_file_equals_the_preset(self):
        for preset, (status, _) in EXPECTED.items():
            with self.subTest(preset):
                result = self.report(self.write(auditor.PRESETS[preset][1]), start='--spec', status=status)
                self.assertIsNone(result['preset'])
                self.assertEqual(result['audit'], self.report(preset)['audit'])

    def test_overrides_apply_to_the_file(self):
        path = self.write(auditor.PRESETS[UNSYNCED][1])
        self.report(path, '--current-rate-adjust', 'on', start='--spec', status='PASS')

    def test_null_is_not_given(self):
        path = self.write({**auditor.PRESETS[CLEAN][1], 'quality': None, 'stage_rates_hz': None})
        self.report(path, start='--spec', status='PASS')
        self.assertEqual(call('--spec', path)[0], 0)

    def test_unreadable_files(self):
        self.refused('--spec', HERE / 'does-not-exist.json', naming='cannot read')
        self.refused('--spec', HERE, naming='cannot read')

    def test_files_that_are_no_json_object(self):
        for content in ('', '{', '[]', '3', 'null', '"text"', '[' * 100000, '{"dither": true, "dither": false}'):
            with self.subTest(content[:20]):
                self.refused('--spec', self.write(content), naming='--spec: ')

    def test_file_too_large(self):
        self.refused('--spec', self.write(' ' * (advisor.MAX_BYTES + 1)), naming='larger')

    def test_invalid_values_in_a_file(self):
        good = auditor.PRESETS[CLEAN][1]
        for field, value in (('source_rate_hz', 48000.0), ('dac_rate_hz', '48000'), ('dac_rate_hz', True),
                             ('dither', 1), ('processed', 'yes'), ('stage_rates_hz', 48000), ('capture_type', 'tape'),
                             ('digital_volume_db', float('nan')), ('digital_volume_db', float('inf')),
                             ('source_format', None), ('bogus', 1)):
            with self.subTest(field, value=value):
                self.refused('--spec', self.write({**good, field: value}), naming=field)

    def test_empty_object(self):
        self.refused('--spec', self.write({}), naming='empty')

    def test_unknown_field_keeps_the_field_names(self):
        path = self.write({**auditor.PRESETS[CLEAN][1], 'bogus': 1})
        self.refused('--spec', path, '--dac-rate', 96000, naming='dac_rate_hz')


class Boundaries(Case):
    def edges(self, option, field, lowest, highest):
        for value in (lowest, highest):
            with self.subTest(option, value=value):
                self.assertEqual(self.report(CLEAN, option, value)['spec'][field], value)
        for value in (lowest - 1, highest + 1):
            with self.subTest(option, value=value):
                self.refused(option, value, naming=f'{option}: must be')

    def test_source_rate(self):
        self.edges('--source-rate', 'source_rate_hz', 8000, 768000)

    def test_dac_rate(self):
        self.edges('--dac-rate', 'dac_rate_hz', 8000, 768000)

    def test_processing_rate(self):
        self.edges('--processing-rate', 'processing_rate_hz', 8000, 768000)

    def test_stage_rate(self):
        for value in (8000, 768000):
            self.report(CLEAN, '--stage-rate', value, status='WARN')
        for value in (7999, 768001):
            self.refused('--stage-rate', 48000, '--stage-rate', value, naming='--stage-rate: must be')

    def test_number_of_stages(self):
        self.report(CLEAN, *('--stage-rate', 48000) * advisor.MAX_STAGES, status='PASS')
        self.refused(*('--stage-rate', 48000) * (advisor.MAX_STAGES + 1), naming='at most 8')

    def test_base_chunksize(self):
        self.edges('--base-chunksize', 'base_chunksize', 64, 8192)

    def test_channels(self):
        self.edges('--playback-channels', 'playback_channels', 1, 64)
        self.edges('--capture-channels', 'capture_channels', 0, 64)

    def test_digital_volume(self):
        self.edges('--digital-volume-db', 'digital_volume_db', -150, 0)

    def test_limits_are_those_of_the_advisor(self):
        self.assertEqual(set(advisor.RATE_LIMITS.values()), {(8000, 768000)})
        self.assertEqual(advisor.CLOCK_LIMITS['base_chunksize'], (64, 8192))


class Refusals(Case):
    def test_not_finite(self):
        for value in ('nan', 'inf', '-inf', '1e999'):
            with self.subTest(value):
                self.refused(f'--digital-volume-db={value}', naming='finite')

    def test_not_whole(self):
        for value in ('48000.5', 'nan', 'inf', '48k', ''):
            with self.subTest(value):
                self.refused('--source-rate', value, naming='whole number')

    def test_huge_number(self):
        self.refused('--dac-rate', '9' * 30, naming='--dac-rate')
        self.refused('--dac-rate', '9' * 5000, naming='--dac-rate')

    def test_unknown_words(self):
        for option in ('--preset', '--capture-type', '--clock-relation', '--quality', '--usb-mode', '--source-format',
                       '--internal-format', '--playback-format', '--capture-format', '--processed', '--dither',
                       '--current-rate-adjust'):
            with self.subTest(option):
                self.refused(option, 'bogus', naming=f'{option}: invalid choice')

    def test_formats_only_where_they_fit(self):
        self.refused('--playback-format', 'F64_LE', naming='--playback-format')
        self.refused('--internal-format', 'S32_LE', naming='--internal-format')

    def test_unknown_option_and_missing_value(self):
        self.refused('--bogus', naming='--bogus')
        self.refused('--dac', 48000, naming='--dac')       # no abbreviations
        self.refused('--dac-rate', naming='expected one argument')
        self.refused('extra', naming='extra')

    def test_line_break_in_an_argument(self):
        self.refused('--preset', 'one\ntwo')
        self.refused('--bo\ngus')

    def test_contradicting_clocks(self):
        self.refused('--same-device', '--clock-relation', 'independent', naming='--clock-relation')
        self.refused('--preset', HIRES, '--same-device', naming='--same-device')

    def test_exclusive_options(self):
        self.refused('--preset', CLEAN, '--list-presets', naming='not allowed')
        self.refused('--preset', CLEAN, '--spec', 'x.json', naming='not allowed')

    def test_list_presets_takes_no_values(self):
        self.refused('--list-presets', '--dac-rate', 48000, naming='--dac-rate')
        self.refused('--list-presets', '--print-spec', naming='--print-spec')

    def test_invalid_values_are_refused_in_every_mode(self):
        for mode in ('--json', '--print-spec'):
            with self.subTest(mode):
                self.refused(mode, '--dac-rate', 1, naming='--dac-rate')


class Output(Case):
    def test_json_schema_is_stable(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                result = self.report(preset)
                self.assertEqual(list(result), [
                    'schema_version', 'preset', 'description', 'applied', 'status', 'ok', 'exit_code', 'overrides',
                    'spec', 'audit', 'cross_checks', 'safety_note'])
                self.assertEqual((result['schema_version'], result['preset'], result['applied']), (1, preset, False))
                self.assertEqual(tuple(result['audit']['sections']), SECTIONS)
                self.assertEqual(tuple(result['cross_checks']), (*SECTIONS, 'verdict', 'recommended_camilladsp'))
                for check in result['cross_checks'].values():
                    self.assertEqual(set(check), {'agrees', 'audit', 'direct'})

    def test_print_spec(self):
        for preset, (_, spec) in auditor.PRESETS.items():
            with self.subTest(preset):
                code, out, err = call('--preset', preset, '--print-spec')
                self.assertEqual((code, json.loads(out), err), (0, spec, ''))

    def test_print_spec_with_overrides(self):
        spec = json.loads(call('--print-spec', '--stage-rate', 44100, '--dither', 'yes')[1])
        self.assertEqual(spec, {**auditor.PRESETS[CLEAN][1], 'stage_rates_hz': [44100], 'dither': True})

    def test_text_has_the_findings_of_the_audit(self):
        for preset, (status, expected) in EXPECTED.items():
            with self.subTest(preset):
                (code, out, err), audit = call('--preset', preset), self.report(preset)['audit']
                self.assertEqual((code, err), (expected, ''))
                self.assertIn(f'\nStatus: {status}\n', out)
                self.assertTrue(out.endswith(f'\nResult: {status}\n'))
                for check in audit['checks']:
                    self.assertIn(f"[{check['status'].upper()}] {check['name']}: {check['message']}", out)
                for item in (*audit['violations'], *audit['warnings'], *audit['recommendations']):
                    self.assertIn(f'  - {item}\n', out)
                self.assertIn(advisor.SAFETY_NOTE, out)
                self.assertEqual(out.count('[AGREES]'), 7)
                self.assertNotIn('[DIFFERS]', out)

    def test_text_shows_the_figures(self):
        out = call('--preset', HIRES)[1]
        for text in (auditor.PRESETS[HIRES][0], '96000 Hz', '2048 frames, 21.3 ms', '4096 frames, 42.7 ms', '5 s',
                     '24.576 Mbit/s', '> uac2  PASS', '146.24 dB, limited by: source', 'chunksize:'):
            with self.subTest(text):
                self.assertIn(text, out)

    def test_text_shows_each_conversion(self):
        self.assertRegex(call('--preset', AIRPLAY)[1],
                         r'\n  source > processing +44100 Hz +48000 Hz  160/147 +non_integer\n')

    def test_given_values_are_marked(self):
        self.assertEqual(call('--dac-rate', 96000, '--dither', 'yes')[1].count('(given)'), 2)
        self.assertNotIn('(given)', call()[1])

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for option in ('--preset', '--spec', '--list-presets', '--json', '--print-spec', '--no-same-device',
                       *(entry[0] for entry in auditor.OPTIONS.values())):
            with self.subTest(option):
                self.assertIn(option, out)
                self.assertIn(option, auditor.__doc__)

    def test_no_host_values(self):
        texts = [SCRIPT.read_text(encoding='utf-8'), *(call('--preset', preset)[1] for preset in EXPECTED)]
        for text in texts:
            self.assertNotRegex(text, r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
            self.assertNotRegex(text, r'(?i)/home/|\.local\b|\bhw:|password|token|api.?key')

    def test_script_imports_only_what_it_needs(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})


class Process(Case):
    def test_exit_status_of_every_preset(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = run('--preset', preset)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertTrue(done.stdout.endswith(f'\nResult: {status}\n'))

    def test_works_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((done.returncode, json.loads(done.stdout)['status']), (0, 'PASS'))

    def test_invalid_input(self):
        for arguments in (('--dac-rate', 7999), ('--preset', 'bogus'), ('--digital-volume-db', 'nan')):
            with self.subTest(arguments):
                done = run(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_help_and_list(self):
        for option in ('--help', '--list-presets'):
            done = run(option)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertTrue(done.stdout)

    def test_printed_spec_piped_into_the_advisor(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.sample_rate_advisor'], cwd=ROOT, text=True,
                              input=run('--preset', UNSYNCED, '--print-spec').stdout, capture_output=True, timeout=60)
        self.assertEqual((done.returncode, json.loads(done.stdout)['status']), (1, 'fail'))


if __name__ == '__main__':
    unittest.main()
