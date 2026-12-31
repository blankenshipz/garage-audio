#!/usr/bin/env python3
"""Tests of diagnose_network_audio.py. Standard library only.

  python3 -m unittest examples/network-audio/test_network_audio_example.py -v

What the script prints is compared with what the advisor returns for the same inputs.
"""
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
SCRIPT = ROOT / 'examples' / 'network-audio' / 'diagnose_network_audio.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import network_audio_advisor as advisor  # noqa: E402

WIRED, DETACHED, CONGESTED = 'wired-gigabit', 'detached-garage-weak-wifi', 'congested-24ghz-shop'
EXPECTED = {WIRED: ('pass', 0), DETACHED: ('fail', 1), CONGESTED: ('warn', 0)}
FUNCTIONS = {'wifi_link': 'evaluate_wifi_link', 'stream_bandwidth': 'plan_stream_bandwidth',
             'jitter_buffer': 'evaluate_jitter_buffer'}

spec = importlib.util.spec_from_file_location('diagnose_network_audio', SCRIPT)
diagnose = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnose)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@functools.cache
def output(*args):
    """The stdout of a run that gives a diagnosis; the exit status has to be 0 or 1."""
    result = run(*args)
    if result.returncode not in (0, 1) or result.stderr:
        raise AssertionError(f'exit {result.returncode}: {result.stderr}')
    return result.stdout


def data(preset, *args):
    return json.loads(output('--preset', preset, '--format', 'json', *args))


def words(text):
    """Without the line breaks of the table."""
    return ' '.join(text.split())


class Presets(unittest.TestCase):
    def check_preset(self, preset):
        status, code = EXPECTED[preset]
        for fmt in ('table', 'json'):
            result = run('--preset', preset, '--format', fmt)
            self.assertEqual((result.returncode, result.stderr), (code, ''), fmt)
        self.assertEqual(json.loads(result.stdout)['overall_status'], status)

    def test_wired_gigabit_passes_with_exit_0(self):
        self.check_preset(WIRED)

    def test_detached_garage_fails_with_exit_1(self):
        self.check_preset(DETACHED)

    def test_congested_shop_warns_with_exit_0(self):
        self.check_preset(CONGESTED)

    def test_detached_garage_fails_for_signal_loss_and_buffer(self):
        results = data(DETACHED)['results']
        self.assertLess(results['wifi_link']['rssi_dbm'], advisor.MIN_RSSI_DBM)
        self.assertLess(results['wifi_link']['snr_db'], advisor.MIN_SNR_DB)
        failed = {check['name'] for check in results['jitter_buffer']['checks'] if check['status'] == 'fail'}
        self.assertEqual(failed, {'packet_loss', 'buffer_size'})

    def test_congested_shop_is_2_4_ghz_with_bluetooth_and_emi(self):
        wifi = data(CONGESTED)['results']['wifi_link']
        self.assertEqual(wifi['inputs']['band_ghz'], 2.4)
        self.assertEqual(wifi['emi_noise_penalty_db'], advisor.EMI_NOISE_PENALTY_DB)
        self.assertIn('Bluetooth shares the 2.4 GHz band and can cause dropouts.', wifi['warnings'])

    def test_wired_gigabit_is_the_default(self):
        self.assertEqual(output(), output('--preset', WIRED))

    def test_list_presets(self):
        result = run('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split(':')[0] for line in result.stdout.splitlines()], list(EXPECTED))


class Json(unittest.TestCase):
    def test_results_equal_direct_advisor_calls(self):
        for preset in EXPECTED:
            report = data(preset)
            self.assertEqual(set(report['results']), set(FUNCTIONS))
            for section, function in FUNCTIONS.items():
                with self.subTest(preset=preset, section=section):
                    self.assertEqual(report['inputs'][section], diagnose.PRESETS[preset][section])
                    self.assertEqual(report['results'][section],
                                     getattr(advisor, function)(diagnose.PRESETS[preset][section]))

    def test_audits_are_ok_and_equal_direct_calls(self):
        for preset in EXPECTED:
            report = data(preset)
            for section, function in FUNCTIONS.items():
                with self.subTest(preset=preset, section=section):
                    self.assertIs(report['audits'][section]['ok'], True)
                    self.assertEqual(report['audits'][section], advisor.audit_network_audio_plan(
                        {'function': function, 'payload': report['inputs'][section]}, report['results'][section]))

    def test_top_level_fields(self):
        report = data(CONGESTED)
        self.assertEqual((report['schema_version'], report['preset'], report['overrides']), (1, CONGESTED, {}))
        self.assertIsNone(report['measured_rssi_check'])
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_clock_drift_is_stated_as_not_modelled(self):
        self.assertIn('Clock drift between rooms is not modelled', data(WIRED)['clock_drift_note'])

    def test_overall_is_the_worst_status(self):
        for args in ((WIRED,), (DETACHED,), (CONGESTED,), (WIRED, '--packet-loss-pct', '1'),
                     (WIRED, '--buffer-ms', '10'), (CONGESTED, '--rssi-dbm', '-90')):
            report = data(*args)
            statuses = [result['status'] for result in report['results'].values()]
            if report['measured_rssi_check']:
                statuses.append(report['measured_rssi_check']['status'])
            expected = next(status for status in ('fail', 'warn', 'pass') if status in statuses)
            with self.subTest(args=args):
                self.assertEqual(report['overall_status'], expected)


class Table(unittest.TestCase):
    def test_sections_with_their_status(self):
        for preset, (status, _) in EXPECTED.items():
            text, results = output('--preset', preset), data(preset)['results']
            with self.subTest(preset=preset):
                self.assertIn(f'OVERALL STATUS: {status.upper()}\n', text)
                for title, section in (('Wi-Fi RF link (estimate)', 'wifi_link'),
                                       ('Stream bandwidth', 'stream_bandwidth'), ('Jitter buffer', 'jitter_buffer')):
                    self.assertIn(f"\n{title}: {results[section]['status'].upper()}\n", text)

    def test_every_finding_and_recommendation_is_shown(self):
        for preset in EXPECTED:
            text = words(output('--preset', preset))
            for result in data(preset)['results'].values():
                for message in result['violations'] + result['warnings'] + result['recommendations']:
                    with self.subTest(preset=preset, message=message):
                        self.assertIn(words(message), text)

    def test_key_figures(self):
        text, results = words(output('--preset', DETACHED)), data(DETACHED)['results']
        for figure in (f"Estimated RSSI {results['wifi_link']['rssi_dbm']:.2f} dBm",
                       f"Estimated SNR {results['wifi_link']['snr_db']:.2f} dB",
                       f"Utilization {results['stream_bandwidth']['utilization_pct']:.2f} %",
                       f"Minimum safe buffer {results['jitter_buffer']['min_safe_buffer_ms']:g} ms",
                       f"Recommended buffer {results['jitter_buffer']['recommended_buffer_ms']} ms"):
            self.assertIn(figure, text)

    def test_notes_and_audits(self):
        for preset in EXPECTED:
            text = words(output('--preset', preset))
            with self.subTest(preset=preset):
                self.assertIn('ILLUSTRATIVE ASSUMPTIONS', text)
                self.assertIn('Clock drift between rooms is not modelled', text)
                self.assertIn('planning figures, not measurements', text)
                self.assertEqual(text.count('Audit ok yes'), 3)

    def test_wired_note_only_for_a_wired_link(self):
        note = 'this Wi-Fi link does not carry them'
        self.assertIn(note, words(output('--preset', WIRED)))
        self.assertNotIn(note, words(output('--preset', CONGESTED)))
        self.assertNotIn(note, words(output('--preset', WIRED, '--link-type', 'wifi_5')))

    def test_throughput_of_a_preset_is_not_called_measured(self):
        self.assertIn('10 Mbps (assumed reading of the preset)', output('--preset', DETACHED))
        self.assertIn('9 Mbps (measured)', output('--preset', DETACHED, '--measured-throughput-mbps', '9'))
        self.assertIn('900 Mbps (planning table of the advisor)', output('--preset', WIRED))

    def test_overrides_are_listed(self):
        text = output('--rssi-dbm', '-60', '--obstacles', 'none', '--shop-emi')
        for line in ('  rssi_dbm = -60.0\n', '  obstacles = none\n', '  shop_emi = yes\n'):
            self.assertIn(line, text)


class MeasuredRssi(unittest.TestCase):
    def check(self, rssi, status, preset=WIRED, *args):
        report = data(preset, '--rssi-dbm', str(rssi), *args)
        found = report['measured_rssi_check']
        self.assertEqual(found['status'], status)
        self.assertEqual(found['measured_rssi_dbm'], rssi)
        noise = report['results']['wifi_link']['effective_noise_floor_dbm']
        self.assertAlmostEqual(found['measured_snr_db'], rssi - noise, places=6)
        return report

    def test_strong_signal_passes(self):
        self.assertEqual(self.check(-50, 'pass')['overall_status'], 'pass')

    def test_medium_signal_warns(self):
        self.assertEqual(self.check(-70, 'warn')['overall_status'], 'warn')

    def test_weak_signal_fails_with_exit_1(self):
        self.check(-80, 'fail')
        self.assertEqual(run('--rssi-dbm', '-80').returncode, 1)

    def test_limits_are_those_of_the_advisor(self):
        quiet = ('--noise-floor-dbm', '-120')       # so that only the RSSI decides
        self.check(advisor.TARGET_RSSI_DBM, 'pass', WIRED, *quiet)
        self.check(advisor.TARGET_RSSI_DBM - 0.001, 'warn', WIRED, *quiet)
        self.check(advisor.MIN_RSSI_DBM, 'warn', WIRED, *quiet)
        self.check(advisor.MIN_RSSI_DBM - 0.001, 'fail', WIRED, *quiet)

    def test_snr_limits_are_those_of_the_advisor(self):
        noise = ('--noise-floor-dbm', '-60')        # so that only the SNR decides
        self.check(-60 + advisor.TARGET_SNR_DB, 'pass', WIRED, *noise)
        self.check(-60 + advisor.TARGET_SNR_DB - 0.001, 'warn', WIRED, *noise)
        self.check(-60 + advisor.MIN_SNR_DB, 'warn', WIRED, *noise)
        self.check(-60 + advisor.MIN_SNR_DB - 0.001, 'fail', WIRED, *noise)

    def test_verdict_matches_the_advisor_at_the_same_signal(self):
        # The transmit power is chosen so that the advisor itself arrives at the RSSI.
        base = {'band_ghz': 5, 'distance_m': 6, 'tx_power_dbm': 0}
        at_zero = advisor.evaluate_wifi_link(base)['rssi_dbm']
        for rssi in (-85, -76, -74, -68, -66, -64, -40):
            for noise in (-92, -88, -80):
                direct = advisor.evaluate_wifi_link(
                    {**base, 'tx_power_dbm': rssi - at_zero, 'noise_floor_dbm': noise})
                self.assertAlmostEqual(direct['rssi_dbm'], rssi, places=5)
                with self.subTest(rssi=rssi, noise=noise):
                    self.assertEqual(diagnose.check_measured_rssi(rssi, direct)['status'], direct['status'])

    def test_shop_emi_lowers_the_measured_snr(self):
        quiet, loud = self.check(-62, 'pass'), self.check(-62, 'warn', WIRED, '--shop-emi')
        self.assertEqual(quiet['measured_rssi_check']['measured_snr_db']
                         - loud['measured_rssi_check']['measured_snr_db'], advisor.EMI_NOISE_PENALTY_DB)

    def test_advisor_result_is_not_altered(self):
        self.assertEqual(self.check(-80, 'fail')['results'], data(WIRED)['results'])

    def test_good_reading_does_not_hide_a_failed_estimate(self):
        self.assertEqual(self.check(-50, 'pass', DETACHED)['overall_status'], 'fail')

    def test_table_labels_it_as_measured_override(self):
        text = words(output('--rssi-dbm', '-80'))
        self.assertIn('Measured RSSI (override): FAIL', text)
        self.assertIn('Measured override, judged by this script with the thresholds of the advisor', text)
        self.assertIn('The measured signal (RSSI) is -80 dBm, below the minimum of -75 dBm.', text)
        self.assertNotIn('Measured RSSI (override)', output('--preset', WIRED))


class Overrides(unittest.TestCase):
    def check(self, args, section, changes, preset=WIRED):
        """The section is what the advisor gives for the changed payload, and the others stay as they are."""
        report, before = data(preset, *args), data(preset)
        payload = {**diagnose.PRESETS[preset][section], **changes}
        self.assertEqual(report['inputs'][section], payload)
        self.assertEqual(report['results'][section], getattr(advisor, FUNCTIONS[section])(payload))
        self.assertNotEqual(report['results'][section], before['results'][section])
        self.assertTrue(all(audit['ok'] for audit in report['audits'].values()))
        for other in set(FUNCTIONS) - {section}:
            self.assertEqual(report['results'][other], before['results'][other])
        return report

    def test_jitter(self):
        report = self.check(('--jitter-ms', '50'), 'jitter_buffer', {'jitter_p99_ms': 50})
        self.assertEqual(report['overall_status'], 'fail')

    def test_rtt(self):
        self.check(('--rtt-ms', '40'), 'jitter_buffer', {'rtt_ms': 40})

    def test_packet_loss(self):
        for loss, status in ((0.4, 'pass'), (0.5, 'warn'), (2, 'fail')):
            report = self.check(('--packet-loss-pct', str(loss)), 'jitter_buffer', {'packet_loss_pct': loss})
            self.assertEqual(report['overall_status'], status)

    def test_buffer(self):
        report = self.check(('--buffer-ms', '70'), 'jitter_buffer', {'configured_buffer_ms': 70})
        self.assertEqual(report['overall_status'], 'warn')

    def test_no_multi_room_sync(self):
        report = self.check(('--no-multi-room-sync',), 'jitter_buffer', {'multi_room_sync': False})
        self.assertEqual(report['results']['jitter_buffer']['buffer_floor_ms'], advisor.SINGLE_FLOOR_MS)

    def test_distance(self):
        self.check(('--distance-m', '40'), 'wifi_link', {'distance_m': 40})

    def test_band(self):
        self.check(('--band-ghz', '6'), 'wifi_link', {'band_ghz': 6})

    def test_noise_floor(self):
        self.check(('--noise-floor-dbm', '-70'), 'wifi_link', {'noise_floor_dbm': -70})

    def test_obstacles(self):
        report = self.check(('--obstacles', 'metal_garage_door, brick,brick'), 'wifi_link',
                            {'obstacles': ['metal_garage_door', 'brick', 'brick']})
        self.assertEqual(report['results']['wifi_link']['obstacle_loss_db'], 50)

    def test_no_obstacles(self):
        self.check(('--obstacles', 'none'), 'wifi_link', {'obstacles': []}, DETACHED)

    def test_bluetooth_and_emi_can_be_turned_off(self):
        self.check(('--no-bluetooth', '--no-shop-emi'), 'wifi_link',
                   {'bluetooth_coexistence': False, 'shop_emi_risk': False}, CONGESTED)

    def test_codec_and_zones(self):
        self.check(('--codec', 'opus_256', '--zone-count', '8'), 'stream_bandwidth',
                   {'codec': 'opus_256', 'zone_count': 8}, CONGESTED)

    def test_measured_throughput(self):
        report = self.check(('--measured-throughput-mbps', '15'), 'stream_bandwidth',
                            {'measured_throughput_mbps': 15})
        self.assertEqual(report['overall_status'], 'fail')

    def test_link_type_drops_the_throughput_of_the_old_link(self):
        stream = data(CONGESTED, '--link-type', 'moca')['results']['stream_bandwidth']
        self.assertEqual(stream['practical_throughput_mbps'], advisor.PRACTICAL_THROUGHPUT_MBPS['moca'])
        stream = data(CONGESTED, '--link-type', 'moca', '--measured-throughput-mbps', '77')['results'][
            'stream_bandwidth']
        self.assertEqual((stream['practical_throughput_mbps'], stream['throughput_source']), (77, 'measured'))

    def test_sample_rate_goes_to_stream_and_buffer(self):
        report = data(WIRED, '--sample-rate-hz', '96000')
        for section in ('stream_bandwidth', 'jitter_buffer'):
            payload = {**diagnose.PRESETS[WIRED][section], 'sample_rate_hz': 96000}
            self.assertEqual(report['results'][section], getattr(advisor, FUNCTIONS[section])(payload))

    def test_a_wire_and_a_better_network_rescue_the_detached_garage(self):
        report = data(DETACHED, '--link-type', 'moca', '--obstacles', 'none', '--packet-loss-pct', '0',
                      '--jitter-ms', '2', '--rtt-ms', '3')
        self.assertEqual(report['overall_status'], 'pass')

    def test_presets_are_not_changed_by_overrides(self):
        before = json.dumps(diagnose.PRESETS)
        diagnose.diagnose(WIRED, {'jitter_ms': 99.0, 'link_type': 'wifi_4', 'obstacles': ['brick']}, -80.0)
        self.assertEqual(json.dumps(diagnose.PRESETS), before)


class Refusals(unittest.TestCase):
    NUMBERS = ('--rssi-dbm', '--noise-floor-dbm', '--band-ghz', '--distance-m', '--zone-count',
               '--measured-throughput-mbps', '--sample-rate-hz', '--jitter-ms', '--rtt-ms', '--packet-loss-pct',
               '--buffer-ms')

    def refused(self, *args):
        result = run(*args)
        self.assertEqual(result.returncode, 2, args)
        self.assertEqual(result.stdout, '')
        self.assertTrue(result.stderr.startswith('error: '), result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertNotIn('Traceback', result.stderr)
        return result.stderr

    def refused_in_process(self, *args):
        """As refused(), but without a new process, for the many combinations."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                diagnose.main(list(args))
        self.assertEqual((caught.exception.code, out.getvalue()), (2, ''))
        self.assertTrue(err.getvalue().startswith('error: '), err.getvalue())

    def test_nan(self):
        self.refused('--rssi-dbm', 'nan')
        self.refused('--jitter-ms', 'NaN')

    def test_infinity(self):
        self.refused('--jitter-ms', 'inf')
        self.refused('--distance-m', 'Infinity')

    def test_negative_infinity(self):
        self.refused('--rssi-dbm', '-inf')
        self.refused('--rssi-dbm=-inf')

    def test_overflow_to_infinity(self):
        self.refused('--buffer-ms', '1e999')
        self.refused('--rssi-dbm=-1e999')

    def test_text(self):
        self.refused('--jitter-ms', 'abc')
        self.refused('--zone-count', 'two')

    def test_every_number_refuses_what_is_not_finite_or_no_number(self):
        for option in self.NUMBERS:
            for value in ('nan', 'NaN', '-nan', 'inf', '-inf', 'Infinity', '-Infinity', '1e999', 'abc', '', ' 5', '1_0',
                          '0x10', '\u0665'):
                with self.subTest(option=option, value=value):
                    self.refused_in_process(f'{option}={value}')

    def test_out_of_range(self):
        for option, values in {
                '--rssi-dbm': ('1', '65', '-120.1'), '--noise-floor-dbm': ('-121', '-19'),
                '--band-ghz': ('3', '0', '60'),
                '--distance-m': ('0', '-1', '1001'), '--zone-count': ('0', '65', '-1', '1.5'),
                '--measured-throughput-mbps': ('0', '-5', '100001'), '--sample-rate-hz': ('44099', '192001'),
                '--jitter-ms': ('-1', '10001'), '--rtt-ms': ('-1', '10001'), '--packet-loss-pct': ('-0.1', '100.1'),
                '--buffer-ms': ('0', '-1', '100001')}.items():
            for value in values:
                with self.subTest(option=option, value=value):
                    self.refused_in_process(f'{option}={value}')

    def test_out_of_range_in_a_process(self):
        self.assertIn('--packet-loss-pct', self.refused('--packet-loss-pct', '101'))
        self.assertIn('--distance-m', self.refused('--distance-m', '-3'))

    def test_unknown_choices(self):
        for option in ('--preset', '--format', '--codec', '--link-type'):
            with self.subTest(option=option):
                self.assertIn(option, self.refused(option, 'spaceship'))

    def test_unknown_obstacles(self):
        self.assertIn('spaceship', self.refused('--obstacles', 'brick,spaceship'))
        for value in ('', ',', 'brick,', 'none,brick', 'Brick'):
            with self.subTest(value=value):
                self.refused_in_process(f'--obstacles={value}')

    def test_refusal_of_the_advisor_exits_2(self):
        too_many = advisor.OBSTACLE_COUNT[1] + 1    # only the advisor checks the count
        self.assertIn('the total of drywall', self.refused('--obstacles', ','.join(['drywall'] * too_many)))
        error = advisor.NetworkAudioAdvisorError('no')
        with mock.patch.object(diagnose, 'diagnose', side_effect=error):
            self.refused_in_process()

    def test_unknown_flag_and_positional(self):
        self.refused('--spaceship')
        self.refused('spaceship')

    def test_abbreviation_and_missing_value(self):
        self.refused('--pre', WIRED)
        self.refused('--jitter-ms')


class Behaviour(unittest.TestCase):
    def test_help_exits_0_and_documents_everything(self):
        result = run('--help')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for text in (*EXPECTED, *Refusals.NUMBERS, '--preset', '--format', '--obstacles', '--codec', '--link-type',
                     '--no-multi-room-sync', '--shop-emi', '--bluetooth', 'exit status:', 'invalid arguments',
                     *advisor.OBSTACLE_LOSS_DB):
            self.assertIn(text, result.stdout)
        self.assertEqual(run('-h').stdout, result.stdout)

    def test_output_is_deterministic(self):
        for fmt in ('table', 'json'):
            args = ('--preset', DETACHED, '--format', fmt, '--rssi-dbm', '-71.5')
            self.assertEqual(run(*args).stdout, run(*args).stdout)

    def test_no_files_are_written(self):
        def files():
            return sorted((str(path), path.stat().st_mtime_ns) for folder in (SCRIPT.parent, ROOT / 'garage_audio')
                          for path in folder.rglob('*'))
        before = files()
        with tempfile.TemporaryDirectory() as folder:
            for fmt in ('table', 'json'):
                self.assertEqual(run('--preset', DETACHED, '--format', fmt, cwd=folder).returncode, 1)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(files(), before)

    def test_only_the_standard_library_and_the_advisor_are_imported(self):
        imports = [line for line in SCRIPT.read_text(encoding='utf-8').splitlines()
                   if line.startswith(('import ', 'from '))]
        for line in imports:
            name = line.split()[1].split('.')[0]
            self.assertTrue(name == 'garage_audio' or name in sys.stdlib_module_names, line)
            self.assertNotIn(name, ('socket', 'urllib', 'http', 'subprocess'))


if __name__ == '__main__':
    unittest.main()
